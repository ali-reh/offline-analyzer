"""Runs the pipeline over documents with a worker pool.

Three things make a 400-file import survivable, and all three live here:

* every (document, stage) is written to the jobs table before and after it runs, so
  a run that was cancelled or killed resumes by skipping what is already done;
* a document that fails is retried, recorded, and left behind -- one unreadable PDF
  in a folder of 400 must not end the import;
* progress is published rather than printed, so the CLI's bar and the UI's activity
  panel are two views of one run.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import StrEnum

from offline_analyzer.core.models import Document, DocumentStatus, JobStatus
from offline_analyzer.core.ports import DocumentRepository, JobRepository
from offline_analyzer.pipeline.events import EventKind, ProgressEvent, ProgressPublisher
from offline_analyzer.pipeline.stages import Stage, StageDefinition

logger = logging.getLogger(__name__)


class _Verdict(StrEnum):
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class _Outcome:
    document: Document
    verdict: _Verdict
    error: str | None = None


@dataclass(frozen=True, slots=True)
class RunResult:
    total: int
    completed: list[str] = field(default_factory=list)
    # Documents the jobs table already had every stage for: the shape a resumed run
    # takes when nothing changed, and distinct from having just done the work.
    skipped: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    cancelled: bool = False

    @property
    def settled(self) -> int:
        """Documents this run finished with, one way or another. Short of `total`
        when the run was cancelled with files still queued."""
        return len(self.completed) + len(self.skipped) + len(self.failed)


class JobRunner:
    def __init__(
        self,
        *,
        stages: Sequence[StageDefinition],
        jobs: JobRepository,
        documents: DocumentRepository,
        publisher: ProgressPublisher | None = None,
        workers: int = 4,
        max_attempts: int = 2,
    ) -> None:
        if not stages:
            raise ValueError("a pipeline needs at least one stage")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._stages = tuple(stages)
        self._jobs = jobs
        self._documents = documents
        self._publisher = publisher or ProgressPublisher()
        self._workers = max(1, workers)
        self._max_attempts = max_attempts
        self._cancelled = threading.Event()
        # No lock around the repositories: `Database` gives each worker its own
        # SQLite connection, so two workers cannot interleave a transaction and
        # serialising them here would only throw the pool away.
        self._counter_lock = threading.Lock()
        self._settled = 0

    @property
    def events(self) -> ProgressPublisher:
        """Subscribe here before calling `run`."""
        return self._publisher

    def cancel(self) -> None:
        """Ask the run to stop. Documents already in flight finish the stage they are
        on and are left resumable; nothing further is started.

        Safe to call from another thread, which is the only way a UI's Cancel button
        or a Ctrl-C handler can reach a run that is busy.
        """
        self._cancelled.set()

    def run(self, documents: Sequence[Document]) -> RunResult:
        self._cancelled.clear()
        with self._counter_lock:
            self._settled = 0

        total = len(documents)
        revived = self._jobs.reset_running()
        if revived:
            logger.info("Reset %d job(s) left running by an interrupted run", revived)
        self._publish(EventKind.RUN_STARTED, done=0, total=total)

        outcomes: list[_Outcome] = []
        finished = False
        try:
            if total:
                with ThreadPoolExecutor(max_workers=self._workers) as pool:
                    # Everything is queued up front; a worker that starts after a
                    # cancel sees the flag and returns without touching the document.
                    # That is what makes cancel land between files rather than
                    # mid-file.
                    futures: list[Future[_Outcome]] = [
                        pool.submit(self._run_document, document, total) for document in documents
                    ]
                    outcomes = [future.result() for future in futures]
            result = self._collect(outcomes, total)
            finished = True
        finally:
            # Every RUN_STARTED gets its RUN_FINISHED, whatever happened in between:
            # it is what takes the run off the Activity list.
            self._publish(
                EventKind.RUN_FINISHED,
                done=result.settled if finished else self._done(),
                total=total,
                cancelled=result.cancelled if finished else self._cancelled.is_set(),
            )
        return result

    # --- one document -------------------------------------------------------

    def _run_document(self, document: Document, total: int) -> _Outcome:
        if self._cancelled.is_set():
            return _Outcome(document=document, verdict=_Verdict.CANCELLED)
        try:
            return self._process(document, total)
        except Exception as exc:
            # The stages already keep their failures to their document; this is what
            # happens around them -- storing the document, reading its jobs. A
            # duplicate row there once raised through future.result(), ended the run
            # without RUN_FINISHED, and left the import listed as running for good,
            # with nothing for Cancel to stop. Now it is this document's failure.
            message = f"{type(exc).__name__}: {exc}"
            logger.exception("Document %s failed outside its stages", document.path)
            return self._settle(_Outcome(document, _Verdict.FAILED, message), total)

    def _process(self, document: Document, total: int) -> _Outcome:
        # jobs.document_id references documents(id) with foreign keys on, so the
        # document has to be stored before its first stage can be recorded -- and it
        # has to be there at all for a later process to resume it.
        self._documents.upsert(document)
        done_stages = self._jobs.completed_stages(document.id)

        worked = False
        for definition in self._stages:
            if definition.stage in done_stages:
                continue
            if self._cancelled.is_set():
                # Between stages, not only between documents: a 400-page scan should
                # not hold Cancel for minutes, and the stages already finished are on
                # disk, so resuming picks up exactly where this stopped.
                return _Outcome(document=document, verdict=_Verdict.CANCELLED)
            worked = True
            if (error := self._run_stage(definition, document, total)) is not None:
                return self._settle(_Outcome(document, _Verdict.FAILED, error), total)

        verdict = _Verdict.COMPLETED if worked else _Verdict.SKIPPED
        return self._settle(_Outcome(document, verdict), total)

    def _run_stage(self, definition: StageDefinition, document: Document, total: int) -> str | None:
        """Run one stage, retrying it. Returns None on success, or the message
        recorded against the failure."""
        for attempt in range(1, self._max_attempts + 1):
            self._jobs.mark(document.id, definition.stage, JobStatus.RUNNING, attempts=attempt)
            self._publish(
                EventKind.STAGE_STARTED,
                done=self._done(),
                total=total,
                document=document,
                stage=definition.stage,
                attempt=attempt,
            )
            try:
                definition.run(document)
            except Exception as exc:
                # Deliberately broad: a stage is arbitrary third-party work (a PDF
                # parser, an HTTP call to Ollama) and the runner's contract is that
                # none of it ends the run.
                message = f"{type(exc).__name__}: {exc}"
                logger.warning(
                    "Stage %s failed for %s (attempt %d/%d): %s",
                    definition.stage,
                    document.path,
                    attempt,
                    self._max_attempts,
                    message,
                )
                if attempt < self._max_attempts:
                    self._jobs.mark(
                        document.id,
                        definition.stage,
                        JobStatus.PENDING,
                        attempts=attempt,
                        error=message,
                    )
                    continue
                self._jobs.mark(
                    document.id,
                    definition.stage,
                    JobStatus.FAILED,
                    attempts=attempt,
                    error=message,
                )
                self._record_failure(document, message)
                return message

            self._jobs.mark(document.id, definition.stage, JobStatus.DONE, attempts=attempt)
            self._advance_status(document, definition.completes_with)
            self._publish(
                EventKind.STAGE_COMPLETED,
                done=self._done(),
                total=total,
                document=document,
                stage=definition.stage,
                attempt=attempt,
            )
            return None

        raise AssertionError("max_attempts is at least 1, so the loop always returns")

    # --- bookkeeping --------------------------------------------------------

    def _advance_status(self, document: Document, status: DocumentStatus) -> None:
        document.status = status
        document.error = None
        self._documents.upsert(document)

    def _record_failure(self, document: Document, message: str) -> None:
        document.status = DocumentStatus.FAILED
        document.error = message
        self._documents.upsert(document)

    def _settle(self, outcome: _Outcome, total: int) -> _Outcome:
        """Count a document as finished with and announce it. A cancelled document is
        not settled: it was never processed, and the run's totals should say so."""
        with self._counter_lock:
            self._settled += 1
            done = self._settled
        if outcome.verdict is _Verdict.FAILED:
            self._publish(
                EventKind.DOCUMENT_FAILED,
                done=done,
                total=total,
                document=outcome.document,
                error=outcome.error,
            )
        else:
            self._publish(
                EventKind.DOCUMENT_COMPLETED,
                done=done,
                total=total,
                document=outcome.document,
            )
        return outcome

    def _done(self) -> int:
        with self._counter_lock:
            return self._settled

    @staticmethod
    def _collect(outcomes: Sequence[_Outcome], total: int) -> RunResult:
        completed: list[str] = []
        skipped: list[str] = []
        failed: dict[str, str] = {}
        cancelled = False
        for outcome in outcomes:
            if outcome.verdict is _Verdict.COMPLETED:
                completed.append(outcome.document.id)
            elif outcome.verdict is _Verdict.SKIPPED:
                skipped.append(outcome.document.id)
            elif outcome.verdict is _Verdict.FAILED:
                failed[outcome.document.id] = outcome.error or ""
            else:
                cancelled = True
        return RunResult(
            total=total,
            completed=completed,
            skipped=skipped,
            failed=failed,
            cancelled=cancelled,
        )

    def _publish(
        self,
        kind: EventKind,
        *,
        done: int,
        total: int,
        document: Document | None = None,
        stage: Stage | None = None,
        attempt: int = 0,
        error: str | None = None,
        cancelled: bool = False,
    ) -> None:
        self._publisher.publish(
            ProgressEvent(
                kind=kind,
                done=done,
                total=total,
                document_id=document.id if document is not None else None,
                path=document.path if document is not None else None,
                stage=stage,
                attempt=attempt,
                error=error,
                cancelled=cancelled,
            )
        )
