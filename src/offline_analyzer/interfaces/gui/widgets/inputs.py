"""Search field, filter chip and segmented control."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.theme.fonts import set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, RAMP, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets.icons import Icon, icon, icon_pixmap
from offline_analyzer.interfaces.gui.widgets.text import isolate


class SearchField(QLineEdit):
    """A query field with a search icon, a clear button and, with `shortcut`, Ctrl+F
    to reach it from anywhere in the window. Give each window one shortcut field."""

    submitted = Signal(str)

    def __init__(
        self,
        placeholder: str = "Search",
        *,
        shortcut: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("search", True)
        set_text_style(self, TYPE.body)
        self.setPlaceholderText(placeholder)
        self.setAccessibleName(placeholder)
        self.setMinimumWidth(METRIC.rail)
        self.addAction(
            icon(Icon.SEARCH, COLOR.text_muted), QLineEdit.ActionPosition.LeadingPosition
        )
        self.setClearButtonEnabled(True)
        clear = self.findChild(QAction, "_q_qlineeditclearaction")
        if clear is not None:
            clear.setIcon(icon(Icon.CLOSE, COLOR.text_muted))
        self.returnPressed.connect(lambda: self.submitted.emit(self.text()))

        self._hint: QLabel | None = None
        if shortcut:
            keys = QKeySequence(QKeySequence.StandardKey.Find)
            QShortcut(keys, self, self._take_focus, context=Qt.ShortcutContext.WindowShortcut)
            self._hint = QLabel(keys.toString(QKeySequence.SequenceFormat.NativeText), self)
            self._hint.setProperty("kbd", True)
            set_text_style(self._hint, TYPE.small)
            self._hint.adjustSize()
            self.setToolTip(f"{placeholder} ({self._hint.text()})")
            self.textChanged.connect(self._sync_hint)
            self._sync_hint()

    def _take_focus(self) -> None:
        self.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.selectAll()

    def _sync_hint(self) -> None:
        # The clear button takes the same corner once there is text.
        if self._hint is None:
            return
        visible = not self.text()
        self._hint.setVisible(visible)
        room = self._hint.width() + SPACE.xs if visible else 0
        self.setTextMargins(0, 0, room, 0)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._hint is not None:
            x = self.width() - METRIC.input_padding_x - self._hint.width()
            self._hint.move(x, (self.height() - self._hint.height()) // 2)


class _ChoiceMenu(QMenu):
    """A menu that stays open while ticking several options, as a filter needs."""

    def __init__(self, stay_open: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._stay_open = stay_open

    def _toggle_in_place(self, action: QAction | None) -> bool:
        if self._stay_open and action is not None and action.isCheckable():
            action.trigger()
            return True
        return False

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if not self._toggle_in_place(self.actionAt(event.position().toPoint())):
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        toggles = event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if not (toggles and self._toggle_in_place(self.activeAction())):
            super().keyPressEvent(event)


class FilterChip(QPushButton):
    """ "Type: PDF, Word" with a chevron. Opens a menu of options; tinted while it
    narrows the results, so a glance shows which filters are on."""

    selection_changed = Signal(list)

    def __init__(
        self,
        name: str,
        options: Sequence[str],
        *,
        multiple: bool = True,
        any_label: str = "any",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._name, self._any = name, any_label
        self._selected: list[str] = []
        self.setProperty("chip", True)
        set_text_style(self, TYPE.control)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self._menu = _ChoiceMenu(stay_open=multiple, parent=self)
        set_text_style(self._menu, TYPE.body)
        clear = self._menu.addAction(f"{name}: {any_label}")
        clear.triggered.connect(lambda: self.set_selected([]))
        self._menu.addSeparator()
        self._group = None if multiple else QActionGroup(self)
        self._options: list[QAction] = []
        for option in options:
            self._add_option(option)
        self.clicked.connect(self._open)
        self._refresh()

    def _add_option(self, option: str) -> None:
        """An option's entry: shown in the interface language, its own value kept as
        the action's data -- what is selected, whatever the menu says."""
        action = self._menu.addAction(option)
        action.setData(option)
        action.setCheckable(True)
        if self._group is not None:
            self._group.addAction(action)
        action.toggled.connect(self._on_toggled)
        self._options.append(action)

    def selected(self) -> list[str]:
        return list(self._selected)

    def set_options(self, options: Sequence[str]) -> None:
        """Replace the choices, for filters whose options come from the library.
        Keeps whatever is still on offer selected."""
        keep = [value for value in self._selected if value in options]
        for action in self._options:
            self._menu.removeAction(action)
            action.deleteLater()
        self._options = []
        for option in options:
            self._add_option(option)
        self.set_selected(keep)

    def set_selected(self, values: Sequence[str]) -> None:
        for action in self._options:
            action.blockSignals(True)
            action.setChecked(action.data() in values)
            action.blockSignals(False)
        self._on_toggled()

    def _on_toggled(self) -> None:
        chosen = [str(a.data()) for a in self._options if a.isChecked()]
        if chosen != self._selected:
            self._selected = chosen
            self._refresh()
            self.selection_changed.emit(self.selected())

    def _refresh(self) -> None:
        value = ", ".join(self._selected) or self._any
        # Each part in the interface language: the values are kept in English.
        shown = ", ".join(t(v) for v in self._selected) or t(self._any)
        self.setText(f"{t(self._name)}: {isolate(shown)}")
        self.setAccessibleName(f"Filter by {self._name.lower()}, {value}")
        self.setProperty("active", bool(self._selected))
        # A property change does not restyle on its own.
        self.style().unpolish(self)
        self.style().polish(self)
        self.adjustSize()

    def _open(self) -> None:
        self._menu.exec(self.mapToGlobal(QPoint(0, self.height() + SPACE.xxs)))

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(hint.width(), METRIC.button_secondary)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if not self.isEnabled():
            color = COLOR.text_subtle
        elif self._selected:
            color = RAMP.accent_900
        else:
            color = COLOR.text
        size = ICON.inline
        pixmap = icon_pixmap(Icon.CHEVRON_DOWN, color, size, self.devicePixelRatioF())
        x = self.width() - METRIC.button_padding_x_secondary - size
        QPainter(self).drawPixmap(x, (self.height() - size) // 2, pixmap)


class SegmentedControl(QFrame):
    """Mutually exclusive options side by side, like Words / Meaning / Hybrid.

    One tab stop for the whole control; Left and Right move the choice, as in a radio
    group. `label` names the choice for screen readers.
    """

    changed = Signal(str)

    def __init__(
        self,
        options: Sequence[str],
        *,
        label: str,
        current: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("segmented", True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(label)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        # The stylesheet's border already insets the contents by its width.
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: list[QPushButton] = []
        # The choice is kept here, not read back from the buttons: by the time a
        # click is reported, the group has already checked the clicked button, and
        # a choice read from it would never look changed.
        self._value = ""
        #: The options as given: a button's text is in the interface language.
        self._options = list(options)
        for index, option in enumerate(options):
            button = QPushButton(option, self)
            button.setProperty("segment", True)
            if index == 0:
                button.setProperty("edge", "first")
            elif index == len(options) - 1:
                button.setProperty("edge", "last")
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            set_text_style(button, TYPE.control_strong)
            button.clicked.connect(lambda _=False, value=option: self.set_current(value))
            self._group.addButton(button, index)
            self._buttons.append(button)
            layout.addWidget(button)
        self.set_current(current or options[0])

    def current(self) -> str:
        return self._value

    def segments(self) -> list[QPushButton]:
        return list(self._buttons)

    def set_current(self, value: str) -> None:
        changed = value != self._value
        self._value = value
        for button, option in zip(self._buttons, self._options, strict=True):
            button.setChecked(option == value)
        self.setAccessibleDescription(value)
        if changed:
            self.changed.emit(value)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        index = self._group.checkedId()
        last = len(self._buttons) - 1
        target = {
            Qt.Key.Key_Left: max(index - 1, 0),
            Qt.Key.Key_Right: min(index + 1, last),
            Qt.Key.Key_Home: 0,
            Qt.Key.Key_End: last,
        }.get(Qt.Key(event.key()))
        if target is None:
            super().keyPressEvent(event)
            return
        self.set_current(self._options[target])


class MessageBox(QPlainTextEdit):
    """Where text is written -- a chat message, a description, an answer, a field's
    value: Enter sends it (returnPressed), Shift+Enter starts a new line. Every field
    that takes sentences is one of these (Ali, 2026-11-05: "make shift + enter work on
    every text field"); a name, a password or a search stays a one-line QLineEdit,
    where Shift+Enter does what Enter does.

    It grows with what is typed, up to `max_lines` lines, then scrolls. Shaped like
    a QLineEdit for its callers -- text(), setText(), returnPressed -- so a screen can
    swap one for the other. With `sends=False` (a page header: there is nothing to
    send) Enter starts a new line too.
    """

    #: Enter, without Shift: the message is to be sent.
    returnPressed = Signal()
    MAX_LINES = 5

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        sends: bool = True,
        max_lines: int | None = None,
        min_lines: int = 1,
    ) -> None:
        super().__init__(parent)
        self._sends = sends
        self._min_lines = min_lines
        if max_lines is not None:
            self.MAX_LINES = max_lines
        self.setTabChangesFocus(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.document().contentsChanged.connect(self._fit)
        self._fit()

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:
        self.setPlainText(text)
        self.moveCursor(self.textCursor().MoveOperation.End)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier or not self._sends:
                self.insertPlainText(chr(10))  # a new line
            else:
                self.returnPressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # The theme's font lands after the box was first sized: one line would overflow
        # and show a scroll bar in an empty box.
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit()

    def _fit(self) -> None:
        """As tall as its lines, from one to MAX_LINES."""
        wanted = self.document().size().toSize().height() or 1
        lines = max(getattr(self, "_min_lines", 1), min(self.MAX_LINES, wanted))  # set late
        line = self.fontMetrics().lineSpacing()
        frame = 2 * (self.frameWidth() + int(self.document().documentMargin()))
        self.setFixedHeight(lines * line + frame)
        # Qt counts a line that just fits as one more to scroll to: the bar only once
        # the box has stopped growing.
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
            if wanted > self.MAX_LINES
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
