"""Demo mode (OA-33).

Done when: every screen and every state can be shown from demo mode alone. And a
screen must not be able to tell demo services from real ones.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel

from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import HealthState, IngestStatus, PlanItemStatus, SearchMode
from offline_analyzer.interfaces.gui.demo_data import DEMO_FOLDER, DEMO_PASSWORD, demo_services
from offline_analyzer.interfaces.gui.screens.base import Screen, ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import AppServices, from_container
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import DataTable, InlineBanner
from offline_analyzer.services import health_service as names

SCREENS = Path(__file__).parents[2] / "src" / "offline_analyzer" / "interfaces" / "gui" / "screens"


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture(scope="module")
def services() -> AppServices:
    return demo_services(seconds_per_stage=0.01)


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.show()
    qtbot.waitExposed(shell)
    return shell


def _settle(screen: Screen, qtbot) -> None:  # type: ignore[no-untyped-def]
    qtbot.waitUntil(lambda: screen.state is not ScreenState.LOADING, timeout=5000)


def _texts(screen: Screen) -> str:
    return " ".join(
        label.text() for label in screen.findChildren(QLabel) if label.isVisibleTo(screen)
    )


# --- done when: every screen, every state ----------------------------------------


@pytest.mark.parametrize("screen_id", list(ScreenId))
def test_every_state_of_every_screen_from_demo_mode(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
    screen_id: ScreenId,
) -> None:
    window.go(screen_id)
    screen = window.current_screen()
    _settle(screen, qtbot)
    for state in (ScreenState.LOADING, ScreenState.EMPTY, ScreenState.ERROR, ScreenState.READY):
        window._preview(state)
        if state is ScreenState.READY:
            _settle(screen, qtbot)
        assert screen.state is state, f"{screen_id.label} did not reach {state.value}"
        if state is ScreenState.ERROR:
            assert "Traceback" not in _texts(screen)
            assert screen.findChildren(InlineBanner)


def test_the_state_previews_are_demo_only(themed: QApplication, qtbot, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    demo = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(demo)
    assert any(c.group == "Demo" for c in demo.commands())
    real = MainWindow(_real_services(tmp_path))
    qtbot.addWidget(real)
    assert not any(c.group == "Demo" for c in real.commands())


# --- the design's content, through the real services -----------------------------


def test_documents_in_english_and_arabic(services: AppServices) -> None:
    stored = services.documents.list_all()
    languages = {d.language for d in stored}
    assert {"en", "ar"} <= languages
    assert len(stored) == 16  # the design's eight, and the eight their timelines cite


def test_one_scan_read_at_84_percent_with_a_doubted_word(services: AppServices) -> None:
    audit = next(d for d in services.documents.list_all() if "التدقيق" in (d.title or ""))
    page = services.documents.get_page(audit.id, 41)
    assert page is not None and page.ocr_used
    assert page.ocr_confidence == pytest.approx(0.84)
    assert [w.text for w in page.ocr_words if w.confidence < 0.6] == ["إشعارٍ"]


def test_the_signature_letter_needs_review_for_two_doubtful_words(
    services: AppServices,
) -> None:
    letter = next(d for d in services.documents.list_all() if d.id == "demo-authorisation")
    summary = services.documents.get_summary(letter.id)
    assert summary is not None and summary.needs_review
    # "الحطاب." ends a sentence: the full stop is not part of the word in doubt.
    assert [d.text for d in services.review.doubts(letter)] == ["الحطاب", "يحوز"]


def test_search_finds_the_designs_results(services: AppServices) -> None:
    words = services.search.search("indemnity", mode=SearchMode.KEYWORD)
    titles = {r.title for r in words}
    assert "Master Services Agreement — Redline v4.pdf" in titles
    assert services.search.search("indemnity", mode=SearchMode.SEMANTIC)


def test_the_import_run_has_the_protected_file(services: AppServices) -> None:
    report = services.importer.ingest(DEMO_FOLDER)
    by_status = {o.path.name: o.status for o in report.outcomes}
    assert by_status["Board pack — restricted.pdf"] is IngestStatus.NEEDS_PASSWORD
    assert by_status["vendor-list.accdb"] is IngestStatus.SKIPPED
    assert by_status["scan_0041.pdf"] is IngestStatus.FAILED
    assert len(report.outcomes) == 10
    locked = DEMO_FOLDER / "Board pack — restricted.pdf"
    retry = services.importer.retry
    assert retry(locked, password="wrong").status is IngestStatus.NEEDS_PASSWORD
    assert retry(locked, password=DEMO_PASSWORD).status is IngestStatus.PROCESSED


def test_the_organize_plan(services: AppServices) -> None:
    plan = services.organize.plan()
    assert plan.items and all(i.status is PlanItemStatus.READY for i in plan.items)
    contracts = [i for i in plan.items if i.category == "Contracts" and i.destination]
    assert any("Contracts" in str(i.destination) for i in contracts)


def test_entity_timelines_and_the_duplicate(services: AppServices) -> None:
    store = services.entities
    mutawa = next(
        e for e in store.list_entities() if e.canonical_name == "Al-Mutawa Trading Company"
    )
    picture = store.entity_picture(mutawa.id)
    assert picture is not None
    assert [
        entry.state.valid_from.year for entry in picture.timeline if entry.state.valid_from
    ] == [
        2019,
        2022,
        2025,
        2026,
    ]
    assert picture.timeline[1].document_title == "Board resolution 2022-14.pdf"
    assert picture.timeline[1].page == 2
    [duplicate] = store.list_duplicates()
    assert mutawa.id in (duplicate.entity_id, duplicate.other_id)


def test_the_health_warning(services: AppServices) -> None:
    report = services.health.check_all()
    warned = [c for c in report.checks if c.state is HealthState.WARNING]
    assert [c.name for c in warned] == [names.OCR_MODEL]
    assert warned[0].fix


# --- the screens show it ------------------------------------------------------------


@pytest.mark.parametrize(
    ("screen_id", "rows"),
    [(ScreenId.DOCUMENTS, 16), (ScreenId.ORGANIZE, 16), (ScreenId.ENTITIES, 8)],
)
def test_screens_list_the_demo_library(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
    screen_id: ScreenId,
    rows: int,
) -> None:
    window.go(screen_id)
    screen = window.current_screen()
    _settle(screen, qtbot)
    assert screen.state is ScreenState.READY
    table = screen.findChildren(DataTable)[0]
    assert table.model().rowCount() == rows


def test_entities_offer_the_duplicate(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.ENTITIES)
    screen = window.current_screen()
    _settle(screen, qtbot)
    table = screen.findChildren(DataTable)[0]
    names_shown = [table.model().row(i).name for i in range(table.model().rowCount())]
    table.select_row(names_shown.index("Al-Mutawa Trading Company"))
    qtbot.waitUntil(lambda: "This may be the same as" in _texts(screen))
    assert "Al Mutawa Trading Co. W.L.L." in _texts(screen)


def test_search_screen_empty_then_results(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.SEARCH)
    screen = window.search_screen
    assert screen.state is ScreenState.EMPTY  # nothing searched yet
    screen.search_for("indemnity")
    _settle(screen, qtbot)
    assert screen.state is ScreenState.READY
    screen.mode.set_current("Words")
    screen.search_for("zzzz-nothing")
    # With results on screen a new search keeps them (and READY) until it lands.
    qtbot.waitUntil(lambda: not screen.searching, timeout=5000)
    assert screen.state is ScreenState.EMPTY
    assert "Nothing matched" in _texts(screen)


def test_import_screen_shows_the_run(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.IMPORT)
    screen = window.import_screen
    screen.choose()  # the demo's folder picker answers at once
    screen.import_now()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)
    assert screen.state is ScreenState.READY
    table = screen.findChildren(DataTable)[0]
    assert table.model().rowCount() == 10


# --- a screen cannot tell ------------------------------------------------------------


def test_screens_never_mention_demo_mode() -> None:
    for path in SCREENS.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\bdemo", text, re.IGNORECASE), f"{path.name} knows about the demo"


def _real_services(tmp_path: Path) -> AppServices:
    from offline_analyzer.bootstrap import build_container

    settings = Settings(app={"data_dir": tmp_path / "data"}, graph={"enabled": False})
    return from_container(build_container(settings))


def test_demo_and_real_hand_screens_the_same_classes(tmp_path: Path) -> None:
    demo, real = demo_services(seconds_per_stage=0.01), _real_services(tmp_path)
    for field in ("documents", "search", "organize", "export", "entities"):
        assert type(getattr(demo, field)) is type(getattr(real, field)), field


def test_the_same_screens_run_on_the_real_container(
    themed: QApplication,
    qtbot,  # type: ignore[no-untyped-def]
    tmp_path: Path,
) -> None:
    shell = MainWindow(_real_services(tmp_path))
    qtbot.addWidget(shell)
    shell.go(ScreenId.DOCUMENTS)
    screen = shell.current_screen()
    _settle(screen, qtbot)
    # An empty real library: the same screen, landing in EMPTY with the way out.
    assert screen.state is ScreenState.EMPTY
    assert "Nothing imported yet" in _texts(screen)


def test_one_threads_rollback_never_undoes_another_threads_write() -> None:
    """The demo shares one in-memory connection. A failed transaction on one thread
    must not roll back what another thread is in the middle of writing."""
    import sqlite3
    import threading

    from offline_analyzer.interfaces.gui.demo_data import MemoryDatabase

    database = MemoryDatabase()
    connection = database.connection
    connection.execute("CREATE TABLE notes (text TEXT)")
    writing, failed = threading.Event(), threading.Event()

    def write() -> None:
        with connection:
            connection.execute("INSERT INTO notes VALUES ('kept')")
            writing.set()
            failed.wait(1)  # still inside the transaction while the other one fails

    def fail() -> None:
        writing.wait(1)
        try:
            with connection:
                connection.execute("SELECT * FROM no_such_table")
        except sqlite3.OperationalError:
            pass
        failed.set()

    threads = [threading.Thread(target=write), threading.Thread(target=fail)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert [row[0] for row in connection.execute("SELECT text FROM notes")] == ["kept"]
