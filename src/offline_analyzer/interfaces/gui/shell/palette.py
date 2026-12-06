"""The command palette (Ctrl+K): jump to a screen, open a recent document, search
documents, ask the chat, run an action.

It dims the window and floats a panel near the top: the recent documents first, then
the commands. Typing filters them; Up and Down move, Enter runs, Escape or a click
outside closes. Whatever was typed is also offered as a document search and as a
question for the chat, so the palette doubles as the search box the redesign has.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QModelIndex, QObject, QPersistentModelIndex, QRect, QSize, Qt
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.theme.fonts import font, set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import Icon, IconLabel, Label

_GROUP_ROLE = Qt.ItemDataRole.UserRole
_KEY_ROLE = Qt.ItemDataRole.UserRole + 1
_MAX_ROWS = 8
_GROUP_WIDTH = SPACE.xxxl


@dataclass(frozen=True)
class Command:
    group: str  # "Go", "Action", "Search", "Recent", a menu's name
    label: str
    run: Callable[[], None]
    keys: str = ""  # the shortcut, shown at the right


class _CommandDelegate(QStyledItemDelegate):
    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._group = font(TYPE.small)
        self._label = font(TYPE.body)
        self._keys = font(TYPE.small, tabular=True)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        rect: QRect = option.rect
        state = option.state
        if state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver):
            painter.fillRect(rect, QColor(COLOR.selection))
        inner = rect.adjusted(METRIC.card_padding, 0, -METRIC.card_padding, 0)
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.setFont(self._group)
        painter.setPen(QColor(COLOR.text_muted))
        group = str(index.data(_GROUP_ROLE)).upper()
        painter.drawText(inner, int(middle | Qt.AlignmentFlag.AlignLeft), group)
        painter.setFont(self._label)
        painter.setPen(QColor(COLOR.text))
        label_rect = inner.adjusted(_GROUP_WIDTH + SPACE.sm, 0, 0, 0)
        painter.drawText(label_rect, int(middle | Qt.AlignmentFlag.AlignLeft), index.data())
        painter.setFont(self._keys)
        painter.setPen(QColor(COLOR.text_muted))
        painter.drawText(inner, int(middle | Qt.AlignmentFlag.AlignRight), index.data(_KEY_ROLE))

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        hint = super().sizeHint(option, index)
        hint.setHeight(METRIC.table_row)
        return hint


class CommandPalette(QWidget):
    """Covers its parent. `open(commands, search, ask)` shows it; `search(text)` is
    what the palette runs for "Search documents for …", and `ask(text)` for "Ask …".
    The recent documents, each opening its document, are kept by `set_documents`."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAccessibleName("Command palette")
        self.hide()
        self._commands: list[Command] = []
        self._documents: list[Command] = []
        self._shown: list[Command] = []
        self._search: Callable[[str], None] | None = None
        self._ask: Callable[[str], None] | None = None

        self._panel = QFrame(self)
        self._panel.setProperty("popover", True)
        self._panel.setFixedWidth(METRIC.palette_width)
        column = QVBoxLayout(self._panel)
        column.setContentsMargins(0, 0, 0, SPACE.xs)
        column.setSpacing(0)

        header = QFrame(self._panel)
        header.setProperty("rule", "bottom")
        header.setFixedHeight(METRIC.palette_header)
        row = QHBoxLayout(header)
        row.setContentsMargins(METRIC.card_padding, 0, METRIC.card_padding, 0)
        row.setSpacing(SPACE.sm)
        row.addWidget(IconLabel(Icon.SEARCH, COLOR.text_subtle, ICON.banner))
        self._field = QLineEdit()
        self._field.setProperty("bare", True)
        self._field.setProperty("focusRing", False)  # the panel is the focus
        self._field.setPlaceholderText("Jump to a screen, find a document, or run an action")
        self._field.setAccessibleName("Command")
        set_text_style(self._field, TYPE.body)
        self._field.textChanged.connect(self._filter)
        self._field.installEventFilter(self)
        row.addWidget(self._field, 1)
        esc = Label("Esc", TYPE.small)
        esc.setProperty("kbd", True)
        row.addWidget(esc, 0, Qt.AlignmentFlag.AlignVCenter)
        column.addWidget(header)

        self._list = QListWidget(self._panel)
        self._list.setProperty("commands", True)
        self._list.setProperty("focusRing", False)
        self._list.setItemDelegate(_CommandDelegate(self._list))
        self._list.setMouseTracking(True)
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._list.itemClicked.connect(self._run)
        self._list.setAccessibleName("Commands")
        column.addWidget(self._list)

    # Opening and closing

    def open(
        self,
        commands: Sequence[Command],
        search: Callable[[str], None],
        ask: Callable[[str], None] | None = None,
    ) -> None:
        self._commands = list(commands)
        self._search, self._ask = search, ask
        self._field.clear()
        self._filter("")
        self.setGeometry(self.parentWidget().rect())  # type: ignore[union-attr]
        self._place_panel()
        self.raise_()
        self.show()
        self._field.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def set_documents(self, documents: Sequence[Command]) -> None:
        """The recent documents, as last read: listed at once if the palette is open."""
        self._documents = list(documents)
        if self.isVisible():
            self._filter(self._field.text())

    def close_palette(self) -> None:
        self.hide()
        parent = self.parentWidget()
        if parent is not None:
            parent.setFocus()

    def _place_panel(self) -> None:
        self._panel.adjustSize()
        x = (self.width() - self._panel.width()) // 2
        self._panel.move(max(x, 0), METRIC.palette_top)

    # Filtering and running

    def _filter(self, text: str) -> None:
        self._list.clear()
        wanted, query = text.strip().lower(), text.strip()
        # A command's words in the interface language (found by them, and by the
        # English); a recent document's title as it is.
        documents = {id(c) for c in self._documents}

        def said(command: Command) -> str:
            return command.label if id(command) in documents else t(command.label)

        # Nothing typed yet: the recent documents first, then every command.
        shown = [*self._documents, *self._commands]
        if wanted:
            shown = [
                c
                for c in [*self._commands, *self._documents]
                if wanted in c.label.lower() or wanted in said(c).lower()
            ]
        fallbacks: list[Command] = []
        if wanted and self._search is not None:
            search = self._search
            fallbacks.append(
                Command("Search", f"Search documents for “{query}”", lambda: search(query))
            )
        if wanted and self._ask is not None:
            ask = self._ask
            asking = Command("Chat", f"Ask “{query}”", lambda: ask(query))
            # A question goes to the chat first; words, to Search.
            fallbacks.insert(0 if query.endswith(("?", "؟")) else len(fallbacks), asking)
        shown = [*shown, *fallbacks]
        for command in shown:
            # Painted by the delegate, so given in the interface language here.
            label, group = said(command), t(command.group)
            item = QListWidgetItem(label)
            item.setData(_GROUP_ROLE, group)
            item.setData(_KEY_ROLE, command.keys)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{group}: {label}")
            self._list.addItem(item)
        self._shown = shown
        if shown:
            self._list.setCurrentRow(0)
        rows = min(len(shown), _MAX_ROWS)
        self._list.setFixedHeight(rows * METRIC.table_row + METRIC.border * 2)
        self._list.setVisible(bool(shown))
        if self.isVisible():
            self._place_panel()

    def _run(self, item: QListWidgetItem | None = None) -> None:
        row = self._list.row(item) if item is not None else self._list.currentRow()
        if 0 <= row < len(self._shown):
            command = self._shown[row]
            self.close_palette()
            command.run()

    # Keys and clicks

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._field and isinstance(event, QKeyEvent):
            if event.type() != QEvent.Type.KeyPress:
                return False
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.close_palette()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._run()
                return True
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self._list.count():
                step = 1 if key == Qt.Key.Key_Down else -1
                row = (self._list.currentRow() + step) % self._list.count()
                self._list.setCurrentRow(row)
                return True
        return False

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # A click on the dimmed window, outside the panel, closes the palette.
        if not self._panel.geometry().contains(event.position().toPoint()):
            self.close_palette()

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._place_panel()

    def paintEvent(self, event: QPaintEvent) -> None:
        QPainter(self).fillRect(self.rect(), QColor(COLOR.scrim))
