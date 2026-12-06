"""OrganizeService (OA-22, steps 3 and 4): plan, apply and undo on real files.

Every test works on a copy of the fixtures in tmp_path. The ticket's "Done when" is
test_plan_apply_undo_leaves_the_folder_exactly_as_it_started.
"""

from __future__ import annotations

import hashlib
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Document,
    FileType,
    MoveStatus,
    OrganizeStrategy,
    Summary,
)
from offline_analyzer.services.organize_service import OrganizeService
from offline_analyzer.storage.sqlite.database import Database
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteFileMoveRepository,
)

FIXTURES = ["lease.txt", "order.docx", "sample.pdf"]
CATEGORIES = {"lease.txt": "Contract", "order.docx": "Invoice", "sample.pdf": "Report"}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(root: Path) -> dict[str, str | bool]:
    """Every path under root, with its content hash (True for a folder)."""
    return {p.relative_to(root).as_posix(): (p.is_dir() or sha(p)) for p in sorted(root.rglob("*"))}


@pytest.fixture
def inbox(tmp_path: Path, fixtures_dir: Path) -> Path:
    folder = tmp_path / "inbox"
    folder.mkdir()
    for name in FIXTURES:
        shutil.copy2(fixtures_dir / name, folder / name)
    return folder


@pytest.fixture
def base(tmp_path: Path) -> Path:
    return tmp_path / "organized"


@pytest.fixture
def database(settings: Settings) -> Database:
    return build_container(settings).database


@pytest.fixture
def documents(database: Database) -> SqliteDocumentRepository:
    return SqliteDocumentRepository(database)


@pytest.fixture
def moves(database: Database) -> SqliteFileMoveRepository:
    return SqliteFileMoveRepository(database)


@pytest.fixture
def service(
    documents: SqliteDocumentRepository, moves: SqliteFileMoveRepository, base: Path
) -> OrganizeService:
    return OrganizeService(documents=documents, moves=moves, base=base)


def add(documents: SqliteDocumentRepository, path: Path, category: str | None) -> Document:
    document = Document(
        path=path,
        sha256=sha(path) if path.exists() else f"missing-{path}",
        file_type=FileType.TEXT,
        size_bytes=path.stat().st_size if path.exists() else 0,
        modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        category=category,
    )
    return documents.upsert(document)


@pytest.fixture
def library(inbox: Path, documents: SqliteDocumentRepository) -> dict[str, Document]:
    return {name: add(documents, inbox / name, CATEGORIES[name]) for name in FIXTURES}


# --- step 3: plan ---------------------------------------------------------------


def test_plan_touches_nothing(
    service: OrganizeService, library: dict[str, Document], inbox: Path, base: Path
) -> None:
    before = snapshot(inbox)

    plan = service.plan()

    assert len(plan.ready) == 3
    assert snapshot(inbox) == before
    assert not base.exists()


def test_plan_sees_every_document_not_just_the_first_hundred(
    service: OrganizeService, documents: SqliteDocumentRepository, tmp_path: Path
) -> None:
    folder = tmp_path / "many"
    folder.mkdir()
    for n in range(120):
        path = folder / f"{n:03}.txt"
        path.write_text(f"document {n}", encoding="utf-8")
        add(documents, path, "Contract")

    assert len(service.plan().items) == 120


def test_plan_carries_the_summary_confidence(
    service: OrganizeService,
    documents: SqliteDocumentRepository,
    library: dict[str, Document],
) -> None:
    lease = library["lease.txt"]
    documents.save_summary(
        Summary(document_id=lease.id, short="s", detailed="d", model="m", confidence=0.83)
    )

    confidence = {item.document_id: item.confidence for item in service.plan().items}

    assert confidence[lease.id] == 0.83
    assert confidence[library["order.docx"].id] is None


def test_plan_skips_documents_a_live_copy_run_already_placed(
    service: OrganizeService, library: dict[str, Document]
) -> None:
    service.apply(service.plan(), OrganizeStrategy.COPY)

    plan = service.plan()

    assert plan.ready == []
    assert {item.reason for item in plan.items} == {"already organized"}


# --- step 4: apply --------------------------------------------------------------


def test_copy_places_files_and_keeps_the_originals(
    service: OrganizeService,
    moves: SqliteFileMoveRepository,
    library: dict[str, Document],
    base: Path,
) -> None:
    report = service.apply(service.plan(), OrganizeStrategy.COPY)

    assert len(report.placed) == 3 and report.skipped == []
    assert len({move.run_id for move in report.placed}) == 1
    for move in report.placed:
        assert move.source.exists()
        assert sha(move.destination) == sha(move.source) == move.sha256
    assert (base / "Contract" / "2024" / "lease.txt").exists()

    logged = moves.moves_in_run(report.run_id)
    assert {move.status for move in logged} == {MoveStatus.DONE}


def test_move_relocates_files_and_updates_the_library(
    service: OrganizeService,
    documents: SqliteDocumentRepository,
    library: dict[str, Document],
    inbox: Path,
) -> None:
    report = service.apply(service.plan(), OrganizeStrategy.MOVE)

    assert list(inbox.iterdir()) == []
    for move in report.placed:
        assert move.destination.exists()
        stored = documents.get(move.document_id)
        assert stored is not None and stored.path == move.destination


def test_apply_never_overwrites_a_file_that_appeared_after_planning(
    service: OrganizeService, library: dict[str, Document], base: Path
) -> None:
    plan = service.plan()
    squatter = base / "Contract" / "2024" / "lease.txt"
    squatter.parent.mkdir(parents=True)
    squatter.write_text("someone else's file", encoding="utf-8")

    report = service.apply(plan, OrganizeStrategy.COPY)

    assert squatter.read_text(encoding="utf-8") == "someone else's file"
    assert [s.reason for s in report.skipped] == ["destination taken since planning"]
    assert len(report.placed) == 2


def test_apply_only_acts_on_rows_left_in_the_plan(
    service: OrganizeService, library: dict[str, Document], base: Path
) -> None:
    # What the Organize screen does when someone unticks a row.
    plan = service.plan()
    keep = library["lease.txt"].id
    plan.items = [item for item in plan.items if item.document_id == keep]

    report = service.apply(plan, OrganizeStrategy.COPY)

    assert [move.document_id for move in report.placed] == [keep]


# --- step 4: undo ---------------------------------------------------------------


@pytest.mark.parametrize("strategy", list(OrganizeStrategy))
def test_plan_apply_undo_leaves_the_folder_exactly_as_it_started(
    service: OrganizeService,
    documents: SqliteDocumentRepository,
    library: dict[str, Document],
    inbox: Path,
    base: Path,
    strategy: OrganizeStrategy,
) -> None:
    before = snapshot(inbox)
    paths_before = {d.id: d.path for d in documents.list_all()}

    service.apply(service.plan(), strategy)
    report = service.undo_last()

    assert len(report.restored) == 3 and report.skipped == []
    assert snapshot(inbox) == before
    assert {d.id: d.path for d in documents.list_all()} == paths_before
    assert list(base.iterdir()) == []  # the category and year folders are gone too


def test_undo_only_reverses_the_last_run(
    service: OrganizeService, library: dict[str, Document]
) -> None:
    lease = library["lease.txt"].id
    first_plan = service.plan()
    first_plan.items = [i for i in first_plan.items if i.document_id == lease]
    first = service.apply(first_plan, OrganizeStrategy.COPY)
    second = service.apply(service.plan(), OrganizeStrategy.COPY)  # the other two
    assert len(first.placed) == 1 and len(second.placed) == 2

    assert service.undo_last().run_id == second.run_id
    assert all(move.destination.exists() for move in first.placed)
    assert not any(move.destination.exists() for move in second.placed)

    assert service.undo_last().run_id == first.run_id
    assert service.undo_last().run_id is None


def test_undo_keeps_a_copy_someone_edited(
    service: OrganizeService, library: dict[str, Document]
) -> None:
    report = service.apply(service.plan(), OrganizeStrategy.COPY)
    edited = next(m for m in report.placed if m.destination.name == "lease.txt")
    edited.destination.write_text("changed after organizing", encoding="utf-8")

    undo = service.undo_last()

    assert edited.destination.exists()
    assert [s.document_id for s in undo.skipped] == [edited.document_id]
    assert len(undo.restored) == 2


def test_undo_never_overwrites_the_original_location(
    service: OrganizeService, library: dict[str, Document], inbox: Path
) -> None:
    report = service.apply(service.plan(), OrganizeStrategy.MOVE)
    (inbox / "lease.txt").write_text("a new file with the old name", encoding="utf-8")

    undo = service.undo_last()

    assert (inbox / "lease.txt").read_text(encoding="utf-8") == "a new file with the old name"
    moved = next(m for m in report.placed if m.source.name == "lease.txt")
    assert moved.destination.exists()
    assert [s.document_id for s in undo.skipped] == [moved.document_id]


def test_undo_with_nothing_applied_does_nothing(service: OrganizeService) -> None:
    report = service.undo_last()

    assert report.run_id is None and report.restored == [] and report.skipped == []


def test_a_move_is_a_change_to_the_document_and_a_copy_is_not(
    service: OrganizeService, documents: SqliteDocumentRepository, library: dict[str, Document]
) -> None:
    """Modified in Documents (Task 37): Organize moving a file is a change made here."""
    service.apply(service.plan(), OrganizeStrategy.COPY)
    assert all(d.changed_at is None for d in documents.list_all())
    service.undo_last()

    service.apply(service.plan(), OrganizeStrategy.MOVE)
    assert all(d.changed_at is not None for d in documents.list_all())
