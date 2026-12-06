"""Empty states, banners, toasts and progress: how a screen says what is going on.

Nothing here reports a problem without a way out. A banner cannot be built without a
fix action, and an empty state offers the action that fills it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAccessible, QAccessibleEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QProgressBar,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.interfaces.gui.theme.tokens import (
    ICON,
    METRIC,
    MOTION,
    RAMP,
    SPACE,
    TYPE,
    token,
)
from offline_analyzer.interfaces.gui.widgets.buttons import Button, IconButton, Variant
from offline_analyzer.interfaces.gui.widgets.icons import Icon, IconLabel
from offline_analyzer.interfaces.gui.widgets.text import Label


@dataclass(frozen=True)
class Action:
    label: str
    run: Callable[[], None]


def _actions(primary: Action | None, secondary: Action | None) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(SPACE.xs)
    for action, variant in ((primary, Variant.PRIMARY), (secondary, Variant.SECONDARY)):
        if action is not None:
            button = Button(action.label, variant)
            button.clicked.connect(action.run)
            row.addWidget(button)
    row.addStretch(1)
    return row


class EmptyState(QWidget):
    """Nothing to show yet: an icon, what is missing, and the action that fixes it."""

    def __init__(
        self,
        icon_name: Icon,
        title: str,
        message: str,
        *,
        primary: Action | None = None,
        secondary: Action | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        column = QVBoxLayout(self)
        pad = SPACE.xxl
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(SPACE.md)
        column.addStretch(1)
        column.addWidget(IconLabel(icon_name, RAMP.neutral_500, ICON.empty))

        text = QVBoxLayout()
        text.setSpacing(SPACE.xs)
        text.addWidget(Label(title, TYPE.title, wrap=True))
        text.addWidget(
            Label(message, TYPE.body, tone="secondary", wrap=True, max_ch=METRIC.empty_column_ch)
        )
        column.addLayout(text)
        if primary or secondary:
            column.addSpacing(SPACE.xs)
            column.addLayout(_actions(primary, secondary))
        column.addStretch(1)


class BannerKind(Enum):
    INFO = ("info", Icon.INFO, "info_fg", "info")
    WARNING = ("warning", Icon.WARNING, "warning_fg", "warning")
    ERROR = ("error", Icon.ERROR, "danger_fg", "danger")

    @property
    def key(self) -> str:
        return self.value[0]

    @property
    def icon(self) -> Icon:
        return self.value[1]

    @property
    def color(self) -> str:
        return token(self.value[2])

    @property
    def tone(self) -> str:
        return self.value[3]


class InlineBanner(QFrame):
    """A problem named in the page, where it happened: what failed, why, and a button
    that fixes it. `fix` is required on purpose."""

    def __init__(
        self,
        kind: BannerKind,
        title: str,
        message: str,
        *,
        fix: Action,
        secondary: Action | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("banner", kind.key)
        self.setAccessibleName(title)
        self.setAccessibleDescription(message)
        row = QHBoxLayout(self)
        pad = METRIC.card_padding
        row.setContentsMargins(pad, pad, pad, pad)
        row.setSpacing(SPACE.sm)

        row.addWidget(IconLabel(kind.icon, kind.color, ICON.banner), 0, Qt.AlignmentFlag.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(SPACE.xs)
        text.addWidget(Label(title, TYPE.subtitle, tone=kind.tone, wrap=True))
        text.addWidget(Label(message, TYPE.body, wrap=True, max_ch=METRIC.message_column_ch))
        text.addSpacing(SPACE.xs)
        text.addLayout(_actions(fix, secondary))
        row.addLayout(text, 1)


class Toast(QFrame):
    """A short note that an action happened, with Undo when it can be taken back.

    `Toast.show_in(window, ...)` floats it at the bottom of the window and dismisses it
    after `MOTION.toast_ms`. Built directly, it stays put, for a gallery.
    """

    dismissed = Signal()

    def __init__(
        self,
        message: str,
        *,
        undo: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("toast", True)
        self.setAccessibleName(message)
        self.setMaximumWidth(METRIC.toast_max_width)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(METRIC.card_padding, SPACE.xs, SPACE.xs, SPACE.xs)
        row.setSpacing(SPACE.sm)
        # One short sentence: a toast that needs two lines should be a banner.
        row.addWidget(Label(message, TYPE.body), 1)
        if undo is not None:
            undo_button = Button("Undo", Variant.GHOST, compact=True)
            undo_button.clicked.connect(undo)
            undo_button.clicked.connect(self.dismiss)
            row.addWidget(undo_button)
        close = IconButton(Icon.CLOSE, "Dismiss", icon_color=RAMP.neutral_400, compact=True)
        close.clicked.connect(self.dismiss)
        row.addWidget(close)

    def dismiss(self) -> None:
        self.hide()
        self.dismissed.emit()
        if self.property("floating"):
            self.deleteLater()

    @classmethod
    def show_in(
        cls,
        window: QWidget,
        message: str,
        *,
        undo: Callable[[], None] | None = None,
        timeout_ms: int = MOTION.toast_ms,
    ) -> Toast:
        # One at a time: a new note replaces one still showing rather than stacking.
        for shown in window.findChildren(Toast):
            if shown.property("floating") and shown.isVisible():
                shown.dismiss()
        toast = cls(message, undo=undo, parent=window)
        toast.setProperty("floating", True)
        toast.adjustSize()
        _Anchor(toast, window)
        toast.raise_()
        toast.show()
        QTimer.singleShot(timeout_ms, toast, toast.dismiss)
        # Screen readers announce it; sighted users see it appear.
        QAccessible.updateAccessibility(QAccessibleEvent(toast, QAccessible.Event.Alert))
        return toast


class _Anchor(QObject):
    """Keeps a floating toast centered at the bottom of its window as the window resizes."""

    def __init__(self, toast: Toast, window: QWidget) -> None:
        super().__init__(toast)
        self._toast, self._window = toast, window
        # Qt drops the filter itself when this object dies with the toast.
        window.installEventFilter(self)
        self._place()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize:
            self._place()
        return False

    def _place(self) -> None:
        """Centred at the bottom, over the status bar -- and above whatever the screen
        keeps at its bottom (the chat's field: a toast over it hid what was typed, Ali
        2026-11-09)."""
        toast, window = self._toast, self._window
        clear = getattr(window, "toast_clearance", None)
        below = max(METRIC.status_bar + SPACE.lg, (clear() if callable(clear) else 0) + SPACE.sm)
        x = (window.width() - toast.width()) // 2
        y = window.height() - toast.height() - below
        toast.move(x, max(0, y))


class ProgressCard(QFrame):
    """Work under way: what is running, how far along, and Cancel.

    `value` is a percentage; None means the length is unknown and the bar runs as a
    busy indicator. Anything that takes over a second shows one of these. With
    `framed=False` it is a row ruled off from the one above, for stacking in a popover.
    """

    cancel_requested = Signal()

    def __init__(
        self,
        title: str,
        detail: str = "",
        *,
        value: int | None = None,
        cancellable: bool = True,
        framed: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if framed:
            self.setProperty("card", True)
        else:
            self.setProperty("rule", "top")
        column = QVBoxLayout(self)
        pad = METRIC.card_padding if framed else 0
        edge = METRIC.card_padding if framed else SPACE.sm
        column.setContentsMargins(pad, edge, pad, edge)
        column.setSpacing(SPACE.xxs)

        top = QHBoxLayout()
        top.setSpacing(SPACE.sm)
        # A title can name a long folder: cut with "…" (whole in the tooltip), not cropped.
        self._title = Label(title, TYPE.strong, elide=True)
        top.addWidget(self._title, 1)
        self._percent = Label("", TYPE.small, tone="muted", tabular=True)
        top.addWidget(self._percent)
        column.addLayout(top)

        self._detail = Label(detail, TYPE.small, tone="muted", wrap=True)
        column.addWidget(self._detail)

        bottom = QHBoxLayout()
        bottom.setSpacing(SPACE.sm)
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.setAccessibleName(title)
        bottom.addWidget(self._bar, 1)
        self._cancel = Button("Cancel", compact=True)
        self._cancel.clicked.connect(self._on_cancel)
        self._cancel.setVisible(cancellable)
        bottom.addWidget(self._cancel)
        column.addSpacing(SPACE.xs)
        column.addLayout(bottom)
        self.set_progress(value, detail)

    def reset(
        self, title: str, detail: str = "", *, value: int | None = None, cancellable: bool = True
    ) -> None:
        """Reuse the card for new work: new text, and Cancel armed again."""
        self.set_title(title)
        self.set_progress(value, detail)
        self._cancel.setText("Cancel")
        self._cancel.setEnabled(True)
        self._cancel.setVisible(cancellable)

    def set_title(self, title: str) -> None:
        self._title.setText(title)
        self._bar.setAccessibleName(title)

    def set_progress(self, value: int | None, detail: str | None = None) -> None:
        if value is None:
            self._bar.setRange(0, 0)
            self._percent.setText("")
        else:
            self._bar.setRange(0, 100)
            self._bar.setValue(value)
            self._percent.setText(f"{value}%")
        if detail is not None:
            self._detail.setText(detail)

    def _on_cancel(self) -> None:
        # Cancelling finishes the current step first; say so rather than go silent.
        self._cancel.setEnabled(False)
        self._cancel.setText("Cancelling…")
        self.cancel_requested.emit()
