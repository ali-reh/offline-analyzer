"""QFont objects built from the type tokens.

Fonts are set in code rather than in the stylesheet: a stylesheet takes one family
name, not a fallback list, and cannot turn on tabular numerals.
"""

from __future__ import annotations

from PySide6.QtGui import QFont, QFontMetricsF, QTextBlockFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import QWidget

from offline_analyzer.interfaces.gui.theme.tokens import METRIC, TYPE, TextStyle

# Qt converts point sizes at a logical 96 DPI on every scale factor, so px * 0.75
# gives the token's size in device-independent pixels, including fractional 12.5.
_PT_PER_PX = 72 / 96

_TNUM = QFont.Tag("tnum")


def font(style: TextStyle = TYPE.body, *, tabular: bool = False) -> QFont:
    """A font for one text style. `tabular` gives every digit the same width, so
    scores and counts line up in columns and do not jitter while they change."""
    qfont = QFont()
    qfont.setFamilies(list(style.family.value))
    qfont.setPointSizeF(style.size * _PT_PER_PX)
    qfont.setWeight(QFont.Weight(style.weight))
    qfont.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if tabular:
        qfont.setFeature(_TNUM, 1)
    return qfont


def set_text_style(widget: QWidget, style: TextStyle, *, tabular: bool = False) -> None:
    widget.setFont(font(style, tabular=tabular))


def set_line_height(document: QTextDocument, style: TextStyle = TYPE.body) -> None:
    """Apply the style's line height to every block. Labels cannot space lines; reading
    text (page text, summaries) goes in a text document and gets it from here."""
    block = QTextBlockFormat()
    block.setLineHeight(
        style.line_height * 100, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value
    )
    cursor = QTextCursor(document)
    cursor.select(QTextCursor.SelectionType.Document)
    cursor.mergeBlockFormat(block)


def column_width(ch: int, style: TextStyle = TYPE.body) -> int:
    """`ch` widths of "0" in pixels, as CSS's ch unit: how wide a text column may run."""
    return round(QFontMetricsF(font(style)).horizontalAdvance("0") * ch)


def reading_column_width(style: TextStyle = TYPE.body) -> int:
    return column_width(METRIC.reading_column_ch, style)
