"""A page of extracted text, as the Search and Documents screens show it.

In a 78-character reading column at 1.6 line height; each paragraph in its own
direction, so an English page with an Arabic clause reads both ways right; words the
OCR doubted marked as warnings; search matches marked, with one of them current; and
one word selected, when a person has picked it to check.

Marks never use the text selection: a selection paints over them. The caret still
works, so a word can be picked by keyboard as well as by click (`word_at_caret`).

The marks are layers, weakest first -- doubt, match, passage, current match,
selected -- and a change to one repaints only the text it covers, putting back
every layer under it. Selecting a doubtful word and moving on leaves it marked as
doubtful, not plain.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QKeyEvent,
    QMouseEvent,
    QResizeEvent,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import QTextBrowser, QTextEdit, QWidget

from offline_analyzer.interfaces.gui.theme.fonts import font, reading_column_width, set_line_height
from offline_analyzer.interfaces.gui.theme.rich import (
    doubt_format,
    match_format,
    passage_format,
    selected_format,
)
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, TYPE
from offline_analyzer.interfaces.gui.widgets.text import ARABIC_ALIGN, is_rtl

Span = tuple[int, int]


def lines_of(text: str, start: int, end: int) -> list[Span]:
    """The non-empty runs of [start, end) between line breaks."""
    runs, run = [], start
    for index in range(start, end + 1):
        if index == end or text[index] == "\n":
            if index > run:
                runs.append((run, index))
            run = index + 1
    return runs


class PageView(QTextBrowser):
    #: A word was clicked, or reached with the keyboard: its start, end and text, and
    #: whether a key picked it (a keyboard reader keeps the focus on the page).
    word_picked = Signal(int, int, str, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("reader", True)
        self.setOpenLinks(False)
        self.setAccessibleName("Page text")
        self.setFont(font(TYPE.body))
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        # The reading column: at most 78 characters, and never wider than the pane --
        # a narrower pane wraps sooner rather than scrolling sideways (see resizeEvent).
        self.setLineWrapMode(QTextEdit.LineWrapMode.FixedPixelWidth)
        self.setLineWrapColumnOrWidth(reading_column_width())
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(METRIC.screen_padding)
        # A doubtful word under the pointer shows a hand: it can be clicked.
        self.viewport().setMouseTracking(True)
        self._text = ""
        self._doubts: list[Span] = []
        self._hits: list[Span] = []
        self._current = 0
        self._passage = False
        self._selected: Span | None = None

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        room = self.viewport().width() - 2 * round(self.document().documentMargin())
        width = max(room, 0)
        self.setLineWrapColumnOrWidth(
            min(reading_column_width(), width) if width else reading_column_width()
        )

    # Text

    def show_text(self, text: str, *, doubts: Sequence[Span] = ()) -> None:
        """Show a page, with the words the OCR doubted (as offsets) marked."""
        self._text = text
        self._hits, self._current, self._passage = [], 0, False
        self._selected = None
        self.setPlainText(text)
        block = self.document().begin()
        while block.isValid():
            direction = QTextBlockFormat()
            rtl = is_rtl(block.text())
            direction.setLayoutDirection(
                Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
            )
            if rtl:
                # Read right to left, set against the left edge like the page's
                # English lines (ARABIC_ALIGN).
                direction.setAlignment(ARABIC_ALIGN)
            QTextCursor(block).mergeBlockFormat(direction)
            block = block.next()
        set_line_height(self.document())
        self._doubts = [span for span in doubts if 0 <= span[0] < span[1] <= len(text)]
        for span in self._doubts:
            self._format(*span, doubt_format())

    def page_text(self) -> str:
        return self._text

    @property
    def doubts(self) -> list[Span]:
        return list(self._doubts)

    # Search marks

    def mark(self, spans: Sequence[Span], *, passage: bool = False) -> None:
        """Mark search hits (or one passage found by meaning) and go to the first."""
        self._hits, self._passage, self._current = list(spans), passage, 0
        for span in self._hits:
            self._repaint(*span)
        if self._hits:
            self.go_to(0)

    @property
    def hit_count(self) -> int:
        return len(self._hits)

    @property
    def current(self) -> int:
        return self._current

    @property
    def passage(self) -> bool:
        return self._passage

    def current_hit(self) -> Span | None:
        return self._hits[self._current] if self._hits else None

    def go_to(self, index: int) -> int:
        """Make hit `index` current: a stronger mark, scrolled into view."""
        if not self._hits:
            return 0
        index = max(0, min(index, len(self._hits) - 1))
        before, self._current = self._current, index
        self._repaint(*self._hits[before])
        self._repaint(*self._hits[index])
        self.reveal(*self._hits[index])
        return index

    def reveal(self, start: int, end: int) -> None:
        """Scroll [start, end) into view by moving the caret, without selecting."""
        cursor = QTextCursor(self.document())
        for position in (min(end, len(self._text)), start):
            cursor.setPosition(position)
            self.setTextCursor(cursor)
            self.ensureCursorVisible()

    # Words

    @property
    def selected(self) -> Span | None:
        return self._selected

    def select(self, span: Span | None) -> None:
        """Mark one word as the one being checked (None: no word), and show it."""
        before, self._selected = self._selected, span
        if before is not None:
            self._repaint(*before)
        if span is not None:
            self._repaint(*span)
            self.reveal(*span)

    def word_at_caret(self) -> tuple[int, int, str] | None:
        """The word the caret is in, for picking one by keyboard."""
        return self._word(self.textCursor())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # A caret moved by a key picks the word it lands in, as a click would. Moves
        # made by the program (scrolling to a hit) do not come through here.
        super().keyPressEvent(event)
        if not self.textCursor().hasSelection():
            word = self.word_at_caret()
            if word is not None:
                self.word_picked.emit(*word, True)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        super().mouseMoveEvent(event)
        position = self.cursorForPosition(event.position().toPoint()).position()
        over = any(start <= position <= end for start, end in self._doubts)
        self.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.IBeamCursor
        )

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if self.textCursor().hasSelection():
            return  # a drag to select text, not a click on a word
        word = self._word(self.cursorForPosition(event.position().toPoint()))
        if word is not None:
            self.word_picked.emit(*word, False)

    def _word(self, cursor: QTextCursor) -> tuple[int, int, str] | None:
        position = cursor.position()
        # A doubt is picked whole, even where Qt's idea of a word would split it.
        for start, end in self._doubts:
            if start <= position <= end:
                return start, end, self._text[start:end]
        cursor = QTextCursor(cursor)
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        word = self._text[start:end]
        return (start, end, word) if word.strip() and re.search(r"\w", word) else None

    # Painting

    def _layers(self) -> Iterator[tuple[Span, QTextCharFormat]]:
        """Every mark on the page, weakest first."""
        for span in self._doubts:
            yield span, doubt_format()
        for index, (start, end) in enumerate(self._hits):
            if self._passage:
                for run in lines_of(self._text, start, end):
                    yield run, passage_format()
            else:
                yield (start, end), match_format(current=index == self._current)
        if self._selected is not None:
            yield self._selected, selected_format()

    def retheme(self) -> None:
        """Every mark is a format colored when it was put on: put them all on again."""
        if self._text:
            self._repaint(0, len(self._text))

    def _repaint(self, start: int, end: int) -> None:
        """Clear [start, end), then put back each mark over it, in order."""
        self._format(start, end, QTextCharFormat(), replace=True)
        for (mark_start, mark_end), fmt in self._layers():
            low, high = max(start, mark_start), min(end, mark_end)
            if low < high:
                self._format(low, high, fmt)

    def _format(self, start: int, end: int, fmt: QTextCharFormat, *, replace: bool = False) -> None:
        cursor = QTextCursor(self.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        if replace:
            cursor.setCharFormat(fmt)
        else:
            cursor.mergeCharFormat(fmt)
