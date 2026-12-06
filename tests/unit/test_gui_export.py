"""The Export screen (OA-39), on the demo library: it writes into the demo's sandbox.

Done when: the preview matches the written file, and CSV opens in Excel with Arabic
intact -- which is UTF-8 with a byte-order mark: without it Excel reads the file in
the system codepage and Arabic turns to mojibake.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from offline_analyzer.core.models import ExportFormat
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.export import ExportScreen
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme

ARABIC = "عقد إيجار المستودع"  # from the demo's Arabic lease


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture
def screen(themed: QApplication, qtbot) -> ExportScreen:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.show()
    qtbot.waitExposed(shell)
    shell.go(ScreenId.EXPORT)
    export = shell.export_screen
    qtbot.waitUntil(lambda: bool(export.preview.toPlainText()), timeout=5000)
    export.shell = shell  # type: ignore[attr-defined]
    return export


def _previewed(screen: ExportScreen, qtbot) -> str:  # type: ignore[no-untyped-def]
    # The newest preview, not the one before it still on show.
    qtbot.waitUntil(lambda: screen.shown_ticket == screen._ticket, timeout=5000)
    return screen.preview.toPlainText()


def _export(screen: ExportScreen, qtbot) -> list[Path]:  # type: ignore[no-untyped-def]
    screen.written.setText("")
    screen.export_button.click()
    qtbot.waitUntil(lambda: bool(screen.written.text()), timeout=10_000)
    qtbot.waitUntil(lambda: screen.state is ScreenState.READY, timeout=5000)
    return screen.last_files


# --- the choices ----------------------------------------------------------------------------


def test_the_scope_the_formats_and_the_button(screen: ExportScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    assert screen.cards[ExportFormat.CSV].property("selected") is True
    assert screen.export_button.text() == "Export 16 documents as CSV"

    screen.cards[ExportFormat.JSONL].setFocus()
    qtbot.keyClick(screen.cards[ExportFormat.JSONL], Qt.Key.Key_Space)
    assert screen.cards[ExportFormat.JSONL].property("selected") is True
    assert screen.cards[ExportFormat.CSV].property("selected") is False

    screen.scope.set_current("One category")
    screen.category.setCurrentText("Contracts")
    qtbot.waitUntil(lambda: "4 documents as JSONL" in screen.export_button.text(), timeout=5000)

    screen.scope.set_current("Search results")  # nothing searched yet
    assert not screen.export_button.isEnabled()
    assert screen.scope_note.text().startswith("Search first")


def test_leaving_the_text_out_leaves_it_out_of_the_preview(screen: ExportScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen.choose_format(ExportFormat.JSONL)
    with_text = _previewed(screen, qtbot)
    screen.text_option.set_current("Without full text")
    without = _previewed(screen, qtbot)
    assert len(without) < len(with_text)


# --- done when: the preview matches the written file ---------------------------------------------


@pytest.mark.parametrize("fmt", [ExportFormat.CSV, ExportFormat.JSONL, ExportFormat.TXT])
def test_the_preview_is_the_written_file(screen: ExportScreen, qtbot, fmt: ExportFormat) -> None:  # type: ignore[no-untyped-def]
    screen.choose_format(fmt)
    preview = _previewed(screen, qtbot)
    files = _export(screen, qtbot)
    written = "".join(path.read_text(encoding="utf-8-sig") for path in sorted(files))
    if fmt is ExportFormat.TXT:
        # One file per document: every one of them is in the preview, word for word.
        for path in files:
            assert path.read_text(encoding="utf-8").strip() in preview
    else:
        assert written == preview
    assert ARABIC in preview


# --- done when: CSV opens in Excel with Arabic intact ---------------------------------------------


def test_the_csv_is_what_excel_reads_as_utf8(screen: ExportScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    [path] = _export(screen, qtbot)
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # the byte-order mark Excel looks for
    assert ARABIC in raw.decode("utf-8-sig")
    assert path.suffix == ".csv"


def test_sqlite_writes_a_database(screen: ExportScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen.choose_format(ExportFormat.SQLITE)
    _previewed(screen, qtbot)
    [path] = _export(screen, qtbot)
    with sqlite3.connect(path) as database:
        [count] = database.execute("SELECT COUNT(*) FROM documents").fetchone()
    assert count == 16


# --- from Search --------------------------------------------------------------------------------


def test_search_results_export_only_those(screen: ExportScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    shell = screen.shell  # type: ignore[attr-defined]
    search = shell.search_screen
    shell.go(ScreenId.SEARCH)
    search.search_for("indemnity")
    qtbot.waitUntil(lambda: not search.searching and bool(search._results), timeout=5000)
    search._export.click()

    ids = list(dict.fromkeys(r.document_id for r in search._results))
    qtbot.waitUntil(lambda: screen._count == len(ids), timeout=5000)
    assert screen.export_button.text() == f"Export {len(ids)} documents as CSV"
