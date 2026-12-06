"""Every screen in every state, on the demo (OA-44).

Seven screens -- eight, with Settings -- times four states is too many to check by hand
each time something changes. Each one is built here, at the 1180px minimum window, and
held to what the design asks of it (docs/ui-build-prompt.md):

* ready, loading, empty and error all build, and none is a dead end: loading says
  what is happening and can be left, empty offers the action that fills it, error
  names the problem and offers the fix;
* no state cuts text off;
* the density rules hold on every ready screen: 24px screen padding at the sides, 40px table rows
  under 36px headers, 32px buttons (36px for a screen's primary action), text never
  below 12.5px, a 248px rail and a 28px status bar.

The table model is tested here too; the worker has its own file (test_gui_worker.py).
The screenshots in docs/ui/screens/ are made from the same states by
scripts/screen_screenshots.py.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget

from offline_analyzer.interfaces.gui.a11y import clipped_text
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import Screen, ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import (
    Button,
    Column,
    DataTable,
    EmptyState,
    InlineBanner,
    ProgressCard,
    TableModel,
    Variant,
)


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.resize(METRIC.window_min_width, METRIC.window_min_height)
    shell.show()
    qtbot.waitExposed(shell)
    return shell


def _open(window: MainWindow, qtbot, screen_id: ScreenId) -> Screen:  # type: ignore[no-untyped-def]
    window.go(screen_id)
    screen = window.screens[screen_id]
    qtbot.waitUntil(lambda: screen.state is not ScreenState.LOADING, timeout=5000)
    qtbot.wait(100)  # the layout settles after the state lands
    return screen


def _shown(screen: Screen, kind: type[QWidget]) -> list[QWidget]:
    return [w for w in screen.findChildren(kind) if w.isVisibleTo(screen)]


SCREENS = list(ScreenId)
STATES = list(ScreenState)


# --- every screen, every state ---------------------------------------------------------------


@pytest.mark.parametrize("state", STATES, ids=lambda s: s.name.lower())
@pytest.mark.parametrize("screen_id", SCREENS, ids=lambda s: s.name.lower())
def test_every_screen_builds_every_state(
    window: MainWindow,
    qtbot,
    screen_id: ScreenId,
    state: ScreenState,  # type: ignore[no-untyped-def]
) -> None:
    screen = _open(window, qtbot, screen_id)
    screen.preview_state(state)
    if state is ScreenState.READY:
        qtbot.waitUntil(lambda: screen.state is not ScreenState.LOADING, timeout=5000)
    else:
        assert screen.state is state
    qtbot.wait(100)

    assert clipped_text(window) == []
    if state is ScreenState.LOADING:
        [card] = _shown(screen, ProgressCard)
        texts = [label.text() for label in card.findChildren(QLabel) if label.text().strip()]
        assert texts, "a loading state says what is happening"
    elif state is ScreenState.EMPTY:
        [empty] = _shown(screen, EmptyState)
        actions = [b for b in empty.findChildren(Button) if b.isVisibleTo(screen)]
        assert actions, "an empty state offers the action that fills it"
    elif state is ScreenState.ERROR:
        [banner] = _shown(screen, InlineBanner)
        assert banner.accessibleName()  # what failed
        assert banner.accessibleDescription()  # why, and what to do
        assert [b for b in banner.findChildren(Button) if b.isVisibleTo(screen)]


@pytest.mark.parametrize("screen_id", SCREENS, ids=lambda s: s.name.lower())
def test_loading_can_be_left(window: MainWindow, qtbot, screen_id: ScreenId) -> None:  # type: ignore[no-untyped-def]
    screen = _open(window, qtbot, screen_id)
    screen.preview_state(ScreenState.LOADING)
    qtbot.wait(50)
    [card] = _shown(screen, ProgressCard)
    cancel = next(b for b in card.findChildren(QAbstractButton) if b.text() == "Cancel")
    cancel.click()
    assert screen.state is ScreenState.READY


@pytest.mark.parametrize("screen_id", SCREENS, ids=lambda s: s.name.lower())
def test_the_empty_state_action_leads_somewhere(
    window: MainWindow, qtbot, screen_id: ScreenId
) -> None:  # type: ignore[no-untyped-def]
    screen = _open(window, qtbot, screen_id)
    screen.preview_state(ScreenState.EMPTY)
    qtbot.wait(50)  # a widget added to a shown page is shown on the next event loop pass
    [empty] = _shown(screen, EmptyState)
    primary = next(b for b in empty.findChildren(Button) if b.isVisibleTo(screen))
    primary.setFocus()  # a click takes the focus, as a person's does
    qtbot.wait(20)
    before = (window.current_screen(), QApplication.focusWidget())
    primary.click()
    qtbot.wait(100)
    after = (window.current_screen(), QApplication.focusWidget())
    # Somewhere else, or something started here: never a button that does nothing.
    assert after != before or screen.state is not ScreenState.EMPTY


@pytest.mark.parametrize("screen_id", SCREENS, ids=lambda s: s.name.lower())
def test_try_again_after_an_error_gets_back_to_the_content(
    window: MainWindow, qtbot, screen_id: ScreenId
) -> None:  # type: ignore[no-untyped-def]
    screen = _open(window, qtbot, screen_id)
    screen.preview_state(ScreenState.ERROR)
    qtbot.wait(50)
    [banner] = _shown(screen, InlineBanner)
    again = next(b for b in banner.findChildren(Button) if b.text() == "Try again")
    again.click()
    qtbot.waitUntil(lambda: screen.state in (ScreenState.READY, ScreenState.EMPTY), timeout=5000)


# --- the design's density rules -----------------------------------------------------------------


def _pixels(widget: QWidget) -> float:
    font = widget.font()
    return font.pixelSize() if font.pixelSize() > 0 else font.pointSizeF() * 96 / 72


@pytest.mark.parametrize("screen_id", SCREENS, ids=lambda s: s.name.lower())
def test_the_density_rules_hold(window: MainWindow, qtbot, screen_id: ScreenId) -> None:  # type: ignore[no-untyped-def]
    screen = _open(window, qtbot, screen_id)
    problems: list[str] = []

    margins = screen.layout().contentsMargins()
    sides = (margins.left(), margins.top(), margins.right(), margins.bottom())
    # 24px at the sides; less above and below since the menus moved to the top (2026-11).
    pad, gap = METRIC.screen_padding, SPACE.md
    if sides != (pad, gap, pad, gap):
        problems.append(f"screen padding {sides}")

    for table in _shown(screen, DataTable):
        assert isinstance(table, DataTable)
        if table.model().rowCount() and table.rowHeight(0) != METRIC.table_row:
            problems.append(f"{table.accessibleName()}: rows {table.rowHeight(0)}px")
        if table.horizontalHeader().height() != METRIC.column_header:
            problems.append(
                f"{table.accessibleName()}: header {table.horizontalHeader().height()}px"
            )

    expected = {
        Variant.PRIMARY.value: METRIC.button_primary,
        Variant.SECONDARY.value: METRIC.button_secondary,
    }
    for button in _shown(screen, Button):
        if button.property("size") == "compact":
            want = METRIC.button_compact
        else:
            want = expected.get(str(button.property("variant")), 0)
        if want and button.height() != want:
            problems.append(f"button {button.text()!r}: {button.height()}px, not {want}")

    for widget in [*_shown(screen, QLabel), *_shown(screen, QAbstractButton)]:
        text = widget.text()  # type: ignore[attr-defined]
        if text and _pixels(widget) + 0.01 < TYPE.small.size:
            problems.append(f"{text[:30]!r}: {_pixels(widget):.1f}px text")

    assert problems == []


def test_the_shell_is_built_to_the_design(window: MainWindow) -> None:
    assert window.topbar.height() == METRIC.top_bar
    assert window.status_bar.height() == METRIC.status_bar
    assert window.width() == METRIC.window_min_width  # and everything above holds at it


# --- the table model ---------------------------------------------------------------------------


@dataclass
class _Doc:
    name: str
    pages: int
    ticked: bool = True
    seen: list[bool] = field(default_factory=list)


def _model(warn: bool = False) -> TableModel:
    def tick(row: _Doc, checked: bool) -> None:
        row.ticked = checked
        row.seen.append(checked)

    columns = [
        Column("", lambda r: r.name, check=lambda r: r.ticked, on_check=tick),
        Column("Name", lambda r: r.name),
        Column("Pages", lambda r: r.pages, numeric=True),
    ]
    model = TableModel(columns, warn=(lambda r: r.pages > 10) if warn else None)
    model.set_rows([_Doc("lease.pdf", 14), _Doc("memo.docx", 2), _Doc("عقد.pdf", 3)])
    return model


def test_the_model_is_as_long_and_as_wide_as_its_rows_and_columns(themed: QApplication) -> None:
    model = _model()
    assert (model.rowCount(), model.columnCount()) == (3, 3)
    assert model.headerData(1, Qt.Orientation.Horizontal) == "Name"
    right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    assert (
        model.headerData(2, Qt.Orientation.Horizontal, Qt.ItemDataRole.TextAlignmentRole) == right
    )
    assert model.data(model.index(1, 2)) == "2"
    assert model.data(model.index(1, 2), Qt.ItemDataRole.UserRole) == 2  # the value itself


def test_a_checkbox_column_ticks_through_the_model(themed: QApplication) -> None:
    model = _model()
    box = model.index(0, 0)
    assert model.flags(box) & Qt.ItemFlag.ItemIsUserCheckable
    assert model.data(box, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    assert model.data(box) is None  # drawn as a box; the name is for screen readers

    assert model.toggle(0)
    assert model.row(0).seen == [False]
    assert model.data(box, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    assert not model.flags(model.index(0, 1)) & Qt.ItemFlag.ItemIsUserCheckable


def test_replacing_a_row_keeps_the_selection(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    table = DataTable(_model().columns, label="Docs")
    qtbot.addWidget(table)
    table.set_rows([_Doc("lease.pdf", 14), _Doc("memo.docx", 2)])
    table.select_row(1)
    with qtbot.waitSignal(table.model().dataChanged):
        table.replace_row(1, _Doc("memo v2.docx", 3))
    assert table.selected_row() == 1
    assert table.model().data(table.model().index(1, 1)) == "memo v2.docx"

    table.set_rows([_Doc("only.pdf", 1)])  # a new set of rows starts afresh
    assert table.model().rowCount() == 1


def test_warning_rows_are_the_ones_the_rule_picks(themed: QApplication) -> None:
    model = _model(warn=True)
    assert model.warn is not None
    assert [model.warn(model.row(i)) for i in range(model.rowCount())] == [True, False, False]
