"""One health check as a row: state, what was found, how to fix it, and Check again."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from offline_analyzer.core.models import HealthCheck, HealthState
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE, Tone
from offline_analyzer.interfaces.gui.widgets.buttons import Button
from offline_analyzer.interfaces.gui.widgets.icons import Icon, icon_pixmap
from offline_analyzer.interfaces.gui.widgets.pills import Tag
from offline_analyzer.interfaces.gui.widgets.text import Label

_LOOK: dict[HealthState, tuple[str, Tone, Icon]] = {
    HealthState.WORKING: ("Working", Tone.ACCENT, Icon.CHECK),
    HealthState.WARNING: ("Warning", Tone.WARNING, Icon.WARNING),
    HealthState.FAILED: ("Failed", Tone.DANGER, Icon.CLOSE),
}


class _StateDot(QWidget):
    def __init__(self, state: HealthState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.setFixedSize(METRIC.health_dot, METRIC.health_dot)

    def sizeHint(self) -> QSize:
        return QSize(METRIC.health_dot, METRIC.health_dot)

    def paintEvent(self, event: QPaintEvent) -> None:
        _, tone, glyph = _LOOK[self.state]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tone.background if self.isEnabled() else COLOR.ground))
        painter.drawEllipse(QRectF(self.rect()))
        color = tone.foreground if self.isEnabled() else COLOR.text_subtle
        size = ICON.inline
        pixmap = icon_pixmap(glyph, color, size, self.devicePixelRatioF())
        offset = (METRIC.health_dot - size) // 2
        painter.drawPixmap(offset, offset, pixmap)


class HealthRow(QFrame):
    """Ruled off from the next row, for stacking inside an unpadded Card."""

    check_requested = Signal(str)  # the check's name, for HealthService.check(name)

    def __init__(self, check: HealthCheck, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.check = check
        self.setProperty("rule", "bottom")
        row = QHBoxLayout(self)
        pad = METRIC.card_padding
        row.setContentsMargins(pad, pad, pad, pad)
        row.setSpacing(SPACE.sm)

        self._dot = _StateDot(check.state)
        row.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(SPACE.xxs)
        heading = QHBoxLayout()
        heading.setSpacing(SPACE.xs)
        heading.addWidget(Label(check.name, TYPE.strong))
        label, tone, _ = _LOOK[check.state]
        self._state_tag = Tag(label, tone, filled=True)
        heading.addWidget(self._state_tag)
        # Shown in its place while the check runs again. A separate widget rather than
        # a relabelled one: a Tag's tone is set when it is made, and "Checking" is not
        # a state the check can be in -- it is the row saying it does not know yet.
        self._checking_tag = Tag("Checking…")
        self._checking_tag.hide()
        heading.addWidget(self._checking_tag)
        heading.addStretch(1)
        text.addLayout(heading)
        text.addWidget(
            Label(
                check.detail,
                TYPE.body,
                tone="secondary",
                wrap=True,
                max_ch=METRIC.message_column_ch,
            )
        )
        if check.fix:
            fix = Label("", TYPE.body, wrap=True, max_ch=METRIC.message_column_ch)
            fix.setTextFormat(Qt.TextFormat.RichText)
            fix.setText(f"<b>To fix:</b> {escape(check.fix)}")
            text.addSpacing(SPACE.xxs)
            text.addWidget(fix)
        row.addLayout(text, 1)

        self.again = Button("Check again")
        self.again.setAccessibleName(f"Check {check.name} again")
        self.again.clicked.connect(lambda: self.check_requested.emit(check.name))
        row.addWidget(self.again, 0, Qt.AlignmentFlag.AlignTop)

    @property
    def checking(self) -> bool:
        return not self._checking_tag.isHidden()

    def set_checking(self, checking: bool) -> None:
        """Say the check is running again.

        Until this, pressing Check again did nothing visible: the row kept the state
        it was about to replace, and a check that has to reach a model that is not
        answering takes seconds to come back. The old state is dimmed rather than
        cleared, because it is still the last thing known.
        """
        self._state_tag.setVisible(not checking)
        self._checking_tag.setVisible(checking)
        self._dot.setEnabled(not checking)
        # No second run while the first is still out: it would land twice and the
        # later answer would not always be the later one.
        self.again.setEnabled(not checking)
        self.setAccessibleDescription(
            f"Checking {self.check.name}" if checking else self.check.detail
        )
