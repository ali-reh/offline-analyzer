"""A list answer in the chat, as a table of its own.

"Who took part between 2010 and 2015?" is 4,378 names. Written out as text they were a
bubble 96,000 pixels tall that took three seconds to draw, and again at every resize and
every new message: the window stopped responding (Ali's test of the archive, 2026-11-11).
A table draws only the rows in view, so it is the same with forty rows or forty thousand,
and it is what a list is for: the figure first, then the rows to search, sort, copy, or
save as a spreadsheet.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from offline_analyzer.core.models import AnswerTable
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE, TYPE, Tone
from offline_analyzer.interfaces.gui.widgets import (
    Button,
    Column,
    DataTable,
    Label,
    SearchField,
    Tag,
    Variant,
)
from offline_analyzer.interfaces.gui.widgets.flow import FlowLayout
from offline_analyzer.processing.cleaning import fold_name

#: Rows in view before the table scrolls inside itself.
_ROWS_IN_VIEW = 10
#: Fixed widths, so that the column of names takes what is left.
_NUMBER_WIDTH = 110
_DAY_WIDTH = 120
#: The most columns given a fixed width each: a wider table shares the room evenly.
_FEW_COLUMNS = 4


def _fold(text: str) -> str:
    return fold_name(text).casefold()


def _cell(column: int) -> Callable[[list[str]], object]:
    def value(row: list[str]) -> object:
        return row[column]

    return value


class ResultTable(QFrame):
    """The figure an answer leads with, what limited it, and its rows: searched as you
    type, sorted by a click on a column, copied, or saved (`save_requested`)."""

    save_requested = Signal()

    def __init__(self, table: AnswerTable, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.table = table
        self._all = [list(row) for row in table.rows]
        self._folded: list[str] | None = None  # each row as the search compares it
        self._sorted: tuple[int, bool] | None = None  # the column, and whether descending
        self.setAccessibleName(f"{table.count} {table.caption}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, SPACE.xs, 0, SPACE.xs)
        outer.setSpacing(SPACE.sm)

        head = QHBoxLayout()
        head.setSpacing(SPACE.sm)
        self.count = Label(f"{table.count:,}", TYPE.display, tabular=True, translate=False)
        self.caption = Label(table.caption, TYPE.small, tone="muted", wrap=True, translate=False)
        head.addWidget(self.count, 0, Qt.AlignmentFlag.AlignBottom)
        head.addWidget(self.caption, 1, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(head)

        if table.conditions:
            tags = QWidget(self)
            flow = FlowLayout(tags, spacing=SPACE.xs)
            for condition in table.conditions:
                flow.addWidget(Tag(condition, Tone.ACCENT))
            outer.addWidget(tags)
        for note in table.notes:
            outer.addWidget(Label(note, TYPE.small, tone="muted", wrap=True, translate=False))

        tools = QHBoxLayout()
        tools.setSpacing(SPACE.xs)
        self.search = SearchField("Search this list", shortcut=False)
        self.search.textChanged.connect(self._show)
        self.copy = Button("Copy", Variant.GHOST, compact=True)
        self.copy.setToolTip(t("Copy the rows shown, to paste into a spreadsheet"))
        self.copy.clicked.connect(self._copy)
        # "Copied" for a moment, then "Copy" again. The widget's own timer: one that
        # outlives it would write on a button that is gone.
        self._copied = QTimer(self)
        self._copied.setSingleShot(True)
        self._copied.setInterval(1500)
        self._copied.timeout.connect(lambda: self.copy.setText("Copy"))
        self.save = Button("Save as Excel", Variant.SECONDARY, compact=True)
        self.save.clicked.connect(self.save_requested.emit)
        tools.addWidget(self.search, 1)
        tools.addWidget(self.copy)
        tools.addWidget(self.save)
        outer.addLayout(tools)

        few = len(table.columns) <= _FEW_COLUMNS
        columns = [
            Column(
                title,
                _cell(n),
                numeric=n in table.numeric,
                width=self._width(n) if few and n else None,
            )
            for n, title in enumerate(table.columns)
        ]
        self.view = DataTable(columns, self._all, label=table.caption)
        header = self.view.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)
        header.sectionClicked.connect(self._sort)
        header.setToolTip(t("Click a column to sort by it"))
        rows = max(1, min(len(self._all), _ROWS_IN_VIEW))
        self.view.setFixedHeight(METRIC.column_header + METRIC.table_row * rows + 2)
        outer.addWidget(self.view)

        self.shown = Label("", TYPE.small, tone="muted", tabular=True)
        outer.addWidget(self.shown)
        self._show()

    def _width(self, column: int) -> int:
        if column in self.table.numeric:
            return _NUMBER_WIDTH
        sample = self._all[0][column] if self._all else ""
        return _DAY_WIDTH if sample[:4].isdigit() and "-" in sample else 2 * _DAY_WIDTH

    def rows(self) -> list[list[str]]:
        """The rows in view of the search and in the order they are sorted."""
        return [self.view.model().row(n) for n in range(self.view.model().rowCount())]

    def _show(self) -> None:
        query = _fold(self.search.text().strip())
        rows = self._all
        if query:
            if self._folded is None:
                self._folded = [_fold(" ".join(row)) for row in self._all]
            rows = [row for row, text in zip(self._all, self._folded, strict=True) if query in text]
        if self._sorted is not None:
            column, descending = self._sorted
            numeric = column in self.table.numeric

            def key(row: list[str]) -> tuple[int, str]:
                value = row[column].strip()
                return (int(value), "") if numeric and value.isdigit() else (0, _fold(value))

            rows = sorted(rows, key=key, reverse=descending)
        self.view.set_rows(rows)
        self.shown.setText(t(f"Showing {len(rows):,} of {len(self._all):,}"))

    def _sort(self, column: int) -> None:
        """By the column clicked; clicked again, the other way round. Numbers start with
        the largest, as a count is read; names and days with the first."""
        if self._sorted is not None and self._sorted[0] == column:
            self._sorted = (column, not self._sorted[1])
        else:
            self._sorted = (column, column in self.table.numeric)
        header = self.view.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(
            column,
            Qt.SortOrder.DescendingOrder if self._sorted[1] else Qt.SortOrder.AscendingOrder,
        )
        self._show()

    def _copy(self) -> None:
        """The rows shown, tab between cells: pasted into a spreadsheet they are columns."""
        lines = ["\t".join(self.table.columns), *("\t".join(row) for row in self.rows())]
        QApplication.clipboard().setText("\n".join(lines))
        self.copy.setText("Copied")
        self._copied.start()
