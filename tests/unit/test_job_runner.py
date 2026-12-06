from __future__ import annotations

import threading
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DocumentStatus,
    ExtractedPage,
    JobStatus,
)
from offline_analyzer.core.ports import JobRepository
from offline_analyzer.ingestion.scanner import scan
from offline_analyzer.pipeline.events import EventKind, ProgressEvent
from offline_analyzer.pipeline.runner import JobRunner
from offline_analyzer.pipeline.stages import Stage, StageFunction, build_pipeline
from offline_analyzer.storage.sqlite.database import Database
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteJobRepository,
)

INCLUDED = {".pdf", ".docx", ".pptx", ".txt", ".md", ".png", ".jpg", ".jpeg"}


@pytest.fixture
def database(settings: Settings) -> Database:
    return build_container(settings).database


@pytest.fixture
def documents(fixtures_dir: Path) -> list[Document]:
    """Real documents off the fixture folder, so a run covers a mix of file types
    rather than a list of identical stand-ins."""
    found = list(scan(fixtures_dir, INCLUDED, max_size_bytes=200 * 1024 * 1024))
    assert len(found) >= 3, "the fixture folder should hold enough files to run over"
    return found


def noop(_document: Document) -> None:
    return None


def recorder(log: list[tuple[str, str]], stage: Stage) -> StageFunction:
    """A stage that does nothing but say it ran, for (document id, stage) assertions."""

    def run(document: Document) -> None:
        log.append((document.id, str(stage)))

    return run


def pipeline(**overrides: StageFunction) -> list:
    """The three required stages, each a no-op unless the test replaces one."""
    stages: dict[str, StageFunction] = {"extract": noop, "chunk": noop, "index": noop}
    stages.update(overrides)
    return build_pipeline(**stages)  # type: ignore[arg-type]


def build_runner(
    database: Database,
    stages: list,
    *,
    workers: int = 2,
    max_attempts: int = 2,
) -> tuple[JobRunner, JobRepository, list[ProgressEvent]]:
    jobs = SqliteJobRepository(database)
    runner = JobRunner(
        stages=stages,
        jobs=jobs,
        documents=SqliteDocumentRepository(database),
        workers=workers,
        max_attempts=max_attempts,
    )
    events: list[ProgressEvent] = []
    runner.events.subscribe(events.append)
    return runner, jobs, events


# --- the happy path ---------------------------------------------------------


def test_every_document_runs_every_stage(database: Database, documents: list[Document]) -> None:
    log: list[tuple[str, str]] = []
    runner, jobs, _ = build_runner(
        database,
        pipeline(**{stage: recorder(log, Stage(stage)) for stage in ("extract", "chunk", "index")}),
    )

    result = runner.run(documents)

    assert result.total == len(documents)
    assert sorted(result.completed) == sorted(document.id for document in documents)
    assert not result.failed
    assert result.cancelled is False
    assert len(log) == len(documents) * 3
    for document in documents:
        assert jobs.completed_stages(document.id) == {"extract", "chunk", "index"}


def test_stages_run_in_order_within_a_document(
    database: Database, documents: list[Document]
) -> None:
    """Chunking needs the pages extraction produced, so order inside a document is a
    correctness property, not a preference. Across documents there is no order."""
    log: list[tuple[str, str]] = []
    runner, _, _ = build_runner(
        database,
        pipeline(**{stage: recorder(log, Stage(stage)) for stage in ("extract", "chunk", "index")}),
        workers=4,
    )

    runner.run(documents)

    for document in documents:
        assert [stage for doc_id, stage in log if doc_id == document.id] == [
            "extract",
            "chunk",
            "index",
        ]


def test_optional_stages_are_left_out_when_not_supplied(
    database: Database, documents: list[Document]
) -> None:
    """`ingest --no-summarize` and a machine without graph.enabled both land here."""
    runner, jobs, _ = build_runner(database, pipeline())

    runner.run(documents[:1])

    assert jobs.completed_stages(documents[0].id) == {"extract", "chunk", "index"}


def test_document_status_advances_with_the_stages(
    database: Database, documents: list[Document]
) -> None:
    repository = SqliteDocumentRepository(database)
    runner, _, _ = build_runner(database, pipeline())

    runner.run(documents[:1])

    stored = repository.get(documents[0].id)
    assert stored is not None
    assert stored.status is DocumentStatus.INDEXED


# --- failures ---------------------------------------------------------------


def test_one_failure_does_not_stop_the_run(database: Database, documents: list[Document]) -> None:
    """The reason this ticket exists: one unreadable file in a folder of 400 must not
    end the import."""
    doomed = documents[1]

    def extract(document: Document) -> None:
        if document.id == doomed.id:
            raise ValueError("cannot read this one")

    runner, _, _ = build_runner(database, pipeline(extract=extract))

    result = runner.run(documents)

    assert doomed.id in result.failed
    assert "cannot read this one" in result.failed[doomed.id]
    assert sorted(result.completed) == sorted(
        document.id for document in documents if document.id != doomed.id
    )
    assert result.settled == len(documents)


def test_a_failure_is_recorded_against_the_document_and_the_stage(
    database: Database, documents: list[Document]
) -> None:
    def chunk(_document: Document) -> None:
        raise RuntimeError("chunking blew up")

    runner, jobs, _ = build_runner(database, pipeline(chunk=chunk))
    runner.run(documents[:1])

    by_stage = {job.stage: job for job in jobs.list_jobs(documents[0].id)}
    assert by_stage["extract"].status is JobStatus.DONE
    assert by_stage["chunk"].status is JobStatus.FAILED
    assert "chunking blew up" in (by_stage["chunk"].error or "")

    stored = SqliteDocumentRepository(database).get(documents[0].id)
    assert stored is not None
    assert stored.status is DocumentStatus.FAILED
    assert "chunking blew up" in (stored.error or "")


def test_later_stages_are_skipped_once_one_fails(
    database: Database, documents: list[Document]
) -> None:
    """Chunking a document that never extracted would only fail again, more slowly."""
    reached: list[str] = []

    def extract(_document: Document) -> None:
        raise OSError("disk went away")

    runner, jobs, _ = build_runner(
        database, pipeline(extract=extract, chunk=lambda d: reached.append(d.id))
    )
    runner.run(documents[:1])

    assert reached == []
    assert {job.stage for job in jobs.list_jobs(documents[0].id)} == {"extract"}


def test_a_stage_is_retried_before_it_counts_as_failed(
    database: Database, documents: list[Document]
) -> None:
    attempts: list[int] = []

    def extract(_document: Document) -> None:
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError("Ollama was still warming up")

    runner, jobs, _ = build_runner(database, pipeline(extract=extract), max_attempts=3)

    result = runner.run(documents[:1])

    assert len(attempts) == 2, "it should have succeeded on the retry"
    assert not result.failed
    by_stage = {job.stage: job for job in jobs.list_jobs(documents[0].id)}
    assert by_stage["extract"].status is JobStatus.DONE
    assert by_stage["extract"].attempts == 2


def test_retries_give_up_after_max_attempts(database: Database, documents: list[Document]) -> None:
    attempts: list[int] = []

    def extract(_document: Document) -> None:
        attempts.append(1)
        raise ValueError("always broken")

    runner, jobs, _ = build_runner(database, pipeline(extract=extract), max_attempts=3)
    runner.run(documents[:1])

    assert len(attempts) == 3
    assert jobs.list_jobs(documents[0].id)[0].attempts == 3


# --- cancel and resume ------------------------------------------------------


def test_a_run_can_be_cancelled_partway(database: Database, documents: list[Document]) -> None:
    """Cancel from inside a stage, which is how a UI's button reaches a busy run: on
    another thread while work is in flight."""
    started: list[str] = []
    runner_box: list[JobRunner] = []

    def extract(document: Document) -> None:
        started.append(document.id)
        if len(started) == 1:
            runner_box[0].cancel()

    runner, _, _ = build_runner(database, pipeline(extract=extract), workers=1)
    runner_box.append(runner)

    result = runner.run(documents)

    assert result.cancelled is True
    assert result.settled < len(documents), "cancel left nothing for the resume to do"
    assert len(started) < len(documents)


def test_a_runner_is_reusable_after_a_cancel(database: Database, documents: list[Document]) -> None:
    """`run` clears the cancel flag, so the UI holding one runner across Start /
    Cancel / Start does not get a second run that silently does nothing."""
    runner_box: list[JobRunner] = []
    seen: list[str] = []

    def extract(document: Document) -> None:
        seen.append(document.id)
        if len(seen) == 1:
            runner_box[0].cancel()

    runner, _, _ = build_runner(database, pipeline(extract=extract), workers=1)
    runner_box.append(runner)
    assert runner.run(documents).cancelled is True

    second = runner.run(documents)

    assert second.cancelled is False
    assert second.settled == len(documents)


def test_a_cancelled_run_resumes_where_it_stopped(
    database: Database, documents: list[Document]
) -> None:
    """The ticket's headline: cancel a run over the fixtures, start it again, and the
    work already done is not repeated."""
    first_pass: list[str] = []
    runner_box: list[JobRunner] = []

    def extract(document: Document) -> None:
        first_pass.append(document.id)
        if len(first_pass) == 2:
            runner_box[0].cancel()

    runner, jobs, _ = build_runner(database, pipeline(extract=extract), workers=1)
    runner_box.append(runner)
    cancelled = runner.run(documents)
    assert cancelled.cancelled is True

    finished_first = {
        document.id
        for document in documents
        if jobs.completed_stages(document.id) == {"extract", "chunk", "index"}
    }
    assert finished_first, "nothing completed before the cancel, so there is no resume to test"

    second_pass: list[str] = []
    resumed_runner, _, _ = build_runner(
        database, pipeline(extract=lambda d: second_pass.append(d.id))
    )
    resumed = resumed_runner.run(documents)

    assert resumed.cancelled is False
    assert set(resumed.skipped) == finished_first, "finished documents were processed again"
    assert not set(second_pass) & finished_first
    for document in documents:
        assert jobs.completed_stages(document.id) == {"extract", "chunk", "index"}


def test_resume_survives_a_restart(
    settings: Settings, documents: list[Document], tmp_path: Path
) -> None:
    """Resume has to come off disk, not off an object still in memory: this is the
    case where the process was killed, so both runs get their own Database."""
    first = build_container(settings).database
    runner, _, _ = build_runner(first, pipeline())
    runner.run(documents[:2])
    first.close()

    second = build_container(settings).database
    resumed_runner, _, _ = build_runner(second, pipeline())
    result = resumed_runner.run(documents[:2])

    assert sorted(result.skipped) == sorted(document.id for document in documents[:2])
    assert result.completed == []


def test_a_stage_left_running_by_a_kill_is_retried(
    database: Database, documents: list[Document]
) -> None:
    """A killed process leaves rows saying "running". Nothing is running at startup,
    so they must go back to pending rather than being read as finished."""
    jobs = SqliteJobRepository(database)
    SqliteDocumentRepository(database).upsert(documents[0])
    jobs.mark(documents[0].id, "extract", JobStatus.RUNNING, attempts=1)

    ran: list[str] = []
    runner, _, _ = build_runner(database, pipeline(extract=lambda d: ran.append(d.id)))
    runner.run(documents[:1])

    assert ran == [documents[0].id], "the half-finished stage was treated as done"
    assert jobs.completed_stages(documents[0].id) == {"extract", "chunk", "index"}


# --- progress events --------------------------------------------------------


def test_a_subscriber_receives_progress_events(
    database: Database, documents: list[Document]
) -> None:
    runner, _, events = build_runner(database, pipeline())

    runner.run(documents)

    kinds = [event.kind for event in events]
    assert kinds[0] is EventKind.RUN_STARTED
    assert kinds[-1] is EventKind.RUN_FINISHED
    assert kinds.count(EventKind.DOCUMENT_COMPLETED) == len(documents)
    assert kinds.count(EventKind.STAGE_COMPLETED) == len(documents) * 3


def test_events_carry_document_stage_and_counts(
    database: Database, documents: list[Document]
) -> None:
    runner, _, events = build_runner(database, pipeline(), workers=1)

    runner.run(documents)

    stage_events = [event for event in events if event.kind is EventKind.STAGE_COMPLETED]
    assert {event.document_id for event in stage_events} == {d.id for d in documents}
    assert {event.stage for event in stage_events} == {Stage.EXTRACT, Stage.CHUNK, Stage.INDEX}
    assert all(event.path is not None for event in stage_events)
    assert all(event.total == len(documents) for event in events)

    settled = [event.done for event in events if event.kind is EventKind.DOCUMENT_COMPLETED]
    assert settled == list(range(1, len(documents) + 1)), "the progress count did not advance"


def test_a_failure_event_carries_the_error(database: Database, documents: list[Document]) -> None:
    def extract(_document: Document) -> None:
        raise ValueError("no text layer and no OCR engine")

    runner, _, events = build_runner(database, pipeline(extract=extract), max_attempts=1)
    runner.run(documents[:1])

    failures = [event for event in events if event.kind is EventKind.DOCUMENT_FAILED]
    assert len(failures) == 1
    assert failures[0].document_id == documents[0].id
    assert "no text layer" in (failures[0].error or "")


def test_the_run_finished_event_reports_cancellation(
    database: Database, documents: list[Document]
) -> None:
    """The activity panel needs to tell "stopped early" from "finished", and needs a
    final count that does not claim the queued files were done."""
    runner_box: list[JobRunner] = []

    def extract(_document: Document) -> None:
        runner_box[0].cancel()

    runner, _, events = build_runner(database, pipeline(extract=extract), workers=1)
    runner_box.append(runner)
    result = runner.run(documents)

    finished = [event for event in events if event.kind is EventKind.RUN_FINISHED]
    assert len(finished) == 1
    assert finished[0].cancelled is True
    assert finished[0].done == result.settled
    assert result.settled < len(documents)


def test_a_broken_subscriber_does_not_stop_the_run(
    database: Database, documents: list[Document]
) -> None:
    """A progress bar that throws must not take a four-hour import with it."""
    runner, _, events = build_runner(database, pipeline())

    def explode(_event: ProgressEvent) -> None:
        raise RuntimeError("the activity panel is gone")

    runner.events.subscribe(explode)
    result = runner.run(documents)

    assert sorted(result.completed) == sorted(document.id for document in documents)
    assert events, "the healthy subscriber stopped receiving events too"


def test_unsubscribe_stops_delivery(database: Database, documents: list[Document]) -> None:
    runner, _, _ = build_runner(database, pipeline())
    received: list[ProgressEvent] = []
    unsubscribe = runner.events.subscribe(received.append)
    unsubscribe()

    runner.run(documents[:1])

    assert received == []


# --- the worker pool --------------------------------------------------------


def test_documents_are_processed_concurrently(
    database: Database, documents: list[Document]
) -> None:
    """Two workers means two documents in a stage at once; without that the pool is
    decoration and a 400-file import takes four times as long as it should."""
    barrier = threading.Barrier(2, timeout=5)

    def extract(_document: Document) -> None:
        # Times out and raises BrokenBarrierError unless a second worker arrives.
        barrier.wait()

    runner, _, _ = build_runner(database, pipeline(extract=extract), workers=2)
    result = runner.run(documents[:2])

    assert not result.failed, result.failed


def test_stage_bodies_can_write_from_the_worker_pool(
    database: Database, documents: list[Document]
) -> None:
    """The case the whole Database class exists for: real stages write their own
    pages and chunks, from whichever worker picked the document up. On a single
    shared connection two of those transactions would interleave.
    """
    repository = SqliteDocumentRepository(database)
    ready = threading.Barrier(4, timeout=10)

    def extract(document: Document) -> None:
        # Force the writes to overlap instead of happening to run one after another.
        ready.wait()
        repository.save_pages(
            document.id,
            [ExtractedPage(number=n, text=f"{document.id} page {n}") for n in (1, 2, 3)],
        )

    def chunk(document: Document) -> None:
        repository.save_chunks(
            document.id,
            [
                Chunk(
                    document_id=document.id,
                    index=0,
                    text=f"{document.id} chunk",
                    page_start=1,
                    page_end=3,
                    token_count=2,
                )
            ],
        )

    runner, _, _ = build_runner(
        database, pipeline(extract=extract, chunk=chunk), workers=4, max_attempts=1
    )
    result = runner.run(documents[:4])

    assert not result.failed, result.failed
    for document in documents[:4]:
        assert [page.number for page in repository.get_pages(document.id)] == [1, 2, 3]
        assert [c.text for c in repository.get_chunks(document.id)] == [f"{document.id} chunk"]


def test_concurrent_stages_do_not_corrupt_the_jobs_table(
    database: Database, documents: list[Document]
) -> None:
    """Four workers sharing one SQLite connection: the runner serialises its own
    writes, so every document still ends with exactly its three job rows."""
    runner, jobs, _ = build_runner(database, pipeline(), workers=4)

    runner.run(documents)

    for document in documents:
        records = jobs.list_jobs(document.id)
        assert [job.stage for job in records] == ["chunk", "extract", "index"]
        assert all(job.status is JobStatus.DONE for job in records)


# --- construction -----------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [({"stages": []}, "at least one stage"), ({"max_attempts": 0}, "max_attempts")],
)
def test_a_runner_that_cannot_work_says_so(database: Database, kwargs: dict, message: str) -> None:
    arguments: dict[str, object] = {
        "stages": pipeline(),
        "jobs": SqliteJobRepository(database),
        "documents": SqliteDocumentRepository(database),
    }
    arguments.update(kwargs)

    with pytest.raises(ValueError, match=message):
        JobRunner(**arguments)  # type: ignore[arg-type]


def test_build_pipeline_keeps_stage_order() -> None:
    stages = build_pipeline(extract=noop, chunk=noop, index=noop, summarize=noop, entities=noop)

    assert [definition.stage for definition in stages] == [
        Stage.EXTRACT,
        Stage.CHUNK,
        Stage.INDEX,
        Stage.SUMMARIZE,
        Stage.ENTITIES,
    ]


def test_build_pipeline_maps_each_stage_to_its_status() -> None:
    stages = build_pipeline(extract=noop, chunk=noop, index=noop)

    assert {d.stage: d.completes_with for d in stages} == {
        Stage.EXTRACT: DocumentStatus.EXTRACTED,
        Stage.CHUNK: DocumentStatus.CHUNKED,
        Stage.INDEX: DocumentStatus.INDEXED,
    }


def test_build_pipeline_passes_the_supplied_callable_through() -> None:
    """The runner calls `definition.run`; a pipeline that quietly substituted
    something else would leave every test above passing while nothing ran."""

    def marker(_document: Document) -> None:
        return None

    stages = build_pipeline(extract=marker, chunk=noop, index=noop)

    assert stages[0].run is marker


def test_a_document_that_cannot_be_stored_fails_alone_and_the_run_still_finishes(
    database: Database, documents: list[Document]
) -> None:
    """Two copies of one file once both reached the runner: the second one's row broke
    documents.sha256, the error went up through future.result(), the run ended with
    no RUN_FINISHED, and the import stayed listed as running with nothing to cancel."""
    twin = documents[1].model_copy(update={"id": "twin", "sha256": documents[0].sha256})
    runner, _, events = build_runner(database, pipeline(), workers=1)

    result = runner.run([documents[0], twin, *documents[2:]])

    assert "twin" in result.failed and "UNIQUE" in result.failed["twin"]
    assert documents[0].id in result.completed
    assert len(result.completed) == len(documents) - 1  # every other one imported
    assert events[-1].kind is EventKind.RUN_FINISHED
    assert [e.kind for e in events].count(EventKind.DOCUMENT_FAILED) == 1
