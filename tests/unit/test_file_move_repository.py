"""The organizer's undo log (OA-22, step 1).

Everything undo needs has to be readable back from `file_moves` alone: which rows
belong to one run, which of them actually reached the disk, and which run is the
last one still applied.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FileMove, MoveStatus, OrganizeStrategy
from offline_analyzer.core.ports import FileMoveRepository
from offline_analyzer.storage.sqlite.database import Database
from offline_analyzer.storage.sqlite.repositories import SqliteFileMoveRepository


@pytest.fixture
def database(settings: Settings) -> Database:
    database = build_container(settings).database
    for n in (1, 2, 3):
        database.connection.execute(
            "INSERT INTO documents (id, path, sha256, file_type, size_bytes, modified_at, "
            "title, language, category, status, error, created_at) VALUES "
            "(?, ?, ?, 'text', 1, '2026-01-01', NULL, NULL, "
            "'Contract', 'indexed', NULL, '2026-01-01')",
            (f"d{n}", f"/in/{n}.txt", f"h{n}"),
        )
    database.connection.commit()
    return database


@pytest.fixture
def moves(database: Database) -> SqliteFileMoveRepository:
    return SqliteFileMoveRepository(database)


def make_move(run_id: str = "run-1", document_id: str = "d1", **overrides: object) -> FileMove:
    values: dict[str, object] = {
        "run_id": run_id,
        "document_id": document_id,
        "source": Path(f"/in/{document_id}.txt"),
        "destination": Path(f"/out/Contract/2026/{document_id}.txt"),
        "strategy": OrganizeStrategy.COPY,
        "sha256": f"sha-{document_id}",
        "applied_at": datetime(2026, 9, 22, 10, 0, tzinfo=UTC),
    }
    values.update(overrides)
    return FileMove.model_validate(values)


def test_repository_satisfies_the_port(moves: SqliteFileMoveRepository) -> None:
    repository: FileMoveRepository = moves
    assert repository is moves


def test_a_recorded_move_starts_pending_and_round_trips(
    moves: SqliteFileMoveRepository,
) -> None:
    # Arabic in both paths: the folders are named after categories in either language.
    move = make_move(
        source=Path("/in/عقد إيجار.pdf"),
        destination=Path("/out/عقود/2024/عقد إيجار.pdf"),
        strategy=OrganizeStrategy.MOVE,
    )
    moves.record(move)

    [stored] = moves.moves_in_run("run-1")
    assert stored.status is MoveStatus.PENDING
    assert stored.undone_at is None
    assert stored == move


def test_mark_done_only_touches_that_document_in_that_run(
    moves: SqliteFileMoveRepository,
) -> None:
    moves.record(make_move("run-1", "d1"))
    moves.record(make_move("run-1", "d2"))

    moves.mark_done("run-1", "d1")

    statuses = {m.document_id: m.status for m in moves.moves_in_run("run-1")}
    assert statuses == {"d1": MoveStatus.DONE, "d2": MoveStatus.PENDING}


def test_moves_in_run_come_back_in_the_order_they_were_applied(
    moves: SqliteFileMoveRepository,
) -> None:
    # Not alphabetical, so an ORDER BY document_id would fail this.
    for document_id in ("d3", "d1", "d2"):
        moves.record(make_move("run-1", document_id))

    assert [m.document_id for m in moves.moves_in_run("run-1")] == ["d3", "d1", "d2"]


def test_moves_in_run_ignores_other_runs(moves: SqliteFileMoveRepository) -> None:
    moves.record(make_move("run-1", "d1"))
    moves.record(make_move("run-2", "d2"))

    assert [m.document_id for m in moves.moves_in_run("run-2")] == ["d2"]


def test_no_run_to_undo_on_an_empty_log(moves: SqliteFileMoveRepository) -> None:
    assert moves.last_applied_run() is None


def test_last_applied_run_is_the_newest_one(moves: SqliteFileMoveRepository) -> None:
    moves.record(make_move("run-1", "d1"))
    moves.record(make_move("run-2", "d2"))

    assert moves.last_applied_run() == "run-2"


def test_an_undone_run_is_not_offered_again(moves: SqliteFileMoveRepository) -> None:
    moves.record(make_move("run-1", "d1"))
    moves.record(make_move("run-2", "d2"))
    moves.record(make_move("run-2", "d3"))

    when = datetime(2026, 9, 22, 11, 0, tzinfo=UTC)
    moves.mark_undone("run-2", "d2", when)
    # Half undone is still applied: the other file is still where the run put it.
    assert moves.last_applied_run() == "run-2"

    moves.mark_undone("run-2", "d3", when)
    assert moves.last_applied_run() == "run-1"
    assert {m.undone_at for m in moves.moves_in_run("run-2")} == {when}


def test_one_document_moves_at_most_once_per_run(moves: SqliteFileMoveRepository) -> None:
    moves.record(make_move("run-1", "d1"))

    with pytest.raises(sqlite3.IntegrityError):
        moves.record(make_move("run-1", "d1"))


def test_the_same_document_can_move_again_in_a_later_run(
    moves: SqliteFileMoveRepository,
) -> None:
    moves.record(make_move("run-1", "d1"))
    moves.record(make_move("run-2", "d1"))

    assert len(moves.moves_in_run("run-1")) == len(moves.moves_in_run("run-2")) == 1


def test_placed_destinations_lists_only_done_rows_still_applied(
    moves: SqliteFileMoveRepository,
) -> None:
    moves.record(make_move("run-1", "d1"))
    moves.record(make_move("run-1", "d2"))  # stays pending: never reached the disk
    moves.record(make_move("run-1", "d3"))
    moves.mark_done("run-1", "d1")
    moves.mark_done("run-1", "d3")
    moves.mark_undone("run-1", "d3", datetime(2026, 9, 23, tzinfo=UTC))

    assert moves.placed_destinations() == {"d1": Path("/out/Contract/2026/d1.txt")}
