"""The status bar: model, Neo4j and network state from the health service, the size
of the library, and the button that opens the activity panel.

Each state is said in words as well as by its dot's color, and its tooltip carries
the check's detail and fix, so the bar answers "is something wrong" and "what do I
do" without leaving the screen.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPaintEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QSizePolicy, QWidget

from offline_analyzer.core.models import HealthCheck, HealthReport, HealthState
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.services import LibraryCounts
from offline_analyzer.interfaces.gui.theme.tokens import (
    COLOR,
    ICON,
    METRIC,
    SPACE,
    TYPE,
    token,
)
from offline_analyzer.interfaces.gui.widgets import Button, Icon, IconLabel, Label, Variant, icon
from offline_analyzer.services import health_service as names

#: Token names, looked up when the dot is painted, so they follow the theme.
_DOT_COLOR = {
    HealthState.WORKING: "neutral_900",
    HealthState.WARNING: "warning_fg",
    HealthState.FAILED: "danger",
}


def model_text(check: HealthCheck) -> str:
    if check.state is HealthState.WORKING:
        return "Summary model ready"
    if check.state is HealthState.WARNING:
        return "Summary model needs attention"
    return "No summary model"


def graph_text(check: HealthCheck) -> str:
    if check.state is HealthState.FAILED:
        return "Neo4j not reachable"
    # Off is healthy (ADR-0002): entities live in SQLite, nothing needs the graph.
    return "Neo4j off" if check.detail.startswith("off") else "Neo4j connected"


def network_text(check: HealthCheck) -> str:
    if check.state is HealthState.WORKING:
        return "No network used"
    return "Sends data off this machine"


def counts_text(counts: LibraryCounts) -> str:
    documents = "document" if counts.documents == 1 else "documents"
    categories = "category" if counts.categories == 1 else "categories"
    return f"{counts.documents:,} {documents} · {counts.categories:,} {categories}"


def _tooltip(check: HealthCheck) -> str:
    # Each part in the interface language: the whole is in no catalog.
    said = f"{t(check.name)}: {t(check.detail)}"
    return said + (f"\n{t('To fix:')} {t(check.fix)}" if check.fix else "")


class _Dot(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.state: HealthState | None = None
        self.setFixedSize(METRIC.status_dot, METRIC.status_dot)

    def sizeHint(self) -> QSize:
        return QSize(METRIC.status_dot, METRIC.status_dot)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        color = token(_DOT_COLOR[self.state]) if self.state else COLOR.border_strong
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(self.rect()))


class _StateMark(QWidget):
    """A dot and a few words for one health check."""

    def __init__(self, waiting: str) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE.xs)
        self._dot = _Dot()
        row.addWidget(self._dot)
        self.text = Label(waiting, TYPE.small, tone="secondary")
        # Never narrower than its words: the stretch before the activity button gives
        # way instead (a squeezed "Summary model ready" lost its last letters).
        self.text.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
        row.addWidget(self.text)

    def show_check(self, check: HealthCheck, words: str) -> None:
        self._dot.state = check.state
        self._dot.update()
        self.text.setText(words)
        self.setToolTip(_tooltip(check))
        self.setAccessibleName(f"{words}. {check.detail}")


class StatusBar(QFrame):
    activity_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("statusBar", True)
        self.setAccessibleName("Status")
        self.setFixedHeight(METRIC.status_bar)
        row = QHBoxLayout(self)
        row.setContentsMargins(METRIC.card_padding, 0, SPACE.xxs, 0)
        row.setSpacing(METRIC.card_padding)

        self.model = _StateMark("Checking the model…")
        self.graph = _StateMark("Checking Neo4j…")
        row.addWidget(self.model)
        row.addWidget(self.graph)

        network = QWidget()
        network_row = QHBoxLayout(network)
        network_row.setContentsMargins(0, 0, 0, 0)
        network_row.setSpacing(SPACE.xs)
        self._network_icon = IconLabel(Icon.NO_NETWORK, COLOR.text_secondary, ICON.inline)
        network_row.addWidget(self._network_icon)
        self.network = Label("Checking the network…", TYPE.small, tone="secondary")
        self.network.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
        network_row.addWidget(self.network)
        self._network_box = network
        row.addWidget(network)

        self.counts = Label("Counting documents…", TYPE.small, tone="secondary", tabular=True)
        self.counts.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
        row.addWidget(self.counts)
        row.addStretch(1)

        self.activity = Button("No tasks running", Variant.GHOST, compact=True)
        self.activity.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.activity.clicked.connect(self.activity_requested.emit)
        row.addWidget(self.activity)

    def show_health(self, report: HealthReport) -> None:
        checks = {check.name: check for check in report.checks}
        if (model := checks.get(names.SUMMARY_MODEL)) is not None:
            self.model.show_check(model, model_text(model))
        if (graph := checks.get(names.GRAPH)) is not None:
            self.graph.show_check(graph, graph_text(graph))
        if (network := checks.get(names.NETWORK)) is not None:
            words = network_text(network)
            self.network.setText(words)
            self.network.setProperty(
                "tone", "secondary" if network.state is HealthState.WORKING else "warning"
            )
            self.network.style().unpolish(self.network)
            self.network.style().polish(self.network)
            self._network_box.setToolTip(_tooltip(network))
            self._network_box.setAccessibleName(f"{words}. {network.detail}")
        self._relayout()

    def show_counts(self, counts: LibraryCounts) -> None:
        self.counts.setText(counts_text(counts))
        self._relayout()

    def _relayout(self) -> None:
        """Lay the bar out again now. New words in a label ask for a layout later, and
        until then the label kept the width of the words before ("Checking the
        model..."), cutting "Summary model ready" short by a few pixels."""
        for label in (self.model.text, self.graph.text, self.network, self.counts):
            label.updateGeometry()
        for row in (self.model.layout(), self.graph.layout(), self.layout()):
            if row is not None:
                row.activate()

    def show_running(self, tasks: int) -> None:
        """The activity button: accent while something runs, quiet when nothing does."""
        if tasks:
            noun = "task" if tasks == 1 else "tasks"
            self.activity.setText(f"{tasks} {noun} running")
            self.activity.setProperty("variant", Variant.PRIMARY.value)
            # Small, regular-weight text on the accent draws under 4.5:1; "busy" takes
            # the darker accent step behind it (theme/stylesheet.py).
            self.activity.setProperty("busy", True)
            self.activity.setIcon(icon(Icon.SPINNER, COLOR.text_on_accent))
        else:
            self.activity.setText("No tasks running")
            self.activity.setProperty("variant", Variant.GHOST.value)
            self.activity.setProperty("busy", False)
            self.activity.setIcon(QIcon())
        self.activity.style().unpolish(self.activity)
        self.activity.style().polish(self.activity)
        self.activity.adjustSize()
