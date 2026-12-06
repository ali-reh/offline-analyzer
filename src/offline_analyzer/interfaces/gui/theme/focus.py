"""The keyboard focus ring: 2px of accent, 2px outside the focused control.

A Qt stylesheet has no outline offset, and a border change would move the control's
content. So the ring is a transparent overlay laid over whichever widget has focus.
Like CSS :focus-visible, it shows only when focus arrived from the keyboard: a mouse
click already tells the user where they are.

A widget can opt out with `setProperty("focusRing", False)` (when it draws its own
focus, as a table's current row does), and set `focusRadius` when its corners are
not the control radius.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QWidget
from shiboken6 import isValid

from offline_analyzer.interfaces.gui.theme.tokens import FOCUS, RADIUS

_TRACKED = {QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide}


class _Ring(QWidget):
    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.radius: float = RADIUS.control

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(FOCUS.color), FOCUS.width))
        half = FOCUS.width / 2
        # Stroke centered on a rect inset by half the pen, so all of it lands inside.
        box = QRectF(self.rect()).adjusted(half, half, -half, -half)
        # Concentric with the control's corner: its radius grows by the gap.
        corner = self.radius + FOCUS.offset + half
        painter.drawRoundedRect(box, corner, corner)


def _host_for(target: QWidget) -> QWidget:
    """Where the ring lives: the nearest scroll viewport, so the ring scrolls and clips
    with the control, or else the window."""
    widget = target.parentWidget()
    while widget is not None and not widget.isWindow():
        area = widget.parentWidget()
        if isinstance(area, QAbstractScrollArea) and area.viewport() is widget:
            return widget
        widget = area
    return target.window()


class _Tracker(QObject):
    """Keeps one ring laid over one target while the target or its containers move."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.target: QWidget | None = None
        self._watched: list[QWidget] = []
        self._ring: _Ring | None = None

    def follow(self, target: QWidget | None) -> None:
        # Any of these may already be gone: a toast deletes itself, close button and
        # all, while that button still has focus.
        for watched in self._watched:
            if isValid(watched):
                watched.removeEventFilter(self)
        self._watched.clear()
        if self.target is not None and isValid(self.target):
            self.target.destroyed.disconnect(self._forget)
        self.target = target
        ring = self._live_ring()
        if target is None:
            if ring is not None:
                ring.hide()
            return
        host = _host_for(target)
        if ring is None or ring.parentWidget() is not host:
            if ring is not None:
                ring.deleteLater()
            self._ring = _Ring(host)
        # Watch the ancestors too: scrolling moves a container, not the control.
        widget: QWidget | None = target
        while widget is not None and widget is not host:
            widget.installEventFilter(self)
            self._watched.append(widget)
            widget = widget.parentWidget()
        target.destroyed.connect(self._forget)
        self.place()

    def _live_ring(self) -> _Ring | None:
        """The ring, unless Qt deleted it along with the widget that hosted it."""
        if self._ring is not None and not isValid(self._ring):
            self._ring = None
        return self._ring

    def _forget(self) -> None:
        # The target is gone, and its ancestors may be going with it.
        self._watched.clear()
        self.target = None
        ring = self._live_ring()
        if ring is not None:
            ring.hide()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in _TRACKED:
            self.place()
        return False

    def place(self) -> None:
        target, ring = self.target, self._live_ring()
        if target is None or ring is None:
            return
        if not target.isVisible() or target.visibleRegion().isEmpty():
            ring.hide()
            return
        grow = FOCUS.offset + FOCUS.width
        host = ring.parentWidget()
        assert host is not None  # a ring is always built with a host
        origin = target.mapTo(host, QPoint(0, 0))
        ring.setGeometry(
            origin.x() - grow,
            origin.y() - grow,
            target.width() + 2 * grow,
            target.height() + 2 * grow,
        )
        radius = target.property("focusRadius")
        ring.radius = float(radius) if radius is not None else RADIUS.control
        ring.raise_()
        ring.show()
        ring.update()


#: Focus that came from the keyboard: Tab, Shift+Tab, an Alt+letter shortcut, and code
#: that moves it as Tab would (a menu's arrow keys pass TabFocusReason).
_FROM_KEYS = {
    Qt.FocusReason.TabFocusReason,
    Qt.FocusReason.BacktabFocusReason,
    Qt.FocusReason.ShortcutFocusReason,
}


class FocusRing(QObject):
    """Install once per application with `FocusRing(app)`.

    The ring shows only for focus the keyboard moved (Ali, 2026-11-09: a square around
    "File" with no Tab pressed). Focus a click gives, the window gives on opening, or the
    app sets itself (the chat's field after sending) draws none."""

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self._tracker = _Tracker(self)
        app.focusChanged.connect(self._on_focus_changed)
        app.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn and isinstance(watched, QWidget):
            reason = event.reason()  # type: ignore[attr-defined]
            from_keys = (
                reason in _FROM_KEYS and QGuiApplication.mouseButtons() == Qt.MouseButton.NoButton
            )
            if from_keys and watched.property("focusRing") is not False:
                self._tracker.follow(watched)
            else:
                self._tracker.follow(None)
        return False

    def _on_focus_changed(self, _old: QWidget | None, new: QWidget | None) -> None:
        if new is None:
            self._tracker.follow(None)


def pin_focus_ring(target: QWidget) -> None:
    """Draw the ring around `target` for good, whatever has focus. For galleries that
    show the focused state next to the others; real screens never call this."""
    _Tracker(target).follow(target)
