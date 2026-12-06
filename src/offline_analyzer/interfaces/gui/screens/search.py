"""The Search screen (T6, the review checkpoint).

Query, Words / Meaning / Hybrid, filters; a result list beside a reading pane that
opens each hit on its page with the matches highlighted and steps through them.

Searching never blocks the window: every search runs on a worker, typing waits for
a pause before searching, and only the newest search may land -- an answer to a
question that has since changed is dropped. While a new search runs, the previous
results stay where they are, with a "Searching…" line and Cancel above them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import count

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.core.errors import ModelNotAvailableError
from offline_analyzer.core.models import (
    DocumentStatus,
    ExtractedPage,
    FileType,
    SearchFilters,
    SearchMode,
    SearchResult,
    TextMatch,
)
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.base import EmptySpec, Screen, ScreenState
from offline_analyzer.interfaces.gui.screens.common import KIND, percent, short_date
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.selection import DocumentSelection, SelectionBar
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.tokens import (
    COLOR,
    ICON,
    METRIC,
    MOTION,
    SPACE,
    TYPE,
    Tone,
)
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    Button,
    Card,
    CheckBox,
    EmptyState,
    FilterChip,
    Icon,
    IconLabel,
    Label,
    SearchField,
    SegmentedControl,
    Tag,
    Toast,
    ToggleButton,
    Variant,
    display_path,
    isolate,
)
from offline_analyzer.interfaces.gui.widgets.page_view import PageView
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, SkeletonCover
from offline_analyzer.interfaces.gui.workers import Worker, run_in_background

_MODES = {"Words": SearchMode.KEYWORD, "Meaning": SearchMode.SEMANTIC, "Hybrid": SearchMode.HYBRID}
_HINTS = {
    "Words": "Words — the letters typed, anywhere in a word, as you type. Aa matches "
    "case; ab matches whole words only.",
    "Meaning": "Meaning — pages that say the same thing in other words, across English "
    "and Arabic. Slower.",
    "Hybrid": "Hybrid — both, ranked together. The best default.",
}
_MATCH = {
    SearchMode.KEYWORD: ("Words", Tone.NEUTRAL, False),
    SearchMode.SEMANTIC: ("Meaning", Tone.ACCENT, True),
    SearchMode.HYBRID: ("Words and meaning", Tone.ACCENT, True),
}
_TYPES = {
    "PDF": FileType.PDF,
    "Word": FileType.DOCX,
    "PowerPoint": FileType.PPTX,
    "Image": FileType.IMAGE,
    "Text": FileType.TEXT,
}
_LANGUAGES = {"English": "en", "Arabic": "ar"}
_STATUSES = {
    "Analyzed": [DocumentStatus.SUMMARIZED, DocumentStatus.ENTITIES_EXTRACTED],
    "In progress": [
        DocumentStatus.DISCOVERED,
        DocumentStatus.EXTRACTED,
        DocumentStatus.CHUNKED,
        DocumentStatus.INDEXED,
    ],
    "Failed": [DocumentStatus.FAILED],
}
_DATES = {"Last 30 days": 30, "Last 12 months": 365, "Last 3 years": 3 * 365}
#: Shorter than this, a query matches too much to be worth searching as you type.
_MIN_TYPED = 2
#: KeywordSearch marks the matched words in its snippets like this.
_MARKED = re.compile(r"\[([^\[\]]+)\]")


def snippet_spans(snippet: str, query: str) -> tuple[str, list[tuple[int, int]]]:
    """The snippet without the keyword index's markers, and where its matches are.

    A keyword snippet says which words matched; a meaning snippet does not, so there
    the query's own words are marked wherever they happen to appear."""
    spans: list[tuple[int, int]] = []
    clean, last = [], 0
    for marked in _MARKED.finditer(snippet):
        clean.append(snippet[last : marked.start()])
        start = sum(len(part) for part in clean)
        clean.append(marked.group(1))
        spans.append((start, start + len(marked.group(1))))
        last = marked.end()
    clean.append(snippet[last:])
    text = "".join(clean)
    if spans:
        return text, spans
    for word in {w for w in re.findall(r"\w+", query) if len(w) >= _MIN_TYPED}:
        # As Words search matches: the letters anywhere, in any case.
        pattern = re.compile(re.escape(word), re.IGNORECASE)
        spans.extend(m.span() for m in pattern.finditer(text))
    return text, sorted(spans)


@dataclass(frozen=True)
class _Request:
    query: str
    mode: SearchMode
    filters: SearchFilters
    match: TextMatch = field(default_factory=TextMatch)


# --- a result row --------------------------------------------------------------


class _ResultRow(QFrame):
    """Title and relevance; type, page, date, how it matched, OCR; a two-line snippet."""

    def __init__(
        self,
        result: SearchResult,
        query: str,
        relevance: float,
        selection: DocumentSelection | None = None,
    ) -> None:
        super().__init__()
        self.document_id = result.document_id
        self.setProperty("resultRow", True)
        column = QVBoxLayout(self)
        pad = METRIC.screen_padding
        column.setContentsMargins(
            pad - METRIC.selection_bar, METRIC.card_padding, pad, METRIC.card_padding
        )
        column.setSpacing(SPACE.xxs)

        top = QHBoxLayout()
        top.setSpacing(SPACE.sm)
        # A narrow results column cuts long titles and details with "…", the whole
        # of them in the tooltip, rather than mid-letter.
        # Picked for export: the same box a Documents row has, before the title.
        self.select: CheckBox | None = None
        if selection is not None:
            self.select = CheckBox(f"Select {result.title} for export")
            self.select.setChecked(result.document_id in selection)
            self.select.toggled.connect(
                lambda picked: selection.set(result.document_id, result.title, picked)
            )
            top.addWidget(self.select)
        title = Label(result.title, TYPE.strong, elide=True)
        title.set_marks([(s.start, s.end) for s in result.title_matches])
        top.addWidget(title, 1)
        score = Label(f"{relevance:.2f}", TYPE.small, tone="muted", tabular=True)
        score.setToolTip("Relevance, relative to the best match for this search")
        top.addWidget(score)
        column.addLayout(top)

        meta = QHBoxLayout()
        meta.setSpacing(SPACE.xs)
        where = f"page {result.page} of {result.page_count}" if result.page else ""
        details = [KIND[result.file_type], where, f"modified {short_date(result.modified_at)}"]
        meta.addWidget(
            Label(
                # Each part in the interface language: the line as a whole is in no catalog.
                " · ".join(t(d) for d in details if d),
                TYPE.small,
                tone="muted",
                tabular=True,
                elide=True,
            )
        )
        label, tone, filled = _MATCH[result.match_type]
        meta.addWidget(Tag(label, tone, filled=filled))
        if result.ocr_confidence is not None:
            meta.addWidget(Tag(f"OCR {percent(result.ocr_confidence)}"))
        meta.addStretch(1)
        column.addLayout(meta)

        text, spans = snippet_spans(result.snippet, query)
        # Two lines at most, as in the design: the reading pane has the rest. Plain
        # text with marks, not HTML, so the label reads its direction off the words.
        snippet = Label(text, TYPE.body, wrap=True, max_lines=2)
        snippet.set_marks(spans)
        column.addSpacing(SPACE.xxs)
        column.addWidget(snippet)
        self.setAccessibleName(f"{result.title}, {where}. {text}")

    def set_current(self, current: bool) -> None:
        self.setProperty("current", current)
        self.style().unpolish(self)
        self.style().polish(self)


# --- the reading pane ------------------------------------------------------------


@dataclass(frozen=True)
class _Opened:
    result: SearchResult
    page: ExtractedPage | None
    #: Where a meaning-only hit's passage sits on the page, when it can be found.
    passage: tuple[int, int] | None
    #: The words on the page the OCR was unsure of.
    doubts: list[tuple[int, int]] = field(default_factory=list)


class _ReadingPane(QWidget):
    open_in_documents = Signal(str, int, object)

    def __init__(self) -> None:
        super().__init__()
        self._opened: _Opened | None = None
        self.reader = PageView()
        self._pages = QStackedWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._pages)
        self._pages.addWidget(
            EmptyState(
                Icon.DOCUMENT,
                "No page selected",
                "Select a result to read the page it was found on, with the matches highlighted.",
            )
        )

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
        top = QHBoxLayout()
        top.setSpacing(SPACE.md)
        names = QVBoxLayout()
        names.setSpacing(SPACE.xxs)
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
        names.addWidget(self.title)
        names.addWidget(self.path)
        top.addLayout(names, 1)
        self.open_button = Button("Open in Documents", Variant.PRIMARY)
        self.open_button.clicked.connect(self._open_in_documents)
        top.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignTop)
        head.addLayout(top)
        self._tags = QHBoxLayout()
        self._tags.setSpacing(SPACE.xs)
        head.addLayout(self._tags)
        column.addWidget(header)

        bar = QFrame()
        bar.setProperty("toolbar", True)
        bar.setFixedHeight(METRIC.column_header)
        tools = QHBoxLayout(bar)
        tools.setContentsMargins(pad, 0, pad, 0)
        tools.setSpacing(SPACE.sm)
        self.previous = Button("Previous hit", compact=True)
        self.previous.clicked.connect(lambda: self.go_to(self.reader.current - 1))
        self.hit_label = Label("", TYPE.small, tone="secondary", tabular=True)
        self.next = Button("Next hit", compact=True)
        self.next.clicked.connect(lambda: self.go_to(self.reader.current + 1))
        self.page_label = Label("", TYPE.small, tone="muted", tabular=True)
        for widget in (self.previous, self.hit_label, self.next):
            tools.addWidget(widget)
        tools.addStretch(1)
        tools.addWidget(self.page_label)
        column.addWidget(bar)

        column.addWidget(self.reader, 1)

        self.doubt_note = Label(
            "Words marked in amber are ones the OCR was unsure of. Check them in Documents.",
            TYPE.small,
            tone="muted",
        )
        self.doubt_note.setContentsMargins(pad, SPACE.xs, pad, SPACE.sm)
        column.addWidget(self.doubt_note)
        self._pages.addWidget(content)

    def clear(self) -> None:
        self._opened = None
        self._pages.setCurrentIndex(0)

    def show_page(self, opened: _Opened) -> None:
        self._opened = opened
        result, page = opened.result, opened.page
        self.title.setText(result.title)
        self.path.setText(display_path(result.path))
        self._set_tags(result)
        where = result.page or 1
        self.page_label.setText(f"Page {where} of {result.page_count}")

        text = page.text if page is not None else ""
        self.reader.show_text(text, doubts=opened.doubts)
        self.doubt_note.setVisible(bool(opened.doubts))
        self._pages.setCurrentIndex(1)
        if result.matches:
            self.reader.mark([(s.start, s.end) for s in result.matches])
        elif opened.passage is not None:
            self.reader.mark([opened.passage], passage=True)
        self._sync_hits()

    def go_to(self, index: int) -> None:
        """Make hit `index` the current one: stronger mark, scrolled into view."""
        self.reader.go_to(index)
        self._sync_hits()

    def current_hit(self) -> tuple[int, int] | None:
        return self.reader.current_hit()

    def _sync_hits(self) -> None:
        count, index = self.reader.hit_count, self.reader.current
        opened = self._opened.result if self._opened is not None else None
        if not count and opened is not None and opened.title_matches:
            self.hit_label.setText("Found by its file name")
        elif not count:
            self.hit_label.setText("Found by meaning: no exact words on this page")
        elif self.reader.passage:
            self.hit_label.setText("Found by meaning: passage highlighted")
        else:
            self.hit_label.setText(f"Hit {index + 1} of {count} on this page")
        self.previous.setEnabled(not self.reader.passage and index > 0)
        self.next.setEnabled(not self.reader.passage and index < count - 1)

    def _set_tags(self, result: SearchResult) -> None:
        while self._tags.count():
            item = self._tags.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        if result.category:
            self._tags.addWidget(Tag(result.category, Tone.ACCENT, filled=True))
        language = {"ar": "Arabic", "en": "English"}.get(result.language or "", "")
        if language:
            self._tags.addWidget(Tag(language, Tone.NEUTRAL, filled=True))
        if result.ocr_confidence is not None:
            self._tags.addWidget(Tag(f"OCR {percent(result.ocr_confidence)}"))
        details = f"{KIND[result.file_type]} · modified {short_date(result.modified_at)}"
        self._tags.addWidget(Label(details, TYPE.small, tone="muted", tabular=True))
        self._tags.addStretch(1)

    def _open_in_documents(self) -> None:
        if self._opened is not None:
            result = self._opened.result
            spans = [(m.start, m.end) for m in result.matches]
            self.open_in_documents.emit(result.document_id, result.page or 1, spans)


# --- the screen -------------------------------------------------------------------


class SearchScreen(Screen):
    loading_text = "Searching the library"
    #: The person asked to open a document at a page (Open in Documents).
    open_document = Signal(str, int, object)
    #: The results as they now stand (query, document ids), for Export's scope.
    results_changed = Signal(str, object)
    #: Export results: the Export screen, scoped to them.
    export_requested = Signal(str, object)

    #: Export selected: the Export screen, scoped to the selection.
    export_selected = Signal()

    def __init__(self, services: AppServices, selection: DocumentSelection | None = None) -> None:
        super().__init__(ScreenId.SEARCH, "Find pages by the words on them or by what they mean.")
        self._services = services
        # Documents picked for export, here and in Documents: one selection, shared.
        self.selection = selection if selection is not None else DocumentSelection(self)
        self.selection.changed.connect(self._sync_selected)
        self._results: list[SearchResult] = []
        self._rows: list[_ResultRow] = []
        self._last: _Request | None = None
        self._generation = count(1)
        self._current_generation = 0
        self._worker: Worker | None = None
        self._opening = 0
        self._quiet = False
        self._pending = False

        self._save = Button("Save this search")
        self._save.clicked.connect(self._save_search)
        self._export = Button("Export results")
        self._export.clicked.connect(self._export_results)
        for button in (self._save, self._export):
            button.setEnabled(False)
            self.header.add_action(button)

        row = QHBoxLayout()
        row.setSpacing(SPACE.sm)
        # The shell owns Ctrl+F, so this field does not register its own.
        self.field = SearchField("Search documents", shortcut=False)
        self.field.submitted.connect(lambda _: self.search_now())
        self.field.textChanged.connect(self._typed)
        row.addWidget(self.field, 1)
        # Find's two options, beside the field where an editor puts them.
        self.match_case = ToggleButton("Aa", "Match case", keys="Alt+C")
        self.whole_word = ToggleButton("ab", "Match whole word", keys="Alt+W", underline=True)
        for toggle, keys in ((self.match_case, "Alt+C"), (self.whole_word, "Alt+W")):
            toggle.toggled.connect(self._match_changed)
            row.addWidget(toggle)
            QShortcut(
                QKeySequence(keys),
                self,
                toggle.toggle,
                context=Qt.ShortcutContext.WidgetWithChildrenShortcut,
            )
        self.mode = SegmentedControl(list(_MODES), label="Match by", current="Hybrid")
        self.mode.changed.connect(self._mode_changed)
        row.addWidget(self.mode)
        go = Button("Search", Variant.PRIMARY)
        go.clicked.connect(self.search_now)
        row.addWidget(go)
        self.controls.addLayout(row)
        self._hint = Label(_HINTS["Hybrid"], TYPE.small, tone="muted")
        self.controls.addWidget(self._hint)
        self.selection_bar = SelectionBar(self.selection, self.export_selected.emit)
        self.controls.addWidget(self.selection_bar)

        filters = QHBoxLayout()
        filters.setSpacing(SPACE.xs)
        self.type_filter = FilterChip("Type", list(_TYPES))
        self.category_filter = FilterChip("Category", [])
        self.language_filter = FilterChip("Language", list(_LANGUAGES))
        self.status_filter = FilterChip("Status", list(_STATUSES))
        self.date_filter = FilterChip("Date", list(_DATES), multiple=False, any_label="any time")
        self._chips = [
            self.type_filter,
            self.category_filter,
            self.language_filter,
            self.status_filter,
            self.date_filter,
        ]
        for chip in self._chips:
            chip.selection_changed.connect(self._filters_changed)
            filters.addWidget(chip)
        self.clear_filters = Button("Clear filters", Variant.GHOST)
        self.clear_filters.setEnabled(False)
        self.clear_filters.clicked.connect(self._clear_filters)
        filters.addWidget(self.clear_filters)
        filters.addStretch(1)
        self.controls.addLayout(filters)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(MOTION.search_debounce_ms)
        self._debounce.timeout.connect(self.search_now)

        panes = QHBoxLayout()
        panes.setSpacing(METRIC.section_gap)
        results = Card(padded=False)
        head = QFrame()
        head.setProperty("rule", "bottom")
        head.setFixedHeight(METRIC.column_header)
        head_row = QHBoxLayout(head)
        head_row.setContentsMargins(METRIC.screen_padding, 0, SPACE.sm, 0)
        head_row.setSpacing(SPACE.xs)
        self.count = Label("", TYPE.small_strong, tone="muted", tabular=True)
        head_row.addWidget(self.count)
        head_row.addStretch(1)
        self._busy = QWidget()
        busy_row = QHBoxLayout(self._busy)
        busy_row.setContentsMargins(0, 0, 0, 0)
        busy_row.setSpacing(SPACE.xs)
        busy_row.addWidget(IconLabel(Icon.SPINNER, COLOR.accent, ICON.inline))
        self.busy_text = Label("", TYPE.small, tone="muted")
        busy_row.addWidget(self.busy_text)
        stop = Button("Cancel", Variant.GHOST, compact=True)
        stop.clicked.connect(self.cancel_search)
        busy_row.addWidget(stop)
        self._busy.hide()
        head_row.addWidget(self._busy)
        self._sorted = Label("Sorted by relevance", TYPE.small, tone="muted")
        head_row.addWidget(self._sorted)
        results.body.addWidget(head)
        self.list = QListWidget()
        self.list.setProperty("results", True)
        self.list.setAccessibleName("Search results")
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.currentRowChanged.connect(self._open)
        results.body.addWidget(self.list, 1)
        panes.addWidget(results, 5)
        # Both panes take their share of the width, not their content's: opening a
        # long title must not shove the result list aside.
        for card in (results,):
            card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        reading = Card(padded=False)
        reading.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.pane = _ReadingPane()
        self.pane.open_in_documents.connect(self.open_document.emit)
        reading.body.addWidget(self.pane, 1)
        self._pane_cover = SkeletonCover(self.pane, Shape.DETAIL, 8)
        panes.addWidget(reading, 6)
        self.body.addLayout(panes, 1)
        self.show_empty(self.empty_spec())

    # Searching

    def load(self) -> None:
        """The Category filter offers the categories the library actually has."""
        documents = self._services.documents

        def categories() -> list[str]:
            return sorted({d.category for d in documents.list_all() if d.category})

        run_in_background(categories, on_done=self.category_filter.set_options, context=self)

    @property
    def searching(self) -> bool:
        """Whether a search is running whose answer will be shown."""
        return self._pending

    def request(self) -> _Request:
        return _Request(
            self.field.text().strip(), _MODES[self.mode.current()], self.filters(), self.match()
        )

    def match(self) -> TextMatch:
        return TextMatch(
            case_sensitive=self.match_case.isChecked(), whole_word=self.whole_word.isChecked()
        )

    def filters(self) -> SearchFilters:
        date = self.date_filter.selected()
        return SearchFilters(
            file_types=[_TYPES[t] for t in self.type_filter.selected()],
            categories=self.category_filter.selected(),
            languages=[_LANGUAGES[x] for x in self.language_filter.selected()],
            statuses=[s for x in self.status_filter.selected() for s in _STATUSES[x]],
            modified_from=datetime.now(UTC) - timedelta(days=_DATES[date[0]]) if date else None,
        )

    def _typed(self, text: str) -> None:
        # Search as you type, after a pause; an empty field goes back to the prompt.
        if not text.strip():
            self._debounce.stop()
            self.cancel_search()
            self._show_results([], _Request("", _MODES[self.mode.current()], self.filters()))
            return
        if len(text.strip()) >= _MIN_TYPED:
            self._debounce.start()

    def search_now(self) -> None:
        self._debounce.stop()
        request = self.request()
        if not request.query:
            self.show_empty(self.empty_spec())
            return
        generation = next(self._generation)
        self._current_generation = generation
        if self._worker is not None and self._worker.running:
            self._worker.cancel()  # its answer would be dropped anyway
        search = self._services.search

        worker = Worker(
            lambda _: search.search(
                request.query, mode=request.mode, filters=request.filters, match=request.match
            ),
            title=f"Searching for “{request.query}”",
            parent=self,
        )
        worker.result.connect(lambda found: self._landed(generation, request, found))
        worker.error.connect(lambda error: self._failed(generation, error))
        self._worker = worker
        self._pending = True
        if self.state is ScreenState.READY and self._results:
            # Keep what is on screen; say a new search is running above it.
            self.busy_text.setText(f"Searching for “{request.query}”…")
            self._busy.show()
            self._sorted.hide()
        else:
            self.show_loading(f"Searching for “{request.query}”", cancel=self.cancel_search)
        worker.start()

    def cancel_search(self) -> None:
        """Drop the running search. The results already on screen stay."""
        self._current_generation = next(self._generation)
        if self._worker is not None and self._worker.running:
            self._worker.cancel()
        self._end_busy()
        if self.state is ScreenState.LOADING:
            if self._results:
                self.show_ready()
            else:
                self.show_empty(self.empty_spec())

    def _landed(self, generation: int, request: _Request, found: object) -> None:
        if generation != self._current_generation:
            return  # the question changed while this one was answered
        assert isinstance(found, list)
        self._end_busy()
        self._show_results(found, request)

    def _failed(self, generation: int, error: object) -> None:
        if generation != self._current_generation or not isinstance(error, BaseException):
            return
        self._end_busy()
        self.show_error(error, fix=Action("Try again", self.search_now))

    def _end_busy(self) -> None:
        self._pending = False
        self._busy.hide()
        self._sorted.show()

    def _show_results(self, results: list[SearchResult], request: _Request) -> None:
        self._results, self._last = results, request
        self.results_changed.emit(request.query, [r.document_id for r in results])
        self.list.clear()
        self._rows = []
        top = max((r.score for r in results), default=0.0) or 1.0
        for result in results:
            row = _ResultRow(result, request.query, result.score / top, self.selection)
            item = QListWidgetItem()
            # Height from the row, width from the list: a long title elides, it never
            # widens the column or scrolls it sideways.
            item.setSizeHint(QSize(0, row.sizeHint().height()))
            item.setData(Qt.ItemDataRole.AccessibleTextRole, row.accessibleName())
            self.list.addItem(item)
            self.list.setItemWidget(item, row)
            self._rows.append(row)
        documents = len({r.document_id for r in results})
        noun = "result" if len(results) == 1 else "results"
        papers = "document" if documents == 1 else "documents"
        self.count.setText(f"{len(results)} {noun} · {documents} {papers}{_rules(request)}")
        self._save.setEnabled(bool(request.query))
        self._export.setEnabled(bool(results))
        if not request.query:
            self.pane.clear()
            self._pane_cover.stop()
            self.show_empty(self.empty_spec())
        elif not results:
            self.pane.clear()
            self._pane_cover.stop()
            self.show_empty(self._nothing_found())
        else:
            self.show_ready()
            self.list.setCurrentRow(0)

    # Opening a result

    def _open(self, row: int) -> None:
        for index, widget in enumerate(self._rows):
            widget.set_current(index == row)
        if not 0 <= row < len(self._results):
            return
        result = self._results[row]
        self._opening += 1
        ticket = self._opening
        documents, review = self._services.documents, self._services.review

        def read() -> _Opened:
            page = documents.get_page(result.document_id, result.page or 1)
            passage = None
            # Found by meaning: find its passage. Found by name alone: nothing to mark.
            by_name = bool(result.title_matches) and not result.matches
            if not result.matches and not by_name and page is not None:
                chunk = documents.get_chunk(result.chunk_id)
                passage = _locate(page.text, chunk.text if chunk is not None else "")
            doubts = [(d.start, d.end) for d in review.doubts_on(page)] if page else []
            return _Opened(result, page, passage, doubts)

        def show(opened: object) -> None:
            if ticket == self._opening and isinstance(opened, _Opened):
                self._pane_cover.stop()
                self.pane.show_page(opened)

        def failed(_error: Exception) -> None:
            if ticket == self._opening:
                self._pane_cover.stop()

        self._pane_cover.start()
        run_in_background(read, on_done=show, on_failed=failed, context=self)

    # Actions

    def _save_search(self) -> None:
        request = self._last
        if request is None or not request.query:
            return
        name, ok = QInputDialog.getText(
            self, t("Save this search"), t("Name it, to run it again later:"), text=request.query
        )
        if not ok or not name.strip():
            return
        search = self._services.search
        run_in_background(
            lambda: search.save_search(
                name,
                request.query,
                mode=request.mode,
                filters=request.filters,
                match=request.match,
            ),
            on_done=lambda _: self._saved(name.strip()),
            on_failed=lambda error: self.show_error(
                error, fix=Action("Try again", self._save_search)
            ),
            context=self,
        )

    def _saved(self, name: str) -> None:
        Toast.show_in(
            self.window(), f"Saved “{isolate(name)}”. Documents → Saved searches runs it again."
        )

    def show_saved(self) -> None:
        """Documents → Saved searches: the searches kept, newest first; one click runs
        it again on the library as it is now."""
        saved = self._services.search.saved_searches()
        if not saved:
            Toast.show_in(
                self.window(), "No saved searches yet. Search, then press Save this search."
            )
            return
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        for kept in saved:
            action = menu.addAction(f"{kept.name}  —  {kept.query}")
            action.triggered.connect(lambda _=False, k=kept: self.run_saved(k.name))
        self.saved_menu = menu
        menu.popup(self.field.mapToGlobal(self.field.rect().bottomLeft()))

    def run_saved(self, name: str) -> None:
        """Run a saved search again: its words, in the way it was saved."""
        kept = self._services.search.saved_search(name)
        if kept is None:
            return
        by_mode = {mode: label for label, mode in _MODES.items()}
        label = by_mode.get(kept.mode)
        if label is not None:
            self.mode.set_current(label)
        self.search_for(kept.query)

    def _export_results(self) -> None:
        """To the Export screen, scoped to these results: previewed before written."""
        ids = list(dict.fromkeys(r.document_id for r in self._results))
        if ids:
            self.export_requested.emit(self._last.query if self._last else "", ids)

    # Filters and modes

    def _filters_changed(self) -> None:
        self.clear_filters.setEnabled(any(chip.selected() for chip in self._chips))
        if not self._quiet and self.field.text().strip():
            self.search_now()

    def _clear_filters(self) -> None:
        self._quiet = True
        for chip in self._chips:
            chip.set_selected([])
        self._quiet = False
        self._filters_changed()

    def _mode_changed(self, mode: str) -> None:
        self._hint.setText(_HINTS[mode])
        # Meaning compares ideas, not letters: case and whole words mean nothing to it.
        meaning = mode == "Meaning"
        for toggle in (self.match_case, self.whole_word):
            toggle.setEnabled(not meaning)
            if meaning:
                toggle.setToolTip(f"{toggle.label}: not used by Meaning search")
            else:
                toggle._describe(toggle.isChecked())
        if self.field.text().strip():
            self.search_now()

    def _match_changed(self) -> None:
        if self.field.text().strip() and self.mode.current() != "Meaning":
            self.search_now()

    # States

    def _nothing_found(self) -> EmptySpec:
        query = self._last.query if self._last else self.field.text().strip()
        words = self.mode.current() == "Words"
        filtered = sum(1 for chip in self._chips if chip.selected())
        secondary = (
            Action(
                f"Clear {filtered} filters" if filtered > 1 else "Clear the filter",
                self._clear_filters,
            )
            if filtered
            else None
        )
        return EmptySpec(
            Icon.SEARCH_EMPTY,
            f"Nothing matched “{query}”",
            "Word search looks for the exact spelling. Search by meaning finds pages that "
            "say the same thing in other words, including Arabic ones."
            if words
            else "Try fewer or different words, or check the spelling.",
            primary=Action("Search by meaning instead", lambda: self.mode.set_current("Meaning"))
            if words
            else None,
            secondary=secondary,
        )

    def empty_spec(self) -> EmptySpec:
        if self.field.text().strip():
            return self._nothing_found()
        return EmptySpec(
            Icon.SEARCH,
            "Search your documents",
            "Type a few words. Words finds exact spellings; Meaning finds pages that say "
            "the same thing differently, in English or Arabic.",
            primary=Action("Type a search", self._start_typing),
        )

    def sample_error(self) -> BaseException:
        return ModelNotAvailableError(
            "The meaning-search model qwen3-embedding-0.6b-q8_0.gguf is not in the models folder"
        )

    def _start_typing(self) -> None:
        self.focus_search()

    def _sync_selected(self) -> None:
        """A document picked or dropped elsewhere -- in Documents, in Export, or on
        another result of the same document -- shows here too."""
        for row in self._rows:
            if row.select is not None:
                row.select.blockSignals(True)
                row.select.setChecked(row.document_id in self.selection)
                row.select.blockSignals(False)
                row.select.setAccessibleDescription(
                    "selected" if row.document_id in self.selection else "not selected"
                )

    def focus_search(self) -> bool:
        self.field.setFocus()
        self.field.selectAll()
        return True

    def search_for(self, text: str) -> None:
        self.field.blockSignals(True)
        self.field.setText(text)
        self.field.blockSignals(False)
        self.search_now()
        self.focus_search()


def _rules(request: _Request) -> str:
    """How Words matched, for the results line: " · Words, match case"."""
    if request.mode is SearchMode.SEMANTIC:
        return ""
    rules = [
        name
        for name, on in (
            ("match case", request.match.case_sensitive),
            ("whole words", request.match.whole_word),
        )
        if on
    ]
    return f" · {', '.join(rules)}" if rules else ""


def _locate(page_text: str, passage: str) -> tuple[int, int] | None:
    """Where a chunk's text sits on its page. A chunk can start mid-page or run onto
    the next one, so it is found by its opening words, then run to its end or the
    page's."""
    head = passage.strip()[:60]
    if not head:
        return None
    start = page_text.find(head)
    if start < 0:
        return None
    return start, min(len(page_text), start + len(passage.strip()))
