"""Progress events, and the publisher interfaces subscribe to.

The runner does not know who is listening. The CLI draws a progress bar from this
stream and the UI's activity panel draws the same run from the same stream, which is
the point: one job system underneath, not a second one written for the window.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from offline_analyzer.pipeline.stages import Stage

logger = logging.getLogger(__name__)


class EventKind(StrEnum):
    RUN_STARTED = "run_started"
    STAGE_STARTED = "stage_started"
    STAGE_COMPLETED = "stage_completed"
    DOCUMENT_COMPLETED = "document_completed"
    DOCUMENT_FAILED = "document_failed"
    RUN_FINISHED = "run_finished"


class ProgressEvent(BaseModel):
    """One thing that happened, with enough context to render a line without asking
    the database anything."""

    kind: EventKind
    # Documents settled so far out of the run's total. Counted per document rather
    # than per stage so the bar does not jump around when a run has optional stages
    # turned off, and so it means the same thing to the CLI and to the UI.
    done: int
    total: int
    document_id: str | None = None
    path: Path | None = None
    stage: Stage | None = None
    attempt: int = 0
    error: str | None = None
    cancelled: bool = False


Subscriber = Callable[[ProgressEvent], None]


class ProgressPublisher:
    """Fan-out to subscribers, safe to publish into from the worker pool."""

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []
        self._lock = threading.Lock()

    def subscribe(self, subscriber: Subscriber) -> Callable[[], None]:
        """Returns the function that unsubscribes, so a closed window takes its own
        listener down without the publisher holding a reference to it forever."""
        with self._lock:
            self._subscribers.append(subscriber)

        def unsubscribe() -> None:
            with self._lock:
                if subscriber in self._subscribers:
                    self._subscribers.remove(subscriber)

        return unsubscribe

    def publish(self, event: ProgressEvent) -> None:
        # Copied under the lock and called outside it: a subscriber is free to
        # subscribe or unsubscribe while handling an event without deadlocking.
        with self._lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber(event)
            except Exception:
                # A progress bar that throws must not take a four-hour import with it.
                logger.exception("Progress subscriber failed on %s", event.kind)
