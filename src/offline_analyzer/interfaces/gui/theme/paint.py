"""Shapes drawn with QPainter rather than the stylesheet.

A pill has to look the same as a widget and inside a table cell, where there is no
widget to style, so both draw it through here.
"""

from __future__ import annotations

from functools import cache

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.theme.fonts import font
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, METRIC, RADIUS, TYPE, Tone


@cache
def _pill_font(strong: bool) -> QFont:
    # Built on first use: a QFont needs the QApplication to exist.
    return font(TYPE.small_strong if strong else TYPE.small)


def pill_size(text: str, *, strong: bool = True) -> QSize:
    text = t(text)  # painted, so through the interface language here
    metrics = QFontMetricsF(_pill_font(strong))
    width = metrics.horizontalAdvance(text) + 2 * METRIC.pill_padding_x
    height = metrics.height() + 2 * METRIC.pill_padding_y + 2 * METRIC.border
    return QSize(round(width + 0.5), round(height + 0.5))


def paint_pill(
    painter: QPainter,
    rect: QRectF,
    text: str,
    tone: Tone,
    *,
    outline: bool = False,
    enabled: bool = True,
) -> None:
    """A filled pill (status) or, with `outline`, a bordered tag, sized by `pill_size`
    and drawn at the left of `rect`, vertically centered."""
    text = t(text)
    size = pill_size(text, strong=not outline)
    box = QRectF(rect.left(), rect.center().y() - size.height() / 2, size.width(), size.height())
    half = METRIC.border / 2
    box.adjust(half, half, -half, -half)

    background = COLOR.surface if outline else tone.background
    foreground = tone.foreground if enabled else COLOR.text_subtle
    border = tone.border if outline else tone.background
    if not enabled:
        background, border = COLOR.ground, COLOR.border

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(border), METRIC.border))
    painter.setBrush(QColor(background))
    painter.drawRoundedRect(box, RADIUS.tag, RADIUS.tag)
    painter.setPen(QColor(foreground))
    painter.setFont(_pill_font(not outline))
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
    painter.restore()
