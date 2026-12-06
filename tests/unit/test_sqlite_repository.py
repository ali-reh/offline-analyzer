from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DocumentStatus,
    ExtractedPage,
    FileType,
    Summary,
)
from offline_analyzer.core.ports import DocumentRepository
from offline_analyzer.storage.sqlite.database import Database
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository


@pytest.fixture
def database(settings: Settings) -> Database:
    return build_container(settings).database


@pytest.fixture
def connection(database: Database) -> sqlite3.Connection:
    return database.connection


@pytest.fixture
def repository(database: Database) -> SqliteDocumentRepository:
    return SqliteDocumentRepository(database)


def make_document(
    *,
    document_id: str = "document-1",
    sha256: str = "hash-1",
    status: DocumentStatus = DocumentStatus.EXTRACTED,
    modified_at: datetime = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
) -> Document:
    return Document(
        id=document_id,
        path=Path("C:/docs/sample.txt"),
        sha256=sha256,
        file_type=FileType.TEXT,
        size_bytes=42,
        modified_at=modified_at,
        status=status,
    )


def make_pages() -> list[ExtractedPage]:
    return [
        ExtractedPage(number=1, text="first page"),
        ExtractedPage(number=2, text="second page", ocr_used=True, ocr_confidence=0.91),
    ]


def make_chunks(document_id: str) -> list[Chunk]:
    return [
        Chunk(
            id="chunk-1",
            document_id=document_id,
            index=0,
            text="first page",
            page_start=1,
            page_end=1,
            token_count=2,
        ),
        Chunk(
            id="chunk-2",
            document_id=document_id,
            index=1,
            text="second page",
            page_start=2,
            page_end=2,
            token_count=2,
        ),
    ]


# --- the acceptance criterion ----------------------------------------------


def test_sqlite_repository_round_trips_document_pages_and_chunks(
    repository: SqliteDocumentRepository,
) -> None:
    document = make_document()
    pages = make_pages()
    chunks = make_chunks(document.id)

    repository.upsert(document)
    repository.save_pages(document.id, pages)
    repository.save_chunks(document.id, chunks)

    stored = repository.get(document.id)
    assert stored is not None
    assert stored.modified_at == document.modified_at
    assert stored.modified_at.tzinfo == UTC
    assert repository.get_pages(document.id) == pages
    assert repository.get_chunks(document.id) == chunks


def test_save_document_round_trips_everything_at_once(
    repository: SqliteDocumentRepository,
) -> None:
    document = make_document()
    pages = make_pages()
    chunks = make_chunks(document.id)
    summary = Summary(
        document_id=document.id,
        short="a lease",
        detailed="a lease, at length",
        keywords=["lease", "2024"],
        model="qwen2.5",
    )

    repository.save_document(document, pages=pages, chunks=chunks, summary=summary)

    assert repository.get(document.id) == document
    assert repository.get_pages(document.id) == pages
    assert repository.get_chunks(document.id) == chunks
    assert repository.get_summary(document.id) == summary


# --- one transaction per document -------------------------------------------


def test_save_document_writes_all_or_nothing(
    repository: SqliteDocumentRepository, connection: sqlite3.Connection
) -> None:
    """Two chunks claiming the same index violate UNIQUE (document_id, idx)."""
    document = make_document()
    clashing = make_chunks(document.id)
    clashing[1] = clashing[1].model_copy(update={"index": 0})

    with pytest.raises(sqlite3.IntegrityError):
        repository.save_document(document, pages=make_pages(), chunks=clashing)

    assert repository.get(document.id) is None
    assert connection.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0


def test_save_document_leaves_omitted_parts_untouched(
    repository: SqliteDocumentRepository,
) -> None:
    document = make_document()
    pages = make_pages()
    repository.save_document(document, pages=pages, chunks=make_chunks(document.id))

    repository.save_document(make_document(status=DocumentStatus.INDEXED))

    stored = repository.get(document.id)
    assert stored is not None
    assert stored.status is DocumentStatus.INDEXED
    assert repository.get_pages(document.id) == pages


# --- timestamps -------------------------------------------------------------


def test_timestamps_are_stored_as_iso_8601_utc(
    repository: SqliteDocumentRepository, connection: sqlite3.Connection
) -> None:
    riyadh = timezone(timedelta(hours=3))
    repository.upsert(make_document(modified_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=riyadh)))

    stored = connection.execute("SELECT modified_at FROM documents").fetchone()[0]
    assert stored == "2026-01-02T00:04:05+00:00"


def test_naive_timestamps_are_read_as_utc_not_local(
    repository: SqliteDocumentRepository, connection: sqlite3.Connection
) -> None:
    """Shifting a naive value by the machine's offset would silently move the date."""
    repository.upsert(make_document(modified_at=datetime(2026, 1, 2, 3, 4, 5)))

    stored = connection.execute("SELECT modified_at FROM documents").fetchone()[0]
    assert stored == "2026-01-02T03:04:05+00:00"


# --- replace, don't accumulate ----------------------------------------------


def test_re_saving_replaces_pages_and_chunks(repository: SqliteDocumentRepository) -> None:
    document = make_document()
    repository.save_document(document, pages=make_pages(), chunks=make_chunks(document.id))

    repository.save_document(
        document,
        pages=[ExtractedPage(number=1, text="only page")],
        chunks=[
            Chunk(
                id="chunk-9",
                document_id=document.id,
                index=0,
                text="only chunk",
                page_start=1,
                page_end=1,
                token_count=2,
            )
        ],
    )

    assert [page.text for page in repository.get_pages(document.id)] == ["only page"]
    assert [chunk.id for chunk in repository.get_chunks(document.id)] == ["chunk-9"]


def test_chunks_stay_searchable_after_being_replaced(
    repository: SqliteDocumentRepository, connection: sqlite3.Connection
) -> None:
    """The FTS triggers must retract the old rows, or search returns deleted text."""
    document = make_document()
    repository.save_document(document, chunks=make_chunks(document.id))
    repository.save_document(
        document,
        chunks=[
            Chunk(
                id="chunk-9",
                document_id=document.id,
                index=0,
                text="replacement text",
                page_start=1,
                page_end=1,
                token_count=2,
            )
        ],
    )

    hits = connection.execute(
        "SELECT text FROM chunks_fts WHERE chunks_fts MATCH ?", ("page OR replacement",)
    ).fetchall()
    assert [row[0] for row in hits] == ["replacement text"]


# --- summaries and keywords -------------------------------------------------


def test_save_summary_fills_the_keyword_join_table(
    repository: SqliteDocumentRepository, connection: sqlite3.Connection
) -> None:
    document = make_document()
    summary = Summary(
        document_id=document.id,
        short="s",
        detailed="d",
        keywords=["Lease", "budget", "lease ", "  "],
        model="qwen2.5",
    )

    repository.save_document(document, summary=summary)

    linked = connection.execute(
        """
        SELECT k.keyword FROM document_keywords dk
        JOIN keywords k ON k.id = dk.keyword_id
        WHERE dk.document_id = ? ORDER BY k.keyword
        """,
        (document.id,),
    ).fetchall()
    # "lease " folds into "Lease" (UNIQUE COLLATE NOCASE), blanks are dropped.
    assert [row[0] for row in linked] == ["budget", "Lease"]
    assert repository.get_summary(document.id) == summary


def test_re_summarizing_replaces_keyword_links(
    repository: SqliteDocumentRepository, connection: sqlite3.Connection
) -> None:
    document = make_document()
    repository.upsert(document)
    repository.save_summary(
        Summary(document_id=document.id, short="s", detailed="d", keywords=["old"], model="m")
    )
    repository.save_summary(
        Summary(document_id=document.id, short="s", detailed="d", keywords=["new"], model="m")
    )

    linked = connection.execute(
        """
        SELECT k.keyword FROM document_keywords dk
        JOIN keywords k ON k.id = dk.keyword_id
        WHERE dk.document_id = ?
        """,
        (document.id,),
    ).fetchall()
    assert [row[0] for row in linked] == ["new"]


def test_get_summary_returns_none_when_absent(repository: SqliteDocumentRepository) -> None:
    assert repository.get_summary("nobody") is None


# --- lookups ----------------------------------------------------------------


def test_lookup_by_hash_and_status(repository: SqliteDocumentRepository) -> None:
    extracted = make_document(document_id="d1", sha256="hash-a")
    indexed = make_document(document_id="d2", sha256="hash-b", status=DocumentStatus.INDEXED)
    repository.upsert(extracted)
    repository.upsert(indexed)

    assert repository.get_by_hash("hash-b") == indexed
    assert repository.get_by_hash("missing") is None
    assert [d.id for d in repository.list_documents(status="indexed")] == ["d2"]
    assert len(repository.list_documents()) == 2


def test_repository_satisfies_the_port(repository: SqliteDocumentRepository) -> None:
    """Static conformance: mypy fails here if the class drifts from the protocol."""
    port: DocumentRepository = repository

    assert port.get("missing") is None
