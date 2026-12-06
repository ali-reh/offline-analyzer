"""Made for people who are not technical: every action that changes something asks
first (and "No" changes nothing), every piece of background work is listed under
Tasks running, closing while work runs asks, and the Overview says where to start."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from offline_analyzer.core.models import FieldKind
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import Toast, dialogs


@pytest.fixture
def window(qapp, qtbot, monkeypatch):  # type: ignore[no-untyped-def]
    apply_theme(qapp)
    monkeypatch.setattr(Toast, "show_in", classmethod(lambda cls, *_a, **_k: None))
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.resize(1440, 900)
    shell.show()
    qtbot.waitExposed(shell)
    return shell


def _fill(window: MainWindow, project_id: str) -> None:
    projects = window.services.projects
    for item in projects.fields(projects.open(project_id)):
        if item.leave_blank:
            continue
        value: object = (
            [{c: "x" for c in item.columns}] if item.kind is FieldKind.TABLE_ROW else "Lina"
        )
        projects.set_value(project_id, item.key, value)  # type: ignore[arg-type]


def test_closing_while_work_runs_asks_and_no_keeps_the_window(window, qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.shell.activity import Task

    task = Task(key=999, title="Writing the rest for me: My CV", cancel=lambda: None, kind="work")
    window.activity._tasks[999] = task
    monkeypatch.setattr(dialogs, "AUTO_ANSWER", False)

    window.close()

    assert window.isVisible()
    assert dialogs.ASKED == ["Something is still working. Close anyway?"]
    window.activity._tasks.pop(999)


def test_start_here_walks_a_newcomer_through_the_three_steps(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.OVERVIEW)  # the app opens on the chat
    screen = window.overview_screen
    qtbot.waitUntil(
        lambda: (
            screen.state is ScreenState.READY and screen.step_marks[0].text().endswith("(done)")
        ),
        timeout=5000,
    )

    marks = [m.text() for m in screen.step_marks]
    assert marks[0].endswith("(done)")  # the demo library has documents
    assert marks[2].endswith("(done)")  # and a document started from a template
    assert marks[1] == "2. Ask about them, or search"
    assert screen.step_buttons[1].property("variant") == "primary"  # the next one to do
    assert screen.start_card.isVisibleTo(screen)

    screen.step_buttons[1].click()
    assert window.current_screen().screen_id is ScreenId.CHAT
