"""Everywhere (refactor.html, "Nothing is lost"): the search box at the top right
(Ctrl+K), the keyboard, Tasks running, the status bar, "Done" messages with Undo,
coming back where you left off, Arabic laid out right to left -- and the sidebar that
is gone."""

from __future__ import annotations

import gc

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtWidgets import QApplication

from offline_analyzer.interfaces.gui import i18n
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.widgets import Button, Label, ProgressCard
from tests.e2e.conftest import App, MakeApp

pytestmark = pytest.mark.e2e


def _type_in_palette(app: App, text: str) -> list[str]:
    palette = app.window.command_palette
    assert palette.isVisible()
    app.qtbot.keyClicks(palette._field, text)  # type: ignore[attr-defined]
    return [command.label for command in palette._shown]


def _shortcuts_shown(app: App, menu: str) -> dict[str, str]:
    """The menu's entries and the shortcut each shows beside it, read off the menu."""
    bar = app.window.topbar
    bar.open_menu(menu)  # as resting the pointer on it does
    shown = {}
    for entry in bar.drops[menu].entries:
        keys = [label.text() for label in entry.findChildren(Label) if label.property("kbd")]
        shown[entry.entry.command] = keys[0] if keys else ""
    bar.close_menu()
    return shown


def _ctrl(app: App, key: Qt.Key) -> None:
    app.activate()
    app.qtbot.keyClick(app.window, key, Qt.KeyboardModifier.ControlModifier)  # type: ignore[attr-defined]


# --- Everywhere --------------------------------------------------------------------


def test_the_search_box_top_right_runs_commands_and_finds_documents(app: App) -> None:
    palette = app.window.command_palette
    app.window.topbar.search.click()
    labels = _type_in_palette(app, "Export")
    assert labels[0] == "Export…"  # File → Export…, by its menu name
    app.qtbot.keyClick(palette._field, Qt.Key.Key_Return)  # type: ignore[attr-defined]
    assert not palette.isVisible() and app.screen is ScreenId.EXPORT

    _ctrl(app, Qt.Key.Key_K)  # the same box from the keyboard
    labels = _type_in_palette(app, "indemnity")
    # Words: searched first; asking the chat comes next.
    assert labels == ["Search documents for “indemnity”", "Ask “indemnity”"]
    app.qtbot.keyClick(palette._field, Qt.Key.Key_Return)  # type: ignore[attr-defined]

    search = app.window.search_screen
    assert app.screen is ScreenId.SEARCH and search.field.text() == "indemnity"
    app.wait_for(lambda: not search.searching and bool(search._results))
    assert any(r.title.startswith("Master Services Agreement") for r in search._results)


def test_the_search_box_top_right_sends_a_question_to_the_chat(app: App) -> None:
    app.window.topbar.search.click()
    labels = _type_in_palette(app, "What does the indemnity clause say?")
    asking = [label for label in labels if label.startswith("Ask")]
    assert asking, f"only offered: {labels}"


def test_go_to_a_screen_with_ctrl_and_a_number_and_search_with_ctrl_f(app: App) -> None:
    for key, screen in (
        (Qt.Key.Key_2, ScreenId.DOCUMENTS),
        (Qt.Key.Key_8, ScreenId.ENTITIES),
        (Qt.Key.Key_0, ScreenId.SETTINGS),
        (Qt.Key.Key_9, ScreenId.CHAT),
    ):
        _ctrl(app, key)
        assert app.screen is screen
    _ctrl(app, Qt.Key.Key_F)
    assert app.screen is ScreenId.SEARCH
    assert app.window.focusWidget() is app.window.search_screen.field

    shown = _shortcuts_shown(app, "Documents")  # and the menus say so
    assert shown["documents"] == "Ctrl+2" and shown["search"] == "Ctrl+F"


def test_every_screen_shortcut_is_shown_beside_its_menu_entry(app: App) -> None:
    documents = _shortcuts_shown(app, "Documents")
    assert documents["overview"] == "Ctrl+1"
    assert documents["entities"] == "Ctrl+8"  # its key from before Templates went
    assert "Templates" not in app.window.topbar.titles


def test_tasks_running_top_right_shows_the_progress_and_cancels(make_app: MakeApp) -> None:
    app = make_app(pace=0.3)  # slow enough to watch
    app.menu("File", "import")
    importing = app.window.import_screen
    importing.options.choose.click()  # the folder picker answers
    importing.options.start.click()

    bar = app.window.topbar
    app.wait_for(lambda: bar.tasks_count.text() == "1")
    tasks = [t for t in app.window.activity.tasks() if t.kind == "import"]
    app.wait_for(lambda: tasks[0].done > 0, timeout=15000)

    bar.tasks.click()
    popover = app.window.popover
    assert popover.isVisible()
    cards = [c for c in popover.findChildren(ProgressCard) if c.isVisibleTo(popover)]
    assert len(cards) == 1
    next(b for b in popover.findChildren(Button) if b.text() == "Cancel").click()

    app.wait_for(lambda: not importing.running, timeout=15000)
    assert importing.summary.text().startswith("Import cancelled")
    app.wait_for(lambda: bar.tasks_count.isHidden())
    popover.hide()


def test_the_status_bar_stays_at_the_bottom_with_models_neo4j_network_and_count(
    app: App,
) -> None:
    bar = app.window.status_bar
    app.wait_for(lambda: bar.model.text.text() == "Summary model ready")
    assert bar.graph.text.text() == "Neo4j connected"
    assert bar.network.text() == "No network used"
    app.wait_for(lambda: bar.counts.text() == "16 documents · 7 categories")

    central = app.window.centralWidget()
    for title, command in (("Documents", "documents"), ("Tools", "settings")):
        app.menu(title, command)
        assert bar.isVisible()
        assert bar.geometry().top() >= app.window.stack.geometry().bottom()
        assert bar.geometry().bottom() == central.rect().bottom()  # the window's last line


def test_a_done_message_offers_undo(app: App) -> None:
    app.menu("Documents", "documents")
    screen = app.window.documents_screen
    app.wait_for(lambda: bool(screen._shown))
    msa = next(r for r in screen._shown if r.title.startswith("Master Services Agreement"))
    screen.table.select_row(screen._shown.index(msa))
    app.wait_for(lambda: screen.title.text() == msa.title)

    screen.remove_action.trigger()  # More → Remove from library

    said = app.wait_toast("Removed")
    assert "The file is not touched." in said
    assert all(r.id != msa.id for r in screen._shown)
    app.toast_button("Undo").click()
    assert any(r.id == msa.id for r in screen._shown)
    app.qtbot.wait(100)  # type: ignore[attr-defined]
    assert app.services.documents.get(msa.id) is not None


@pytest.fixture
def arabic(themed: QApplication):  # type: ignore[no-untyped-def]
    """The interface in Arabic, as Settings' Interface language gives it at start."""
    # A change of the application's direction reaches every widget there is. Earlier
    # tests' windows are closed but may still wait to be deleted: let them go first,
    # or the change reaches a widget half taken down (an access violation).
    _let_closed_windows_go()
    i18n.install("ar")
    try:
        yield
    finally:
        _let_closed_windows_go()
        i18n.install("en")
        themed.setLayoutDirection(Qt.LayoutDirection.LeftToRight)


def _let_closed_windows_go() -> None:
    QApplication.processEvents()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()
    QApplication.processEvents()


def test_arabic_lays_everything_out_right_to_left_and_the_top_bar_mirrors(
    arabic: None, make_app: MakeApp
) -> None:
    app = make_app()
    window, bar = app.window, app.window.topbar
    assert window.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert bar.layoutDirection() == Qt.LayoutDirection.RightToLeft
    file, tools = bar.titles["File"], bar.titles["Tools"]
    assert file.text() != "File"  # in Arabic
    # Mirrored: the first menu at the right, the last to its left.
    assert file.mapTo(window, QPoint(0, 0)).x() > tools.mapTo(window, QPoint(0, 0)).x()
    assert bar.search.mapTo(window, QPoint(0, 0)).x() < tools.mapTo(window, QPoint(0, 0)).x()

    bar.open_menu("File")  # as resting the pointer on it does
    drop = bar.drops["File"]
    host = drop.parentWidget()
    assert host is not None and drop.isVisible()
    title_right = file.mapTo(host, QPoint(file.width(), 0)).x()
    assert abs(drop.geometry().x() + drop.width() - title_right) <= 1  # under its right edge
    bar.close_menu()

    app.menu("Documents", "documents")
    assert app.window.documents_screen.layoutDirection() == Qt.LayoutDirection.RightToLeft


def test_there_is_no_sidebar_to_collapse(app: App) -> None:
    window = app.window
    assert not hasattr(window, "rail")
    assert window.topbar is not None and window.topbar.isVisible()
    # The menus sit across the top and take no width: every screen is window-wide.
    assert window.stack.width() == window.centralWidget().width()
    assert window.topbar.geometry().bottom() < window.stack.geometry().top()
