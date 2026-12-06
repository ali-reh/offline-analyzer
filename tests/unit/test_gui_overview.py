"""The Overview screen (OA-37), on the demo library.

Done when: every card leads somewhere, and the health warnings match the Settings
screen and the rail badge. Along the way: counts by category, items needing review,
the last import, health with a link to the fix, recent documents, quick actions, and
the empty state pointing at Import.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton

from offline_analyzer.core.models import HealthReport, HealthState
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import LinkButton, Status

LETTER = "خطاب تفويض بالتوقيع (صورة ممسوحة).jpg"  # the demo's one document needing review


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
    # The app opens on the chat now; the overview is Documents → Library overview.
    shell.run_command("overview")
    overview = shell.overview_screen
    qtbot.waitUntil(lambda: overview.state is ScreenState.READY, timeout=5000)
    qtbot.waitUntil(lambda: bool(overview.health_count.text()), timeout=5000)
    return shell


def _link(card: object, text: str) -> LinkButton:
    return next(b for b in card.findChildren(LinkButton) if b.text() == text)  # type: ignore[attr-defined]


def _button(window: MainWindow, text: str) -> QPushButton:
    return next(b for b in window.overview_screen.findChildren(QPushButton) if b.text() == text)


def _documents_open_at(window: MainWindow, qtbot, title: str) -> None:  # type: ignore[no-untyped-def]
    documents = window.documents_screen
    assert window.current_screen() is documents
    qtbot.waitUntil(lambda: documents.title.text() == title, timeout=5000)


# --- the cards, and where each leads ------------------------------------------------------


def test_needs_review_lists_the_document_and_opens_it(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    card = window.overview_screen.review
    assert [row.title for row in card._rows] == [LETTER]  # type: ignore[attr-defined]
    assert window.overview_screen.review_count.text() == "1 document"
    card.table.clicked.emit(card.table.model().index(0, 0))
    _documents_open_at(window, qtbot, LETTER)


def test_review_all_shows_only_the_documents_needing_review(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _link(window.overview_screen.review, "Review all").click()
    documents = window.documents_screen
    qtbot.waitUntil(lambda: bool(documents._shown), timeout=5000)
    assert documents.status_filter.selected() == ["Needs review"]
    assert {row.status for row in documents._shown} == {Status.NEEDS_REVIEW}


def test_a_category_shows_that_category_in_documents(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    card = window.overview_screen.categories
    rows = card._rows
    counts = dict(rows)  # type: ignore[arg-type]
    assert sum(counts.values()) == 16
    index = next(i for i, (name, _) in enumerate(rows) if name == "Contracts")  # type: ignore[misc]
    card.table.clicked.emit(card.table.model().index(index, 0))

    documents = window.documents_screen
    qtbot.waitUntil(lambda: bool(documents._shown), timeout=5000)
    assert documents.category_filter.selected() == ["Contracts"]
    assert {row.category for row in documents._shown} == {"Contracts"}
    assert len(documents._shown) == counts["Contracts"]


def test_recent_documents_open_and_all_documents_clears_the_filters(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    card = window.overview_screen.recent
    newest = card._rows[0]
    card.table.clicked.emit(card.table.model().index(0, 0))
    _documents_open_at(window, qtbot, newest.title)  # type: ignore[attr-defined]

    window.show_documents(None, Status.NEEDS_REVIEW)
    window.go(ScreenId.OVERVIEW)
    _link(card, "All documents").click()
    documents = window.documents_screen
    assert not any(chip.selected() for chip in documents._chips)
    assert len(documents._shown) == len(documents._rows)


def test_the_last_import_and_where_it_leads(window: MainWindow) -> None:
    overview = window.overview_screen
    assert overview.import_when.text() == "14 Sep 2026, 09:30"
    assert overview.import_counts.text() == (
        "10 files · 6 imported · 2 skipped · 1 needs a password · 1 failed"
    )
    _link(overview.last_import, "Import").click()
    assert window.current_screen().screen_id is ScreenId.IMPORT


def test_an_import_updates_the_last_import(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.import_screen
    window.go(ScreenId.IMPORT)
    screen.choose_files()
    screen.import_now()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)
    overview = window.overview_screen
    qtbot.waitUntil(lambda: overview.import_counts.text().startswith("3 files"), timeout=5000)
    assert overview.import_source.text() == "3 files picked"


def test_quick_actions(window: MainWindow) -> None:
    _button(window, "Search").click()
    assert window.current_screen().screen_id is ScreenId.SEARCH
    window.go(ScreenId.OVERVIEW)
    _button(window, "Import documents").click()
    assert window.current_screen().screen_id is ScreenId.IMPORT


# --- done when: health matches Settings and the rail badge -----------------------------------


def _overview_problems(window: MainWindow) -> list[str]:
    names = []
    for link in window.overview_screen.health.findChildren(LinkButton):
        if link.text() == "How to fix" and link.isVisible():
            names.append(link.accessibleName().removeprefix("How to fix: "))
    return names


def _settings_problems(window: MainWindow) -> list[str]:
    return [c.name for c in window.settings_screen._checks if c.state is not HealthState.WORKING]


def _badge(window: MainWindow) -> int:
    count = window.topbar.health_count.text()
    return int(count) if count else 0


def test_health_matches_settings_and_the_rail_badge(window: MainWindow) -> None:
    problems = _overview_problems(window)
    assert problems == ["OCR"]  # the demo's one warning: its vision model is missing
    assert problems == _settings_problems(window)
    assert _badge(window) == len(problems) == 1
    assert window.overview_screen.health_count.text() == "1 warning"


def test_they_still_match_after_one_check_is_run_again_in_settings(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    settings = window.settings_screen
    fixed = [c.model_copy(update={"state": HealthState.WORKING}) for c in settings._checks]
    # What Settings' Check again on one row reports once the OCR model is installed.
    settings._checks = fixed
    settings.report_changed.emit(HealthReport(checks=fixed))

    assert _overview_problems(window) == [] == _settings_problems(window)
    assert _badge(window) == 0
    assert window.overview_screen.health_count.text() == ""


def test_how_to_fix_leads_to_settings(window: MainWindow) -> None:
    link = next(
        b
        for b in window.overview_screen.health.findChildren(LinkButton)
        if b.text() == "How to fix"
    )
    link.click()
    assert window.current_screen().screen_id is ScreenId.SETTINGS


# --- nothing imported -------------------------------------------------------------------------


def test_nothing_imported_points_at_import(themed: QApplication, qtbot, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.bootstrap import build_container
    from offline_analyzer.config.settings import Settings
    from offline_analyzer.interfaces.gui.services import from_container

    settings = Settings(app={"data_dir": tmp_path / "data"}, graph={"enabled": False})
    shell = MainWindow(from_container(build_container(settings)))
    qtbot.addWidget(shell)
    shell.go(ScreenId.OVERVIEW)  # the app opens on the chat
    overview = shell.overview_screen
    qtbot.waitUntil(lambda: overview.state is ScreenState.EMPTY, timeout=5000)
    assert overview.problem is None
    start = next(
        b
        for b in overview.findChildren(QPushButton)
        if b.text() == "Import documents"
        and b.isVisibleTo(overview)
        and b.parent() is not overview.header
    )
    start.click()
    assert shell.current_screen().screen_id is ScreenId.IMPORT


# --- refresh --------------------------------------------------------------------------------


def test_refresh_reads_the_whole_app_again(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime

    from offline_analyzer.core.models import Document, FileType

    # Documents opened on a document, then back to the Overview.
    window.open_document("demo-msa", 1)
    documents = window.documents_screen
    qtbot.waitUntil(lambda: documents.title.text().startswith("Master Services"), timeout=5000)
    window.go(ScreenId.OVERVIEW)
    # Something the screens have not seen: imported from elsewhere.
    window.services.documents.save_document(
        Document(
            path=Path("C:/intake/Fresh import.pdf"),
            sha256="fresh-import",
            file_type=FileType.PDF,
            size_bytes=1,
            modified_at=datetime(2026, 9, 30, tzinfo=UTC),
            title="Fresh import.pdf",
        )
    )
    overview = window.overview_screen

    overview.refresh_button.click()
    qtbot.waitUntil(lambda: overview.total.text() == "17 documents", timeout=5000)
    assert overview.recent._rows[0].title == "Fresh import.pdf"  # type: ignore[attr-defined]
    qtbot.waitUntil(
        lambda: window.status_bar.counts.text().startswith("17 documents"), timeout=5000
    )

    # The other screens read again when next opened -- keeping what was open.
    window.go(ScreenId.DOCUMENTS)
    qtbot.waitUntil(lambda: len(documents._rows) == 17, timeout=5000)
    qtbot.waitUntil(lambda: documents.title.text().startswith("Master Services"), timeout=5000)
