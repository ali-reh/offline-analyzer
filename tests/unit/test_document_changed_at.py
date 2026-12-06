"""Modified in Documents moves when a person changes a document here (Task 37), and
the file's own date -- what Organize and the date filter go by -- does not."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import Document, DocumentStatus, ExtractedPage, FileType, Summary
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository

FILE_DATE = datetime(2024, 3, 1, tzinfo=UTC)


def _library(settings: Settings, tmp_path) -> SqliteDocumentRepository:  # type: ignore[no-untyped-def]
    documents = SqliteDocumentRepository(build_container(settings).database)
    documents.upsert(
        Document(
            id="d",
            path=tmp_path / "d.txt",
            sha256="d",
            file_type=FileType.TEXT,
            size_bytes=1,
            modified_at=FILE_DATE,
            status=DocumentStatus.SUMMARIZED,
        )
    )
    return documents


def _recent(moment: datetime | None) -> bool:
    return moment is not None and datetime.now(UTC) - moment < timedelta(minutes=1)


def test_importing_is_not_a_change_and_the_file_date_shows(settings: Settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    document = _library(settings, tmp_path).get("d")
    assert document is not None
    assert document.changed_at is None and document.last_modified == FILE_DATE


def test_a_change_shows_as_modified_and_leaves_the_file_date(settings: Settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    documents = _library(settings, tmp_path)
    documents.touch("d")
    document = documents.get("d")
    assert document is not None and _recent(document.changed_at)
    assert document.modified_at == FILE_DATE  # Organize's year, the date filter's date
    assert document.last_modified == document.changed_at

    documents.upsert(document.model_copy(update={"category": "Leases", "changed_at": None}))
    assert documents.get("d").changed_at == document.changed_at  # type: ignore[union-attr]  # upsert never clears it


def test_saving_text_corrections_and_finishing_a_review_are_changes(
    settings: Settings, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    documents = _library(settings, tmp_path)
    documents.save_pages("d", [ExtractedPage(number=1, text="helo")])
    assert documents.save_changes("d", saved_by="me") == 0
    assert documents.get("d").changed_at is None  # type: ignore[union-attr]  # nothing to save

    documents.correct_page("d", 1, "hello", corrected_by="me")
    documents.save_changes("d", saved_by="me")
    assert _recent(documents.get("d").changed_at)  # type: ignore[union-attr]

    other = _library(settings, tmp_path)
    other.save_summary(Summary(document_id="d", short="s", detailed="d", model="m"))
    other.mark_reviewed("d")
    assert _recent(other.get("d").changed_at)  # type: ignore[union-attr]
