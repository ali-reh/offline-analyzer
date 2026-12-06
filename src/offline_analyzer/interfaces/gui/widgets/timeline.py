"""How something changed over time: dated entries on a rule, each with its source."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPaintEvent
from PySide6.QtWidgets import QGridLayout, QVBoxLayout, QWidget

from offline_analyzer.interfaces.gui.theme.fonts import font
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets.buttons import LinkButton
from offline_analyzer.interfaces.gui.widgets.text import Label


@dataclass(frozen=True)
class TimelineEntry:
    date: str
    text: str
    source: str | None = None  # "Board resolution 2022-14.pdf, page 2"


class _Stem(QWidget):
    """One entry's right-hand side: the rule down its left edge, a dot at its first
    line, then the text and the source link."""

    def __init__(self, entry: TimelineEntry, index: int, timeline: Timeline) -> None:
        super().__init__(timeline)
        column = QVBoxLayout(self)
        indent = METRIC.timeline_dot // 2 + SPACE.md
        column.setContentsMargins(indent, 0, 0, SPACE.md)
        column.setSpacing(SPACE.xxs)
        column.addWidget(Label(entry.text, TYPE.body, wrap=True))
        if entry.source:
            link = LinkButton(entry.source, small=True)
            link.clicked.connect(lambda: timeline.source_opened.emit(index))
            column.addWidget(link)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dot = METRIC.timeline_dot
        rule_x = dot / 2
        painter.fillRect(
            QRectF(rule_x - METRIC.border / 2, 0, METRIC.border, self.height()),
            QColor(COLOR.border),
        )
        # Centered on the first line of text, whatever the scale.
        line_center = QFontMetricsF(font(TYPE.body)).height() / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLOR.accent if self.isEnabled() else COLOR.text_subtle))
        painter.drawEllipse(QRectF(0, line_center - dot / 2, dot, dot))


class Timeline(QWidget):
    """Entries oldest first. `source_opened(index)` fires when an entry's source is
    chosen, so the screen can open that document at that page."""

    source_opened = Signal(int)

    def __init__(
        self, entries: Sequence[TimelineEntry] = (), parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(SPACE.md)
        self._grid.setVerticalSpacing(0)
        self._grid.setColumnMinimumWidth(0, METRIC.timeline_date)
        self._grid.setColumnStretch(1, 1)
        self._count = 0
        for entry in entries:
            self.add_entry(entry)

    def add_entry(self, entry: TimelineEntry) -> None:
        date = Label(entry.date, TYPE.small_strong, tone="muted", tabular=True)
        date.setFixedWidth(METRIC.timeline_date)
        date.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        # Drop the date to the baseline of the entry's first line.
        body_line = QFontMetricsF(font(TYPE.body)).height()
        date_line = QFontMetricsF(font(TYPE.small_strong)).height()
        date.setContentsMargins(0, round((body_line - date_line) / 2), 0, 0)
        row = self._count
        self._grid.addWidget(date, row, 0, Qt.AlignmentFlag.AlignTop)
        self._grid.addWidget(_Stem(entry, row, self), row, 1)
        self._count += 1
