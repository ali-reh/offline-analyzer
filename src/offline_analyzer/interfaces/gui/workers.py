"""Run blocking work off the UI thread and hand progress and results back on it.

OCR, model calls and imports take seconds to minutes; none of it may run on the
thread that paints the window. A `Worker` runs one function on the thread pool and
reports through signals, which Qt queues back to the UI thread, so every slot may
touch widgets:

    worker = Worker(lambda work: summarize(document, work), title="Summarizing")
    worker.progress.connect(card.set_progress)
    worker.result.connect(show_summary)
    worker.error.connect(screen.show_error)
    worker.start()

The function receives a `WorkContext`: `work.report(done, total, detail)` for
progress, `work.check()` between steps so Cancel lands. Work that already publishes
job-runner events (an import) is followed instead: `worker.follow(importer.events,
cancel=importer.cancel)` turns the runner's events into the same progress signal,
and Cancel reaches the runner.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from shiboken6 import isValid

from offline_analyzer.pipeline.events import EventKind, ProgressEvent, ProgressPublisher

logger = logging.getLogger(__name__)


class Cancelled(Exception):
    """Raised by `WorkContext.check()` once Cancel was pressed. The worker treats it
    as a cancellation, not a failure."""


class WorkContext:
    """What a running function gets: a way to report progress and to learn that it
    should stop. Thread-safe; lives on the pool thread with the work."""

    def __init__(self, worker: Worker) -> None:
        self._worker = worker

    @property
    def cancelled(self) -> bool:
        return self._worker.is_cancelled

    def check(self) -> None:
        """Stop here if Cancel was pressed. Call it between steps."""
        if self.cancelled:
            raise Cancelled

    def report(self, done: int, total: int, detail: str = "") -> None:
        self._worker._emit("progress", done, total, detail)


class Worker(QObject):
    """One function on the thread pool, with its progress, result and failure.

    Exactly one of `result`, `error` or `cancelled` fires, then `finished`. `error`
    carries the exception itself; turning it into words for a person is the
    screen's job (see screens/base.py), and the traceback goes to the log only.
    """

    progress = Signal(int, int, str)  # done, total, what is happening now
    result = Signal(object)
    error = Signal(object)  # the Exception
    cancelled = Signal()
    finished = Signal()

    def __init__(
        self,
        work: Callable[[WorkContext], Any],
        *,
        title: str = "",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.title = title
        #: True: listed under Tasks running, but no toast when it ends well.
        self.quiet = False
        self._work = work
        self._cancel = threading.Event()
        self._cancel_hooks: list[Callable[[], None]] = []
        self._unsubscribe: Callable[[], None] | None = None
        self.running = False
        self.finished.connect(self._done)

    @property
    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def follow(
        self, publisher: ProgressPublisher, *, cancel: Callable[[], None] | None = None
    ) -> Worker:
        """Report a job runner's events as this worker's progress. `cancel` is how
        Cancel reaches the runner, which stops between files and stages."""
        self._unsubscribe = publisher.subscribe(self._on_event)
        if cancel is not None:
            self._cancel_hooks.append(cancel)
        return self

    def start(self, pool: QThreadPool | None = None) -> Worker:
        # Held until finished: without a reference Python would collect the worker
        # while the pool thread still emits through it.
        _running.add(self)
        self.running = True
        (pool or QThreadPool.globalInstance()).start(_Job(self))
        return self

    def cancel(self) -> None:
        """Ask the work to stop. Safe from any thread; the work stops at its next
        `check()`, or the runner at its next file."""
        if self._cancel.is_set():
            return
        self._cancel.set()
        for hook in self._cancel_hooks:
            hook()

    def _on_event(self, event: ProgressEvent) -> None:
        # Called on the runner's pool threads; the signal queues it to the UI thread.
        detail = event.path.name if event.path is not None else ""
        if event.kind is EventKind.DOCUMENT_FAILED and event.path is not None:
            detail = f"Could not read {event.path.name}"
        self._emit("progress", event.done, event.total, detail)

    def _emit(self, name: str, *args: object) -> None:
        # The worker may have died with its parent (a closed screen): drop the news.
        if isValid(self):
            getattr(self, name).emit(*args)

    def _run(self) -> None:
        """On the pool thread."""
        try:
            if self.is_cancelled:
                raise Cancelled
            value = self._work(WorkContext(self))
        except Cancelled:
            self._emit("cancelled")
        except Exception as exc:  # reported through `error`, never into the pool
            logger.exception("Background work failed: %s", self.title or self._work)
            self._emit("error", exc)
        else:
            if self.is_cancelled:
                # Work that ignored check() but finished anyway was still cancelled
                # as far as the person who pressed Cancel is concerned.
                self._emit("cancelled")
            else:
                self._emit("result", value)
        self._emit("finished")

    def _done(self) -> None:
        self.running = False
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        _running.discard(self)


class _Job(QRunnable):
    def __init__(self, worker: Worker) -> None:
        super().__init__()
        self._worker = worker

    def run(self) -> None:
        self._worker._run()


_running: set[Worker] = set()


def run_in_background(
    work: Callable[[], Any],
    *,
    on_done: Callable[[Any], None] | None = None,
    on_failed: Callable[[Exception], None] | None = None,
    context: QObject | None = None,
    pool: QThreadPool | None = None,
) -> Worker:
    """A worker for a plain function, for short work with no progress to report.
    With `context`, the result is dropped if that object is gone by the time the
    work ends, instead of delivered to a deleted window."""
    worker = Worker(lambda _work: work(), parent=context)
    if on_done is not None:
        worker.result.connect(on_done)
    if on_failed is not None:
        worker.error.connect(on_failed)
    worker.destroyed.connect(lambda: _running.discard(worker))
    return worker.start(pool)
