"""Labels that take a text style and a tone, and read Arabic right to left."""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Sequence

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFontMetricsF, QResizeEvent, QTextLayout, QTextOption
from PySide6.QtWidgets import QLabel, QWidget

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.theme.fonts import column_width, set_text_style
from offline_analyzer.interfaces.gui.theme.rich import highlighted_html, markdown_html
from offline_analyzer.interfaces.gui.theme.tokens import TYPE, TextStyle

_RTL = {"R", "AL"}
_LTR = {"L"}
_OPENS = {"LRI", "RLI", "FSI"}
#: First-strong isolate and pop directional isolate (UAX #9).
FSI, PDI = "\u2068", "\u2069"


def is_rtl(text: str) -> bool:
    """True when the first strongly directional character is right to left, the rule
    Unicode's bidi algorithm uses for a paragraph's direction. Isolated text is
    skipped, as the algorithm skips it (rule P2): an isolated Arabic file name followed
    by ", page 3" is an English line with an Arabic name in it."""
    depth = 0
    for char in text:
        kind = unicodedata.bidirectional(char)
        if kind in _OPENS:
            depth += 1
        elif kind == "PDI":
            depth = max(depth - 1, 0)
        elif depth:
            continue
        elif kind in _RTL:
            return True
        elif kind in _LTR:
            return False
    return False


def has_rtl(text: str) -> bool:
    """Whether any of the text is right to left."""
    return any(unicodedata.bidirectional(char) in _RTL for char in text)


def mostly_rtl(text: str) -> bool:
    """Whether the text is an Arabic one: at least three in ten of its letters are right
    to left. An Arabic answer naming files in Latin letters is; an English answer with
    one Arabic file name in it is not."""
    kinds = [unicodedata.bidirectional(char) for char in text]
    rtl = sum(kind in _RTL for kind in kinds)
    return rtl > 0 and rtl * 10 >= 3 * (rtl + sum(kind in _LTR for kind in kinds))


def is_pure_rtl(text: str) -> bool:
    """Whether the text is right to left with no English or French in it: Arabic,
    with only digits, punctuation and citation marks besides. A name in Latin letters
    -- "Ali Haddad" in an Arabic answer -- makes it mixed."""
    return has_rtl(text) and not any(unicodedata.bidirectional(char) == "L" for char in text)


#: Where a line of Arabic starts: at the left edge, like every other line. Absolute,
#: so a right-to-left paragraph keeps its own order -- the "؟" of a question still
#: ends it -- and only the edge it is set against moves. Qt would otherwise mirror a
#: plain AlignLeft to the right in a right-to-left widget.
ARABIC_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute


def isolate(text: str) -> str:
    """`text` as a unit of its own direction, for putting a name in a sentence.

    Without it, an Arabic file name inside an English line is reordered with the
    line around it: "Read عقد إيجار.pdf, page 3" shows ".pdf" beside the first Arabic
    word. Left as it is when there is nothing right to left in it, so English stays
    free of invisible characters.
    """
    return f"{FSI}{text}{PDI}" if has_rtl(text) else text


_SEPARATORS = ("\\", "/")


def display_path(path: object) -> str:
    """A path to show: left to right, with each Arabic folder or file name isolated.

    A path is read left to right whatever its names are in; without isolation two
    Arabic folders side by side swap places, as the bidi algorithm joins them into one
    right-to-left run across the separator.
    """
    text = str(path)
    if not has_rtl(text):
        return text
    parts: list[str] = []
    current = ""
    for char in text:
        if char in _SEPARATORS:
            parts.extend([isolate(current), char])
            current = ""
        else:
            current += char
    parts.append(isolate(current))
    return "".join(parts)


class Label(QLabel):
    """A QLabel with a text style, an optional tone and the right direction.

    `max_ch` caps the width at that many characters, for explanations that should not
    run the width of the window. `elide` is for one line that may not fit, like a
    title in a list: it ends in "…" where it is cut, and the whole text is the tooltip,
    instead of the line being cropped mid-letter. `elide_mode` says where: a path is
    cut in the middle, so its drive and its file name both stay in sight.

    `max_lines` shows at most that many wrapped lines, ending in "…" when there is
    more and the whole text in the tooltip. The text is cut, not the box, so no line
    is ever shown in part -- Arabic, which reaches higher and lower than Latin, would
    be.
    """

    # Defaults on the class: Qt may ask for the size hint while __init__ is running.
    elides = False
    _elide_mode = Qt.TextElideMode.ElideRight
    max_lines: int | None = None
    _room = (0, 0)  # margin added for Arabic strokes, (top, bottom)
    _full = ""
    _marks: list[tuple[int, int]] = []  # noqa: RUF012 -- replaced per instance, never mutated
    #: Purely Arabic text set on the right, as in a conversation; mixed text, and
    #: everything else, on the left. For chat messages only (screens/chat.py).
    _pure_arabic_right = False
    #: The Markdown shown, while it is (set_markdown): text() gives it back, not the
    #: HTML it is drawn from.
    _markdown: str | None = None
    #: Whether its text is the interface's, put through t(); off for the person's own
    #: words and the answers in a chat, which no catalog pattern may change.
    _translate = True

    def __init__(
        self,
        text: str = "",
        style: TextStyle = TYPE.body,
        *,
        tone: str | None = None,
        tabular: bool = False,
        wrap: bool = False,
        max_ch: int | None = None,
        elide: bool = False,
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
        max_lines: int | None = None,
        pure_arabic_right: bool = False,
        translate: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._pure_arabic_right = pure_arabic_right
        self._translate = translate
        self.elides = elide and not wrap
        self._elide_mode = elide_mode
        self.max_lines = max_lines if wrap else None
        set_text_style(self, style, tabular=tabular)
        if tone:
            self.setProperty("tone", tone)
        self.setWordWrap(wrap)
        if max_ch:
            self.setMaximumWidth(column_width(max_ch, style))
        self.setText(text)

    def heightForWidth(self, width: int) -> int:
        # A layout asks at the width it has to give, not the width the label will take
        # after max_ch caps it; measuring at the wider width reserves too few lines.
        width = min(width, self.maximumWidth())
        if self.max_lines is not None:
            return self._clamped_height()
        return super().heightForWidth(width)

    def _clamped_height(self) -> int:
        """Room for exactly `max_lines` lines of this text, whatever the width: rows in
        a list are sized before they are laid out, so the height cannot wait for one.
        Measured from the text's own line, so Arabic gets the room it takes."""
        margins = self.contentsMargins()
        line = self._layout(self._full or " ", 1_000_000).lineAt(0)
        lines = self.max_lines or 1
        # And half a descent more under the last line: a line of Arabic can reach
        # lower than the line it was measured from (the hooks of ي and ق).
        below = math.ceil(line.descent() / 2)
        return math.ceil(line.height() * lines) + below + margins.top() + margins.bottom()

    def text(self) -> str:
        """The whole text, even while it is shown cut short."""
        if self._markdown is not None:
            return self._markdown
        return self._full if self.elides or self.max_lines is not None else super().text()

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        if self.max_lines is not None:
            # A list sizes its rows from this before they are laid out: say the cut
            # height, not the height of every line the text would wrap to.
            hint.setHeight(self._clamped_height())
        if self.elides:
            margins = self.contentsMargins()
            full = self.fontMetrics().horizontalAdvance(self._full)
            hint.setWidth(full + margins.left() + margins.right() + 2 * self.margin())
        return hint

    def minimumSizeHint(self) -> QSize:
        # Eliding, it can shrink to its "…" (its size hint still asks for all of it).
        hint = super().minimumSizeHint()
        if self.elides:
            hint.setWidth(self.fontMetrics().horizontalAdvance("…"))
        return hint

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.elides:
            self._fit()
        if event.size().width() != event.oldSize().width():
            self._clamp()

    def _clamp(self) -> None:
        """Show the first `max_lines` lines, ending in "…" when there is more.

        The text is cut rather than the box: a line hidden below the box still draws
        into it -- Arabic dots and hamzas rise above their own line -- so the only
        clean edge is one with nothing laid out past it.
        """
        width = self.contentsRect().width()
        if self.max_lines is None or width <= 0:
            return
        full = self._full
        shown = full
        if self._line_count(full, width) > self.max_lines:
            shown = full[: self._line_end(full, width, self.max_lines)].rstrip() + "…"
            # The "…" itself may tip the last line over: give back a word at a time.
            while self._line_count(shown, width) > self.max_lines and " " in shown:
                shown = shown[:-1].rstrip().rsplit(" ", 1)[0].rstrip() + "…"
        kept = len(shown) if shown == full else len(shown) - 1
        marks = [(a, min(b, kept)) for a, b in self._marks if a < kept]
        QLabel.setText(
            self, highlighted_html(shown[:kept], marks) + shown[kept:] if marks else shown
        )
        self.setToolTip(full if shown != full else "")

    def _layout(self, text: str, width: int) -> QTextLayout:
        layout = QTextLayout(text, self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WordWrap)
        option.setTextDirection(self.layoutDirection())
        layout.setTextOption(option)
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(width)
        layout.endLayout()
        return layout

    def _line_count(self, text: str, width: int) -> int:
        return self._layout(text, width).lineCount()

    def _line_end(self, text: str, width: int, lines: int) -> int:
        line = self._layout(text, width).lineAt(lines - 1)
        return line.textStart() + line.textLength()

    def retheme(self) -> None:
        """Search marks, and a Markdown answer's table rules and header, are colored in
        the label's own HTML, so they are written again in the new theme's colors;
        plain text follows the stylesheet by itself."""
        if self._markdown is not None:
            self.set_markdown(self._markdown)
        elif self._marks:
            self.set_marks(self._marks)

    def set_marks(self, spans: Sequence[tuple[int, int]]) -> None:
        """Highlight [start, end) spans of the text, as search matches are. On an
        eliding label they stay highlighted in whatever part of the text shows."""
        self._marks = list(spans)
        self.setTextFormat(Qt.TextFormat.RichText if self._marks else Qt.TextFormat.AutoText)
        if self.elides:
            self._fit()
        elif self.max_lines is not None:
            self._clamp()
        else:
            QLabel.setText(
                self, highlighted_html(self._full, self._marks) if self._marks else self._full
            )

    def _fit(self) -> None:
        width = max(self.contentsRect().width(), 0)
        if self._marks or self._elide_mode == Qt.TextElideMode.ElideRight:
            shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, width)
        else:
            shown = self.fontMetrics().elidedText(self._full, self._elide_mode, width)
        if self._marks:
            # Elided on the right: what shows is a prefix of the text, then "…".
            kept = len(shown) if shown == self._full else max(len(shown) - 1, 0)
            spans = [(a, min(b, kept)) for a, b in self._marks if a < kept]
            tail = "" if shown == self._full else "…"
            QLabel.setText(self, highlighted_html(self._full[:kept], spans) + tail)
        else:
            QLabel.setText(self, shown)
        self.setToolTip(self._full if shown != self._full else "")

    def setText(self, text: str) -> None:
        if self._translate:
            text = t(text)  # the interface language (i18n.py); the user's text unchanged
        self._full, self._marks = text, []  # new text: its own marks, if any, follow
        if self._markdown is not None:  # plain text again after Markdown: not HTML
            self._markdown = None
            self.setTextFormat(Qt.TextFormat.AutoText)
        super().setText(text)
        if self.elides:
            self._fit()
        rtl = is_rtl(text)
        self.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        )
        # Arabic at the left edge like every other line, read right to left inside it
        # (ARABIC_ALIGN). A chat message read right to left keeps the right, with or
        # without Latin letters in it (Ali, 2026-11-11: "if one word in arabic make it
        # rtl"; an answer listing files by name sat at the left): Qt mirrors a plain
        # AlignLeft there in a right-to-left widget.
        vertical = Qt.AlignmentFlag.AlignTop if self.wordWrap() else Qt.AlignmentFlag.AlignVCenter
        right = rtl and self._pure_arabic_right
        horizontal = Qt.AlignmentFlag.AlignLeft if right else ARABIC_ALIGN
        self.setAlignment(horizontal | vertical)
        self._make_room(text)
        if self.max_lines is not None:
            self._clamp()

    def set_markdown(self, text: str) -> None:
        """Show `text` as Markdown: a chat answer with headings, bold, lists or a table.

        The direction, alignment and room for Arabic strokes are worked out from the
        text itself, as setText does -- not from the HTML it becomes, whose first
        letters are always Latin tags."""
        self.setText(text)
        self.setTextFormat(Qt.TextFormat.RichText)
        # An Arabic answer runs right to left on every line, whatever a line starts with.
        QLabel.setText(self, markdown_html(text, rtl=mostly_rtl(text)))
        self._markdown = text

    def _make_room(self, text: str) -> None:
        """Room for strokes that reach past the font's ascent and descent.

        A label is as tall as its font says a line is, and Arabic in the UI font reaches
        lower -- the tails of ر and و, the bowl of ج -- and, with hamza and shadda,
        higher; at its natural height a label cut them off by a pixel. The difference
        is measured from the text itself and added as margin.
        """
        top = bottom = 0
        if has_rtl(text):
            metrics = QFontMetricsF(self.font())
            ink = metrics.tightBoundingRect(text)
            top = max(0, math.ceil(-ink.top() - metrics.ascent()))
            bottom = max(0, math.ceil(ink.bottom() - metrics.descent()) + 1)
        # On top of whatever margins the label was given, not instead of them.
        was_top, was_bottom = self._room
        margins = self.contentsMargins()
        self.setContentsMargins(
            margins.left(),
            margins.top() - was_top + top,
            margins.right(),
            margins.bottom() - was_bottom + bottom,
        )
        self._room = (top, bottom)
