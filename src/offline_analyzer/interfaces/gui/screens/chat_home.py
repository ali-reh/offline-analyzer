"""The chat's start page (the 2026-11 redesign): a greeting, the library at a glance,
and four large ways to start. It takes the place of the Overview as the first thing
the app shows, and of the line of text that used to sit over an empty chat.

Each starting card sends a request to the chat, the same as typing it, so a card and
the words it stands for do exactly the same thing.
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import Label, LinkButton
from offline_analyzer.interfaces.gui.widgets.icons import Icon, IconLabel

#: The four ways to start: (icon, title, one line, what it sends to the chat).
STARTS = (
    (Icon.IMPORT, "Import files", "Bring in a folder or a few files", "Import files"),
    (
        Icon.FOLDER,
        "Organize into folders",
        "By category and year, with a plan first",
        "Organize my documents by category and year",
    ),
    (Icon.EXPORT, "Export", "Your documents as a spreadsheet or a copy", "Export my documents"),
    (Icon.PEN, "Write a document", "A proposal, a CV, a report: guided", "Write a document"),
)


def greeting(now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


class _StartCard(QPushButton):
    def __init__(self, icon: Icon, title: str, line: str) -> None:
        super().__init__()
        self.setProperty("startCard", True)
        self.setAccessibleName(t(title))
        self.setAccessibleDescription(t(line))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE.md, SPACE.sm, SPACE.md, SPACE.sm)
        row.setSpacing(SPACE.sm)
        box = QFrame()
        box.setProperty("menuIcon", True)
        box.setFixedSize(METRIC.menu_icon + SPACE.xxs, METRIC.menu_icon + SPACE.xxs)
        inner = QHBoxLayout(box)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(
            IconLabel(icon, COLOR.text_muted, ICON.banner), 0, Qt.AlignmentFlag.AlignCenter
        )
        row.addWidget(box, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(Label(title, TYPE.strong))
        words.addWidget(Label(line, TYPE.small, tone="muted", wrap=True))
        row.addLayout(words, 1)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class ChatHome(QWidget):
    """The greeting and the four starting cards, centred over an empty chat."""

    #: A starting card: the request it stands for, sent to the chat.
    start = Signal(str)
    #: "N documents need review": the Needs review list.
    review = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAccessibleName("Start")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, SPACE.xl, 0, SPACE.md)
        column.setSpacing(SPACE.xs)
        mark = QFrame()
        mark.setProperty("appMark", True)
        mark.setFixedSize(METRIC.menu_icon + SPACE.sm, METRIC.menu_icon + SPACE.sm)
        inner = QHBoxLayout(mark)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(
            IconLabel(Icon.DOCUMENT, COLOR.text_on_accent, ICON.banner),
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        column.addWidget(mark, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(SPACE.sm)
        self.hello = Label(greeting(), TYPE.display)
        _center(self.hello)
        column.addWidget(self.hello)
        self.library = Label(
            "Ask about your documents, or say what to do: import, organize, export, "
            "write a document.",
            TYPE.body,
            tone="secondary",
            wrap=True,
        )
        _center(self.library)
        column.addWidget(self.library)
        # The last import, and what is waiting for a person: one line, shown when known.
        recent = QHBoxLayout()
        recent.setSpacing(SPACE.sm)
        recent.addStretch(1)
        self.last_import = Label("", TYPE.small, tone="muted")
        self.last_import.hide()
        recent.addWidget(self.last_import)
        self.review_link = LinkButton("", small=True)
        self.review_link.setToolTip("Open the documents that need a person to check them.")
        self.review_link.clicked.connect(self.review.emit)
        self.review_link.hide()
        recent.addWidget(self.review_link)
        recent.addStretch(1)
        column.addLayout(recent)
        column.addSpacing(SPACE.lg)
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE.sm)
        grid.setVerticalSpacing(SPACE.sm)
        self.cards: list[_StartCard] = []
        for number, (icon, title, line, request) in enumerate(STARTS):
            card = _StartCard(icon, title, line)
            card.clicked.connect(lambda _=False, r=request: self.start.emit(r))
            grid.addWidget(card, number // 2, number % 2)
            self.cards.append(card)
        holder = QWidget()
        holder.setLayout(grid)
        holder.setMaximumWidth(METRIC.reading_column_ch * 10)
        column.addWidget(holder, 0, Qt.AlignmentFlag.AlignHCenter)

    def show_library(
        self,
        documents: int,
        categories: int,
        not_ready: int,
        *,
        last_import: str = "",
        needs_review: int = 0,
    ) -> None:
        """The line under the greeting: the library at a glance. Whole sentences, so
        the Arabic catalog can match them. `last_import`: when the last import ended
        and what it brought in; `needs_review`: documents waiting for a person."""
        self.hello.setText(greeting())
        if documents == 0:
            said = (
                "Your library is empty. Import files to begin, or write a document from a template."
            )
        elif not_ready:
            said = (
                f"{documents} documents in {categories} categories; {not_ready} still "
                "being read. Ask about them, or say what to do."
            )
        else:
            said = (
                f"{documents} documents in {categories} categories. Ask about them, or "
                "say what to do."
            )
        self.library.setText(said)
        _center(self.hello)
        _center(self.library)
        self.last_import.setText(last_import)
        self.last_import.setVisible(bool(last_import))
        self.review_link.setText(
            "1 document needs review"
            if needs_review == 1
            else f"{needs_review} documents need review"
        )
        self.review_link.setVisible(needs_review > 0)


def _center(label: Label) -> None:
    """Centred: Label sets its own alignment with each text, so this follows setText."""
    vertical = Qt.AlignmentFlag.AlignTop if label.wordWrap() else Qt.AlignmentFlag.AlignVCenter
    label.setAlignment(Qt.AlignmentFlag.AlignHCenter | vertical)
