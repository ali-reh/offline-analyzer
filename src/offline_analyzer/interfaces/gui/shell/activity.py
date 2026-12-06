"""Background work the user can see: the activity center and its popover.

Two kinds of work become tasks here. An import is watched through its job runner's
ProgressPublisher -- the same stream the CLI's progress bar reads -- whose events
arrive on the runner's threads and are queued to the UI thread before anything here
touches them. Anything else a screen runs is a `Worker`, tracked through its signals,
which Qt already delivers on the UI thread. Either way Cancel is one button away.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import count

from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from offline_analyzer.interfaces.gui.screens.base import describe_error
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import Button, Label, ProgressCard, Variant, isolate
from offline_analyzer.interfaces.gui.workers import Worker
from offline_analyzer.pipeline.events import EventKind, ProgressEvent, ProgressPublisher
from offline_analyzer.pipeline.stages import Stage

_DOING = {
    Stage.EXTRACT: "Reading",
    Stage.CHUNK: "Splitting",
    Stage.INDEX: "Indexing",
    Stage.SUMMARIZE: "Summarizing",
    Stage.ENTITIES: "Finding people and organizations in",
}


@dataclass
class Task:
    key: int
    title: str
    cancel: Callable[[], None]
    detail: str = "Starting…"
    done: int = 0
    total: int = 0
    failed: int = 0
    cancelling: bool = False
    cancelled: bool = False
    failures: list[str] = field(default_factory=list)
    #: "import" for a job-runner import, "work" for a screen's Worker.
    kind: str = "import"
    failed_with: str | None = None
    started: float = field(default_factory=time.monotonic)
    #: No toast when it ends well: its result on screen says so (an answer).
    quiet: bool = False

    @property
    def seconds(self) -> float:
        return time.monotonic() - self.started

    @property
    def percent(self) -> int | None:
        return round(100 * self.done / self.total) if self.total else None

    def summary(self) -> str:
        """One line for when it is over, for a toast."""
        if self.kind == "work":
            if self.cancelled:
                return f"Cancelled: {self.title}."
            if self.failed_with is not None:
                return f"{self.title} did not finish: {self.failed_with}"
            return f"Done: {self.title}."
        noun = "file" if self.total == 1 else "files"
        if self.cancelled:
            return f"Import cancelled after {self.done} of {self.total} {noun}."
        text = f"Imported {self.done - self.failed} of {self.total} {noun}."
        if self.failed:
            text += f" {self.failed} could not be read; see Import for why."
        return text


class _Relay(QObject):
    forward = Signal(object)


class ActivityCenter(QObject):
    """Every run in progress. `changed` fires on any progress; `finished(task)` once
    per run, with the task as it ended."""

    changed = Signal()
    finished = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tasks: dict[int, Task] = {}
        self._keys = count(1)

    def tasks(self) -> list[Task]:
        return list(self._tasks.values())

    def watch(
        self, publisher: ProgressPublisher, *, title: str, cancel: Callable[[], None]
    ) -> Callable[[], None]:
        """Show every run `publisher` announces. Returns the unsubscribe function."""
        relay = _Relay(self)
        current: dict[str, Task] = {}

        def on_event(event: ProgressEvent) -> None:
            if event.kind is EventKind.RUN_STARTED:
                started = Task(key=next(self._keys), title=title, cancel=cancel)
                current["task"] = started
                self._tasks[started.key] = started
            task = current.get("task")
            if task is None:
                return  # subscribed mid-run: wait for the next one to start
            _apply(task, event)
            if event.kind is EventKind.RUN_FINISHED:
                del self._tasks[task.key]
                current.pop("task", None)
                self.changed.emit()
                self.finished.emit(task)
            else:
                self.changed.emit()

        # Pool thread -> queued signal -> UI thread.
        relay.forward.connect(on_event, Qt.ConnectionType.QueuedConnection)
        return publisher.subscribe(relay.forward.emit)

    def track(self, worker: Worker) -> Task:
        """List a screen's Worker until it finishes, with its progress and Cancel."""
        task = Task(
            key=next(self._keys),
            title=worker.title,
            cancel=worker.cancel,
            kind="work",
            quiet=bool(getattr(worker, "quiet", False)),
        )
        self._tasks[task.key] = task

        def progressed(done: int, total: int, detail: str) -> None:
            task.done, task.total = done, total
            if detail and not task.cancelling:
                task.detail = detail
            self.changed.emit()

        def failed(error: object) -> None:
            task.failed_with = (
                describe_error(error).title if isinstance(error, BaseException) else None
            )

        def cancelled() -> None:
            task.cancelled = True

        def finished() -> None:
            self._tasks.pop(task.key, None)
            self.changed.emit()
            self.finished.emit(task)

        worker.progress.connect(progressed)
        worker.error.connect(failed)
        worker.cancelled.connect(cancelled)
        worker.finished.connect(finished)
        self.changed.emit()
        return task

    def request_cancel(self, task: Task) -> None:
        task.cancelling = True
        task.detail = "Stopping after the file in progress…"
        task.cancel()
        self.changed.emit()


def _apply(task: Task, event: ProgressEvent) -> None:
    task.total = event.total
    task.done = event.done
    noun = "file" if event.total == 1 else "files"
    if event.kind is EventKind.RUN_STARTED:
        task.title = f"{task.title} {event.total} {noun}"
    elif event.kind is EventKind.STAGE_STARTED and event.path is not None and not task.cancelling:
        doing = _DOING.get(event.stage, "Working on") if event.stage else "Working on"
        task.detail = f"{doing} {isolate(event.path.name)} · {event.done} of {event.total} done"
    elif event.kind is EventKind.DOCUMENT_FAILED:
        task.failed += 1
        if event.path is not None:
            task.failures.append(event.path.name)
    elif event.kind is EventKind.RUN_FINISHED:
        task.cancelled = event.cancelled


class ActivityPopover(QFrame):
    """The list of running tasks, opened from the status bar. A popup: a click
    outside or Escape closes it."""

    def __init__(self, center: ActivityCenter, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAccessibleName("Activity")
        self._center = center
        self._cards: dict[int, ProgressCard] = {}
        self._anchor: QWidget | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame(self)
        panel.setProperty("popover", True)
        outer.addWidget(panel)
        column = QVBoxLayout(panel)
        pad = METRIC.card_padding
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(SPACE.sm)

        header = QHBoxLayout()
        header.addWidget(Label("Activity", TYPE.subtitle), 1)
        close = Button("Close", Variant.GHOST, compact=True)
        close.clicked.connect(self.hide)
        header.addWidget(close)
        column.addLayout(header)

        self._empty = Label(
            "Nothing is running. Imports show their progress here, and can be cancelled from here.",
            TYPE.small,
            tone="muted",
            wrap=True,
        )
        column.addWidget(self._empty)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(0)
        column.addLayout(self._rows)
        self.setFixedWidth(METRIC.popover_width)

        center.changed.connect(self._sync)
        self._sync()

    def open_above(self, anchor: QWidget) -> None:
        """Open with its bottom-right corner just above `anchor`'s top-right."""
        self._open(anchor, below=False)

    def open_below(self, anchor: QWidget) -> None:
        """Open with its top-right corner just under `anchor`'s bottom-right: from the
        Tasks icon in the top bar."""
        self._open(anchor, below=True)

    def _open(self, anchor: QWidget, *, below: bool) -> None:
        self._anchor = anchor
        self._below = below
        self._sync()
        self._place()
        self.show()
        self.activateWindow()

    def _place(self) -> None:
        # Re-anchored whenever it changes size, so it grows away from its button --
        # upward from the status bar, downward from the top bar -- as runs come and go.
        if self._anchor is None:
            return
        self.adjustSize()
        if getattr(self, "_below", False):
            corner = self._anchor.mapToGlobal(QPoint(self._anchor.width(), self._anchor.height()))
            self.move(corner.x() - self.width(), corner.y() + SPACE.xs)
            return
        corner = self._anchor.mapToGlobal(QPoint(self._anchor.width(), 0))
        # Inset from the window's edge rather than flush with the button.
        self.move(corner.x() - self.width() - SPACE.sm, corner.y() - self.height() - SPACE.xs)

    def _sync(self) -> None:
        tasks = {task.key: task for task in self._center.tasks()}
        for key in list(self._cards):
            if key not in tasks:
                self._cards.pop(key).deleteLater()
        for key, task in tasks.items():
            card = self._cards.get(key)
            if card is None:
                card = ProgressCard(task.title, framed=False)
                card.cancel_requested.connect(lambda t=task: self._center.request_cancel(t))
                self._cards[key] = card
                self._rows.addWidget(card)
            card.set_title(task.title)
            card.set_progress(task.percent, task.detail)
        self._empty.setVisible(not tasks)
        if self.isVisible():
            self._place()
