"""The component library. Skipped when the gui extra is not installed."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from offline_analyzer.core.models import HealthCheck, HealthState
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.stylesheet import _forced, build_stylesheet
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, MOTION, Tone
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    BannerKind,
    Button,
    Column,
    DataTable,
    FilterChip,
    HealthRow,
    Icon,
    IconButton,
    InlineBanner,
    LinkButton,
    ProgressCard,
    SegmentedControl,
    Status,
    TableModel,
    Timeline,
    TimelineEntry,
    Toast,
    is_rtl,
)
from offline_analyzer.interfaces.gui.widgets.gallery import ComponentGallery, State
from offline_analyzer.interfaces.gui.widgets.icons import icons_dir

GUI = Path(__file__).parents[2] / "src" / "offline_analyzer" / "interfaces" / "gui"


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


def _show(qtbot, widget: QWidget) -> QWidget:  # type: ignore[no-untyped-def]
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)
    return widget


# Library-wide rules


def test_no_widget_styles_itself_outside_theme() -> None:
    """Done-when of OA-30: screens and components style through theme/ only."""
    offenders = [
        f"{path.relative_to(GUI)}:{number}"
        for path in GUI.rglob("*.py")
        if "theme" not in path.relative_to(GUI).parts
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if re.search(r"\.setStyleSheet\(|\.setStyle\(|QPalette\(", line)
    ]
    assert not offenders, offenders


def test_every_icon_has_a_file() -> None:
    for name in Icon:
        assert (icons_dir() / f"{name.value}.svg").is_file(), name


def test_status_tones_follow_the_design() -> None:
    assert Status.ANALYZED.tone is Status.ANALYZING.tone is Tone.ACCENT
    assert Status.QUEUED.tone is Status.SKIPPED.tone is Tone.NEUTRAL
    assert Status.NEEDS_REVIEW.tone is Status.NEEDS_PASSWORD.tone is Tone.WARNING
    assert Status.FAILED.tone is Tone.DANGER


def test_forced_states_mirror_every_hover_and_focus_rule() -> None:
    sheet = build_stylesheet()
    assert sheet.count('[showHover="true"]') >= sheet.count(":hover") - sheet.count("::")
    assert (
        _forced('QPushButton[segment="true"]:checked:hover', ":hover", '[showHover="true"]')
        == 'QPushButton[segment="true"][showHover="true"]:checked'
    )
    assert (
        _forced('QFrame[toast="true"] QPushButton:hover', ":hover", '[showHover="true"]')
        == 'QFrame[toast="true"] QPushButton[showHover="true"]'
    )


def test_gallery_builds_every_state(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    gallery = _show(qtbot, ComponentGallery())
    assert len(State) == 5
    qtbot.waitUntil(lambda: not gallery._after_show)


def test_rtl_detection() -> None:
    assert is_rtl("عقد الإيجار.pdf")
    assert not is_rtl("lease.pdf")
    assert not is_rtl("2025 — lease")
    assert is_rtl("2025 عقد")  # digits are weak; the first strong character decides


# Buttons and inputs


def test_button_text_keeps_ampersands(themed: QApplication) -> None:
    button = Button("Open Settings & health")
    assert button.text() == "Open Settings & health"


def test_icon_button_is_named_for_screen_readers(themed: QApplication) -> None:
    button = IconButton(Icon.SETTINGS, "Settings")
    assert button.accessibleName() == "Settings"
    assert button.toolTip() == "Settings"


def test_filter_chip_reports_and_shows_its_selection(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    chip = FilterChip("Type", ["PDF", "Word", "Images"])
    qtbot.addWidget(chip)
    seen: list[list[str]] = []
    chip.selection_changed.connect(seen.append)

    assert chip.text() == "Type: any"
    assert chip.property("active") is False
    chip.set_selected(["PDF", "Word"])
    assert chip.text() == "Type: PDF, Word"
    assert chip.property("active") is True
    assert seen == [["PDF", "Word"]]


def test_filter_menu_stays_open_while_ticking(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    chip = FilterChip("Type", ["PDF", "Word"])
    qtbot.addWidget(chip)
    menu = chip._menu
    pdf = chip._options[0]
    assert menu._toggle_in_place(pdf)  # handled without closing
    assert chip.selected() == ["PDF"]


def test_segmented_control_moves_with_arrow_keys(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    control = SegmentedControl(["Words", "Meaning", "Hybrid"], label="Match by")
    _show(qtbot, control)
    changes: list[str] = []
    control.changed.connect(changes.append)
    control.setFocus()

    qtbot.keyClick(control, Qt.Key.Key_Right)
    qtbot.keyClick(control, Qt.Key.Key_End)
    qtbot.keyClick(control, Qt.Key.Key_Right)  # already last: no change
    assert changes == ["Meaning", "Hybrid"]
    assert control.current() == "Hybrid"
    assert control.height() == METRIC.input


def test_segmented_control_changes_on_a_click(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    # The bug this guards: the button group checks a clicked segment before the click
    # is reported, so a choice read back from the buttons never looked changed, and
    # clicking a segment did nothing but light it up.
    control = SegmentedControl(["Summary", "Text", "People"], label="Show")
    _show(qtbot, control)
    changes: list[str] = []
    control.changed.connect(changes.append)

    summary, text, people = control.segments()
    qtbot.mouseClick(text, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(people, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(people, Qt.MouseButton.LeftButton)  # already chosen: no change
    assert changes == ["Text", "People"]
    assert control.current() == "People"
    assert [s.isChecked() for s in (summary, text, people)] == [False, False, True]


# Feedback


def test_banner_cannot_be_built_without_a_fix(themed: QApplication) -> None:
    with pytest.raises(TypeError):
        InlineBanner(BannerKind.ERROR, "Failed", "Why")  # type: ignore[call-arg]
    InlineBanner(BannerKind.ERROR, "Failed", "Why", fix=Action("Fix it", lambda: None))


def test_toast_undo_runs_once_and_dismisses(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _show(qtbot, QWidget())
    undone: list[bool] = []
    toast = Toast.show_in(window, "Moved 12 files.", undo=lambda: undone.append(True))
    undo = next(b for b in toast.findChildren(Button) if b.text() == "Undo")
    undo.click()
    qtbot.waitUntil(lambda: not isValid(toast))
    assert undone == [True]


def test_toast_dismisses_and_deletes_itself(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    # Not waitSignal: the toast is deleted right after it emits, and pytest-qt would
    # then disconnect from a destroyed object.
    window = _show(qtbot, QWidget())
    toast = Toast.show_in(window, "Saved.", timeout_ms=10)
    dismissed: list[bool] = []
    toast.dismissed.connect(lambda: dismissed.append(True))
    qtbot.waitUntil(lambda: not isValid(toast), timeout=MOTION.toast_ms)
    assert dismissed == [True]


def test_progress_card_cancel(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    card = ProgressCard("Importing", "File 1 of 4", value=25)
    qtbot.addWidget(card)
    cancel = next(b for b in card.findChildren(Button) if b.text() == "Cancel")
    with qtbot.waitSignal(card.cancel_requested):
        cancel.click()
    assert not cancel.isEnabled()
    card.set_progress(None)  # unknown length: busy bar, no percentage
    assert card._bar.maximum() == 0


def test_health_row_asks_for_its_own_check(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    row = HealthRow(
        HealthCheck(name="Neo4j", state=HealthState.FAILED, detail="Off.", fix="Start it.")
    )
    qtbot.addWidget(row)
    again = next(b for b in row.findChildren(Button) if b.text() == "Check again")
    with qtbot.waitSignal(row.check_requested) as signal:
        again.click()
    assert signal.args == ["Neo4j"]


def test_timeline_opens_the_right_source(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    timeline = Timeline(
        [TimelineEntry("2019", "Founded", "a.pdf, page 1"), TimelineEntry("2022", "Moved", "b.pdf")]
    )
    qtbot.addWidget(timeline)
    second = next(b for b in timeline.findChildren(LinkButton) if b.text() == "b.pdf")
    with qtbot.waitSignal(timeline.source_opened) as signal:
        second.click()
    assert signal.args == [1]


# Table


def _documents_table() -> DataTable:
    return DataTable(
        [
            Column("Name", lambda row: row[0]),
            Column("Pages", lambda row: row[1], numeric=True, width=METRIC.rail // 3),
            Column("Status", lambda row: row[2], pill=True),
        ],
        [
            ("a.pdf", 3, Status.ANALYZED),
            ("عقد.pdf", 12, Status.FAILED),
            ("c.docx", 1, Status.QUEUED),
        ],
        label="Documents",
    )


def test_table_model_roles(themed: QApplication) -> None:
    model = _documents_table().model()
    assert isinstance(model, TableModel)
    name, pages, status = (model.index(1, column) for column in range(3))
    right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    assert model.data(pages, Qt.ItemDataRole.TextAlignmentRole) == right
    # Arabic is leading-aligned like any text; its cell is laid out right to left, and
    # Qt mirrors the leading edge to the right (test_gui_rtl covers the cell).
    leading = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    assert model.data(name, Qt.ItemDataRole.TextAlignmentRole) == leading  # Arabic
    assert model.data(status, Qt.ItemDataRole.DisplayRole) is None  # drawn as a pill
    assert model.data(status, Qt.ItemDataRole.AccessibleTextRole) == "Failed"
    assert model.data(status, Qt.ItemDataRole.UserRole) is Status.FAILED


def test_table_metrics_and_keyboard(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    table = _show(qtbot, _documents_table())
    assert isinstance(table, DataTable)
    assert table.horizontalHeader().height() == METRIC.column_header
    assert table.rowHeight(0) == METRIC.table_row

    table.setFocus()
    table.select_row(0)
    qtbot.keyClick(table.viewport(), Qt.Key.Key_Down)
    assert table.selected_row() == 1
    qtbot.keyClick(table.viewport(), Qt.Key.Key_End)
    assert table.selected_row() == 2
    with qtbot.waitSignal(table.row_activated) as signal:
        qtbot.keyClick(table.viewport(), Qt.Key.Key_Return)
    assert signal.args == [2]
    assert not table.tabKeyNavigation()  # Tab leaves the table


def test_a_row_is_selected_in_a_right_to_left_table_too(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    """QTableView.selectRow looks for a column at x = the viewport's width when the layout
    is right to left, finds none and selects nothing: in the Arabic interface a source
    clicked under a chat answer opened no document (Ali's hand test, 2026-11-11)."""
    table = _documents_table()
    table.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    _show(qtbot, table)
    picked: list[int | None] = []
    table.selectionModel().selectionChanged.connect(lambda *_: picked.append(table.selected_row()))

    table.select_row(1)

    assert table.selected_row() == 1
    assert table.currentIndex().row() == 1
    assert picked == [1], "whoever listens for the selection is told"

    table.select_row(99)  # no such row: what is selected stays selected

    assert table.selected_row() == 1
