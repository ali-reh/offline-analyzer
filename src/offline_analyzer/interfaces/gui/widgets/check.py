"""A checkbox drawn as the table draws its own, for a pick outside a table.

Search results are rows of widgets, not a table, but a result picked for export should
look picked the way a row in Documents does: the same box, the same tick.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import QAbstractButton, QWidget

from offline_analyzer.interfaces.gui.theme.tokens import ICON, RADIUS, SPACE
from offline_analyzer.interfaces.gui.widgets.table import paint_check


class CheckBox(QAbstractButton):
    """A box that ticks. `label` names it for screen readers and the tooltip; the
    state is said in words too ("selected"), not by the tick alone."""

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setProperty("focusRadius", RADIUS.tag)
        side = ICON.control + 2 * SPACE.xxs
        self.setFixedSize(side, side)
        self.toggled.connect(self._describe)
        self._describe(False)

    def sizeHint(self) -> QSize:
        side = ICON.control + 2 * SPACE.xxs
        return QSize(side, side)

    def _describe(self, ticked: bool) -> None:
        self.setAccessibleDescription("selected" if ticked else "not selected")

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        size = ICON.control
        box = QRectF((self.width() - size) / 2, (self.height() - size) / 2, size, size)
        paint_check(painter, box, self.isChecked(), enabled=self.isEnabled())
