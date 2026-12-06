"""The app shell: rail, status bar, activity and command palette (OA-31).

Runs the window on the demo services, whose import goes through the real JobRunner,
so the activity tests exercise the real progress stream and the real cancel.
"""

from __future__ import annotations

import os
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication

from offline_analyzer.core.models import HealthCheck, HealthReport, HealthState
from offline_analyzer.interfaces.gui.demo_data import DEMO_FOLDER, demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import AppServices, LibraryCounts, count_library
from offline_analyzer.interfaces.gui.shell.activity import ActivityCenter, Task
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import Button, Toast
from offline_analyzer.interfaces.gui.workers import run_in_background
from offline_analyzer.pipeline.events import EventKind, ProgressEvent, ProgressPublisher
from offline_analyzer.services import health_service as names


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


def _services(*, health: object | None = None, seconds_per_stage: float = 0.05) -> AppServices:
    services = demo_services(seconds_per_stage=seconds_per_stage)
    return replace(services, health=health) if health is not None else services  # type: ignore[arg-type]


def _imports(finished: list[Task]) -> list[Task]:
    # Screens load their content through Activity too; these tests follow imports.
    return [task for task in finished if task.kind == "import"]


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(_services())
    qtbot.addWidget(shell)
    shell.show()
    qtbot.waitExposed(shell)
    return shell


# Done when: every screen opens from the menus across the top (the redesign)

_COMMAND_SCREENS = {
    "overview": ScreenId.OVERVIEW,
    "documents": ScreenId.DOCUMENTS,
    "search": ScreenId.SEARCH,
    "import": ScreenId.IMPORT,
    "organize": ScreenId.ORGANIZE,
    "export": ScreenId.EXPORT,
    "artifacts": ScreenId.CHAT,  # everything made, in the chat (the Templates tab is gone)
    "entities": ScreenId.ENTITIES,
    "new_chat": ScreenId.CHAT,
    "settings": ScreenId.SETTINGS,
}


def test_the_app_opens_on_the_chat(window: MainWindow) -> None:
    assert window.current_screen().screen_id is ScreenId.CHAT
    assert window.topbar.titles["Chat"].property("current") is True


def test_every_screen_opens_from_the_menus(window: MainWindow) -> None:
    from offline_analyzer.interfaces.gui.shell.topbar import MENUS, SCREEN_MENU

    commands = {entry.command for _, items in MENUS for entry in items if entry is not None}
    assert set(_COMMAND_SCREENS) <= commands  # every screen has a menu entry
    for command, screen in _COMMAND_SCREENS.items():
        window.run_command(command)
        assert window.current_screen().screen_id is screen
        menu = SCREEN_MENU[screen]
        assert window.topbar.titles[menu].property("current") is True  # underlined


def test_screens_open_from_the_keyboard(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.activateWindow()
    qtbot.keyClick(window, Qt.Key.Key_4, Qt.KeyboardModifier.ControlModifier)
    assert window.current_screen().screen_id is ScreenId.IMPORT


def test_menus_are_walked_with_the_keyboard(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    bar = window.topbar
    file_title = bar.titles["File"]
    file_title.setFocus()
    qtbot.keyClick(file_title, Qt.Key.Key_Down)
    assert bar.open_name == "File"
    first = bar.drops["File"].entries[0]
    assert first.hasFocus() and first.entry.command == "import"
    qtbot.keyClick(first, Qt.Key.Key_Down)
    assert bar.drops["File"].entries[1].hasFocus()
    qtbot.keyClick(bar.drops["File"].entries[1], Qt.Key.Key_Right)
    assert bar.open_name == "Chat"  # across to the next menu
    qtbot.keyClick(bar.drops["Chat"].entries[0], Qt.Key.Key_Escape)
    assert bar.open_name is None and bar.titles["Chat"].hasFocus()


def test_a_menu_opens_after_a_rest_and_switches_at_once(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    from offline_analyzer.interfaces.gui.shell.topbar import MENU_CLOSE_MS, MENU_OPEN_MS

    bar = window.topbar
    QApplication.sendEvent(bar.titles["Documents"], QEvent(QEvent.Type.Enter))
    assert bar.open_name is None  # passing over opens nothing
    qtbot.wait(MENU_OPEN_MS + 150)
    assert bar.open_name == "Documents"  # resting on it does
    QApplication.sendEvent(bar.titles["Chat"], QEvent(QEvent.Type.Enter))
    assert bar.open_name == "Chat"  # with one open, moving across switches at once
    QApplication.sendEvent(bar.titles["Chat"], QEvent(QEvent.Type.Leave))
    qtbot.wait(MENU_CLOSE_MS + 150)
    assert bar.open_name is None  # and leaving closes it
    QApplication.sendEvent(bar.titles["Tools"], QEvent(QEvent.Type.Enter))
    qtbot.wait(MENU_OPEN_MS + 150)
    bar.drops["Tools"].entries[-1].click()
    assert bar.open_name is None and window.current_screen().screen_id is ScreenId.SETTINGS


def test_a_title_click_goes_to_its_place_the_one_used_last(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Ali (2026-11-09): hovering keeps the menu; a click goes -- File to Import (or the
    File screen used last), Documents to All documents (or the one used last), Tools to
    Settings & health, Chat to a new chat (or the chat open)."""
    bar = window.topbar
    bar.titles["File"].click()
    assert bar.open_name is None and window.current_screen().screen_id is ScreenId.IMPORT
    window.run_command("export")
    bar.titles["Documents"].click()
    assert window.current_screen().screen_id is ScreenId.DOCUMENTS
    bar.titles["File"].click()
    assert window.current_screen().screen_id is ScreenId.EXPORT  # where File led last
    window.run_command("entities")
    bar.titles["Tools"].click()
    assert window.current_screen().screen_id is ScreenId.SETTINGS
    bar.titles["Documents"].click()
    assert window.current_screen().screen_id is ScreenId.ENTITIES
    bar.titles["Chat"].click()
    assert window.current_screen().screen_id is ScreenId.CHAT
    assert not window.chat_screen.has_chat()  # nothing used yet: a new chat


# Done when: the status bar shows real state


def test_status_bar_shows_health_and_counts(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    bar = window.status_bar
    qtbot.waitUntil(lambda: bar.model.text.text() == "Summary model ready")
    assert bar.graph.text.text() == "Neo4j connected"
    assert bar.network.text() == "No network used"
    # Counted from the demo library itself, through the real repository.
    qtbot.waitUntil(lambda: bar.counts.text() == "16 documents · 7 categories")
    # The demo's missing Arabic OCR pack is its one warning.
    health = window.topbar.health
    qtbot.waitUntil(lambda: health.accessibleName() == "Health: 1 thing to fix")


class _BrokenGraph:
    def check_all(self) -> HealthReport:
        return HealthReport(
            checks=[
                HealthCheck(name=names.SUMMARY_MODEL, state=HealthState.FAILED, detail="gone"),
                HealthCheck(
                    name=names.GRAPH,
                    state=HealthState.FAILED,
                    detail="not reachable at bolt://localhost:7687",
                    fix="Start Neo4j.",
                ),
                HealthCheck(
                    name=names.NETWORK,
                    state=HealthState.WARNING,
                    detail="configured to reach another machine",
                ),
            ]
        )

    def check(self, name: str) -> HealthCheck:
        return next(c for c in self.check_all().checks if c.name == name)


def test_status_bar_reports_failures_in_words(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    shell = MainWindow(_services(health=_BrokenGraph()))
    qtbot.addWidget(shell)
    bar = shell.status_bar
    qtbot.waitUntil(lambda: bar.graph.text.text() == "Neo4j not reachable")
    assert bar.model.text.text() == "No summary model"
    assert bar.network.text() == "Sends data off this machine"
    assert "Start Neo4j." in bar.graph.toolTip()


# Done when: the activity panel shows a running import with a working Cancel


def test_activity_shows_a_running_import_and_cancels_it(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    finished: list[Task] = []
    window.activity.finished.connect(finished.append)
    window.go(ScreenId.IMPORT)
    window.start_import(DEMO_FOLDER)

    def importing() -> list[Task]:
        return [task for task in window.activity.tasks() if task.kind == "import"]

    qtbot.waitUntil(lambda: bool(importing()) and importing()[0].done > 0)
    assert window.status_bar.activity.text() == "1 task running"
    window.toggle_activity()
    cancel = next(b for b in window.popover.findChildren(Button) if b.text() == "Cancel")
    cancel.click()

    qtbot.waitUntil(lambda: bool(_imports(finished)), timeout=10_000)
    task = _imports(finished)[0]
    assert task.cancelled
    assert task.done < task.total
    # The Overview reads the library again once an import ends: let that finish too.
    qtbot.waitUntil(lambda: window.activity.tasks() == [], timeout=5000)
    assert window.status_bar.activity.text() == "No tasks running"


def test_a_finished_import_reports_its_failure(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.services.importer._pause = 0.001  # type: ignore[attr-defined]
    finished: list[Task] = []
    window.activity.finished.connect(finished.append)
    window.start_import(DEMO_FOLDER)
    qtbot.waitUntil(lambda: bool(_imports(finished)), timeout=10_000)
    # The design's run: eight files reach the runner (a duplicate and an Access file
    # are skipped up front); the protected PDF and the damaged scan do not import.
    assert _imports(finished)[0].summary() == (
        "Imported 6 of 8 files. 2 could not be read; see Import for why."
    )


def test_activity_center_takes_events_from_worker_threads(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    center = ActivityCenter()
    publisher = ProgressPublisher()
    center.watch(publisher, title="Importing", cancel=lambda: None)

    def run() -> None:
        publisher.publish(ProgressEvent(kind=EventKind.RUN_STARTED, done=0, total=2))
        publisher.publish(
            ProgressEvent(kind=EventKind.DOCUMENT_COMPLETED, done=1, total=2, path=Path("a.pdf"))
        )

    worker = threading.Thread(target=run)
    worker.start()
    worker.join()
    qtbot.waitUntil(lambda: bool(center.tasks()))
    task = center.tasks()[0]
    assert (task.title, task.done, task.percent) == ("Importing 2 files", 1, 50)


# Palette and search


def test_palette_filters_runs_and_closes(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.activateWindow()
    qtbot.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    palette = window.command_palette
    assert palette.isVisible()
    qtbot.keyClicks(palette._field, "entit")
    assert palette._shown[0].label == "Entities"
    qtbot.keyClick(palette._field, Qt.Key.Key_Return)
    assert not palette.isVisible()
    assert window.current_screen().screen_id is ScreenId.ENTITIES

    window.open_palette()
    qtbot.keyClick(palette._field, Qt.Key.Key_Escape)
    assert not palette.isVisible()


def test_palette_searches_documents(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.open_palette()
    qtbot.keyClicks(window.command_palette._field, "indemnity cap")
    search = next(c for c in window.command_palette._shown if c.group == "Search")
    assert search.label == "Search documents for “indemnity cap”"
    search.run()
    assert window.current_screen().screen_id is ScreenId.SEARCH
    assert window.search_screen.field.text() == "indemnity cap"


def test_ctrl_f_reaches_search_from_any_screen(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.ORGANIZE)
    window.activateWindow()
    qtbot.keyClick(window, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert window.current_screen().screen_id is ScreenId.SEARCH
    assert window.search_screen.field.hasFocus()


# Plumbing


def test_library_counts_from_the_repository() -> None:
    stored = [
        SimpleNamespace(category="Contracts"),
        SimpleNamespace(category="Contracts"),
        SimpleNamespace(category="Invoices"),
        SimpleNamespace(category=None),
    ]
    documents = SimpleNamespace(list_all=lambda: stored)
    count = count_library(cast("object", documents))  # type: ignore[arg-type]
    assert count() == LibraryCounts(documents=4, categories=2)


def test_background_result_is_dropped_when_its_owner_is_gone(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    owner = QObject()
    gate = threading.Event()
    delivered: list[object] = []
    run_in_background(lambda: gate.wait(5) and "late", on_done=delivered.append, context=owner)
    owner.deleteLater()
    qtbot.wait(50)
    gate.set()
    qtbot.wait(200)
    assert delivered == []


# Toasts


def _visible_toasts(window: MainWindow) -> list[Toast]:
    return [t for t in window.findChildren(Toast) if t.isVisible()]


def test_opening_a_screen_says_nothing(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.DOCUMENTS)
    screen = window.current_screen()
    qtbot.waitUntil(lambda: screen.state is not ScreenState.LOADING)
    qtbot.wait(50)
    assert _visible_toasts(window) == []


def test_a_new_toast_replaces_the_last(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    Toast.show_in(window, "First.")
    Toast.show_in(window, "Second.")
    qtbot.waitUntil(lambda: len(_visible_toasts(window)) == 1)
    assert _visible_toasts(window)[0].accessibleName() == "Second."


def test_the_screens_keep_their_keys_and_templates_is_gone(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """The Templates tab went with the old template logic (Ali, 2026-11-05): no menu,
    no screen, and Ctrl+7 goes nowhere; the chat stays Ctrl+9 and Settings Ctrl+0."""
    assert "Templates" not in window.topbar.titles
    assert "templates" not in {screen.name.lower() for screen in ScreenId}
    window.activateWindow()
    qtbot.keyClick(window, Qt.Key.Key_0, Qt.KeyboardModifier.ControlModifier)
    assert window.current_screen().screen_id is ScreenId.SETTINGS
    qtbot.keyClick(window, Qt.Key.Key_9, Qt.KeyboardModifier.ControlModifier)
    assert window.current_screen().screen_id is ScreenId.CHAT
    window.run_command("artifacts")
    assert window.chat_screen.pages.currentWidget() is window.chat_screen.artifacts_page
