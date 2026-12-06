"""Selected documents export: picked by hand in Documents and Search, written by Export.

The user flow: open Documents or Search, pick documents, move between the two and keep
picking -- one combined selection -- then Export > Selected documents writes exactly
those, and the selection is cleared once it has.
"""

from __future__ import annotations

import csv
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.selection import DocumentSelection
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
    shell.resize(1440, 900)
    shell.show()
    qtbot.waitExposed(shell)
    shell.go(ScreenId.DOCUMENTS)
    qtbot.waitUntil(lambda: bool(shell.documents_screen._shown), timeout=5000)
    return shell


def _tick_in_documents(window: MainWindow, *titles: str) -> None:
    screen = window.documents_screen
    for title in titles:
        row = next(i for i, r in enumerate(screen._shown) if r.title == title)
        assert screen.table.model().toggle(row)


def _search(window: MainWindow, qtbot, query: str) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.SEARCH)
    search = window.search_screen
    search.search_for(query)
    qtbot.waitUntil(lambda: not search.searching and bool(search._results), timeout=5000)


INSURANCE = "Insurance Renewal Schedule 2026.pdf"
RESOLUTION = "Board resolution 2022-14.pdf"
MINUTES = "Board Minutes — 14 May 2026.docx"


# --- the selection -----------------------------------------------------------------------------


def test_the_selection_keeps_order_and_says_when_it_changes(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    selection = DocumentSelection()
    with qtbot.waitSignal(selection.changed):
        selection.add("b", "B.pdf")
    selection.add("a", "A.pdf")
    selection.add("b", "B.pdf")  # already in: no change
    assert selection.items() == [("b", "B.pdf"), ("a", "A.pdf")]
    assert "a" in selection and len(selection) == 2

    selection.set("b", "B.pdf", False)
    assert selection.ids() == ["a"]
    with qtbot.waitSignal(selection.changed):
        selection.clear()
    assert len(selection) == 0


# --- hybrid selection across Documents and Search ------------------------------------------------


def test_picks_from_documents_and_search_make_one_selection(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _tick_in_documents(window, INSURANCE, RESOLUTION)
    documents_bar = window.documents_screen.selection_bar
    assert documents_bar.isVisible()
    assert documents_bar.count.text() == "2 documents selected for export"

    _search(window, qtbot, "indemnity")
    search = window.search_screen
    rows = {row.document_id: row for row in search._rows}
    insurance = next(r.document_id for r in search._results if r.title == INSURANCE)
    minutes = next(r.document_id for r in search._results if r.title == MINUTES)
    assert rows[insurance].select.isChecked()  # picked in Documents, shown picked here
    assert not rows[minutes].select.isChecked()

    rows[minutes].select.click()  # and one more, picked here
    assert search.selection_bar.count.text() == "3 documents selected for export"

    window.go(ScreenId.DOCUMENTS)
    picked = set(window.selection.titles())
    assert picked == {INSURANCE, RESOLUTION, MINUTES}
    assert window.documents_screen.selection_bar.count.text() == "3 documents selected for export"


def test_unticking_anywhere_unticks_everywhere(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _tick_in_documents(window, INSURANCE)
    _search(window, qtbot, "indemnity")
    row = next(r for r in window.search_screen._rows if r.document_id in window.selection)
    row.select.click()  # removed from Search
    assert len(window.selection) == 0
    assert not window.documents_screen.selection_bar.isVisibleTo(window.documents_screen)


def test_a_result_is_picked_from_the_keyboard(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _search(window, qtbot, "indemnity")
    box = window.search_screen._rows[0].select
    assert box is not None and box.accessibleName().startswith("Select ")
    box.setFocus()
    qtbot.keyClick(box, Qt.Key.Key_Space)
    assert box.isChecked() and box.accessibleDescription() == "selected"
    assert len(window.selection) == 1


# --- Export > Selected documents -----------------------------------------------------------------


def test_export_selected_opens_export_on_the_selection(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _tick_in_documents(window, INSURANCE, RESOLUTION)
    window.documents_screen.selection_bar.export_button.click()

    export = window.export_screen
    assert window.current_screen() is export
    assert export.scope.current() == "Selected documents"
    assert export.scope_note.text() == "Only the 2 documents you selected"
    qtbot.waitUntil(
        lambda: export.export_button.text() == "Export 2 documents as CSV", timeout=5000
    )
    assert export.selected_card.isVisibleTo(export)
    assert export.selected_table.model().rowCount() == 2
    preview = export.preview.toPlainText()
    assert INSURANCE in preview and RESOLUTION in preview and MINUTES not in preview


def test_a_document_can_be_dropped_in_export_before_writing(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _tick_in_documents(window, INSURANCE, RESOLUTION)
    window.export_selection()
    export = window.export_screen
    model = export.selected_table.model()
    assert model.toggle(0)  # untick the first

    assert window.selection.titles() == [RESOLUTION]
    qtbot.waitUntil(lambda: export.export_button.text() == "Export 1 document as CSV", timeout=5000)


def test_only_the_selected_are_written_and_the_selection_clears(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _tick_in_documents(window, INSURANCE, RESOLUTION)
    _search(window, qtbot, "indemnity")
    next(
        r for r in window.search_screen._rows if r.document_id not in window.selection
    ).select.click()
    wanted = set(window.selection.ids())
    window.export_selection()
    export = window.export_screen
    qtbot.waitUntil(
        lambda: export.export_button.text() == "Export 3 documents as CSV", timeout=5000
    )

    export.export_button.click()
    qtbot.waitUntil(lambda: bool(export.last_files), timeout=10_000)
    qtbot.waitUntil(lambda: export.state is ScreenState.READY, timeout=5000)

    [path] = export.last_files
    with path.open(encoding="utf-8-sig", newline="") as handle:
        written = {row["id"] for row in csv.DictReader(handle)}
    assert written == wanted
    assert len(window.selection) == 0  # spent
    assert export.scope_note.text().startswith("Select documents in Documents or Search")
    assert not export.export_button.isEnabled()


def test_with_nothing_selected_the_option_says_how_to_select(window: MainWindow) -> None:
    export = window.export_screen
    window.go(ScreenId.EXPORT)
    export.scope.set_current("Selected documents")
    assert export.scope_note.text() == (
        "Select documents in Documents or Search: only those are exported."
    )
    assert not export.export_button.isEnabled()
    assert not export.selected_card.isVisibleTo(export)
