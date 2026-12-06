"""Background work and the four screen states (OA-32).

Done when: a 10-second task keeps the window responsive, appears in the activity
panel and can be cancelled; every state is reachable in tests.
"""

from __future__ import annotations

import os
import threading
import time
from itertools import pairwise

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import QApplication, QLabel

from offline_analyzer.core.errors import (
    ModelNotAvailableError,
    ProtectedDocumentError,
)
from offline_analyzer.interfaces.gui.demo_data import DEMO_FOLDER, DemoImporter
from offline_analyzer.interfaces.gui.screens.base import (
    EmptySpec,
    Problem,
    Screen,
    ScreenState,
    describe_error,
)
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.activity import Task
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import Action, Button, Icon
from offline_analyzer.interfaces.gui.workers import WorkContext, Worker


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


def _ten_seconds(work: WorkContext) -> str:
    """The ticket's 10-second task: a hundred steps, each reporting and checking."""
    for step in range(100):
        work.check()
        work.report(step, 100, f"Step {step + 1} of 100")
        time.sleep(0.1)
    return "done"


# --- the worker ------------------------------------------------------------


def test_result_and_progress_arrive_on_the_ui_thread(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    ui = QThread.currentThread()
    seen: list[tuple[str, bool]] = []

    def work(context: WorkContext) -> int:
        context.report(1, 2, "half")
        return 42

    worker = Worker(work, title="Counting")
    worker.progress.connect(
        lambda d, t, x: seen.append((f"{d}/{t} {x}", QThread.currentThread() is ui))
    )
    worker.result.connect(
        lambda value: seen.append((f"result {value}", QThread.currentThread() is ui))
    )
    with qtbot.waitSignal(worker.finished):
        worker.start()
    assert seen == [("1/2 half", True), ("result 42", True)]


def test_a_failure_is_reported_not_raised(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    worker = Worker(lambda _: (_ for _ in ()).throw(ModelNotAvailableError("weights not found")))
    with qtbot.waitSignal(worker.error) as signal:
        worker.start()
    assert isinstance(signal.args[0], ModelNotAvailableError)


def test_cancel_stops_work_at_its_next_check(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    started = threading.Event()

    def work(context: WorkContext) -> str:
        started.set()
        while True:
            context.check()
            time.sleep(0.01)

    worker = Worker(work)
    results: list[object] = []
    worker.result.connect(results.append)
    worker.start()
    assert started.wait(2)
    with qtbot.waitSignal(worker.cancelled, timeout=2000):
        worker.cancel()
    qtbot.waitUntil(lambda: not worker.running)
    assert results == []


def test_worker_follows_a_job_runner_and_cancels_it(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    importer = DemoImporter(seconds_per_stage=0.05)
    worker = Worker(lambda _: importer.ingest(DEMO_FOLDER), title="Importing")
    worker.follow(importer.events, cancel=importer.cancel)
    progress: list[tuple[int, int, str]] = []
    worker.progress.connect(lambda d, t, x: progress.append((d, t, x)))
    outcome: list[str] = []
    worker.result.connect(lambda _: outcome.append("result"))
    worker.cancelled.connect(lambda: outcome.append("cancelled"))

    worker.start()
    qtbot.waitUntil(lambda: any(done > 0 for done, _, _ in progress), timeout=5000)
    worker.cancel()
    qtbot.waitUntil(lambda: not worker.running, timeout=5000)

    assert outcome == ["cancelled"]
    assert all(total == 8 for _, total, _ in progress)
    # Cancel reached the runner: it stopped short of the eight files.
    assert max(done for done, _, _ in progress) < 8


# --- done when: a 10-second task -------------------------------------------


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.demo_data import demo_services

    shell = MainWindow(demo_services())
    qtbot.addWidget(shell)
    shell.show()
    qtbot.waitExposed(shell)
    return shell


def _heartbeat(qtbot) -> tuple[QTimer, list[float]]:  # type: ignore[no-untyped-def]
    """A 50ms timer on the UI thread. If the window froze, its ticks would stop."""
    ticks: list[float] = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start(50)
    return timer, ticks


def test_ten_second_task_keeps_the_window_responsive(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.screens[ScreenId.DOCUMENTS]
    window.go(ScreenId.DOCUMENTS)
    finished: list[Task] = []
    window.activity.finished.connect(
        lambda task: finished.append(task) if task.title == "Reading 100 pages" else None
    )
    timer, ticks = _heartbeat(qtbot)

    started = time.monotonic()
    screen.run(_ten_seconds, what="Reading 100 pages", on_result=lambda _: None)
    assert screen.state is ScreenState.LOADING
    # It is in the activity panel, and the status bar says so.
    qtbot.waitUntil(lambda: any(t.title == "Reading 100 pages" for t in window.activity.tasks()))
    qtbot.waitUntil(lambda: window.status_bar.activity.text() == "1 task running")

    qtbot.waitUntil(lambda: bool(finished), timeout=20_000)
    timer.stop()
    elapsed = time.monotonic() - started

    assert elapsed >= 9.5  # it really ran for ten seconds
    gaps = [later - earlier for earlier, later in pairwise(ticks)]
    # The proof: the UI thread never went a quarter of a second without running.
    assert max(gaps) < 0.25, f"the UI thread stalled for {max(gaps):.2f}s"
    # And it kept ticking throughout. Windows timers fire in ~15.6ms steps, so a
    # 50ms timer really ticks every ~62ms; count against 100ms to allow for that.
    assert len(ticks) >= elapsed / 0.1
    assert screen.state is ScreenState.READY
    assert finished[0].summary() == "Done: Reading 100 pages."
    assert window.activity.tasks() == []


def test_ten_second_task_cancels_from_the_activity_panel(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.screens[ScreenId.DOCUMENTS]
    before = screen.state
    finished: list[Task] = []
    window.activity.finished.connect(
        lambda task: finished.append(task) if task.title == "Reading 100 pages" else None
    )
    screen.run(_ten_seconds, what="Reading 100 pages", on_result=lambda _: None)

    def reading() -> list[Task]:
        return [t for t in window.activity.tasks() if t.title == "Reading 100 pages"]

    qtbot.waitUntil(lambda: bool(reading()) and reading()[0].done >= 5)

    window.toggle_activity()
    cancel = next(b for b in window.popover.findChildren(Button) if b.text() == "Cancel")
    pressed = time.monotonic()
    cancel.click()
    qtbot.waitUntil(lambda: bool(finished), timeout=3000)

    assert time.monotonic() - pressed < 1.0  # stops at the next step, not at the end
    assert finished[0].cancelled
    assert finished[0].summary() == "Cancelled: Reading 100 pages."
    assert screen.state is before  # back where it was before the work began


# --- done when: every state is reachable ------------------------------------


class _Probe(Screen):
    def __init__(self) -> None:
        super().__init__(ScreenId.DOCUMENTS, "A screen for testing states.")


_NOTHING = EmptySpec(Icon.DOCUMENT, "No documents yet", "Import a folder to start.")


@pytest.fixture
def probe(themed: QApplication, qtbot) -> _Probe:  # type: ignore[no-untyped-def]
    screen = _Probe()
    qtbot.addWidget(screen)
    screen.show()
    return screen


def test_ready_is_where_a_screen_starts(probe: _Probe) -> None:
    assert probe.state is ScreenState.READY


def test_loading_then_ready(probe: _Probe, qtbot) -> None:  # type: ignore[no-untyped-def]
    states: list[ScreenState] = []
    probe.state_changed.connect(states.append)
    got: list[object] = []
    worker = probe.run(lambda _: ["a.pdf"], what="Loading documents", on_result=got.append)
    assert probe.state is ScreenState.LOADING
    qtbot.waitUntil(lambda: not worker.running)
    assert states == [ScreenState.LOADING, ScreenState.READY]
    assert got == [["a.pdf"]]


def test_loading_then_empty(probe: _Probe, qtbot) -> None:  # type: ignore[no-untyped-def]
    worker = probe.run(
        lambda _: [],
        what="Loading documents",
        on_result=lambda _: None,
        empty_when=lambda rows: not rows,
        empty=_NOTHING,
    )
    qtbot.waitUntil(lambda: not worker.running)
    assert probe.state is ScreenState.EMPTY
    assert "No documents yet" in _texts(probe)


def test_loading_then_error_with_try_again(probe: _Probe, qtbot) -> None:  # type: ignore[no-untyped-def]
    attempts: list[int] = []

    def flaky(_: WorkContext) -> str:
        attempts.append(1)
        if len(attempts) == 1:
            raise ModelNotAvailableError("LLM weights not found: models/qwen.gguf")
        return "ok"

    worker = probe.run(flaky, what="Summarizing", on_result=lambda _: None)
    qtbot.waitUntil(lambda: not worker.running)
    assert probe.state is ScreenState.ERROR
    text = _texts(probe)
    assert "A model is missing" in text
    assert "LLM weights not found: models/qwen.gguf." in text
    assert "Open Settings & health" in text
    assert "Traceback" not in text

    again = next(b for b in probe.findChildren(Button) if b.text() == "Try again")
    again.click()
    qtbot.waitUntil(lambda: probe.state is ScreenState.READY)
    assert len(attempts) == 2


def test_loading_says_what_is_happening(probe: _Probe) -> None:
    with pytest.raises(ValueError, match="says what is happening"):
        probe.show_loading("   ")
    probe.show_loading("Comparing meaning across 1,284 documents", "About 4 seconds")
    assert "Comparing meaning across 1,284 documents" in _texts(probe)


def test_error_can_be_shown_directly(probe: _Probe) -> None:
    probe.show_error(
        Problem("Export failed", "The disk is full.", "Free some space."),
        fix=Action("Retry", lambda: None),
    )
    assert probe.state is ScreenState.ERROR
    assert probe.problem is not None and probe.problem.title == "Export failed"


def _texts(widget: Screen) -> str:
    return " ".join(
        label.text() for label in widget.findChildren(QLabel) if label.isVisibleTo(widget)
    )


# --- errors in words ----------------------------------------------------------


def test_known_errors_get_their_own_fix() -> None:
    problem = describe_error(ProtectedDocumentError("Board pack.pdf is encrypted"))
    assert problem.title == "This document is protected"
    assert problem.cause == "Board pack.pdf is encrypted."
    assert "password" in problem.fix


def test_unknown_errors_never_show_a_traceback() -> None:
    error = RuntimeError('boom\nTraceback (most recent call last):\n  File "x.py", line 1')
    problem = describe_error(error)
    assert problem.title == "Something went wrong"
    assert "boom" in problem.cause
    assert "Traceback" not in problem.cause + problem.fix
    assert "offline-analyzer.log" in problem.fix


def test_unknown_error_without_a_message() -> None:
    problem = describe_error(KeyError())
    assert problem.cause == "An unexpected problem stopped this."
