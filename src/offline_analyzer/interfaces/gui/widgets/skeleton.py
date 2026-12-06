"""Skeletons: grey shapes where content is about to be, while the user waits.

Every wait for something to read shows one: a screen fetching its content (under the
progress card that says what is happening), a document's details, a search result's
page, a chat answer before its first word, a chat card's work (the pages of a document
being made). The shapes follow what is coming -- lines of text, rows of a list, cards,
pages -- and one soft shine crosses them all together, the way the text reads (right to
left in Arabic), so the window reads as working, not frozen.

A skeleton stays blank for its first `MOTION.skeleton_delay_ms`: a wait shorter than
that shows nothing at all rather than a flash. It is drawn, not built from widgets, so a
screen can show one for free; the shine's timer runs only while one is on screen.
"""

from __future__ import annotations

import time
import weakref
from enum import Enum
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget
from shiboken6 import isValid

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, METRIC, MOTION, RADIUS, SPACE


class Shape(Enum):
    LINES = "lines"  # a paragraph: full lines, the last one short
    ROWS = "rows"  # a list or a table: a mark, a title, a short fact at the end
    CARDS = "cards"  # a row of tiles: counts, KPI cards, templates
    PAGES = "pages"  # page pictures side by side
    DETAIL = "detail"  # a title, a line of facts, then a paragraph


#: How much of the width each line, or each row's title, takes: uneven, like text.
_LINE_WIDTHS = (1.0, 0.94, 0.98, 0.9, 0.96, 0.92)
_TITLE_WIDTHS = (0.42, 0.58, 0.35, 0.5, 0.46, 0.38)
_PAGE_RATIO = 1.414  # A4, upright
_SHINE_WIDTH = 0.3  # of the window's width


class Skeleton(QWidget):
    """`count` lines, rows, cards or pages of the given shape, as wide as its layout
    gives it and as tall as they need."""

    def __init__(self, shape: Shape = Shape.LINES, count: int = 3, parent: QWidget | None = None):
        super().__init__(parent)
        self.shape, self.count = shape, max(1, count)
        self.setAccessibleName(t("Loading"))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._shown_at = 0.0
        self._edge = 0  # the margin inside a cover

    # --- size --------------------------------------------------------------------------

    def content_height(self) -> int:
        line, title, gap = METRIC.skeleton_line, METRIC.skeleton_title, SPACE.sm
        n = self.count
        if self.shape is Shape.LINES:
            return n * line + (n - 1) * gap
        if self.shape is Shape.ROWS:
            return n * METRIC.table_row
        if self.shape is Shape.CARDS:
            return 2 * METRIC.table_row
        if self.shape is Shape.PAGES:
            return round(METRIC.page_thumb * _PAGE_RATIO)
        return title + SPACE.xs + line + SPACE.lg + n * line + (n - 1) * gap

    def sizeHint(self) -> QSize:
        return QSize(METRIC.page_thumb, self.content_height() + 2 * self._edge)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.content_height() + 2 * self._edge)

    # --- the shapes ---------------------------------------------------------------------

    def bones(self) -> list[QRectF]:
        """Where each shape is drawn, in the widget's coordinates, mirrored in a
        right-to-left layout."""
        width = max(self.width() - 2 * self._edge, 0)
        laid = [r.translated(self._edge, self._edge) for r in self._laid(width)]
        if self.layoutDirection() is Qt.LayoutDirection.RightToLeft:
            full = self.width()
            laid = [QRectF(full - r.right(), r.top(), r.width(), r.height()) for r in laid]
        return laid

    def _laid(self, width: int) -> list[QRectF]:
        line, title, gap, n = METRIC.skeleton_line, METRIC.skeleton_title, SPACE.sm, self.count
        rects: list[QRectF] = []

        def lines(top: float) -> None:
            for i in range(n):
                share = 0.62 if i == n - 1 and n > 1 else _LINE_WIDTHS[i % len(_LINE_WIDTHS)]
                rects.append(QRectF(0, top + i * (line + gap), width * share, line))

        if self.shape is Shape.LINES:
            lines(0)
        elif self.shape is Shape.DETAIL:
            rects.append(QRectF(0, 0, width * 0.45, title))
            rects.append(QRectF(0, title + SPACE.xs, width * 0.3, line))
            lines(title + SPACE.xs + line + SPACE.lg)
        elif self.shape is Shape.ROWS:
            row, mark = METRIC.table_row, title
            for i in range(n):
                top = i * row + (row - mark) / 2
                rects.append(QRectF(0, top, mark, mark))
                left = mark + SPACE.sm
                fact = min(width * 0.14, METRIC.timeline_date)
                share = _TITLE_WIDTHS[i % len(_TITLE_WIDTHS)]
                room = max(width - left - fact - SPACE.md, 0)
                middle = i * row + (row - line) / 2
                rects.append(QRectF(left, middle, room * share, line))
                rects.append(QRectF(width - fact, middle, fact, line))
        elif self.shape is Shape.CARDS:
            each = (width - (n - 1) * SPACE.md) / n
            for i in range(n):
                rects.append(QRectF(i * (each + SPACE.md), 0, each, 2 * METRIC.table_row))
        else:  # pages, as many as fit
            page, tall = METRIC.page_thumb, round(METRIC.page_thumb * _PAGE_RATIO)
            fits = max(1, int((width + SPACE.sm) // (page + SPACE.sm)))
            for i in range(min(n, fits)):
                rects.append(QRectF(i * (page + SPACE.sm), 0, page, tall))
        return rects

    # --- showing ------------------------------------------------------------------------

    @property
    def ready(self) -> bool:
        """Past the first moments, when it starts to show."""
        waited = (time.monotonic() - self._shown_at) * 1000
        return self.isVisible() and waited >= MOTION.skeleton_delay_ms

    def showEvent(self, event: Any) -> None:
        self._shown_at = time.monotonic()
        _SHINE.add(self)
        super().showEvent(event)

    def hideEvent(self, event: Any) -> None:
        _SHINE.discard(self)
        super().hideEvent(event)

    def paintEvent(self, _event: Any) -> None:
        if not self.ready:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_ground(painter)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._shine())
        for rect in self.bones():
            radius = min(RADIUS.tag, rect.height() / 2)
            painter.drawRoundedRect(rect, radius, radius)
        painter.end()

    def _paint_ground(self, painter: QPainter) -> None:
        """A skeleton in a layout sits on whatever is behind it."""

    def _shine(self) -> QLinearGradient:
        """The base color, with a band of shine at the place the shared clock says,
        measured across the window so every skeleton's shine lines up."""
        window = self.window()
        across = max(window.width(), 1)
        band = across * _SHINE_WIDTH
        phase = (time.monotonic() * 1000 % MOTION.skeleton_cycle_ms) / MOTION.skeleton_cycle_ms
        centre = -band + phase * (across + 2 * band)
        if self.layoutDirection() is Qt.LayoutDirection.RightToLeft:
            centre = across - centre
        offset = self.mapTo(window, QPoint(0, 0)).x() if window is not self else 0
        x = centre - offset
        gradient = QLinearGradient(x - band / 2, 0, x + band / 2, 0)
        base, shine = QColor(COLOR.skeleton), QColor(COLOR.skeleton_shine)
        gradient.setColorAt(0.0, base)
        gradient.setColorAt(0.5, shine)
        gradient.setColorAt(1.0, base)
        return gradient


class SkeletonCover(Skeleton):
    """A skeleton laid over `target` while what it shows is fetched: the details of
    another document, the page of a search result. `start()` when asking, `stop()`
    when it lands. Until the delay is over the old content shows through; after it,
    the cover hides it under a plain panel with the shapes on it. Clicks pass through
    as before."""

    def __init__(self, target: QWidget, shape: Shape = Shape.DETAIL, count: int = 4) -> None:
        super().__init__(shape, count, parent=target)
        self._target = target
        self._edge = SPACE.md
        target.installEventFilter(self)
        self.hide()

    @property
    def covering(self) -> bool:
        return self.isVisible()

    def start(self) -> None:
        self.setGeometry(self._target.rect())
        self.raise_()
        if self.isVisible():  # asked again: the wait starts over, without a flash back
            return
        self.show()

    def stop(self) -> None:
        self.hide()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._target and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._target.rect())
        return False

    def _paint_ground(self, painter: QPainter) -> None:
        painter.fillRect(self.rect(), QColor(COLOR.surface))


class _Shine(QObject):
    """The one clock every skeleton on screen is repainted by."""

    def __init__(self) -> None:
        super().__init__()
        self._on: weakref.WeakSet[Skeleton] = weakref.WeakSet()
        self._timer: QTimer | None = None

    @property
    def running(self) -> bool:
        return self._alive() and self._timer is not None and self._timer.isActive()

    def _alive(self) -> bool:
        """Qt deletes the timer with the application; skeletons still hide after."""
        return self._timer is not None and isValid(self._timer)

    def add(self, skeleton: Skeleton) -> None:
        self._on.add(skeleton)
        if not self._alive():
            self._timer = QTimer()
            self._timer.setInterval(MOTION.skeleton_frame_ms)
            self._timer.timeout.connect(self._tick)
        assert self._timer is not None
        if not self._timer.isActive():
            self._timer.start()

    def discard(self, skeleton: Skeleton) -> None:
        self._on.discard(skeleton)
        if not self._on and self._alive():
            assert self._timer is not None
            self._timer.stop()

    def _tick(self) -> None:
        for skeleton in list(self._on):
            if skeleton.isVisible():
                skeleton.update()


_SHINE = _Shine()


def shine_running() -> bool:
    """Whether the shine's clock runs (for tests: it stops with the last skeleton)."""
    return _SHINE.running
