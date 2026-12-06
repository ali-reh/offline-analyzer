"""The Organize screen (OA-38), on the demo library -- whose files are real, in a
sandbox of its own, so Apply and Undo are checked on the disk.

Done when: nothing changes on disk before Apply and the screen says so; Undo restores
every file. Along the way: the plan table with per-row ticks and category editing,
Copy or Move with Move clearly marked, and low-confidence rows standing out.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.organize import OrganizeScreen
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.show()
    qtbot.waitExposed(shell)
    shell.go(ScreenId.ORGANIZE)
    qtbot.waitUntil(lambda: shell.current_screen().state is ScreenState.READY, timeout=5000)
    return shell


def _screen(window: MainWindow) -> OrganizeScreen:
    screen = window.current_screen()
    assert isinstance(screen, OrganizeScreen)
    return screen


def _disk(window: MainWindow) -> dict[Path, int]:
    """Every file in the demo's sandbox, and when it last changed."""
    root = window.services.organize.base.parent
    return {path: path.stat().st_mtime_ns for path in root.rglob("*") if path.is_file()}


def _settled(screen: OrganizeScreen, qtbot, action) -> None:  # type: ignore[no-untyped-def]
    """Do `action` (Apply, Undo) and wait for the new plan it leads to."""
    plan = screen._plan
    action()
    qtbot.waitUntil(
        lambda: screen._plan is not plan and screen.state is not ScreenState.LOADING,
        timeout=10_000,
    )


# --- the plan -------------------------------------------------------------------------------


def test_the_plan_lists_every_file_least_sure_first(window: MainWindow) -> None:
    screen = _screen(window)
    rows = screen._rows
    assert len(rows) == 16 and all(row.include for row in rows)
    scored = [row.item.confidence for row in rows if row.item.confidence is not None]
    assert scored == sorted(scored) and rows[0].item.confidence == scored[0]
    # Guesses stand out: tinted, first, and counted above the table.
    assert screen._unsure(rows[0].item)
    assert screen.table.model().warn is not None and screen.table.model().warn(rows[0])
    assert "a guess: tinted, and listed first" in screen.notice.text()
    assert screen._folder(rows[0].item).startswith(rows[0].item.category or "")


# --- done when: nothing changes on disk before Apply, and the screen says so --------------


def test_nothing_changes_on_disk_before_apply(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _screen(window)
    before = _disk(window)
    assert screen.notice.text().startswith(
        "This is a plan. Nothing on disk has changed, and nothing will until you Apply."
    )

    screen.table.model().toggle(0)  # untick one
    screen.table.select_row(1)
    screen.category.setCurrentText("Contracts")
    screen._recategorize()  # file another elsewhere
    screen.mode.set_current("Move")
    screen.apply_button.click()  # asks first: still nothing
    assert screen.confirm_row.isVisibleTo(screen)
    screen.cancel_button.click()

    assert _disk(window) == before
    assert "Nothing on disk has changed" in screen.notice.text()


# --- ticks, categories, Copy or Move ----------------------------------------------------------


def test_only_the_ticked_rows_are_applied(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _screen(window)
    left_out = [screen._rows[0].item, screen._rows[1].item]
    screen.table.model().toggle(0)
    screen.table.model().toggle(1)
    assert screen.apply_button.text() == "Copy 14 files"
    assert "14 of 16 ticked" in screen.notice.text()

    _settled(screen, qtbot, screen.apply_button.click)

    assert screen.last_run.text().startswith("Copied 14 files into ")
    for item in left_out:
        assert item.destination is not None and not item.destination.exists()
        assert item.source.exists()


def test_a_changed_category_is_where_the_file_goes(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _screen(window)
    screen.table.select_row(0)
    row = screen._rows[0]
    screen.category.setCurrentText("Contracts")
    assert screen.category.lineEdit() is not None
    screen.category.lineEdit().returnPressed.emit()  # type: ignore[union-attr]

    assert screen._rows[0].item.category == "Contracts"
    assert screen._folder(screen._rows[0].item).startswith("Contracts")
    for other in range(1, len(screen._rows)):
        screen.table.model().toggle(other)  # this one alone
    _settled(screen, qtbot, screen.apply_button.click)

    document = window.services.documents.get(row.item.document_id)
    assert document is not None and document.category == "Contracts"  # the library agrees
    organized = window.services.organize.base
    assert any(p.name == row.item.source.name for p in (organized / "Contracts").rglob("*"))


def test_move_is_marked_and_asks_first(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _screen(window)
    assert screen.mode_note.text() == "Copy leaves every original where it is."
    assert not screen.move_icon.isVisibleTo(screen)

    screen.mode.set_current("Move")
    assert screen.move_icon.isVisibleTo(screen)
    assert screen.mode_note.property("tone") == "warning"
    assert "takes each file out of the folder it is in now" in screen.mode_note.text()
    assert screen.apply_button.text() == "Move 16 files"

    screen.apply_button.click()
    assert screen.confirm_text.text().startswith("Move 16 files out of their folders into ")
    assert window.focusWidget() is screen.confirm_button


# --- done when: Undo restores every file --------------------------------------------------------


def test_undo_restores_every_moved_file(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _screen(window)
    before = set(_disk(window))
    sources = [row.item.source for row in screen._rows]
    screen.mode.set_current("Move")
    screen.apply_button.click()
    _settled(screen, qtbot, screen.confirm_button.click)
    assert screen.last_run.text().startswith("Moved 16 files into ")
    assert not any(source.exists() for source in sources)
    assert screen.undo_button.isEnabled()

    _settled(screen, qtbot, screen.undo_button.click)

    assert screen.last_run.text() == "Put back 16 files from the last run."
    assert set(_disk(window)) == before  # every file where it was, nothing left behind
    document = window.services.documents.get(screen._rows[0].item.document_id)
    assert document is not None and document.path in sources  # the library followed


def test_undo_takes_back_copies(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _screen(window)
    before = set(_disk(window))
    _settled(screen, qtbot, screen.apply_button.click)
    assert len(set(_disk(window)) - before) == 16

    _settled(screen, qtbot, screen.undo_button.click)
    assert set(_disk(window)) == before


# --- the checkbox itself ------------------------------------------------------------------


def test_a_click_or_space_ticks_a_row(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _screen(window)
    table = screen.table
    cell = table.visualRect(table.model().index(0, 0)).center()
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=cell)
    assert not screen._rows[0].include
    table.setCurrentIndex(table.model().index(0, 2))
    qtbot.keyClick(table, Qt.Key.Key_Space)
    assert screen._rows[0].include
    assert table.model().index(0, 0).data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked


# --- Done: final, and no Undo after it ------------------------------------------------------


def test_done_asks_then_makes_the_run_final(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _screen(window)
    assert not screen.done_button.isEnabled()  # nothing to finalize yet
    _settled(screen, qtbot, screen.apply_button.click)
    copies = set(_disk(window))
    assert screen.done_button.isEnabled() and screen.undo_button.isEnabled()

    screen.done_button.click()
    assert screen.finish_row.isVisibleTo(screen)
    assert "Undo last run will no longer be available" in screen.finish_text.text()
    assert "cannot be reversed" in screen.finish_text.text()
    screen.keep_cancel.click()
    assert not screen.finish_row.isVisibleTo(screen) and screen.undo_button.isEnabled()

    screen.done_button.click()
    _settled(screen, qtbot, screen.keep_button.click)
    assert screen.last_run.text().startswith("Finalized: 16 files stay where they are.")
    assert not screen.undo_button.isEnabled() and not screen.done_button.isEnabled()
    assert not window.services.organize.can_undo()
    assert window.services.organize.undo_last().run_id is None  # nothing left to take back
    assert set(_disk(window)) == copies


def test_undo_closes_the_finalize_question(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _screen(window)
    _settled(screen, qtbot, screen.apply_button.click)
    screen.done_button.click()
    assert screen.finish_row.isVisibleTo(screen)
    _settled(screen, qtbot, screen.undo_button.click)
    assert not screen.finish_row.isVisibleTo(screen)
