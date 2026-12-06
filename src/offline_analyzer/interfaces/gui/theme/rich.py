"""Marked-up text: search matches and words the OCR doubted.

Screens hand over plain text and character ranges; the look of a match or a doubt is
decided here, from the tokens, so no screen writes a color into rich text.
"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFrameFormat,
    QTextLength,
    QTextTable,
)

from offline_analyzer.interfaces.gui.theme.tokens import COLOR, RAMP


def match_format(*, current: bool = False) -> QTextCharFormat:
    """A search match in page text. The one the reader is on is a shade stronger, so
    Next hit visibly moves."""
    fmt = QTextCharFormat()
    fmt.setBackground(QColor(RAMP.accent_300 if current else COLOR.highlight))
    fmt.setForeground(QColor(RAMP.accent_900))
    fmt.setFontWeight(QFont.Weight.DemiBold)
    return fmt


def passage_format() -> QTextCharFormat:
    """A passage found by meaning: no single word matched, so the whole of it is
    tinted, lighter than a word match."""
    fmt = QTextCharFormat()
    fmt.setBackground(QColor(COLOR.selection))
    return fmt


def doubt_format() -> QTextCharFormat:
    """A word the OCR was unsure of: tinted as a warning, and underlined as a spell
    checker marks one, so it stands out without relying on the color alone."""
    fmt = QTextCharFormat()
    fmt.setBackground(QColor(COLOR.doubt))
    fmt.setForeground(QColor(COLOR.warning_fg))
    fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
    fmt.setUnderlineColor(QColor(COLOR.warning_fg))
    return fmt


def selected_format() -> QTextCharFormat:
    """The word a person picked to check or change: the strongest mark on the page."""
    fmt = QTextCharFormat()
    fmt.setBackground(QColor(COLOR.accent))
    fmt.setForeground(QColor(COLOR.text_on_accent))
    return fmt


def markdown_html(text: str, *, rtl: bool = False) -> str:
    """An answer the model wrote in Markdown, as HTML for a QLabel: headings, bold,
    lists, and tables drawn as tables -- ruled, padded, with a tinted header row --
    instead of a wall of pipes and dashes.

    Qt reads the Markdown (GitHub's dialect, tables included); only the tables' look
    is decided here, from the tokens. Text that is not Markdown comes out as it was.

    `rtl`: every line runs right to left, whatever it starts with. Left to itself each
    paragraph and list item takes the direction of its first letter, so in an Arabic
    answer a list of files ("t01-d10 ... — 2 إشارات") was laid out as English lines, its
    bullets on the left and its page numbers reversed (Ali's hand test, 2026-11-11).
    """
    document = QTextDocument()
    document.setMarkdown(text, QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
    for frame in document.rootFrame().childFrames():
        if isinstance(frame, QTextTable):
            _style_table(frame)
    if rtl:
        cursor = QTextCursor(document)
        cursor.select(QTextCursor.SelectionType.Document)
        right_to_left = QTextBlockFormat()
        right_to_left.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        cursor.mergeBlockFormat(right_to_left)
    return document.toHtml()


def _style_table(table: QTextTable) -> None:
    fmt = table.format()
    fmt.setBorder(1)
    fmt.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
    fmt.setBorderBrush(QBrush(QColor(COLOR.border_strong)))
    fmt.setBorderCollapse(True)
    fmt.setCellPadding(6)
    fmt.setCellSpacing(0)
    fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
    fmt.setHeaderRowCount(1)
    table.setFormat(fmt)
    bold = QTextCharFormat()
    bold.setFontWeight(QFont.Weight.DemiBold)
    for column in range(table.columns()):
        cell = table.cellAt(0, column)
        cell_format = cell.format().toTableCellFormat()
        cell_format.setBackground(QColor(COLOR.header))
        cell.setFormat(cell_format)
        cursor = cell.firstCursorPosition()
        cursor.setPosition(cell.lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
        cursor.mergeCharFormat(bold)


def highlighted_html(text: str, spans: Sequence[tuple[int, int]]) -> str:
    """`text` as HTML for a QLabel, with each [start, end) span marked as a match."""
    marked = (
        f'<span style="background-color:{COLOR.highlight}; color:{RAMP.accent_900}; '
        'font-weight:600">{}</span>'
    )
    parts, last = [], 0
    for start, end in sorted(spans):
        if start < last:
            continue  # overlapping spans: the first one wins
        parts.append(escape(text[last:start]))
        parts.append(marked.format(escape(text[start:end])))
        last = end
    parts.append(escape(text[last:]))
    return "".join(parts)
