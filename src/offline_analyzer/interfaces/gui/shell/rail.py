"""The left rail: grouped screens, Settings & health pinned at the bottom with the
warning count, and a toggle that collapses it to icons.

Each item is a checkable button, so the stylesheet draws hover, pressed and the
current item's tint and accent bar. The item paints its own icon and label, because
the design's gap between them (`SPACE.sm`) is not something a stylesheet can set.

Keyboard: Tab reaches the rail, Up and Down move along it, Enter or Space opens.
Collapsed, every item keeps its tooltip and accessible name.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QMouseEvent, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QFrame,
    QPushButton,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.ids import Group, ScreenId
from offline_analyzer.interfaces.gui.theme.fonts import font
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE, live
from offline_analyzer.interfaces.gui.widgets import Label
from offline_analyzer.interfaces.gui.widgets.icons import Icon, icon_pixmap

_ICON_GAP = SPACE.sm


class _RailButton(QPushButton):
    def __init__(self, label: str, icon_name: Icon, *, quiet: bool = False) -> None:
        super().__init__()
        self.label, self.icon_name = label, icon_name
        self.collapsed = False
        self.setProperty("railItem", True)
        if quiet:
            self.setProperty("quiet", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(label)
        self.setProperty("focusRadius", 0)
        self._font = font(TYPE.small if quiet else TYPE.body)
        self._current_font = font(TYPE.strong)
        self._color = COLOR.text_muted if quiet else COLOR.text

    def icon_x(self) -> float:
        if self.collapsed:
            return (self.width() - ICON.banner) / 2
        return METRIC.card_padding

    def paintEvent(self, event: QPaintEvent) -> None:
        # The stylesheet draws the background and the accent bar; no text or icon.
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)

        color = self._color if self.isEnabled() else COLOR.text_subtle
        size = ICON.banner
        top = (self.height() - size) / 2
        pixmap = icon_pixmap(self.icon_name, color, size, self.devicePixelRatioF())
        # Painted by hand, so mirrored by hand: in Arabic the icon is at the right and
        # the name runs leftward from it.
        rtl = self.layoutDirection() is Qt.LayoutDirection.RightToLeft
        icon_x = self.width() - self.icon_x() - size if rtl else self.icon_x()
        painter.drawPixmap(QPointF(icon_x, top), pixmap)
        if self.collapsed:
            return
        painter.setFont(self._current_font if self.isChecked() else self._font)
        painter.setPen(QColor(live(color)))
        gap = self.icon_x() + size + _ICON_GAP
        box = QRectF(0, 0, self.width() - gap, self.height())
        if not rtl:
            box.moveLeft(gap)
        side = Qt.AlignmentFlag.AlignRight if rtl else Qt.AlignmentFlag.AlignLeft
        painter.drawText(
            box,
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute | side),
            t(self.label),  # painted, so through the interface language by hand
        )


class _Badge(Label):
    def __init__(self, parent: QWidget) -> None:
        super().__init__("", TYPE.small_strong, parent=parent)
        self.setProperty("badge", True)
        self.hide()

    def setText(self, text: str) -> None:
        # Label aligns text to its leading edge on every change; a count is centered.
        super().setText(text)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)


class RailItem(_RailButton):
    """One screen. Settings & health carries a badge with the warning count."""

    #: Double-clicked: the screen to start over (Screen.restart).
    double_clicked = Signal()

    def __init__(self, screen: ScreenId) -> None:
        super().__init__(screen.label, screen.icon)
        self.screen_id = screen
        self.setCheckable(True)
        self.setToolTip(screen.label)
        self._badge = _Badge(self)
        self._warnings = 0

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        super().mouseDoubleClickEvent(event)  # the second click is still a click
        if event.button() is Qt.MouseButton.LeftButton:
            self.double_clicked.emit()

    def set_warnings(self, count: int) -> None:
        self._warnings = count
        self._badge.setText(str(count))
        self._badge.setVisible(count > 0)
        noun = "warning" if count == 1 else "warnings"
        suffix = f", {count} {noun}" if count else ""
        self.setAccessibleName(f"{self.label}{suffix}")
        self.setToolTip(f"{self.label}{suffix}")
        self._place_badge()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._place_badge()

    def _place_badge(self) -> None:
        size = METRIC.badge
        if self.collapsed:
            # On the icon's top-right corner, where it reads as belonging to it.
            x = self.icon_x() + ICON.banner - size / 2
            y = (self.height() - ICON.banner) / 2 - size / 2
        else:
            x = self.width() - SPACE.sm - size
            y = (self.height() - size) / 2
        self._badge.move(round(x), round(max(y, 0)))


class Rail(QFrame):
    navigate = Signal(object)  # ScreenId
    #: A screen's item double-clicked (ScreenId): open it, started over.
    restart = Signal(object)
    collapsed_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("rail", True)
        self.setAccessibleName("Navigation")
        self._items: dict[ScreenId, RailItem] = {}
        self._group_labels: list[Label] = []
        self._buttons = QButtonGroup(self)
        self._buttons.setExclusive(True)
        self.collapsed = False

        column = QVBoxLayout(self)
        column.setContentsMargins(0, SPACE.md, 0, SPACE.sm)
        column.setSpacing(0)
        for group in (Group.LIBRARY, Group.ACTIONS, Group.KNOWLEDGE):
            heading = Label(group.value.upper(), TYPE.small_strong, tone="muted")
            spaced = heading.font()
            spaced.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 104)
            heading.setFont(spaced)
            heading.setContentsMargins(METRIC.card_padding, 0, METRIC.card_padding, SPACE.xs)
            self._group_labels.append(heading)
            column.addWidget(heading)
            for screen in ScreenId:
                if screen.group is group:
                    column.addWidget(self._add(screen))
            column.addSpacing(SPACE.lg)
        column.addStretch(1)

        bottom = QFrame(self)
        bottom.setProperty("rule", "top")
        pinned = QVBoxLayout(bottom)
        pinned.setContentsMargins(0, SPACE.sm, 0, 0)
        pinned.setSpacing(0)
        pinned.addWidget(self._add(ScreenId.SETTINGS))
        self._toggle = _RailButton("Collapse rail", Icon.CHEVRON_LEFT, quiet=True)
        self._toggle.clicked.connect(lambda: self.set_collapsed(not self.collapsed))
        self._toggle.installEventFilter(self)
        pinned.addWidget(self._toggle)
        column.addWidget(bottom)
        self.setFixedWidth(METRIC.rail)

    def _add(self, screen: ScreenId) -> RailItem:
        item = RailItem(screen)
        item.clicked.connect(lambda: self.navigate.emit(screen))
        item.double_clicked.connect(lambda: self.restart.emit(screen))
        item.installEventFilter(self)
        self._buttons.addButton(item)
        self._items[screen] = item
        return item

    def item(self, screen: ScreenId) -> RailItem:
        return self._items[screen]

    def set_current(self, screen: ScreenId) -> None:
        """Check `screen`'s item and make it the rail's one Tab stop: Tab enters the
        rail at the current screen, and Up and Down reach the rest."""
        self._items[screen].setChecked(True)
        for button in self._focus_order():
            current = button is self._items[screen]
            button.setFocusPolicy(
                Qt.FocusPolicy.StrongFocus if current else Qt.FocusPolicy.ClickFocus
            )

    def set_warnings(self, count: int) -> None:
        self._items[ScreenId.SETTINGS].set_warnings(count)

    def set_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        self.setFixedWidth(METRIC.rail_collapsed if collapsed else METRIC.rail)
        for heading in self._group_labels:
            heading.setVisible(not collapsed)
        for button in (*self._items.values(), self._toggle):
            button.collapsed = collapsed
            button.update()
        for item in self._items.values():
            item.set_warnings(item._warnings)
        self._toggle.label = "Expand rail" if collapsed else "Collapse rail"
        self._toggle.icon_name = Icon.CHEVRON_RIGHT if collapsed else Icon.CHEVRON_LEFT
        self._toggle.setAccessibleName(self._toggle.label)
        self._toggle.setToolTip(self._toggle.label if collapsed else "")
        self.collapsed_changed.emit(collapsed)

    def _focus_order(self) -> list[QAbstractButton]:
        return [*self._items.values(), self._toggle]

    def eventFilter(self, watched: object, event: object) -> bool:
        # Up and Down walk the rail, so one Tab leaves it for the screen.
        if isinstance(event, QKeyEvent) and event.type() == QKeyEvent.Type.KeyPress:
            order = self._focus_order()
            if watched in order and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                step = -1 if event.key() == Qt.Key.Key_Up else 1
                index = (order.index(watched) + step) % len(order)
                order[index].setFocus(Qt.FocusReason.TabFocusReason)
                return True
        return False
