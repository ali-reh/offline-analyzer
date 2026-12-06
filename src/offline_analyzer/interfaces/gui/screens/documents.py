"""The Documents screen (T7): check what was extracted before trusting anything else.

A filterable table beside a detail panel with three tabs:

* Summary -- the summary, key points, keywords, and the category with how sure the
  classifier was. A document that needs review says so, with Review the text;
* Text -- the page text in the reading column with its OCR confidence. Words the OCR
  was unsure of are marked as warnings. Clicking any word selects it and opens the
  word panel under the page, which asks about it: it's correct as read, or it should
  say something else. A change goes through the real corrector, which re-chunks and
  re-indexes, so search finds the fix;
* People -- who and what the document mentions, each opening the Entities screen.

Review the text walks through the doubtful words one at a time, page to page, under
a review bar: Previous word and Next word move, each answer moves on by itself, Go
back leaves (answers already given stay saved), and Done marks the document reviewed,
taking it out of "Needs review".

Search's Open in Documents lands here, on the Text tab, at the hit's page, with the
matches highlighted.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from statistics import fmean

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetricsF, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.core.models import (
    Document,
    DocumentEntity,
    DoubtfulWord,
    ExtractedPage,
    Summary,
)
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.base import EmptySpec, Screen, describe_error
from offline_analyzer.interfaces.gui.screens.common import document_status, percent, short_date
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.library import (
    DocumentRow,
    Go,
    document_rows,
    nothing_imported,
)
from offline_analyzer.interfaces.gui.selection import (
    DocumentSelection,
    SelectionBar,
    documents_count,
)
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.fonts import font, set_text_style
from offline_analyzer.interfaces.gui.theme.paint import pill_size
from offline_analyzer.interfaces.gui.theme.tokens import ICON, METRIC, MOTION, SPACE, TYPE, Tone
from offline_analyzer.interfaces.gui.widgets import (
    ARABIC_ALIGN,
    Action,
    BannerKind,
    Button,
    Card,
    Column,
    DataTable,
    EmptyState,
    FilterChip,
    Icon,
    IconButton,
    InlineBanner,
    Label,
    SegmentedControl,
    Status,
    StatusPill,
    Tag,
    Toast,
    Variant,
    dialogs,
    display_path,
    is_rtl,
    isolate,
)
from offline_analyzer.interfaces.gui.widgets.page_view import PageView, Span
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, SkeletonCover
from offline_analyzer.interfaces.gui.workers import WorkContext, Worker, run_in_background

_KINDS = ["PDF", "Word", "PowerPoint", "Image", "Text"]
_STATUSES = [s.label for s in Status if s is not Status.NEEDS_PASSWORD]
_DATES = {"Last 30 days": 30, "Last 12 months": 365, "Last 3 years": 3 * 365}
_TABS = ["Summary", "Text", "Entities"]
_ENTITY_KIND = {"PERSON": "Person", "ORG": "Organization", "PLACE": "Place"}


@dataclass(frozen=True)
class _Detail:
    row: DocumentRow
    document: Document | None
    summary: Summary | None
    people: list[DocumentEntity]
    ocr: float | None  # mean confidence over the pages read by OCR
    doubts: list[DoubtfulWord]  # every word the OCR was unsure of, in reading order
    unsaved: list[int]  # the pages changed since the last save


@dataclass(frozen=True)
class _Pending:
    """An Open in Documents that arrived before the document was on screen."""

    document_id: str
    page: int
    spans: list[Span]


@dataclass(frozen=True)
class _Answered:
    """The page after an answer about one of its words, and what changed with it."""

    number: int
    page: ExtractedPage | None
    doubts: list[DoubtfulWord]
    #: Re-read when the text changed: the document's mentions were cut again.
    people: list[DocumentEntity] | None
    #: Where the answered word was, for the review to carry on after it.
    at: int
    #: The pages changed since the last save, this answer's included.
    unsaved: list[int]


@dataclass(frozen=True)
class _Reviewed:
    summary: Summary | None
    status: Status


def _words(count: int) -> str:
    return f"{count} word" if count == 1 else f"{count} words"


def _on_pages(pages: Sequence[int]) -> str:
    """'on page 3', 'on pages 1 and 3', 'on pages 1, 3 and 7', 'on 12 pages'."""
    if len(pages) == 1:
        return f"on page {pages[0]}"
    if len(pages) > 5:
        return f"on {len(pages)} pages"
    listed = ", ".join(str(n) for n in pages[:-1])
    return f"on pages {listed} and {pages[-1]}"


def _in_order(doubts: Sequence[DoubtfulWord]) -> list[DoubtfulWord]:
    return sorted(doubts, key=lambda d: (d.page, d.start))


def _clear(layout: QVBoxLayout | QHBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget() if item is not None else None
        if widget is not None:
            # Hidden now, deleted when Qt is next idle: until then it is still a child,
            # and must not be seen (or found) beside what replaces it.
            widget.hide()
            widget.deleteLater()
        elif item is not None and item.layout() is not None:
            _clear(item.layout())  # type: ignore[arg-type]


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


# --- the three tabs -----------------------------------------------------------


class _SummaryTab(QScrollArea):
    def __init__(self, review: Action) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._review = review
        content = QWidget()
        self._column = QVBoxLayout(content)
        pad = METRIC.screen_padding
        self._column.setContentsMargins(pad, pad, pad, pad)
        self._column.setSpacing(METRIC.section_gap)
        self.setWidget(content)

    def show_detail(self, detail: _Detail) -> None:
        _clear(self._column)
        summary = detail.summary
        if summary is not None and summary.needs_review:
            count = len(detail.doubts)
            why = (
                f"The OCR was unsure of {_words(count)} in this document. Check "
                f"{'it' if count == 1 else 'each one'} before relying on the summary."
                if count
                else "The classifier was not sure of the category, or the text was hard "
                "to read. Read the text before relying on the summary."
            )
            self._column.addWidget(
                InlineBanner(BannerKind.WARNING, "Check this one", why, fix=self._review)
            )
        if summary is None:
            self._column.addWidget(
                Label(
                    "Not summarized yet. The document is still being processed, or this "
                    "machine has no summary model (see Settings & health).",
                    TYPE.body,
                    tone="secondary",
                    wrap=True,
                    max_ch=METRIC.reading_column_ch,
                )
            )
            self._column.addStretch(1)
            return

        self._section("Summary")
        self._column.addWidget(
            Label(summary.short, TYPE.body, wrap=True, max_ch=METRIC.reading_column_ch)
        )
        if summary.key_points:
            self._section("Key points")
            points = QVBoxLayout()
            points.setSpacing(SPACE.xs)
            for point in summary.key_points:
                points.addWidget(
                    Label(f"•  {point}", TYPE.body, wrap=True, max_ch=METRIC.reading_column_ch)
                )
            self._column.addLayout(points)
        if summary.keywords:
            self._section("Keywords")
            row = QHBoxLayout()
            row.setSpacing(SPACE.xs)
            for keyword in summary.keywords:
                row.addWidget(Tag(keyword))
            row.addStretch(1)
            self._column.addLayout(row)
        self._section("Category")
        sure = f" · {percent(summary.confidence)} sure" if summary.confidence is not None else ""
        self._column.addWidget(Label(f"{detail.row.category or 'None yet'}{sure}", TYPE.body))
        self._column.addStretch(1)

    def _section(self, title: str) -> None:
        heading = Label(title, TYPE.subtitle)
        self._column.addWidget(heading)


class _ReviewBar(QFrame):
    """Over the page while a person reviews the text: how far they are, how to move
    between the doubtful words, and the two ways out."""

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("toolbar", "review")
        self.setAccessibleName("Reviewing the text")
        self.setFixedHeight(METRIC.column_header + SPACE.xs)
        row = QHBoxLayout(self)
        pad = METRIC.screen_padding
        row.setContentsMargins(pad, 0, pad, 0)
        row.setSpacing(SPACE.sm)
        self.back = Button("Go back", Variant.GHOST, icon_name=Icon.CHEVRON_LEFT, compact=True)
        self.back.setToolTip(
            "Leave the review. Answers you gave stay saved; the document still needs review."
        )
        self.progress = Label("", TYPE.small, tone="secondary", tabular=True, elide=True)
        # Icons, not words: the detail pane is half the window, and the bar has to
        # hold its way out (Go back, Done) at any width.
        self.previous = IconButton(Icon.CHEVRON_LEFT, "Previous word", compact=True)
        self.next = IconButton(Icon.CHEVRON_RIGHT, "Next word", compact=True)
        self.done = Button("Done", Variant.PRIMARY, icon_name=Icon.CHECK, compact=True)
        row.addWidget(self.back)
        row.addWidget(self.progress, 1)
        for button in (self.previous, self.next, self.done):
            row.addWidget(button)


class _WordPanel(QFrame):
    """Under the page, about the selected word: keep it as read, or say what it
    should be. Enter answers, Esc closes without an answer.

    Keeping a word asks once more before it is saved: it clears a warning a person
    may not have looked at closely, and after it the word is no longer marked.
    """

    keep_requested = Signal()
    change_requested = Signal(str)
    closed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("wordPanel", True)
        self.setAccessibleName("The selected word")
        column = QVBoxLayout(self)
        pad = METRIC.screen_padding
        column.setContentsMargins(pad, METRIC.card_padding, pad, METRIC.card_padding)
        column.setSpacing(SPACE.sm)

        head = QHBoxLayout()
        head.setSpacing(SPACE.sm)
        self.title = Label("", TYPE.subtitle)
        self.close_button = IconButton(Icon.CLOSE, "Close (Esc)", compact=True)
        self.close_button.clicked.connect(self.closed.emit)
        head.addWidget(self.title, 1)
        head.addWidget(self.close_button)
        column.addLayout(head)

        self.question = Label("", TYPE.body, wrap=True, max_ch=METRIC.reading_column_ch)
        column.addWidget(self.question)

        # Asking: what the page says, and the two answers.
        self._answering = QWidget()
        answer = QHBoxLayout(self._answering)
        answer.setContentsMargins(0, 0, 0, 0)
        answer.setSpacing(SPACE.sm)
        self.field = QLineEdit()
        set_text_style(self.field, TYPE.body)
        self.field.setAccessibleName("What the page says")
        self.field.setToolTip(
            "Enter changes the word, or keeps an unchanged word as read (you are asked "
            "to confirm). Esc closes."
        )
        self.field.textChanged.connect(self._sync)
        self.field.returnPressed.connect(self._enter)
        self.keep = Button("It's correct", icon_name=Icon.CHECK)
        self.keep.setToolTip("The OCR read this word right: keep it, and stop marking it.")
        self.keep.clicked.connect(self._ask_to_keep)
        # "Change word", not "Save": saving is the document's checkpoint (_SaveBar).
        self.change = Button("Change word", Variant.PRIMARY)
        self.change.clicked.connect(self._change_word)
        answer.addWidget(self.field, 1)
        answer.addWidget(self.keep)
        answer.addWidget(self.change)
        column.addWidget(self._answering)

        # Confirming "it's correct".
        self._confirming = QWidget()
        confirm = QHBoxLayout(self._confirming)
        confirm.setContentsMargins(0, 0, 0, 0)
        confirm.setSpacing(SPACE.sm)
        self.cancel = Button("Cancel")
        self.cancel.clicked.connect(self._back_to_question)
        self.confirm = Button("Keep word", Variant.PRIMARY, icon_name=Icon.CHECK)
        self.confirm.clicked.connect(self._confirmed)
        # The keys, in the room left of the buttons rather than on a line of their own.
        keys = Label("Enter keeps it · Esc goes back", TYPE.small, tone="secondary", elide=True)
        confirm.addWidget(keys, 1)
        confirm.addWidget(self.cancel)
        confirm.addWidget(self.confirm)
        column.addWidget(self._confirming)

        self.hint = Label("", TYPE.small, tone="secondary", wrap=True)
        column.addWidget(self.hint)

        self._word = ""
        self._doubtful = False
        self._busy = False
        self._asked = ("", "")  # the question's title and text, to go back to
        self.hide()

    @property
    def confirming(self) -> bool:
        return not self._confirming.isHidden()

    def ask(self, word: str, confidence: float | None, *, read_by_ocr: bool) -> None:
        """Ask about `word`: a doubtful one (with the OCR's confidence) or any other."""
        self._word, self._doubtful, self._busy = word, confidence is not None, False
        self.setProperty("doubtful", self._doubtful)
        _repolish(self)
        if confidence is not None:
            self._asked = (
                "Is this word right?",
                f"The OCR read “{word}” and was only {percent(confidence)} sure of it.",
            )
        else:
            read = "The OCR read" if read_by_ocr else "The text has"
            self._asked = (
                "Change this word",
                f"{read} “{word}”. Type what the page shows instead.",
            )
        self.keep.setVisible(self._doubtful)
        direction = (
            Qt.LayoutDirection.RightToLeft if is_rtl(word) else Qt.LayoutDirection.LeftToRight
        )
        self.field.setLayoutDirection(direction)
        self.field.setAlignment(ARABIC_ALIGN | Qt.AlignmentFlag.AlignVCenter)
        self.field.setText(word)
        self._show_question()
        self.show()

    def set_busy(self, what: str) -> None:
        self._busy = True
        self._set_enabled(False)
        self._set_hint(what)
        self.hint.show()

    def show_problem(self, title: str, cause: str) -> None:
        self._busy = False
        self._set_enabled(True)
        self.hint.show()  # hidden while confirming; a failure is worth the line
        self._set_hint(f"{title}. {cause}" if cause else title, tone="danger")

    def replacement(self) -> str:
        return self.field.text().strip()

    def changed(self) -> bool:
        return bool(self.replacement()) and self.replacement() != self._word

    # Asking, and confirming

    def _show_question(self) -> None:
        title, question = self._asked
        self.title.setText(title)
        self.question.setText(question)
        self._confirming.hide()
        self._answering.show()
        self.hint.show()
        self._set_enabled(True)

    def _ask_to_keep(self) -> None:
        """ "It's correct": say what keeping the word does, and ask to confirm it."""
        if self._busy or not self._doubtful:
            return
        self.title.setText("Keep this word as read?")
        self.question.setText(
            # Opens with English words: a sentence takes its direction from its
            # first letter, and an Arabic word first would turn it right to left.
            f"The word “{self._word}” will be kept as read and no longer marked for "
            "review. You can undo this later."
        )
        self._answering.hide()
        self.hint.hide()
        self._confirming.show()
        self.confirm.setFocus()

    def _back_to_question(self) -> None:
        self._show_question()
        self.field.setFocus()
        self.field.selectAll()

    def _confirmed(self) -> None:
        if not self._busy and self.confirming:
            self.keep_requested.emit()

    # Keys, hints and buttons

    def _set_enabled(self, enabled: bool) -> None:
        for widget in (self.field, self.keep, self.close_button, self.cancel, self.confirm):
            widget.setEnabled(enabled)
        self._sync()

    def _sync(self) -> None:
        self.change.setEnabled(not self._busy and self.changed())
        if self._busy or self.confirming:
            return
        if self.changed():
            hint = f"Enter changes “{self._word}” to “{self.replacement()}”."
        elif not self.replacement():
            hint = "Type the word the page shows."
        elif self._doubtful:
            hint = "Type the right word to change it, or keep it as read."
        else:
            hint = "Type the right word to change it."
        self._set_hint(hint)

    def _set_hint(self, text: str, *, tone: str = "secondary") -> None:
        self.hint.setText(text)
        if self.hint.property("tone") != tone:
            self.hint.setProperty("tone", tone)
            _repolish(self.hint)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # The field and the buttons pass Esc (and, on a button, Enter) up to here.
        key = event.key()
        if self._busy:
            super().keyPressEvent(event)
        elif key == Qt.Key.Key_Escape:
            if self.confirming:
                self._back_to_question()
            else:
                self.closed.emit()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.confirming:
            self._confirmed()
        else:
            super().keyPressEvent(event)

    def _change_word(self) -> None:
        if self.changed():
            self.change_requested.emit(self.replacement())

    def _enter(self) -> None:
        if self._busy:
            return
        if self.changed():
            self.change_requested.emit(self.replacement())
        elif self._doubtful and self.replacement() == self._word:
            self._ask_to_keep()


class _SaveBar(QWidget):
    """Under the page while the document has changes since its last save. Undo takes
    them back to that save; Save makes them permanent -- after asking, since then
    nothing can take them back. On a document that needs review, saving also marks it
    reviewed, as Done does, and says so before it is confirmed.
    """

    undo_requested = Signal()
    save_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName("Unsaved changes")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE.sm)
        self.status = Label("", TYPE.small, tone="secondary", wrap=True)
        self.undo = Button("Undo changes", Variant.GHOST, icon_name=Icon.UNDO, compact=True)
        self.undo.setToolTip("Take back the changes since the last save, and their doubts.")
        self.undo.clicked.connect(self.undo_requested.emit)
        self.save = Button("Save changes", Variant.PRIMARY, compact=True)
        self.save.setToolTip("Make the changes permanent. Once saved, they can't be undone.")
        self.save.clicked.connect(self._ask)
        self.cancel = Button("Cancel", compact=True)
        self.cancel.clicked.connect(self._back)
        self.confirm = Button("Save", Variant.PRIMARY, icon_name=Icon.CHECK, compact=True)
        self.confirm.clicked.connect(self._confirmed)
        row.addWidget(self.status, 1)
        for button in (self.undo, self.save, self.cancel, self.confirm):
            row.addWidget(button)
        self._pages: list[int] = []
        self._confirming = False
        self._busy = False
        self._finishes_review = False
        self.hide()

    @property
    def confirming(self) -> bool:
        return self._confirming

    def show_changes(self, pages: Sequence[int], *, finishes_review: bool = False) -> None:
        """The pages changed since the last save; none hides the bar.
        `finishes_review`: the document needs review, and saving marks it reviewed."""
        self._pages, self._finishes_review = list(pages), finishes_review
        if not self._pages:
            self._confirming = False
        self._show_state()
        self.setVisible(bool(self._pages))

    def reset(self) -> None:
        """Stop asking, without saving."""
        if self._confirming:
            self._confirming = False
            self._show_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._sync_buttons()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # The buttons pass Esc and Enter up to here.
        key = event.key()
        if self._confirming and not self._busy and key == Qt.Key.Key_Escape:
            self._back()
        elif self._confirming and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._confirmed()
        else:
            super().keyPressEvent(event)

    def _ask(self) -> None:
        if self._busy:
            return
        self._confirming = True
        self._show_state()
        self.confirm.setFocus()

    def _back(self) -> None:
        self._confirming = False
        self._show_state()
        self.save.setFocus()

    def _confirmed(self) -> None:
        if self._confirming and not self._busy:
            self.save_requested.emit()

    def _show_state(self) -> None:
        where = _on_pages(self._pages) if self._pages else ""
        also = " and mark the document as reviewed" if self._finishes_review else ""
        if self._confirming:
            self.status.setText(
                f"Save the changes {where}{also}? Once saved, they can't be undone."
            )
        else:
            self.status.setText(f"Unsaved changes {where}.")
        self.save.setToolTip(f"Make the changes permanent{also}. Once saved, they can't be undone.")
        self.undo.setVisible(not self._confirming)
        self.save.setVisible(not self._confirming)
        self.cancel.setVisible(self._confirming)
        self.confirm.setVisible(self._confirming)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        for button in (self.undo, self.save, self.cancel, self.confirm):
            button.setEnabled(not self._busy)


class _TextTab(QWidget):
    """One page at a time: its OCR confidence, its doubtful words, and a word's panel."""

    def __init__(self) -> None:
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        self.review_bar = _ReviewBar()
        self.review_bar.hide()
        column.addWidget(self.review_bar)

        bar = QFrame()
        bar.setProperty("toolbar", True)
        bar.setFixedHeight(METRIC.column_header + SPACE.xs)
        tools = QHBoxLayout(bar)
        pad = METRIC.screen_padding
        tools.setContentsMargins(pad, 0, pad, 0)
        tools.setSpacing(SPACE.sm)
        # Arrows either side of "Page 41 of 96", not worded buttons: the detail pane
        # is half the window, and at its narrowest the words did not fit.
        self.previous = IconButton(Icon.CHEVRON_LEFT, "Previous page", compact=True)
        self.page_label = Label("", TYPE.small, tone="secondary", tabular=True)
        self.next = IconButton(Icon.CHEVRON_RIGHT, "Next page", compact=True)
        self.ocr_label = Label("", TYPE.small, tone="muted", tabular=True)
        self.ocr_label.setToolTip("How this page was read, and how sure the OCR was")
        self.review = Button("", compact=True)
        self.review.setToolTip("Go through the words the OCR was unsure of, one at a time.")
        tools.addWidget(self.previous)
        tools.addWidget(self.page_label)
        tools.addWidget(self.next)
        tools.addSpacing(SPACE.sm)
        tools.addWidget(self.ocr_label)
        tools.addStretch(1)
        tools.addWidget(self.review)
        column.addWidget(bar)

        self.page = PageView()
        column.addWidget(self.page, 1)

        self.panel = _WordPanel()
        column.addWidget(self.panel)

        # Makes way for the word panel while it is open: the panel says all there is
        # to say about the word, and in a short window both would crush the page.
        self.footer = QWidget()
        footer = QVBoxLayout(self.footer)
        footer.setContentsMargins(pad, SPACE.xs, pad, SPACE.sm)
        footer.setSpacing(SPACE.sm)
        self.note = Label("", TYPE.small, tone="muted", wrap=True)
        footer.addWidget(self.note)
        self.save_bar = _SaveBar()
        footer.addWidget(self.save_bar)
        column.addWidget(self.footer)


class _PeopleTab(QWidget):
    open_entity = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._people: list[DocumentEntity] = []
        self.table = DataTable(
            [
                Column("Name", lambda p: p.entity.canonical_name),
                Column(
                    "Kind",
                    lambda p: _ENTITY_KIND.get(p.entity.entity_type, p.entity.entity_type.title()),
                    width=METRIC.rail // 2,
                ),
                Column("Mentions", lambda p: p.mentions, numeric=True, width=METRIC.rail // 3),
                Column(
                    "Pages",
                    lambda p: ", ".join(str(n) for n in p.pages),
                    numeric=True,
                    width=METRIC.rail // 2,
                ),
            ],
            label="People, organizations and places in this document",
        )
        self.table.row_activated.connect(self._open)
        self.table.selectionModel().selectionChanged.connect(self._sync)
        column.addWidget(self.table, 1)
        actions = QHBoxLayout()
        pad = METRIC.screen_padding
        actions.setContentsMargins(pad, SPACE.sm, pad, SPACE.sm)
        self.open_button = Button("Open in Entities")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(lambda: self._open(self.table.selected_row() or 0))
        actions.addWidget(self.open_button)
        self.empty = Label(
            "No entities found in this document. People, organizations and places are "
            "found when a document is analyzed; after its text is corrected, on the next "
            "entity run.",
            TYPE.small,
            tone="muted",
            wrap=True,
        )
        actions.addWidget(self.empty, 1)
        column.addLayout(actions)

    def show_people(self, people: Sequence[DocumentEntity]) -> None:
        self._people = list(people)
        self.table.set_rows(self._people)
        self.table.setVisible(bool(self._people))
        self.empty.setVisible(not self._people)
        self.open_button.setVisible(bool(self._people))
        self._sync()

    def _sync(self) -> None:
        self.open_button.setEnabled(self.table.selected_row() is not None)

    def _open(self, row: int) -> None:
        if 0 <= row < len(self._people):
            self.open_entity.emit(self._people[row].entity.id)


# --- the screen ------------------------------------------------------------------


class DocumentsScreen(Screen):
    loading_text = "Reading the library"
    loading_skeleton = ((Shape.ROWS, 8),)
    #: Open the Entities screen at this entity.
    open_entity = Signal(str)

    #: Export selected: the Export screen, scoped to the selection.
    export_selected = Signal()

    #: Ask about it: a new chat about one document, (id, title).
    ask_about = Signal(str, str)

    #: A document has been taken out of the library: what other screens show of the
    #: library -- counts, results -- is out of date.
    removed = Signal()

    #: How many documents need review, each time the list is read or one changes: the
    #: Needs review menu entry's badge.
    review_count = Signal(int)

    def __init__(
        self,
        services: AppServices,
        go: Go,
        selection: DocumentSelection | None = None,
    ) -> None:
        super().__init__(
            ScreenId.DOCUMENTS, "Every document, with its summary, text and the people in it."
        )
        self._services, self._go = services, go
        self._rows: list[DocumentRow] = []
        self._shown: list[DocumentRow] = []
        self._detail: _Detail | None = None
        self._open_page: ExtractedPage | None = None
        self._page_number = 1
        self._page_ticket = 0
        #: Documents taken out of the library and not gone yet: hidden at once, removed
        #: when the toast's Undo has run out (or the window closes), by id, with the
        #: row to put back.
        self._removing: dict[str, tuple[QTimer, DocumentRow]] = {}
        #: The document's doubtful words, kept current as they are answered.
        self._doubts: list[DoubtfulWord] = []
        #: The pages changed since the document's last save.
        self._unsaved: list[int] = []
        #: The selected word on the open page: start, end, text.
        self._word: tuple[int, int, str] | None = None
        self._busy = False
        self._reviewing = False
        self._back_to = "Summary"
        self._pending: _Pending | None = None
        self._ticket = 0

        filters = QHBoxLayout()
        filters.setSpacing(SPACE.xs)
        self.type_filter = FilterChip("Type", _KINDS)
        self.status_filter = FilterChip("Status", _STATUSES)
        self.date_filter = FilterChip("Date", list(_DATES), multiple=False, any_label="any time")
        self.category_filter = FilterChip("Category", [])
        self._chips = [self.type_filter, self.status_filter, self.date_filter, self.category_filter]
        for chip in self._chips:
            chip.selection_changed.connect(self._apply_filters)
            filters.addWidget(chip)
        self.clear_filters = Button("Clear filters", Variant.GHOST)
        self.clear_filters.setEnabled(False)
        self.clear_filters.clicked.connect(self._clear_filters)
        filters.addWidget(self.clear_filters)
        filters.addStretch(1)
        self.select_all_button = Button("Select all", Variant.GHOST)
        self.select_all_button.setToolTip(
            "Pick every document shown for export (Ctrl+A); the filters decide which"
        )
        self.select_all_button.clicked.connect(self.select_all_shown)
        filters.addWidget(self.select_all_button)
        self.count = Label("", TYPE.small, tone="muted", tabular=True)
        filters.addWidget(self.count)
        self.controls.addLayout(filters)
        # Documents picked for export, here and in Search: one selection, shared.
        self.selection = selection if selection is not None else DocumentSelection(self)
        self.selection_bar = SelectionBar(self.selection, self.export_selected.emit)
        self.controls.addWidget(self.selection_bar)
        self.refresh_button = Button("Refresh")
        self.refresh_button.setToolTip(
            "Read the library again: documents imported since, and their latest status (F5)."
        )
        self.refresh_button.clicked.connect(self.refresh)
        self.header.add_action(self.refresh_button)
        refresh = QShortcut(QKeySequence("F5"), self)
        refresh.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        refresh.activated.connect(self.refresh)

        panes = QHBoxLayout()
        panes.setSpacing(METRIC.section_gap)
        listing = Card(padded=False)
        # Beside the detail panel there is room for four columns; the type is in the
        # detail and in the Type filter.
        self.table = DataTable(
            [
                Column(
                    "",
                    lambda r: "Selected for export" if r.id in self.selection else "Not selected",
                    # The box and its padding: every pixel spared goes to the name.
                    width=METRIC.cell_padding_x + ICON.control + SPACE.xs,
                    check=lambda r: r.id in self.selection,
                    on_check=lambda r, picked: self.selection.set(r.id, r.title, picked),
                ),
                Column("Name", lambda r: r.title),
                Column("Pages", lambda r: r.pages, numeric=True, width=METRIC.rail // 4),
                Column("Status", lambda r: r.status, pill=True, width=_status_width()),
                Column("Modified", lambda r: r.modified, numeric=True, width=_date_width()),
            ],
            label="Documents",
        )
        self.table.selectionModel().selectionChanged.connect(self._selected)
        self.selection.changed.connect(self.table.viewport().update)
        self.selection.changed.connect(self._sync_select_all)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._row_menu_at)
        select_all = QShortcut(QKeySequence.StandardKey.SelectAll, self.table)
        select_all.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        select_all.activated.connect(self.select_all_shown)
        listing.body.addWidget(self.table)
        panes.addWidget(listing, 1)

        detail = Card(padded=False)
        self._detail_pages = QStackedWidget()
        self._detail_pages.addWidget(
            EmptyState(
                Icon.DOCUMENT,
                "No document selected",
                "Select a document to read its summary, check its text, and see who it mentions.",
            )
        )
        self._detail_pages.addWidget(self._build_detail())
        detail.body.addWidget(self._detail_pages, 1)
        # Skeletons over what is being read: another document's details, a page of its
        # text, a summary being written again.
        self._detail_cover = SkeletonCover(self._detail_pages, Shape.DETAIL, 5)
        self._page_cover = SkeletonCover(self.text_tab.page, Shape.LINES, 12)
        self._summary_cover = SkeletonCover(self.summary_tab, Shape.LINES, 6)
        panes.addWidget(detail, 1)
        # Each pane takes its share of the width, whatever it happens to be showing.
        for card in (listing, detail):
            card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.body.addLayout(panes, 1)

    def _build_detail(self) -> QWidget:
        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        header = QFrame()
        header.setProperty("rule", "bottom")
        head = QVBoxLayout(header)
        pad = METRIC.screen_padding
        head.setContentsMargins(pad, METRIC.card_padding, pad, METRIC.card_padding)
        head.setSpacing(SPACE.sm)
        self.title = Label("", TYPE.title, wrap=True)
        # One line, cut with "…" and whole in the tooltip: a long path wrapping here
        # would push the page down in a short window.
        self.path = Label(
            "",
            TYPE.small,
            tone="muted",
            tabular=True,
            elide=True,
            elide_mode=Qt.TextElideMode.ElideMiddle,
        )
        # Its own line, not the end of the tag row: beside four tags in a half-window
        # pane it was cut off.
        self.facts = Label("", TYPE.small, tone="muted", tabular=True, wrap=True)
        head.addWidget(self.title)
        head.addWidget(self.path)
        head.addWidget(self.facts)
        # Hidden while reviewing: the review bar needs the height, and is the task.
        self._actions = QWidget()
        self._actions.setLayout(self._build_actions())
        head.addWidget(self._actions)
        self._tags = QHBoxLayout()
        self._tags.setSpacing(SPACE.xs)
        head.addLayout(self._tags)
        self._tab_pages = QStackedWidget()
        self.tabs = SegmentedControl(_TABS, label="Show", current="Summary")
        self.tabs.changed.connect(lambda tab: self._tab_pages.setCurrentIndex(_TABS.index(tab)))
        head.addWidget(self.tabs)
        column.addWidget(header)

        self.summary_tab = _SummaryTab(
            Action("Review the text", lambda: self.start_review(back_to="Summary"))
        )
        tab = self.text_tab = _TextTab()
        tab.previous.clicked.connect(lambda: self._load_page(self._page_number - 1))
        tab.next.clicked.connect(lambda: self._load_page(self._page_number + 1))
        tab.save_bar.undo_requested.connect(self._undo)
        tab.save_bar.save_requested.connect(self._save_changes)
        tab.review.clicked.connect(lambda: self.start_review(back_to="Text"))
        tab.page.word_picked.connect(self._picked)
        tab.panel.keep_requested.connect(self._keep)
        tab.panel.change_requested.connect(self._change)
        tab.panel.closed.connect(self._close_word)
        tab.review_bar.back.clicked.connect(self._leave_review)
        tab.review_bar.previous.clicked.connect(lambda: self._step(-1))
        tab.review_bar.next.clicked.connect(lambda: self._step(+1))
        tab.review_bar.done.clicked.connect(self._done)
        self.people_tab = _PeopleTab()
        self.people_tab.open_entity.connect(self.open_entity.emit)
        for page in (self.summary_tab, self.text_tab, self.people_tab):
            self._tab_pages.addWidget(page)
        column.addWidget(self._tab_pages, 1)
        return content

    def _build_actions(self) -> QHBoxLayout:
        """What can be done with the document open: its file, a chat about it, and in
        More the rest -- its folder, a new summary, another category, removal.

        Three buttons, not four: beside the list at the window's narrowest, a fourth
        cut "Show in folder" and "Ask about it" short. The right-click menu on a row
        has every one of them too."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE.xs)
        self.open_button = Button("Open", icon_name=Icon.DOCUMENT, compact=True)
        self.open_button.setToolTip("Open the file in the program Windows has for it")
        self.open_button.clicked.connect(lambda: self.open_file())
        self.ask_button = Button("Ask about it", icon_name=Icon.CHAT, compact=True)
        self.ask_button.setToolTip("A new chat that answers from this document only")
        self.ask_button.clicked.connect(lambda: self.ask_about_document())
        # No icon of its own: Qt draws a menu button's arrow.
        self.more_button = Button("More", compact=True)
        menu = QMenu(self.more_button)
        self.folder_action = menu.addAction("Show in folder")
        self.folder_action.triggered.connect(lambda: self.show_in_folder())
        menu.addSeparator()
        self.summarize_action = menu.addAction("Summarize again")
        self.summarize_action.triggered.connect(lambda: self.summarize_again())
        self.category_action = menu.addAction("Change category…")
        self.category_action.triggered.connect(lambda: self.change_category())
        menu.addSeparator()
        self.remove_action = menu.addAction("Remove from library")
        self.remove_action.triggered.connect(lambda: self.remove_document())
        self.more_button.setMenu(menu)
        for button in (self.open_button, self.ask_button, self.more_button):
            row.addWidget(button)
        row.addStretch(1)
        return row

    # Picking for export, and the right-click menu

    def _all_shown_picked(self) -> bool:
        return bool(self._shown) and all(row.id in self.selection for row in self._shown)

    def select_all_shown(self) -> None:
        """Tick every document the filters show -- or, when they all are, untick them.
        The ones hidden by a filter are left as they are: what is shown is what is
        meant."""
        picked = not self._all_shown_picked()
        self.selection.set_many([(row.id, row.title) for row in self._shown], picked)

    def _sync_select_all(self) -> None:
        self.select_all_button.setText("Deselect all" if self._all_shown_picked() else "Select all")
        self.select_all_button.setEnabled(bool(self._shown))

    def row_menu(self, row: DocumentRow) -> QMenu:
        """What a right-click on `row` offers: the document's own actions, picking it
        for export, and -- when it is one of several picked -- the two that make sense
        for all of them at once."""
        menu = QMenu(self)
        menu.addAction("Open", lambda: self.open_file(row))
        menu.addAction("Show in folder", lambda: self.show_in_folder(row))
        menu.addAction("Ask about it", lambda: self.ask_about_document(row))
        menu.addSeparator()
        again = menu.addAction("Summarize again", lambda: self.summarize_again(row))
        again.setEnabled(self._services.summarize_again is not None)
        menu.addAction("Change category…", lambda: self.change_category(row))
        remove = menu.addAction("Remove from library", lambda: self.remove_document(row))
        remove.setEnabled(self._services.remove_document is not None)
        menu.addSeparator()
        if row.id in self.selection:
            menu.addAction("Deselect", lambda: self.selection.remove(row.id))
        else:
            menu.addAction("Select for export", lambda: self.selection.add(row.id, row.title))
        menu.addAction(
            "Deselect all" if self._all_shown_picked() else "Select all",
            self.select_all_shown,
        )
        picked = self._picked_rows()
        if row.id in self.selection and len(picked) > 1:
            count = len(picked)
            menu.addSeparator()
            menu.addAction(
                f"Change category of {count:,} selected…",
                lambda: self.change_category_of(picked),
            )
            many = menu.addAction(
                f"Remove {count:,} selected from library", lambda: self._remove(picked)
            )
            many.setEnabled(self._services.remove_document is not None)
        return menu

    def _row_menu_at(self, position: QPoint) -> None:
        index = self.table.indexAt(position)
        if not index.isValid() or index.row() >= len(self._shown):
            return
        row = self._shown[index.row()]
        # The row right-clicked is the one acted on, so it is the one shown too.
        self.table.select_row(index.row())
        self.row_menu(row).exec(self.table.viewport().mapToGlobal(position))

    def _picked_rows(self) -> list[DocumentRow]:
        return [row for row in self._rows if row.id in self.selection]

    # The document's actions

    def _open(self, row: DocumentRow | None = None) -> tuple[DocumentRow, Document] | None:
        """The document acted on: `row`'s, from the right-click menu, or the one open."""
        if row is not None:
            document = self._services.documents.get(row.id)
            return (row, document) if document is not None else None
        detail = self._detail
        if detail is None or detail.document is None:
            return None
        return detail.row, detail.document

    def open_file(self, row: DocumentRow | None = None) -> None:
        opened = self._open(row)
        if opened is not None and not self._services.open_file(opened[1].path):
            self._file_missing(opened[1])

    def show_in_folder(self, row: DocumentRow | None = None) -> None:
        opened = self._open(row)
        if opened is not None and not self._services.show_in_folder(opened[1].path):
            self._file_missing(opened[1])

    def _file_missing(self, document: Document) -> None:
        Toast.show_in(
            self.window(),
            f"The file is not at {isolate(display_path(document.path))} any more. "
            "It may have been moved or renamed since it was imported.",
        )

    def ask_about_document(self, row: DocumentRow | None = None) -> None:
        opened = self._open(row)
        if opened is not None:
            self.ask_about.emit(opened[0].id, opened[0].title)

    def summarize_again(self, row: DocumentRow | None = None) -> Worker | None:
        """A new summary from the text as it is now -- after OCR fixes, or a change of
        summary language -- keeping the category it has.

        Listed in Activity while it runs, like an import: a long document is minutes
        of model time, and that is where to see it and Cancel it. Activity says when
        it is done, or why not."""
        opened, again = self._open(row), self._services.summarize_again
        if opened is None or again is None:
            return None
        row, _ = opened
        if not dialogs.ask(
            self,
            f"Write a new summary of {row.title}?",
            "The summary it has now is replaced. This can take a few minutes; you can "
            "follow it, and stop it, under Tasks running.",
            yes="Yes, write a new one",
        ):
            return None
        self.summarize_action.setEnabled(False)

        def work(context: WorkContext) -> None:
            again(row.id, context.check)

        worker = Worker(work, title=f"Summarizing {isolate(row.title)} again", parent=self)

        def landed(_: object) -> None:
            self._changed_now(row.id)
            if self._detail is not None and self._detail.row.id == row.id:
                self._selected()

        def finished() -> None:
            self.summarize_action.setEnabled(True)
            self._summary_cover.stop()

        worker.result.connect(landed)
        worker.finished.connect(finished)
        if self._detail is not None and self._detail.row.id == row.id:
            self._summary_cover.start()  # the summary on screen is being written again
        self.work_started.emit(worker)
        return worker.start()

    def choose_category(self, title: str, current: str | None, options: list[str]) -> str | None:
        """Ask for the category; None when the person changed their mind. Any name will
        do: the list is the library's, and a new one is typed in."""
        choices = sorted(set(options) | ({current} if current else set()))
        chosen, ok = QInputDialog.getItem(
            self,
            t("Change category"),
            f"Category for {isolate(title)}:",
            choices,
            choices.index(current) if current in choices else 0,
            True,  # editable: a category the library does not have yet
        )
        if not ok:
            return None
        return " ".join(chosen.split()) or None

    def change_category(self, row: DocumentRow | None = None) -> None:
        opened = self._open(row)
        if opened is not None:
            self.change_category_of([opened[0]])

    def change_category_of(self, rows: Sequence[DocumentRow]) -> None:
        """One category for one document, or for every one picked."""
        if not rows:
            return
        documents = self._services.documents
        current = rows[0].category if len({r.category for r in rows}) == 1 else None
        title = rows[0].title if len(rows) == 1 else documents_count(len(rows))
        known = sorted({r.category for r in self._rows if r.category})
        chosen = self.choose_category(title, current, known)
        if chosen is None:
            return
        ids = [r.id for r in rows if r.category != chosen]

        def apply() -> None:
            for document_id in ids:
                document = documents.get(document_id)
                if document is not None:
                    documents.upsert(document.model_copy(update={"category": chosen}))
                    documents.touch(document_id)

        def done(_: object) -> None:
            Toast.show_in(
                self.window(),
                f"{isolate(title)} {'is' if len(rows) == 1 else 'are'} in {chosen} now.",
            )
            self.refresh()

        if ids:
            run_in_background(apply, on_done=done, context=self)

    def remove_document(self, row: DocumentRow | None = None) -> None:
        opened = self._open(row)
        if opened is not None:
            self._remove([opened[0]])

    def _remove(self, rows: Sequence[DocumentRow]) -> None:
        """Take documents out of the library -- text, summary, people and both indexes;
        the files stay where they are. Gone from the list at once, and removed for good
        when the toast's Undo runs out, so undoing never has to rebuild one."""
        if not rows or self._services.remove_document is None:
            return
        what = f'"{rows[0].title}"' if len(rows) == 1 else f"these {len(rows)} documents"
        if not dialogs.ask(
            self,
            f"Remove {what} from the library?",
            "Its text, summary and search entries are removed from the app. The file on "
            "your computer is not touched, and you can press Undo right after.",
            yes="Yes, remove it",
            danger=True,
        ):
            return
        ids = [row.id for row in rows]
        for row in rows:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda document_id=row.id: self._finish_removal(document_id))
            self._removing[row.id] = (timer, row)
            timer.start(MOTION.toast_ms + 500)
        if self._detail is not None and self._detail.row.id in ids:
            self._detail, self._pending = None, None
            self._detail_cover.stop()
            self._detail_pages.setCurrentIndex(0)
        # Not for export any more either: they are not in the library.
        self.selection.set_many([(row.id, row.title) for row in rows], False)
        self._show([r for r in self._rows if r.id not in ids])
        what = isolate(rows[0].title) if len(rows) == 1 else documents_count(len(rows))
        files = "The file is" if len(rows) == 1 else "The files are"
        Toast.show_in(
            self.window(),
            f"Removed {what} from the library. {files} not touched.",
            undo=lambda: self._undo_removals(ids),
        )

    def _undo_removals(self, ids: Sequence[str]) -> None:
        for document_id in ids:
            self._undo_removal(document_id, select=len(ids) == 1)

    def _undo_removal(self, document_id: str, *, select: bool = True) -> None:
        held = self._removing.pop(document_id, None)
        if held is None:
            return
        timer, row = held
        timer.stop()
        self._show(sorted([*self._rows, row], key=lambda r: r.modified_at, reverse=True))
        if select:
            self.select_document(document_id)

    def _finish_removal(self, document_id: str) -> None:
        held = self._removing.pop(document_id, None)
        remove = self._services.remove_document
        if held is None or remove is None:
            return
        title = held[1].title

        def failed(error: Exception) -> None:
            Toast.show_in(self.window(), f"Could not remove {isolate(title)}: {error}")

        run_in_background(
            lambda: remove(document_id),
            on_done=lambda _: self.removed.emit(),
            on_failed=failed,
            context=self,
        )

    def flush_removals(self) -> None:
        """Remove now what is waiting for its Undo to run out: the window is closing."""
        remove = self._services.remove_document
        for document_id, (timer, _) in list(self._removing.items()):
            timer.stop()
            if remove is not None:
                remove(document_id)
        self._removing.clear()

    # The list

    def load(self) -> None:
        # Read again (Refresh, here or on the Overview): the open document stays open
        # if it is still there.
        if self._detail is not None and self._pending is None:
            self._pending = _Pending(self._detail.row.id, 1, [])
        self.run(
            lambda _: document_rows(self._services),
            what=self.loading_text,
            on_result=self._show,
            empty_when=lambda rows: not rows,
            empty=self.empty_spec(),
        )

    def show_filtered(self, category: str | None = None, status: Status | None = None) -> None:
        """Only one category, or one status (neither: everything): where the
        Overview's cards lead. Works before the list has loaded too."""
        if category is not None:
            # On offer even before the library is read, so the choice survives it.
            known = {row.category for row in self._rows if row.category}
            self.category_filter.set_options(sorted(known | {category}))
        wanted = {
            self.category_filter: [category] if category else [],
            self.status_filter: [status.label] if status else [],
        }
        for chip in self._chips:
            chip.blockSignals(True)
            chip.set_selected(wanted.get(chip, []))
            chip.blockSignals(False)
        self._apply_filters()

    def restart(self) -> None:
        """Every document, from the top, read from the library again, with no
        filters. What is open stays open -- it may have changes not saved yet."""
        self._clear_filters()
        self.table.scrollToTop()
        self.refresh()

    def refresh(self) -> None:
        """Read the library again -- documents imported since, and their latest
        status -- keeping the open document open if it is still there."""
        self.load()

    def _show(self, rows: list[DocumentRow]) -> None:
        # One being removed stays hidden, though the database still has it.
        self._rows = [row for row in rows if row.id not in self._removing]
        self.category_filter.set_options(sorted({r.category for r in rows if r.category}))
        self._apply_filters()
        self._count_review()
        if self._pending is not None:
            if any(row.id == self._pending.document_id for row in rows):
                self._select(self._pending.document_id)
            else:
                # Gone from the library since: nothing is open, rather than a
                # detail panel for a document that no longer exists.
                self._pending, self._detail = None, None
                self._detail_cover.stop()
                self._detail_pages.setCurrentIndex(0)

    def _apply_filters(self) -> None:
        kinds = set(self.type_filter.selected())
        statuses = set(self.status_filter.selected())
        categories = set(self.category_filter.selected())
        dates = self.date_filter.selected()
        since = datetime.now(UTC) - timedelta(days=_DATES[dates[0]]) if dates else None
        self._shown = [
            row
            for row in self._rows
            if (not kinds or row.kind in kinds)
            and (not statuses or row.status.label in statuses)
            and (not categories or row.category in categories)
            and (since is None or row.modified_at >= since)
        ]
        self.table.set_rows(self._shown)
        self.count.setText(f"{len(self._shown):,} of {len(self._rows):,} documents")
        self._sync_select_all()
        self.clear_filters.setEnabled(any(chip.selected() for chip in self._chips))

    def _clear_filters(self) -> None:
        for chip in self._chips:
            chip.blockSignals(True)
            chip.set_selected([])
            chip.blockSignals(False)
        self._apply_filters()

    # Opening a document

    def select_document(self, document_id: str) -> None:
        """Select a document (Open in Documents without a page)."""
        self.open_at(document_id, 1, [])

    def open_at(self, document_id: str, page: int, spans: Sequence[Span]) -> None:
        """Open a document on its Text tab at `page`, with `spans` highlighted: where
        Search's Open in Documents lands."""
        self._pending = _Pending(document_id, page, list(spans))
        if self._rows:
            self._select(document_id)

    def _select(self, document_id: str) -> None:
        index = next((i for i, row in enumerate(self._shown) if row.id == document_id), None)
        if index is None and any(row.id == document_id for row in self._rows):
            # Hidden by a filter: the person asked for this document, so show it.
            self._clear_filters()
            index = next(i for i, row in enumerate(self._shown) if row.id == document_id)
        if index is None:
            return
        if self.table.selected_row() == index:
            # Selected already, so selecting it changes nothing: once it is on show,
            # turn to the page asked for here (its read on the way does it otherwise).
            if self._detail is not None and self._detail.row.id == document_id:
                self._open_pending(document_id)
        else:
            self.table.select_row(index)
        self.table.scrollTo(self.table.model().index(index, 0))

    def _selected(self) -> None:
        index = self.table.selected_row()
        if index is None or index >= len(self._shown):
            return
        row = self._shown[index]
        self._ticket += 1
        ticket = self._ticket
        documents, entities = self._services.documents, self._services.entities
        review = self._services.review

        def read() -> _Detail:
            pages = documents.get_pages(row.id)
            read_by_ocr = [p.ocr_confidence for p in pages if p.ocr_confidence is not None]
            return _Detail(
                row=row,
                document=documents.get(row.id),
                summary=documents.get_summary(row.id),
                people=entities.entities_in_document(row.id),
                ocr=fmean(read_by_ocr) if read_by_ocr else None,
                doubts=_in_order([d for page in pages for d in review.doubts_on(page)]),
                unsaved=[page.number for page in pages if page.unsaved],
            )

        def show(detail: object) -> None:
            if ticket == self._ticket and isinstance(detail, _Detail):
                self._detail_cover.stop()
                self._show_detail(detail)

        def failed(_error: Exception) -> None:
            if ticket == self._ticket:
                self._detail_cover.stop()

        self._detail_cover.start()
        run_in_background(read, on_done=show, on_failed=failed, context=self)

    def _show_detail(self, detail: _Detail) -> None:
        self._detail, self._doubts = detail, list(detail.doubts)
        self._unsaved = list(detail.unsaved)
        # Another document: whatever was being reviewed or asked about was the last one's.
        self._reviewing, self._word = False, None
        self.text_tab.panel.hide()
        self.text_tab.save_bar.reset()
        self._sync_review()
        self._show_header(detail)
        self.summary_tab.show_detail(detail)
        self.people_tab.show_people(detail.people)
        self._detail_pages.setCurrentIndex(1)
        self._open_pending(detail.row.id)

    def _open_pending(self, document_id: str) -> None:
        """The page Open in Documents asked for, its matches marked, on the Text tab;
        else the first page."""
        pending = (
            self._pending if self._pending and self._pending.document_id == document_id else None
        )
        self._pending = None
        if pending is not None and (pending.spans or pending.page > 1):
            self.tabs.set_current("Text")
            self._load_page(pending.page, pending.spans)
        else:
            self._load_page(1)

    def _show_header(self, detail: _Detail) -> None:
        row = detail.row
        self.title.setText(row.title)
        self.path.setText(display_path(detail.document.path) if detail.document is not None else "")
        has_file = detail.document is not None
        self.open_button.setEnabled(has_file)
        self.folder_action.setEnabled(has_file)
        again = self._services.summarize_again is not None
        self.summarize_action.setEnabled(again and has_file)
        self.summarize_action.setToolTip(
            "" if again else "Needs the summary model: see Settings & health"
        )
        self.remove_action.setEnabled(self._services.remove_document is not None)
        _clear(self._tags)
        self._tags.addWidget(StatusPill(row.status))
        if row.category:
            self._tags.addWidget(Tag(row.category, Tone.ACCENT, filled=True))
        language = {"ar": "Arabic", "en": "English"}.get(row.language, "")
        if language:
            self._tags.addWidget(Tag(language, Tone.NEUTRAL, filled=True))
        if detail.ocr is not None:
            self._tags.addWidget(Tag(f"OCR {percent(detail.ocr)}"))
        self._tags.addStretch(1)
        pages = f"{row.pages} page{'' if row.pages == 1 else 's'}"
        self.facts.setText(f"{row.kind} · {pages} · modified {row.modified}")

    # The Text tab

    def _load_page(
        self,
        number: int,
        spans: Sequence[Span] = (),
        then: Callable[[], None] | None = None,
    ) -> None:
        detail = self._detail
        if detail is None:
            return
        number = max(1, min(number, max(detail.row.pages, 1)))
        documents, document_id = self._services.documents, detail.row.id
        self._page_ticket += 1
        ticket = self._page_ticket

        def read() -> ExtractedPage | None:
            return documents.get_page(document_id, number)

        def show(page: object) -> None:
            if ticket != self._page_ticket or self._detail is None:
                return  # another page, or another document, was asked for since
            self._page_cover.stop()
            self._show_page(number, page if isinstance(page, ExtractedPage) else None, spans)
            if then is not None:
                then()

        def failed(_error: Exception) -> None:
            if ticket == self._page_ticket:
                self._page_cover.stop()

        self._page_cover.start()
        run_in_background(read, on_done=show, on_failed=failed, context=self)

    def _show_page(self, number: int, page: ExtractedPage | None, spans: Sequence[Span]) -> None:
        assert self._detail is not None
        tab = self.text_tab
        self._open_page, self._page_number, self._word = page, number, None
        tab.panel.hide()
        total = self._detail.row.pages
        tab.page_label.setText(f"Page {number} of {total}")
        tab.previous.setEnabled(number > 1)
        tab.next.setEnabled(number < total)
        if page is None:
            tab.page.show_text("")
            tab.ocr_label.setText("This page has no text.")
            tab.note.setText("")
        else:
            doubts = self._doubts_on(number)
            tab.page.show_text(page.text, doubts=[(d.start, d.end) for d in doubts])
            if spans:
                tab.page.mark(list(spans))
            tab.ocr_label.setText(_ocr_line(page))
            tab.note.setText(_page_note(page, len(doubts)))
        self._sync_review()

    def _doubts_on(self, number: int) -> list[DoubtfulWord]:
        return [d for d in self._doubts if d.page == number]

    def _doubt_at(self, start: int, end: int) -> DoubtfulWord | None:
        return next(
            (d for d in self._doubts_on(self._page_number) if d.start < end and start < d.end),
            None,
        )

    # A word

    def _picked(self, start: int, end: int, word: str, by_keyboard: bool) -> None:
        # Picked with the arrow keys, the focus stays on the page so the keys keep
        # moving through it; a click goes straight to the answer.
        self._pick(start, end, word, focus=not by_keyboard)

    def _pick(self, start: int, end: int, word: str, *, focus: bool) -> None:
        page = self._open_page
        if page is None or self._busy:
            return
        tab = self.text_tab
        tab.save_bar.reset()  # a word picked is an answer to give, not a save to confirm
        self._word = (start, end, word)
        tab.page.select((start, end))
        doubt = self._doubt_at(start, end)
        tab.panel.ask(
            word, doubt.confidence if doubt is not None else None, read_by_ocr=page.ocr_used
        )
        if focus:
            tab.panel.field.setFocus()
            tab.panel.field.selectAll()
        self._sync_review()

    def _close_word(self) -> None:
        tab = self.text_tab
        focus = QApplication.focusWidget()
        had_focus = focus is not None and tab.panel.isAncestorOf(focus)
        self._word = None
        tab.page.select(None)
        tab.panel.hide()
        if had_focus:
            tab.page.setFocus()
        self._sync_review()

    def _keep(self) -> None:
        word, detail = self._word, self._detail
        if word is None or detail is None or detail.document is None:
            return
        start, end, text = word
        document, number, review = detail.document, self._page_number, self._services.review
        user = self._services.user

        def keep() -> _Answered:
            page = review.keep_word(document, number, start, end, by=user)
            return _Answered(
                number,
                page,
                _in_order(review.doubts(document)),
                None,
                start,
                [p.number for p in review.changes(document)],
            )

        self._answer(keep, f"Keeping “{text}”…", done=f"Kept “{text}” as the OCR read it.")

    def _change(self, replacement: str) -> None:
        word, detail = self._word, self._detail
        if word is None or detail is None or detail.document is None:
            return
        start, end, _ = word
        document, number, review = detail.document, self._page_number, self._services.review
        entities, user = self._services.entities, self._services.user

        def change() -> _Answered:
            page = review.correct_word(document, number, start, end, replacement, by=user)
            return _Answered(
                number,
                page,
                _in_order(review.doubts(document)),
                entities.entities_in_document(document.id),
                start,
                [p.number for p in review.changes(document)],
            )

        self._answer(
            change,
            "Changing the word and updating search…",
            done=f"Changed. Search now finds “{replacement}”.",
        )

    def _answer(self, work: Callable[[], _Answered], what: str, *, done: str) -> None:
        """Save an answer off the UI thread, then show the page as it now is -- and,
        while reviewing, move on to the next doubtful word."""
        detail = self._detail
        if detail is None:
            return
        self._busy = True
        self.text_tab.panel.set_busy(what)

        def saved(result: object) -> None:
            self._busy = False
            if isinstance(result, _Answered) and self._is_open(detail):
                # While reviewing, the next word is the news; elsewhere, say it saved.
                self._answered(result, advance=True, message=None if self._reviewing else done)

        def failed(error: Exception) -> None:
            self._busy = False
            problem = describe_error(error)
            self.text_tab.panel.show_problem(f"That didn't work: {problem.title}", problem.cause)

        run_in_background(work, on_done=saved, on_failed=failed, context=self)

    def _answered(self, result: _Answered, *, advance: bool, message: str | None) -> None:
        self._doubts, self._unsaved = result.doubts, result.unsaved
        if result.people is not None and self._detail is not None:
            self._detail = replace(self._detail, people=result.people, doubts=result.doubts)
            self.people_tab.show_people(result.people)
        self._page_ticket += 1  # a page read still on its way is older than this one
        self._show_page(result.number, result.page, ())
        if self._reviewing and advance:
            self._carry_on(result.number, result.at)
        if message:
            Toast.show_in(self.window(), message)

    def _undo(self) -> None:
        """Take back every change since the last save, on every page."""
        detail = self._detail
        if detail is None or detail.document is None or self._busy:
            return
        document, number = detail.document, self._page_number
        documents, entities, review = (
            self._services.documents,
            self._services.entities,
            self._services.review,
        )

        def undo() -> tuple[_Answered, bool]:
            undone = review.undo_changes(document)
            pages = [documents.get_page(document.id, n) for n in undone]
            back_to_a_save = any(p is not None and p.saved_at is not None for p in pages)
            answered = _Answered(
                number,
                documents.get_page(document.id, number),
                _in_order(review.doubts(document)),
                entities.entities_in_document(document.id),
                0,
                [],
            )
            return answered, back_to_a_save

        def undone(result: object) -> None:
            self._busy = False
            self.text_tab.save_bar.set_busy(False)
            if not isinstance(result, tuple) or not self._is_open(detail):
                return
            answered, back_to_a_save = result
            back = "as it was at the last save" if back_to_a_save else "as the OCR read it"
            self._answered(answered, advance=False, message=f"Changes undone. The text is {back}.")

        def failed(error: Exception) -> None:
            self._busy = False
            self.text_tab.save_bar.set_busy(False)
            problem = describe_error(error)
            Toast.show_in(self.window(), f"Not undone: {problem.title}.")

        self._busy = True
        self.text_tab.save_bar.set_busy(True)
        run_in_background(undo, on_done=undone, on_failed=failed, context=self)

    def _save_changes(self) -> None:
        """Save: the changes so far become permanent, and Undo's new starting point. On a
        document that needs review, it is Done as well: saved means checked."""
        detail = self._detail
        if detail is None or detail.document is None or self._busy:
            return
        document, number = detail.document, self._page_number
        documents, review, user = (
            self._services.documents,
            self._services.review,
            self._services.user,
        )
        finishing = self._needs_review()

        def save() -> tuple[int, ExtractedPage | None, _Reviewed | None]:
            count = review.save(document, by=user)
            reviewed = self._finish(document, detail.row) if finishing else None
            return count, documents.get_page(document.id, number), reviewed

        def saved(result: object) -> None:
            self._busy = False
            self.text_tab.save_bar.set_busy(False)
            if not isinstance(result, tuple) or not self._is_open(detail):
                return
            count, page, reviewed = result
            self._changed_now(detail.row.id)
            self._unsaved = []
            self._page_ticket += 1  # a page read still on its way is older than this one
            self._show_page(number, page, ())  # the note now says who saved it
            pages = "1 page" if count == 1 else f"{count} pages"
            if reviewed is not None:
                self._reviewed(reviewed, saved=pages)
            else:
                Toast.show_in(self.window(), f"Saved changes on {pages}. They're permanent now.")

        def failed(error: Exception) -> None:
            self._busy = False
            self.text_tab.save_bar.set_busy(False)
            problem = describe_error(error)
            Toast.show_in(self.window(), f"Not saved: {problem.title}.")

        self._busy = True
        self.text_tab.save_bar.set_busy(True)
        run_in_background(save, on_done=saved, on_failed=failed, context=self)

    def _needs_review(self) -> bool:
        """Flagged for a person's review, which Done -- or Save -- clears. (The flag,
        not the status: a document the classifier could not place still shows Needs
        review after it, until it has a category.)"""
        summary = self._detail.summary if self._detail is not None else None
        return summary is not None and summary.needs_review

    def _is_open(self, detail: _Detail) -> bool:
        return self._detail is not None and self._detail.row.id == detail.row.id

    # Reviewing

    def start_review(self, *, back_to: str = "Text") -> None:
        """Go through the doubtful words from the first one on (or after) this page.
        `back_to` is the tab Go back and Done return to."""
        if self._detail is None:
            return
        self._reviewing, self._back_to = True, back_to
        self.tabs.set_current("Text")
        self._sync_review()
        if self._doubts:
            later = [d for d in self._doubts if d.page >= self._page_number]
            self._go_to_doubt(later[0] if later else self._doubts[0])
        else:
            self.text_tab.review_bar.done.setFocus()

    def _step(self, direction: int) -> None:
        """The next doubtful word after the selected one (or the one before),
        wrapping round the document."""
        if not self._doubts or self._busy:
            return
        here = (self._page_number, self._word[0] if self._word is not None else -1)
        if direction > 0:
            later = [d for d in self._doubts if (d.page, d.start) > here]
            self._go_to_doubt(later[0] if later else self._doubts[0])
        else:
            earlier = [d for d in self._doubts if (d.page, d.start) < here]
            self._go_to_doubt(earlier[-1] if earlier else self._doubts[-1])

    def _carry_on(self, number: int, at: int) -> None:
        """After an answer: the next doubtful word from where that one was."""
        if not self._doubts:
            self.text_tab.review_bar.done.setFocus()
            return
        later = [d for d in self._doubts if (d.page, d.start) >= (number, at)]
        self._go_to_doubt(later[0] if later else self._doubts[0])

    def _go_to_doubt(self, doubt: DoubtfulWord) -> None:
        def select() -> None:
            self._pick(doubt.start, doubt.end, doubt.text, focus=True)

        if doubt.page == self._page_number and self._open_page is not None:
            select()
        else:
            self._load_page(doubt.page, then=select)

    def _leave_review(self) -> None:
        """Go back: out of the review, to where it started. Nothing is undone."""
        self._reviewing = False
        self._close_word()
        self.tabs.set_current(self._back_to)

    def _done(self) -> None:
        detail = self._detail
        if detail is None or detail.document is None:
            return
        document, row = detail.document, detail.row

        def finish() -> _Reviewed:
            return self._finish(document, row)

        def finished(result: object) -> None:
            self.text_tab.review_bar.done.setEnabled(True)
            if isinstance(result, _Reviewed) and self._is_open(detail):
                self._changed_now(detail.row.id)
                self._reviewed(result)

        def failed(error: Exception) -> None:
            self.text_tab.review_bar.done.setEnabled(True)
            problem = describe_error(error)
            Toast.show_in(self.window(), f"Not marked as reviewed: {problem.title}.")

        self.text_tab.review_bar.done.setEnabled(False)
        run_in_background(finish, on_done=finished, on_failed=failed, context=self)

    def _finish(self, document: Document, row: DocumentRow) -> _Reviewed:
        """Mark it reviewed, and read back what that makes its status. Off the UI
        thread: Done and Save both come here."""
        documents = self._services.documents
        self._services.review.finish(document)
        summary = documents.get_summary(document.id)
        stored = documents.get(document.id)
        status = document_status(stored, summary) if stored is not None else row.status
        return _Reviewed(summary, status)

    def _replace_row(self, row: DocumentRow) -> None:
        # In place: re-listing would lose the selection, and with it the document on
        # screen.
        self._rows = [row if r.id == row.id else r for r in self._rows]
        for index, shown in enumerate(self._shown):
            if shown.id == row.id:
                self._shown[index] = row
                self.table.replace_row(index, row)
        self._count_review()

    def _count_review(self) -> None:
        self.review_count.emit(sum(row.status is Status.NEEDS_REVIEW for row in self._rows))

    def _changed_now(self, document_id: str) -> None:
        """A change was just made to the document here: Modified says today."""
        now = datetime.now(UTC)
        for row in self._rows:
            if row.id == document_id:
                stamped = replace(row, modified=short_date(now), modified_at=now)
                self._replace_row(stamped)
                if self._detail is not None and self._detail.row.id == document_id:
                    self._detail = replace(self._detail, row=stamped)
                    self._show_header(self._detail)

    def _reviewed(self, result: _Reviewed, *, saved: str | None = None) -> None:
        """The review is finished: by Done, or by Save (`saved` says what it saved)."""
        assert self._detail is not None
        row = replace(self._detail.row, status=result.status)
        self._detail = replace(self._detail, row=row, summary=result.summary)
        self._replace_row(row)
        self._show_header(self._detail)
        self.summary_tab.show_detail(self._detail)
        if self._unsaved:
            # Stay on the text, where Save is: the review is over, the changes are not
            # permanent yet.
            self._reviewing = False
            self._close_word()
            self.tabs.set_current("Text")
        elif self._reviewing:
            self._leave_review()
        if saved is not None and result.status is Status.NEEDS_REVIEW:
            message = f"Saved changes on {saved}. The document still needs a category."
        elif saved is not None:
            message = f"Saved changes on {saved}, and marked the document as reviewed."
        elif result.status is Status.NEEDS_REVIEW:
            message = "Text reviewed. The document still needs a category."
        else:
            message = "Marked as reviewed."
        # A sentence at a time in the interface language: together they are in no catalog.
        message = t(message)
        left = len(self._doubts)
        if left:
            message += " " + t(
                f"{_words(left).capitalize()} left unchecked, still marked on the page."
            )
        if self._unsaved:
            message += " " + t("Save your changes to make them permanent.")
        Toast.show_in(self.window(), message)

    def _sync_review(self) -> None:
        tab, detail = self.text_tab, self._detail
        tab.footer.setVisible(tab.panel.isHidden())
        tab.save_bar.show_changes(self._unsaved, finishes_review=self._needs_review())
        left = len(self._doubts)
        needs_review = detail is not None and detail.row.status is Status.NEEDS_REVIEW
        tab.review.setText(f"Review {_words(left)}" if left else "Review the text")
        tab.review.setVisible(
            not self._reviewing and self._open_page is not None and (left > 0 or needs_review)
        )
        bar = tab.review_bar
        bar.setVisible(self._reviewing)
        self._actions.setVisible(not self._reviewing)
        if not self._reviewing:
            return
        # Nothing left to move between: the arrows go, and leave room for the rest.
        bar.previous.setVisible(left > 0)
        bar.next.setVisible(left > 0)
        current = self._doubt_at(*self._word[:2]) if self._word is not None else None
        if not left:
            bar.progress.setText("All words checked")
        elif current is not None:
            place = self._doubts.index(current) + 1
            # The page is in the toolbar under the bar ("Page 41 of 96").
            bar.progress.setText(f"Word {place} of {left}")
        else:
            bar.progress.setText(f"{_words(left).capitalize()} to check")
        bar.progress.setToolTip(
            "Every word the OCR was unsure of has an answer. Done marks the document as reviewed."
            if not left
            else "The words the OCR was unsure of that have no answer yet."
        )
        bar.done.setToolTip(
            "Mark the document as reviewed."
            if not left
            else f"Mark the document as reviewed. {_words(left).capitalize()} left "
            "unchecked stay marked."
        )

    # States

    def empty_spec(self) -> EmptySpec:
        return nothing_imported(self._go)


def _ocr_line(page: ExtractedPage) -> str:
    """How this page was read, short enough for the page toolbar."""
    if not page.ocr_used:
        return "No OCR needed"
    return f"OCR {percent(page.ocr_confidence)}" if page.ocr_confidence is not None else "OCR"


def _page_note(page: ExtractedPage, doubts: int) -> str:
    """Under the page: what the marks mean, and who saved it. (Changes not yet saved
    are the save bar's to tell.)"""
    if doubts:
        note = (
            f"Marked words are ones the OCR was unsure of ({doubts} on this page). "
            "Click one to check it."
        )
    else:
        note = "Click any word to change it."
    if page.saved_by and not page.unsaved:
        note += f" Saved by {page.saved_by}."
    return note


def _date_width() -> int:
    """The Modified column: the widest date it shows, in the table's own figures, and
    its cell padding -- measured, so a date is never cut to "2 Aug 20…". Every month,
    as its name is in the interface language."""
    metrics = QFontMetricsF(font(TYPE.body, tabular=True))
    widest = max(
        metrics.horizontalAdvance(short_date(datetime(2026, month, 28)).replace("28", "30"))
        for month in range(1, 13)
    )
    return math.ceil(widest) + 2 * METRIC.cell_padding_x + 1


def _status_width() -> int:
    """The Status column: the widest pill a document's status can be, and padding."""
    statuses = (
        Status.ANALYZED,
        Status.ANALYZING,
        Status.QUEUED,
        Status.NEEDS_REVIEW,
        Status.FAILED,
    )
    widest = max(pill_size(status.label, strong=True).width() for status in statuses)
    return math.ceil(widest) + 2 * METRIC.cell_padding_x
