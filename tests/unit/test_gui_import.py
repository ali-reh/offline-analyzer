"""The Import screen (OA-36), on the demo's import run through the real JobRunner.

Done when: importing fills the table live, one failure never stops the run, and
Cancel stops after the current file. Along the way: folder choice and options, the
password prompt with retry, skip and cancel, and skipped files that say why.

The demo run is the design's ten files: six that import, a duplicate and an Access
database skipped up front, a protected PDF and a damaged scan.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLineEdit

from offline_analyzer.core.models import IngestStatus
from offline_analyzer.interfaces.gui.demo_data import DEMO_FOLDER, DEMO_PASSWORD, demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.import_screen import ImportRow, ImportScreen
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme

LOCKED = "Board pack — restricted.pdf"
DAMAGED = "scan_0041.pdf"


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


def _window(qtbot, pace: float) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=pace))
    qtbot.addWidget(shell)
    shell.show()
    qtbot.waitExposed(shell)
    shell.go(ScreenId.IMPORT)
    return shell


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    return _window(qtbot, 0.01)


def _row(screen: ImportScreen, name: str) -> ImportRow:
    return next(row for row in screen.rows() if row.name == name)


def _statuses(screen: ImportScreen) -> dict[str, IngestStatus]:
    return {row.name: row.outcome.status for row in screen.rows()}


def _import(screen: ImportScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen.choose()  # the demo's folder picker answers at once
    screen.import_now()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)


def _select(screen: ImportScreen, name: str) -> None:
    screen.table.select_row(next(i for i, r in enumerate(screen.rows()) if r.name == name))


# --- folder choice and options -------------------------------------------------------


def test_a_folder_is_chosen_before_import(window: MainWindow) -> None:
    screen = window.import_screen
    # The demo's last run is on show until this one starts.
    assert screen.state is ScreenState.READY and "6 imported" in screen.summary.text()
    options = screen.options
    assert not options.start.isEnabled()
    assert options.start.toolTip() == "Choose a folder or files first."

    screen.choose()
    assert options.folder.text() == str(DEMO_FOLDER)
    assert options.start.isEnabled()
    assert not screen.running  # choosing does not start anything


def test_the_options_reach_the_importer(
    window: MainWindow,
    qtbot,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    importer = window.services.importer
    asked: dict[str, Any] = {}
    real = importer.ingest

    def recording(folder: Path, **options: Any) -> Any:
        asked.update(options)
        return real(folder, **options)

    monkeypatch.setattr(importer, "ingest", recording)
    screen = window.import_screen
    screen.choose()
    screen.options.subfolders.set_current("This folder only")
    assert not screen.options.findChildren(QLineEdit)  # no password up front
    screen.import_now()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)

    assert asked["subfolders"] is False and asked["password"] is None
    # A protected PDF asks for its own password once the import is done.
    assert _statuses(screen)[LOCKED] is IngestStatus.NEEDS_PASSWORD


# --- done when: importing fills the table live ------------------------------------------


def test_the_table_fills_while_the_import_runs(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, 0.05)
    screen = window.import_screen
    screen.choose()
    screen.import_now()

    # Every file is listed as soon as the folder has been looked through...
    qtbot.waitUntil(lambda: len(screen.rows()) == 10, timeout=5000)
    assert screen.running
    assert screen.progress.isVisible()
    assert IngestStatus.QUEUED in _statuses(screen).values()
    # ...then each one is read and settles, while the rest are still going.
    qtbot.waitUntil(
        lambda: IngestStatus.PROCESSED in _statuses(screen).values() and screen.running,
        timeout=5000,
    )
    assert screen.table.model().rowCount() == 10

    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)
    assert not screen.progress.isVisible()
    assert screen.summary.text() == (
        "10 files · 6 imported · 2 skipped · 1 needs a password · 1 failed"
    )


def test_a_row_says_how_its_file_is_doing(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Pages, OCR language and confidence, the status pill, and the result."""
    screen = window.import_screen
    _import(screen, qtbot)
    audit = _row(screen, "تقرير التدقيق الداخلي ٢٠٢٥ (نسخة ممسوحة).pdf")
    assert (audit.pages, audit.ocr, audit.status.label, audit.result) == (
        96,
        "Arabic · 84%",
        "Analyzed",
        "Read 96 pages",
    )
    letter = _row(screen, "خطاب تفويض بالتوقيع (صورة ممسوحة).jpg")
    assert (letter.ocr, letter.status.label, letter.result) == (
        "Arabic · 61%",
        "Needs review",
        "Low OCR confidence — check the text",
    )
    assert _row(screen, "Master Services Agreement — Redline v4.pdf").ocr == "Not needed"
    assert _row(screen, DAMAGED).pages == "—"


# --- done when: one failure never stops the run -------------------------------------------


def test_one_failure_never_stops_the_run(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.import_screen
    _import(screen, qtbot)
    statuses = _statuses(screen)
    names = [row.name for row in screen.rows()]

    assert statuses[DAMAGED] is IngestStatus.FAILED
    assert _row(screen, DAMAGED).result == "The file is damaged and cannot be opened"
    assert statuses[LOCKED] is IngestStatus.NEEDS_PASSWORD
    # The files after the protected one were read all the same.
    after = names[names.index(LOCKED) + 1 :]
    assert any(statuses[name] is IngestStatus.PROCESSED for name in after)


def test_skipped_files_say_why(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.import_screen
    _import(screen, qtbot)
    assert _row(screen, "vendor-list.accdb").result == "Unsupported file type (.accdb)"
    duplicate = _row(screen, "Insurance Renewal Schedule 2026 (copy).pdf")
    assert duplicate.result == "Already imported as Insurance Renewal Schedule 2026.pdf"
    assert duplicate.status.label == "Skipped"


# --- done when: Cancel stops after the current file ----------------------------------------


def test_cancel_stops_after_the_files_being_read(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, 0.2)
    screen = window.import_screen
    screen.choose()
    screen.import_now()
    qtbot.waitUntil(lambda: IngestStatus.IMPORTING in _statuses(screen).values(), timeout=5000)

    screen.progress.cancel_requested.emit()
    assert "Stopping after the files being read" in screen.progress._detail.text()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)

    statuses = list(_statuses(screen).values())
    assert IngestStatus.CANCELLED in statuses  # the files not reached
    assert statuses.count(IngestStatus.PROCESSED) < 6
    assert screen.summary.text().startswith("Import cancelled. 10 files")
    cancelled = next(r for r in screen.rows() if r.outcome.status is IngestStatus.CANCELLED)
    assert cancelled.result == "Cancelled: importing again picks it up"


# --- a protected PDF: password, retry, skip and cancel ------------------------------------


def test_the_password_prompt_retries_until_the_file_opens(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.import_screen
    _import(screen, qtbot)
    _select(screen, LOCKED)
    assert screen.password_button.isVisibleTo(screen)
    screen.password_button.click()

    panel = screen.password_panel
    assert panel.isVisibleTo(screen)
    assert panel.question.text().startswith(f"The file “{LOCKED}” is protected.")
    assert window.focusWidget() is panel.field

    panel.field.setText("wrong")
    panel.unlock.click()
    qtbot.waitUntil(lambda: "did not open it" in panel.hint.text(), timeout=5000)
    assert panel.hint.property("tone") == "danger"
    assert _statuses(screen)[LOCKED] is IngestStatus.NEEDS_PASSWORD  # retry is still open

    panel.field.setText(DEMO_PASSWORD)
    qtbot.keyClick(panel.field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: _statuses(screen)[LOCKED] is IngestStatus.PROCESSED, timeout=5000)
    assert not panel.isVisibleTo(screen)
    assert "7 imported" in screen.summary.text()


def test_skip_leaves_the_file_out_and_says_so(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.import_screen
    _import(screen, qtbot)
    _select(screen, LOCKED)
    screen.password_button.click()
    screen.password_panel.skip.click()

    assert _statuses(screen)[LOCKED] is IngestStatus.SKIPPED
    assert _row(screen, LOCKED).result == (
        "Left out without its password; the next import asks again"
    )
    assert not screen.password_panel.isVisibleTo(screen)
    assert "3 skipped" in screen.summary.text()


def test_cancel_closes_the_question_and_changes_nothing(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.import_screen
    _import(screen, qtbot)
    _select(screen, LOCKED)
    screen.password_button.click()
    screen.password_panel.cancel.click()
    assert not screen.password_panel.isVisibleTo(screen)

    screen.password_button.click()
    qtbot.keyClick(screen.password_panel.field, Qt.Key.Key_Escape)
    assert not screen.password_panel.isVisibleTo(screen)
    assert _statuses(screen)[LOCKED] is IngestStatus.NEEDS_PASSWORD


def test_a_failed_file_can_be_tried_again(
    window: MainWindow,
    qtbot,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    screen = window.import_screen
    _import(screen, qtbot)
    _select(screen, DAMAGED)
    assert screen.retry_button.isVisibleTo(screen)
    assert not screen.password_button.isVisibleTo(screen)
    importer = window.services.importer
    real = importer.retry
    tried: list[str] = []

    def recording(path: Path, **options: Any) -> Any:
        tried.append(path.name)
        return real(path, **options)

    monkeypatch.setattr(importer, "retry", recording)
    screen.retry_button.click()
    qtbot.waitUntil(lambda: bool(tried) and screen.retry_button.isEnabled(), timeout=5000)
    assert tried == [DAMAGED]
    assert _statuses(screen)[DAMAGED] is IngestStatus.FAILED  # still damaged, and says so


def test_nothing_can_be_retried_while_the_import_runs(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, 0.2)
    screen = window.import_screen
    screen.choose()
    screen.import_now()
    qtbot.waitUntil(lambda: len(screen.rows()) == 10, timeout=5000)
    assert not screen.options.start.isEnabled()
    assert not screen.options.choose.isEnabled()
    screen.progress.cancel_requested.emit()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)
    assert screen.options.start.isEnabled()


# --- the fixtures, through the real import service ------------------------------------------


def _real_window(
    qtbot,  # type: ignore[no-untyped-def]
    tmp_path: Path,
    fixtures_dir: Path,
    files: list[str] | None = None,
) -> tuple[MainWindow, Path]:
    """The window over the real import service and a copy of the fixtures; only the
    vision model is stood in for. `files` are what Choose files answers with."""
    import shutil
    from dataclasses import replace

    from offline_analyzer.bootstrap import build_container, build_extractor_registry
    from offline_analyzer.config.settings import Settings
    from offline_analyzer.ingestion.extractors.pdf import PdfExtractor
    from offline_analyzer.interfaces.gui.services import from_container
    from offline_analyzer.llm.factory import estimate_tokens
    from offline_analyzer.services.ingest_service import IngestService
    from offline_analyzer.storage.sqlite.repositories import SqliteJobRepository
    from tests.fakes import FakeOcr

    folder = tmp_path / "documents"
    shutil.copytree(fixtures_dir, folder)
    settings = Settings(app={"data_dir": tmp_path / "data"}, graph={"enabled": False})
    container = build_container(settings)
    ocr = FakeOcr("text read from the image", confidence=0.83)
    importer = IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, ocr),
        documents=container.documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
        unlocked_extractor=lambda password: PdfExtractor(ocr_engine=ocr, password=password),
    )
    services = replace(
        from_container(container),
        importer=importer,
        choose_folder=lambda _parent: folder,
        choose_files=lambda _parent: [folder / name for name in files or []],
    )
    shell = MainWindow(services)
    qtbot.addWidget(shell)
    shell.go(ScreenId.IMPORT)
    return shell, folder


def test_importing_the_fixtures_fills_the_table_live(
    themed: QApplication,
    qtbot,  # type: ignore[no-untyped-def]
    tmp_path: Path,
    fixtures_dir: Path,
) -> None:
    shell, folder = _real_window(qtbot, tmp_path, fixtures_dir)
    screen = shell.import_screen
    # What arrived, and whether the run was still going when it did.
    arrivals: list[tuple[bool, IngestStatus]] = []
    shell._files.forward.connect(
        lambda outcome: arrivals.append((screen.running, outcome.status)),
        Qt.ConnectionType.QueuedConnection,
    )

    _import(screen, qtbot)

    # Every file a person would see there; a dot-file like .gitkeep is not one.
    files = sorted(p.name for p in folder.iterdir() if not p.name.startswith("."))
    assert sorted(row.name for row in screen.rows()) == files
    # Live: files settled into the table while the run was still going.
    assert (True, IngestStatus.PROCESSED) in arrivals
    assert (True, IngestStatus.IMPORTING) in arrivals
    statuses = _statuses(screen)
    # The two protected PDFs, each with a password of its own.
    assert statuses.pop("protected.pdf") is IngestStatus.NEEDS_PASSWORD
    assert statuses.pop("protected2.pdf") is IngestStatus.NEEDS_PASSWORD
    assert statuses.pop("protected3.pdf") is IngestStatus.NEEDS_PASSWORD
    assert set(statuses.values()) == {IngestStatus.PROCESSED}
    panel = screen.password_panel

    _select(screen, "protected.pdf")
    screen.password_button.click()
    panel.field.setText("letmein")
    panel.unlock.click()
    qtbot.waitUntil(
        lambda: _statuses(screen)["protected.pdf"] is IngestStatus.PROCESSED, timeout=10_000
    )

    # The first one's password does not open the second: it says so, and asks again.
    _select(screen, "protected2.pdf")
    screen.password_button.click()
    panel.field.setText("letmein")
    panel.unlock.click()
    qtbot.waitUntil(lambda: "did not open it" in panel.hint.text(), timeout=10_000)
    panel.field.setText("letmein1")
    panel.unlock.click()
    qtbot.waitUntil(
        lambda: _statuses(screen)["protected2.pdf"] is IngestStatus.PROCESSED, timeout=10_000
    )


# --- files picked by hand ----------------------------------------------------------------------


def test_files_can_be_picked_instead_of_a_folder(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.import_screen
    options = screen.options
    screen.choose_files()

    assert options.folder.text().startswith("3 files: Master Services Agreement")
    assert not options.subfolders.isEnabled()  # a folder's question
    assert options.subfolders.toolTip() == "Only for a folder."
    screen.import_now()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)

    assert _statuses(screen) == {
        "Master Services Agreement — Redline v4.pdf": IngestStatus.PROCESSED,
        LOCKED: IngestStatus.NEEDS_PASSWORD,
        "خطاب تفويض بالتوقيع (صورة ممسوحة).jpg": IngestStatus.PROCESSED,
    }
    assert screen.summary.text() == "3 files · 2 imported · 1 needs a password"

    screen.choose()  # back to a folder: its question comes back
    assert options.subfolders.isEnabled()


def test_picked_files_through_the_real_import(
    themed: QApplication,
    qtbot,  # type: ignore[no-untyped-def]
    tmp_path: Path,
    fixtures_dir: Path,
) -> None:
    picked = ["lease.txt", "sample.pdf", "vendor-list.accdb"]
    shell, folder = _real_window(qtbot, tmp_path, fixtures_dir, files=picked)
    (folder / "vendor-list.accdb").write_bytes(b"not a document")
    screen = shell.import_screen

    screen.choose_files()
    screen.import_now()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)

    assert [row.name for row in screen.rows()] == picked  # only those, in that order
    assert _statuses(screen) == {
        "lease.txt": IngestStatus.PROCESSED,
        "sample.pdf": IngestStatus.PROCESSED,
        "vendor-list.accdb": IngestStatus.SKIPPED,
    }
    assert _row(screen, "vendor-list.accdb").result == "Unsupported file type (.accdb)"


def test_the_file_picker_offers_the_types_an_import_reads(
    themed: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    from offline_analyzer.interfaces.gui.services import files_picker

    asked: list[str] = []

    def dialog(parent: object, caption: str, folder: str, filters: str) -> tuple[list[str], str]:
        asked.append(filters)
        return ["C:/in/a.pdf", "C:/in/b.docx"], ""

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", dialog)
    chosen = files_picker([".pdf", ".docx", ".jpg"])(None)  # type: ignore[arg-type]

    assert chosen == [Path("C:/in/a.pdf"), Path("C:/in/b.docx")]
    # The documents first; everything else is still one choice away, and says why
    # when it is not imported.
    assert asked == ["Documents (*.pdf *.docx *.jpg);;All files (*)"]


def test_a_long_read_says_how_long_and_why(window: MainWindow) -> None:
    import time

    from offline_analyzer.core.models import FileOutcome
    from offline_analyzer.interfaces.gui.screens.import_screen import ImportRequest

    screen = window.import_screen
    scan = DEMO_FOLDER / "scan.jpg"
    screen.begin(ImportRequest(folder=DEMO_FOLDER))
    screen.show_file(FileOutcome(path=scan, status=IngestStatus.QUEUED))
    screen.show_file(FileOutcome(path=scan, status=IngestStatus.IMPORTING))
    detail = screen.progress._detail

    assert detail.text() == "Reading scan.jpg · 0 of 1 done"  # a moment in: just the name
    screen._reading[scan] = ("scan.jpg", time.monotonic() - 75)  # as if 75 s had passed
    screen._clock.timeout.emit()  # the once-a-second tick
    assert detail.text().startswith("Reading scan.jpg (1 min 15 s) · 0 of 1 done.")
    assert "read by the local vision model" in detail.text()
