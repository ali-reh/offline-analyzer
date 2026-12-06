"""Component gallery, for `offline-analyzer gui --demo components`.

The first card shows each interactive component in every state side by side. Hover,
pressed and focus are forced so they can be compared without a mouse; Tab through the
page to see the real focus ring. The rest shows every other component, and the
Enabled / Disabled switch at the top greys all of them at once.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QGridLayout,
    QHBoxLayout,
    QMainWindow,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.core.models import HealthCheck, HealthState
from offline_analyzer.interfaces.gui.theme.focus import pin_focus_ring
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE, TYPE, Tone
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    BannerKind,
    Button,
    Card,
    Column,
    DataTable,
    EmptyState,
    FilterChip,
    HeaderLevel,
    HealthRow,
    Icon,
    IconButton,
    InlineBanner,
    Label,
    LinkButton,
    ProgressCard,
    SearchField,
    SectionHeader,
    SegmentedControl,
    Status,
    StatusPill,
    Tag,
    Timeline,
    TimelineEntry,
    Toast,
    Variant,
)


class State(Enum):
    DEFAULT = "Default"
    HOVER = "Hover"
    PRESSED = "Pressed"
    FOCUSED = "Focused"
    DISABLED = "Disabled"


@dataclass(frozen=True)
class _Specimen:
    """How to build one component, and which part of it takes hover and press."""

    name: str
    build: Callable[[], QWidget]
    part: Callable[[QWidget], QWidget] = lambda widget: widget
    pressable: bool = True


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def _focus(widget: QWidget) -> None:
    widget.setProperty("showFocus", True)
    _repolish(widget)
    pin_focus_ring(widget)


def _force(
    specimen: _Specimen, widget: QWidget, state: State, later: Callable[[Callable[[], None]], None]
) -> None:
    """Put `widget` in `state` through the stylesheet's forced-state properties. The
    focus ring goes through `later`, because it needs the widget to be in its window."""
    part = specimen.part(widget)
    if state is State.HOVER:
        part.setProperty("showHover", True)
        _repolish(part)
    elif state is State.PRESSED and isinstance(part, QAbstractButton):
        part.setDown(True)
    elif state is State.FOCUSED:
        later(lambda: _focus(widget))
    elif state is State.DISABLED:
        widget.setEnabled(False)


def _chip(active: bool) -> FilterChip:
    chip = FilterChip("Type", ["PDF", "Word", "PowerPoint", "Images"])
    if active:
        chip.set_selected(["PDF", "Word"])
    return chip


# Five of each share a row, which has to fit the minimum window width.
_NAME_WIDTH = SPACE.xxxl * 2
_SEARCH_WIDTH = SPACE.xxxl * 2 + SPACE.xl


def _search() -> SearchField:
    # The Ctrl+F shortcut belongs to one field per window.
    field = SearchField("Search", shortcut=False)
    field.setFixedWidth(_SEARCH_WIDTH)
    return field


def _segmented() -> SegmentedControl:
    # Organize's Copy / Move; Search's three-way switch is in the page header.
    return SegmentedControl(["Copy", "Move"], label="Organize by", current="Move")


_SPECIMENS = [
    _Specimen("Primary button", lambda: Button("Import documents", Variant.PRIMARY)),
    _Specimen("Secondary button", lambda: Button("Check again")),
    _Specimen("Ghost button", lambda: Button("Clear filters", Variant.GHOST)),
    _Specimen("Icon button", lambda: IconButton(Icon.SETTINGS, "Settings")),
    _Specimen("Button with icon", lambda: Button("Import", icon_name=Icon.IMPORT)),
    _Specimen("Compact button", lambda: Button("Cancel", compact=True)),
    _Specimen("Link", lambda: LinkButton("Open in Documents")),
    _Specimen("Search field", lambda: _search(), pressable=False),
    _Specimen("Filter chip", lambda: _chip(False)),
    _Specimen("Filter chip, filtering", lambda: _chip(True)),
    _Specimen(
        "Segmented control",
        _segmented,
        part=lambda widget: widget.segments()[0],  # type: ignore[attr-defined]
    ),
]


@dataclass(frozen=True)
class _Doc:
    name: str
    kind: str
    pages: int
    status: Status
    modified: str


_DOCS = [
    _Doc("Master Services Agreement — Redline v4.pdf", "PDF", 14, Status.ANALYZED, "12 Aug"),
    _Doc("إيجار-المستودع-٢.pdf", "PDF", 14, Status.NEEDS_REVIEW, "9 Aug"),
    _Doc("minutes-2026-05-14.docx", "Word", 6, Status.ANALYZING, "3 Aug"),
    _Doc("procurement-q3.pptx", "PowerPoint", 19, Status.QUEUED, "1 Aug"),
    _Doc("Board pack — restricted.pdf", "PDF", 0, Status.NEEDS_PASSWORD, "28 Jul"),
    _Doc("scan-0041.tif", "Image", 1, Status.FAILED, "27 Jul"),
    _Doc("notes.txt", "Text", 1, Status.SKIPPED, "20 Jul"),
]


class ComponentGallery(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Offline Analyzer — Components")
        self.setMinimumSize(METRIC.window_min_width, METRIC.window_min_height)
        self.resize(METRIC.window_width, METRIC.window_height)
        self._after_show: list[Callable[[], None]] = []
        self._showcase = QWidget()

        content = QWidget()
        page = QVBoxLayout(content)
        pad = METRIC.screen_padding
        page.setContentsMargins(pad, pad, pad, pad)
        page.setSpacing(METRIC.section_gap)

        header = SectionHeader(
            "Components",
            "Every component screens are built from. Tab through the page to see the "
            "focus ring; the switch greys everything below the state table.",
            level=HeaderLevel.SCREEN,
        )
        toast = Button("Show a toast")
        toast.clicked.connect(self._show_toast)
        header.add_action(toast)
        header.add_action(
            SegmentedControl(["Words", "Meaning", "Hybrid"], label="Match by", current="Hybrid")
        )
        enabled = SegmentedControl(["Enabled", "Disabled"], label="Show components")
        enabled.changed.connect(lambda value: self._showcase.setEnabled(value == "Enabled"))
        header.add_action(enabled)
        page.addWidget(header)
        page.addWidget(self._states())

        showcase = QVBoxLayout(self._showcase)
        showcase.setContentsMargins(0, 0, 0, 0)
        showcase.setSpacing(METRIC.section_gap)
        for section in (
            self._pills(),
            self._layout(),
            self._feedback(),
            self._timeline_and_health(),
            self._table(),
        ):
            showcase.addWidget(section)
        page.addWidget(self._showcase)
        page.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.setCentralWidget(scroll)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        # Once the widgets are in the window, so each ring finds its viewport.
        pending, self._after_show = self._after_show, []
        for step in pending:
            QTimer.singleShot(0, step)

    def _show_toast(self) -> None:
        Toast.show_in(
            self,
            "Moved 12 files into Contracts.",
            undo=self._say("Move undone. The 12 files are back."),
        )

    def _say(self, what: str) -> Callable[[], None]:
        """A stand-in action for the gallery: says what a real screen would do."""

        def say() -> None:
            Toast.show_in(self, what)

        return say

    # Sections

    def _states(self) -> Card:
        card = Card("States")
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE.md)
        grid.setVerticalSpacing(SPACE.md)
        for column, state in enumerate(State, start=1):
            grid.addWidget(Label(state.value, TYPE.small_strong, tone="muted"), 0, column)
        for row, specimen in enumerate(_SPECIMENS, start=1):
            name = Label(specimen.name, TYPE.small, tone="muted", wrap=True)
            name.setFixedWidth(_NAME_WIDTH)
            grid.addWidget(name, row, 0)
            for column, state in enumerate(State, start=1):
                if state is State.PRESSED and not specimen.pressable:
                    grid.addWidget(Label("—", TYPE.small, tone="subtle"), row, column)
                    continue
                widget = specimen.build()
                _force(specimen, widget, state, self._after_show.append)
                grid.addWidget(widget, row, column, Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(len(State) + 1, 1)
        card.body.addLayout(grid)
        return card

    def _pills(self) -> Card:
        card = Card("Status pills and tags")
        pills = QHBoxLayout()
        pills.setSpacing(SPACE.xs)
        for status in Status:
            pills.addWidget(StatusPill(status))
        pills.addStretch(1)
        card.body.addLayout(pills)

        tags = QHBoxLayout()
        tags.setSpacing(SPACE.xs)
        for tag in (
            Tag("OCR 84%"),
            Tag("Words"),
            Tag("Meaning", Tone.ACCENT, filled=True),
            Tag("Low confidence", Tone.WARNING, filled=True),
            Tag("Unreadable", Tone.DANGER, filled=True),
        ):
            tags.addWidget(tag)
        tags.addStretch(1)
        card.body.addLayout(tags)
        return card

    def _layout(self) -> QWidget:
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE.md)
        header = SectionHeader(
            "Section header", "A heading for a group inside a screen, with its actions."
        )
        header.add_action(Button("Export results"))
        header.add_action(Button("Save this search", Variant.PRIMARY))
        column.addWidget(header)

        row = QHBoxLayout()
        row.setSpacing(METRIC.section_gap)
        count = Label("8", TYPE.small, tone="muted", tabular=True)
        titled = Card("Card with a header", trailing=count)
        titled.body.addWidget(
            Label(
                f"The header is {METRIC.column_header}px tall and ruled off; the body has "
                f"{METRIC.card_padding}px padding.",
                wrap=True,
            )
        )
        plain = Card()
        plain.body.addWidget(Label("A card with no header.", wrap=True))
        row.addWidget(titled, 1)
        row.addWidget(plain, 1)
        column.addLayout(row)
        return holder

    def _feedback(self) -> QWidget:
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE.md)
        column.addWidget(SectionHeader("Feedback"))

        empty = Card(padded=False)
        empty.body.addWidget(
            EmptyState(
                Icon.SEARCH_EMPTY,
                "Nothing matched “indemnity cap”",
                "Word search looks for the exact spelling. Switch to Meaning to find pages "
                "that say the same thing in other words, including Arabic ones, or widen "
                "the filters.",
                primary=Action("Search by meaning instead", self._say("Searching by meaning")),
                secondary=Action("Clear 3 filters", self._say("Filters cleared")),
            )
        )
        column.addWidget(empty)

        column.addWidget(
            InlineBanner(
                BannerKind.ERROR,
                "Meaning search is unavailable",
                "The embedding model file qwen3-embed-q4.gguf is not in the models folder, "
                "so pages cannot be compared by meaning. Copy the file into "
                "C:\\OfflineAnalyzer\\models\\, then select Check again.",
                fix=Action("Open Settings & health", self._say("Opening Settings & health")),
                secondary=Action("Search by words instead", self._say("Searching by words")),
            )
        )
        column.addWidget(
            InlineBanner(
                BannerKind.WARNING,
                "Arabic OCR is not installed",
                "Scanned Arabic pages will import without text until the Arabic language "
                "pack is in the tessdata folder.",
                fix=Action("Show me how", self._say("Opening the fix")),
            )
        )
        column.addWidget(
            InlineBanner(
                BannerKind.INFO,
                "Nothing on disk has changed yet",
                "This is a plan. Files move only when you select Apply, and the last run "
                "can always be undone.",
                fix=Action("Apply plan", self._say("Applying")),
            )
        )

        row = QHBoxLayout()
        row.setSpacing(METRIC.section_gap)
        progress = ProgressCard(
            "Importing D:\\Shared\\Legal", "File 248 of 400 · about 3 minutes left", value=62
        )
        busy = ProgressCard(
            "Comparing meaning across 1,284 documents",
            "The window stays usable while this runs.",
        )
        row.addWidget(progress, 1)
        row.addWidget(busy, 1)
        column.addLayout(row)

        toasts = QHBoxLayout()
        toasts.addWidget(Toast("Moved 12 files into Contracts.", undo=lambda: None))
        toasts.addWidget(Toast("Search saved."))
        toasts.addStretch(1)
        column.addLayout(toasts)
        return holder

    def _timeline_and_health(self) -> QWidget:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(METRIC.section_gap)

        timeline = Card("Timeline")
        timeline.body.addWidget(
            Timeline(
                [
                    TimelineEntry(
                        "Mar 2019",
                        "Registered as Al-Mutawa Trading Company",
                        "Commercial register extract.pdf, page 1",
                    ),
                    TimelineEntry(
                        "14 Jun 2022",
                        "Moved headquarters to Harbor Street",
                        "Board resolution 2022-14.pdf, page 2",
                    ),
                    TimelineEntry(
                        "18 Jan 2025",
                        "Managing director changed to Noura Al-Sabah",
                        "Minutes 2025-01-18.docx, page 3",
                    ),
                    TimelineEntry(
                        "1 Mar 2025",
                        "جدّد عقد إيجار المستودع الرئيسي لثلاث سنوات",
                        "عقد الإيجار.pdf، صفحة ٣",
                    ),
                ]
            )
        )
        row.addWidget(timeline, 1)

        health = Card("Health checks", padded=False)
        for check in (
            HealthCheck(
                name="Summary model",
                state=HealthState.WORKING,
                detail="Qwen2.5 7B loaded from C:\\OfflineAnalyzer\\models. Uses 5.8 GB.",
            ),
            HealthCheck(
                name="OCR languages",
                state=HealthState.WARNING,
                detail="English is installed. Arabic is missing, so Arabic scans get no text.",
                fix="Copy ara.traineddata into C:\\OfflineAnalyzer\\tessdata, then Check again.",
            ),
            HealthCheck(
                name="Neo4j",
                state=HealthState.FAILED,
                detail="Nothing is answering at bolt://localhost:7687.",
                fix="Start Neo4j Desktop, then select Check again.",
            ),
        ):
            health_row = HealthRow(check)
            health_row.check_requested.connect(lambda name: self._say(f"Checking {name}")())
            health.body.addWidget(health_row)
        row.addWidget(health, 1)
        return holder

    def _table(self) -> Card:
        card = Card("DataTable", padded=False)
        table = DataTable(
            [
                Column("Name", lambda d: d.name),
                Column("Type", lambda d: d.kind, width=METRIC.rail // 2),
                Column("Pages", lambda d: d.pages or "", numeric=True, width=METRIC.rail // 3),
                Column("Status", lambda d: d.status, pill=True, width=METRIC.rail * 2 // 3),
                Column("Modified", lambda d: d.modified, numeric=True, width=METRIC.rail // 2),
            ],
            _DOCS,
            label="Documents",
        )
        table.select_row(0)
        table.preview_hover(2)
        table.row_activated.connect(lambda row: self._say(f"Opening {_DOCS[row].name}")())
        table.setFixedHeight(
            METRIC.column_header + METRIC.table_row * len(_DOCS) + 2 * METRIC.border
        )
        card.body.addWidget(table)
        note = Label(
            "Row 1 is selected and row 3 shows the hover. Arrow keys move the selection; "
            "Enter opens the row.",
            TYPE.small,
            tone="muted",
            wrap=True,
        )
        note.setContentsMargins(METRIC.card_padding, SPACE.xs, METRIC.card_padding, SPACE.sm)
        card.body.addWidget(note)
        return card
