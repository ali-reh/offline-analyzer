"""DataTable: the one table every screen uses.

A sticky header (`METRIC.column_header`), rows of `METRIC.table_row` ruled by
hairlines, a whole-row hover, and the selected row tinted with the accent
selection bar at its left edge. Arrow keys, Home/End and
Page Up/Down move the selection; Enter activates the row; Tab leaves the table rather
than walking its cells.

    table = DataTable([
        Column("Name", lambda d: d.name),
        Column("Pages", lambda d: d.pages, numeric=True, width=80),
        Column("Status", lambda d: d.status, pill=True),
    ])
    table.set_rows(documents)
    table.row_activated.connect(lambda i: open_document(documents[i]))
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import (
    QAbstractItemModel,
    QAbstractTableModel,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRect,
    QRectF,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QWidget,
)

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.theme.fonts import font
from offline_analyzer.interfaces.gui.theme.paint import paint_pill
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, RADIUS, TYPE
from offline_analyzer.interfaces.gui.widgets.icons import Icon, icon_pixmap
from offline_analyzer.interfaces.gui.widgets.pills import Status
from offline_analyzer.interfaces.gui.widgets.text import ARABIC_ALIGN, is_rtl

_Index = QModelIndex | QPersistentModelIndex
_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


@dataclass(frozen=True)
class Column:
    title: str
    value: Callable[[Any], object]
    numeric: bool = False  # right-aligned, tabular numerals
    pill: bool = False  # value is a Status, drawn as its pill
    width: int | None = None  # None: share what is left
    #: A checkbox column: whether the row is ticked, and what ticking it does. Click
    #: or Space toggles it; `value` is then only what a screen reader hears.
    check: Callable[[Any], bool] | None = None
    on_check: Callable[[Any, bool], None] | None = None


class TableModel(QAbstractTableModel):
    def __init__(
        self,
        columns: Sequence[Column],
        parent: QObject | None = None,
        *,
        warn: Callable[[Any], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self.columns = list(columns)
        #: Rows that should stand out, tinted as a warning (a guess, a low score).
        self.warn = warn
        self._rows: list[Any] = []
        self._tabular = font(TYPE.body, tabular=True)

    def flags(self, index: _Index) -> Qt.ItemFlag:
        flags = super().flags(index)
        if index.isValid() and self.columns[index.column()].check is not None:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(self, index: _Index, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        column = self.columns[index.column()] if index.isValid() else None
        if column is None or column.on_check is None or role != Qt.ItemDataRole.CheckStateRole:
            return False
        checked = value in (Qt.CheckState.Checked, Qt.CheckState.Checked.value, True)
        column.on_check(self._rows[index.row()], checked)
        last = len(self.columns) - 1
        self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), last))
        return True

    def toggle(self, row: int) -> bool:
        """Flip the row's checkbox, if the table has one. Whether it did."""
        for number, column in enumerate(self.columns):
            if column.check is not None and 0 <= row < len(self._rows):
                ticked = column.check(self._rows[row])
                state = Qt.CheckState.Unchecked if ticked else Qt.CheckState.Checked
                return self.setData(self.index(row, number), state, Qt.ItemDataRole.CheckStateRole)
        return False

    def set_rows(self, rows: Sequence[Any]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def row(self, index: int) -> Any:
        return self._rows[index]

    def replace_row(self, index: int, row: Any) -> None:
        """Change one row in place: unlike `set_rows`, the selection stays."""
        self._rows[index] = row
        self.dataChanged.emit(self.index(index, 0), self.index(index, len(self.columns) - 1))

    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008 (Qt signature)
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        column = self.columns[index.column()]
        value = column.value(self._rows[index.row()])
        if role == Qt.ItemDataRole.UserRole:
            return value
        if column.check is not None:
            if role == Qt.ItemDataRole.CheckStateRole:
                ticked = column.check(self._rows[index.row()])
                return Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked
            if role == Qt.ItemDataRole.DisplayRole:
                return None  # the box is drawn; `value` is for screen readers
        text = value.label if isinstance(value, Status) else ("" if value is None else str(value))
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            # A pill is painted by the delegate; the text stays for screen readers.
            if column.pill and role == Qt.ItemDataRole.DisplayRole:
                return None
            return text
        if role == Qt.ItemDataRole.TextAlignmentRole:
            # Arabic is right-aligned by its direction (the delegate sets it), not by
            # a flag: Qt mirrors AlignLeft in a right-to-left cell.
            return _RIGHT if column.numeric else _LEFT
        if role == Qt.ItemDataRole.FontRole and column.numeric:
            return self._tabular
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation != Qt.Orientation.Horizontal:
            return None
        column = self.columns[section]
        if role == Qt.ItemDataRole.DisplayRole:
            return t(column.title)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _RIGHT if column.numeric else _LEFT
        return None


class _RowDelegate(QStyledItemDelegate):
    def __init__(self, table: DataTable) -> None:
        super().__init__(table)
        self._table = table

    def initStyleOption(self, option: QStyleOptionViewItem, index: _Index) -> None:
        super().initStyleOption(option, index)
        # The cell's own direction, as a Label takes it: the view is left to right, and
        # Arabic laid out in a left-to-right paragraph puts ".pdf", brackets and
        # numbers on the wrong side of the words -- unlike the same name in a label.
        if is_rtl(option.text):
            option.direction = Qt.LayoutDirection.RightToLeft
            # At the left edge like the column's other cells (ARABIC_ALIGN); a column
            # set to the right -- numbers, dates -- keeps its own side.
            horizontal = option.displayAlignment & Qt.AlignmentFlag.AlignHorizontal_Mask
            if not horizontal & (Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignHCenter):
                vertical = option.displayAlignment & Qt.AlignmentFlag.AlignVertical_Mask
                # In the Arabic interface the table itself runs right to left: its
                # headers and its other cells start at the right, and so does this one.
                # Left there, a name sat at the far end of its column from its header
                # (the list answers in the chat, 2026-11-11).
                mirrored = self._table.layoutDirection() is Qt.LayoutDirection.RightToLeft
                leading = (
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
                    if mirrored
                    else ARABIC_ALIGN
                )
                option.displayAlignment = leading | vertical

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        table = self._table
        rect: QRect = option.rect
        state = option.state
        selected = bool(state & QStyle.StateFlag.State_Selected)
        enabled = table.isEnabled()

        model = table.model()
        if selected:
            painter.fillRect(rect, QColor(COLOR.selection))
        elif index.row() == table.hover_row and enabled:
            painter.fillRect(rect, QColor(COLOR.hover))
        elif model.warn is not None and model.warn(model.row(index.row())):
            painter.fillRect(rect, QColor(COLOR.warning_bg))
        rule = QRect(rect.left(), rect.bottom() - METRIC.border + 1, rect.width(), METRIC.border)
        painter.fillRect(rule, QColor(COLOR.border))
        if selected and index.column() == 0:
            bar = QRect(rect.left(), rect.top(), METRIC.selection_bar, rect.height())
            painter.fillRect(bar, QColor(COLOR.accent if enabled else COLOR.border_strong))

        column = model.columns[index.column()]
        value = index.data(Qt.ItemDataRole.UserRole)
        if column.check is not None:
            ticked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
            paint_check(painter, _check_box(rect), ticked, enabled=enabled)
            return
        if column.pill and isinstance(value, Status):
            inner = QRectF(rect.adjusted(METRIC.cell_padding_x, 0, -METRIC.cell_padding_x, 0))
            paint_pill(painter, inner, value.label, value.tone, enabled=enabled)
            return

        # The row look is drawn above; the style draws only the text.
        plain = QStyleOptionViewItem(option)
        plain.state = state & ~(
            QStyle.StateFlag.State_Selected
            | QStyle.StateFlag.State_MouseOver
            | QStyle.StateFlag.State_HasFocus
        )
        super().paint(painter, plain, index)

    def editorEvent(
        self,
        event: QEvent,
        model: QAbstractItemModel,
        option: QStyleOptionViewItem,
        index: _Index,
    ) -> bool:
        # A click anywhere in a checkbox cell ticks it: the box is small, the cell is
        # the target.
        column = self._table.model().columns[index.column()]
        if (
            column.check is not None
            and event.type() == QEvent.Type.MouseButtonRelease
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
        ):
            return self._table.model().toggle(index.row())
        return super().editorEvent(event, model, option, index)


def _check_box(cell: QRect) -> QRectF:
    size = ICON.control
    top = cell.center().y() - size / 2 + 1
    return QRectF(cell.left() + METRIC.cell_padding_x, top, size, size)


def paint_check(painter: QPainter, box: QRectF, ticked: bool, *, enabled: bool) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if ticked:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLOR.accent if enabled else COLOR.border_strong))
    else:
        # A control's outline needs 3:1 against what it sits on; border_strong is 1.4.
        painter.setPen(QColor(COLOR.text_subtle))
        painter.setBrush(QColor(COLOR.surface))
    painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS.tag, RADIUS.tag)
    if ticked:
        glyph = ICON.inline
        ratio = painter.device().devicePixelRatioF()
        pixmap = icon_pixmap(Icon.CHECK, COLOR.text_on_accent, glyph, ratio)
        offset = (box.width() - glyph) / 2
        painter.drawPixmap(int(box.left() + offset), int(box.top() + offset), pixmap)
    painter.restore()


class DataTable(QTableView):
    row_activated = Signal(int)

    def __init__(
        self,
        columns: Sequence[Column],
        rows: Sequence[Any] = (),
        *,
        label: str = "",
        warn: Callable[[Any], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.hover_row = -1
        self.setModel(TableModel(columns, self, warn=warn))
        self.setItemDelegate(_RowDelegate(self))
        if label:
            self.setAccessibleName(label)

        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setTabKeyNavigation(False)
        self.setCornerButtonEnabled(False)
        self.setMouseTracking(True)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

        rows_header = self.verticalHeader()
        rows_header.hide()
        rows_header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        rows_header.setDefaultSectionSize(METRIC.table_row)

        header = self.horizontalHeader()
        header.setFixedHeight(METRIC.column_header)
        header.setHighlightSections(False)
        header.setSectionsClickable(False)
        header.setDefaultAlignment(_LEFT)
        header.setFont(font(TYPE.small_strong))
        # The stretching column takes what is left; only a table without one lets the
        # last column fill the width, or the two share it and round past the edge.
        header.setStretchLastSection(all(column.width is not None for column in columns))
        for number, column in enumerate(columns):
            if column.width is not None:
                header.setSectionResizeMode(number, QHeaderView.ResizeMode.Fixed)
                self.setColumnWidth(number, column.width)
            else:
                header.setSectionResizeMode(number, QHeaderView.ResizeMode.Stretch)

        self.activated.connect(lambda index: self.row_activated.emit(index.row()))
        self.set_rows(rows)

    def model(self) -> TableModel:
        model = super().model()
        assert isinstance(model, TableModel)
        return model

    def set_rows(self, rows: Sequence[Any]) -> None:
        self.model().set_rows(rows)
        self.hover_row = -1

    def moveCursor(
        self, action: QAbstractItemView.CursorAction, modifiers: Qt.KeyboardModifier
    ) -> QModelIndex:
        # A table view's Home and End walk columns; in a list of documents selected by
        # row they should reach the first and last row.
        rows = self.model().rowCount()
        if rows and action == QAbstractItemView.CursorAction.MoveHome:
            return self.model().index(0, 0)
        if rows and action == QAbstractItemView.CursorAction.MoveEnd:
            return self.model().index(rows - 1, 0)
        return super().moveCursor(action, modifiers)

    def replace_row(self, index: int, row: Any) -> None:
        self.model().replace_row(index, row)

    def selected_row(self) -> int | None:
        rows = self.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def select_row(self, row: int) -> None:
        # Through the selection model, not QTableView.selectRow: laid out right to left,
        # that looks for a column at x = the viewport's width, finds none (the last pixel
        # is width - 1) and selects nothing -- in the Arabic interface a source clicked
        # under a chat answer opened no document (Ali's hand test, 2026-11-11).
        model = self.model()
        if not 0 <= row < model.rowCount():
            return
        self.selectionModel().setCurrentIndex(
            model.index(row, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )

    def preview_hover(self, row: int) -> None:
        """Show `row` as hovered without a mouse, for galleries and screenshots."""
        self.hover_row = row
        self.viewport().update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Space ticks the current row's checkbox, whichever cell has the focus.
        row = self.currentIndex().row()
        if event.key() == Qt.Key.Key_Space and row >= 0 and self.model().toggle(row):
            return
        super().keyPressEvent(event)

    def viewportEvent(self, event: QEvent) -> bool:
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            row = self.rowAt(event.position().toPoint().y())  # type: ignore[attr-defined]
            if row != self.hover_row:
                self.preview_hover(row)
        elif kind == QEvent.Type.Leave:
            self.preview_hover(-1)
        return super().viewportEvent(event)
