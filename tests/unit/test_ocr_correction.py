"""Saving OCR corrections (OA-28).

The ticket's "Done when" is three things, and
`test_correcting_a_word_changes_the_page_and_search_and_keeps_the_original` asserts
all three at once: the page changes, search finds the corrected word, and the reader's
version is still recoverable.

The rest is mostly about what a correction must *not* quietly destroy -- the original
after a second edit, and the document's entity mentions.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import LlmSection, NerSection, ProcessingSection, Settings
from offline_analyzer.core.models import (
    Document,
    DocumentStatus,
    Entity,
    ExtractedPage,
    FileType,
    Mention,
    OcrWord,
    SearchMode,
)
from offline_analyzer.nlp.ner.llm_ner import LlmEntityExtractor
from offline_analyzer.services.entity_service import EntityService
from offline_analyzer.services.ingest_service import IngestService
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteJobRepository,
)
from tests.fakes import ScriptedModel

#: What a scan of "Al-Masri" often comes back as.
MISREAD = "The tenant Al-Masn shall pay rent monthly."
CORRECTED = "The tenant Al-Masri shall pay rent monthly."


@pytest.fixture
def container(settings: Settings):  # type: ignore[no-untyped-def]
    """A build with no entity stage, stated here rather than inherited from
    `config/default.toml`: `[ner] enabled` is a deployment choice, and when it is on
    a correction re-reads the changed chunk, which is the opposite of what
    `test_without_an_entity_stage_...` is about. The test that wants a stage builds
    its own `IngestService` with one.
    """
    return build_container(settings.model_copy(update={"ner": NerSection(enabled=False)}))


@pytest.fixture
def documents(container) -> SqliteDocumentRepository:  # type: ignore[no-untyped-def]
    return SqliteDocumentRepository(container.database)


@pytest.fixture
def ingest(container) -> IngestService:  # type: ignore[no-untyped-def]
    return container.ingest


@pytest.fixture
def document(documents: SqliteDocumentRepository, ingest: IngestService) -> Document:
    """One scanned document, imported: a page the reader was unsure of, chunked and
    searchable, exactly as it would be after an import."""
    document = Document(
        path=Path("/in/lease.pdf"),
        sha256="sha-lease",
        file_type=FileType.PDF,
        size_bytes=1000,
        modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        title="lease",
        language="en",
        category="Contract",
        status=DocumentStatus.INDEXED,
    )
    documents.save_document(
        document,
        pages=[
            ExtractedPage(
                number=1,
                text=MISREAD,
                ocr_used=True,
                ocr_confidence=0.71,
                ocr_words=[OcrWord(text="Al-Masn", confidence=0.4)],
            ),
            ExtractedPage(number=2, text="Signed in Dubai.", ocr_used=True, ocr_confidence=0.9),
        ],
    )
    ingest.reindex(document)  # chunk and index it, the way an import would
    return document


def found(container, word: str) -> list[str]:  # type: ignore[no-untyped-def]
    return [r.document_id for r in container.search.search(word, mode=SearchMode.KEYWORD)]


# --- the ticket's "Done when" ---------------------------------------------------


def test_correcting_a_word_changes_the_page_and_search_and_keeps_the_original(
    container, documents: SqliteDocumentRepository, ingest: IngestService, document: Document
) -> None:  # type: ignore[no-untyped-def]
    assert found(container, "Al-Masri") == []
    assert found(container, "Al-Masn") == [document.id]

    page = ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    # 1. the page changed
    assert page.text == CORRECTED
    # 2. search finds the corrected word, and no longer the misreading
    assert found(container, "Al-Masri") == [document.id]
    assert found(container, "Al-Masn") == []
    # 3. the original is still recoverable
    assert page.original_text == MISREAD


def test_a_correction_records_who_and_when(ingest: IngestService, document: Document) -> None:
    before = datetime.now(UTC)

    page = ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    assert page.corrected_by == "ali"
    assert page.corrected_at is not None and page.corrected_at >= before.replace(microsecond=0)
    assert page.corrected is True


def test_an_untouched_page_is_not_marked_corrected(
    documents: SqliteDocumentRepository, ingest: IngestService, document: Document
) -> None:
    ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    [_, second] = documents.get_pages(document.id)

    assert second.corrected is False
    assert second.original_text is None


# --- the original survives -------------------------------------------------------


def test_correcting_twice_still_recovers_the_readers_version(
    ingest: IngestService, document: Document
) -> None:
    """The failure this guards: keeping "what was there before" on every edit makes
    the original the previous correction, so the machine's reading is lost on the
    second pass -- exactly when someone is working hard on a difficult page."""
    ingest.correct_page(document, 1, "A first attempt at the line.", corrected_by="ali")

    page = ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    assert page.text == CORRECTED
    assert page.original_text == MISREAD


def test_a_correction_can_be_undone(container, ingest: IngestService, document: Document) -> None:  # type: ignore[no-untyped-def]
    ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    restored = ingest.restore_page(document, 1)

    assert restored is not None
    assert restored.text == MISREAD
    assert restored.original_text is None and restored.corrected is False
    # Search follows it back, or the undo would only be half done.
    assert found(container, "Al-Masn") == [document.id]
    assert found(container, "Al-Masri") == []


def test_undoing_a_page_nobody_corrected_does_nothing(
    ingest: IngestService, document: Document
) -> None:
    assert ingest.restore_page(document, 2) is None


def test_corrected_pages_are_listed_for_the_badge(
    documents: SqliteDocumentRepository, ingest: IngestService, document: Document
) -> None:
    ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    corrected = documents.corrected_pages(document.id)

    assert [p.number for p in corrected] == [1]


def test_correcting_a_page_that_is_not_there_says_so(
    ingest: IngestService, document: Document
) -> None:
    with pytest.raises(KeyError, match="No page 99"):
        ingest.correct_page(document, 99, "text", corrected_by="ali")


# --- what a correction does to the rest ------------------------------------------


def test_the_per_word_underlines_go_with_the_text_they_described(
    documents: SqliteDocumentRepository, ingest: IngestService, document: Document
) -> None:
    """Otherwise the screen keeps underlining a word somebody has just fixed."""
    ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    [first, _] = documents.get_pages(document.id)

    assert first.ocr_words == []
    # The page-level score stays: it still describes how the scan was read.
    assert first.ocr_confidence == 0.71


def test_re_chunking_replaces_rather_than_doubles(
    documents: SqliteDocumentRepository, ingest: IngestService, document: Document
) -> None:
    before = len(documents.get_chunks(document.id))

    ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    assert len(documents.get_chunks(document.id)) == before


def test_the_other_pages_are_untouched(
    container, ingest: IngestService, document: Document
) -> None:  # type: ignore[no-untyped-def]
    ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    assert found(container, "Dubai") == [document.id]


def test_without_an_entity_stage_a_changed_chunk_returns_to_the_backfill_queue(
    container, ingest: IngestService, document: Document
) -> None:  # type: ignore[no-untyped-def]
    """This document is one chunk, and the correction changes it, so its mentions go
    (`mentions.chunk_id` cascades). This build has no entity stage to re-read it, so
    the document is no longer marked extracted and `entities backfill` picks it up."""
    entities = SqliteEntityRepository(container.database)
    entities.mark_extracted(document.id)
    person = entities.upsert_entity(Entity(entity_type="PERSON", canonical_name="Al-Masn"))
    [chunk] = container.documents.get_chunks(document.id)[:1]
    entities.record_mentions(
        [
            Mention(
                text="Al-Masn",
                entity_type="PERSON",
                document_id=document.id,
                chunk_id=chunk.id,
                page=1,
            )
        ],
        [person.id],
    )
    assert entities.document_has_mentions(document.id)

    ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    assert entities.document_has_mentions(document.id) is False
    assert entities.is_extracted(document.id) is False
    # The entity itself survives; only the evidence tying it to this document went.
    assert [e.canonical_name for e in entities.list_entities()] == ["Al-Masn"]


def test_a_correction_keeps_what_the_unchanged_chunks_knew(
    settings: Settings,
) -> None:
    """Every chunk used to be deleted and re-cut, and the cascade took all of the
    document's mentions for a one-word fix. Now only the changed chunk is replaced
    and re-read; the other keeps its row, its mentions and its place."""
    small = settings.model_copy(
        update={"processing": ProcessingSection(chunk_size_tokens=12, chunk_overlap_tokens=0)}
    )
    container = build_container(small)
    documents = SqliteDocumentRepository(container.database)
    store = SqliteEntityRepository(container.database)
    model = ScriptedModel(
        [
            ScriptedModel.entities({"text": "Al-Masn", "type": "PERSON"}),
            ScriptedModel.entities({"text": "Acme Holdings", "type": "ORGANIZATION"}),
            ScriptedModel.entities({"text": "Al-Masri", "type": "PERSON"}),
        ]
    )
    section = NerSection(entity_types=["PERSON", "ORGANIZATION"])
    entities = EntityService(
        documents=documents,
        entities=store,
        extractor=LlmEntityExtractor(model, llm=LlmSection(), ner=section),
        match_threshold=section.match_threshold,
        candidate_threshold=section.candidate_threshold,
    )
    ingest = IngestService(
        settings=small,
        registry=container.extractors,
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=lambda text: len(text.split()),
        chunk_entities=entities,
    )
    document = Document(
        path=Path("/in/lease.pdf"),
        sha256="sha-lease",
        file_type=FileType.PDF,
        size_bytes=1000,
        modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        title="lease",
        status=DocumentStatus.INDEXED,
    )
    documents.save_document(
        document,
        pages=[
            ExtractedPage(number=1, text=MISREAD, ocr_used=True, ocr_confidence=0.7),
            ExtractedPage(number=2, text="Signed in Dubai for Acme Holdings, the landlord."),
        ],
    )
    ingest.reindex(document)
    entities.extract(document)
    first, second = documents.get_chunks(document.id)

    ingest.correct_page(document, 1, CORRECTED, corrected_by="ali")

    after = documents.get_chunks(document.id)
    assert after[1].id == second.id  # page 2's chunk kept its row
    assert after[0].id != first.id
    assert len(model.prompts) == 3  # two at first, then only the changed chunk
    names = {e.canonical_name for e in store.list_entities() if store.mention_counts(e.id)[0]}
    assert names == {"Acme Holdings", "Al-Masri"}
    assert store.is_extracted(document.id)


# --- Arabic ----------------------------------------------------------------------


def test_an_arabic_correction_round_trips(
    container, documents: SqliteDocumentRepository, ingest: IngestService
) -> None:  # type: ignore[no-untyped-def]
    """The case this feature is for: a vision model that produced almost the right
    Arabic word."""
    document = Document(
        path=Path("/in/عقد.pdf"),
        sha256="sha-arabic",
        file_type=FileType.PDF,
        size_bytes=500,
        modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        title="عقد",
        language="ar",
        status=DocumentStatus.INDEXED,
    )
    documents.save_document(
        document,
        pages=[ExtractedPage(number=1, text="عقد ايجار بين الطرفين", ocr_used=True)],
    )
    ingest.reindex(document)

    page = ingest.correct_page(document, 1, "عقد إيجار بين الطرفين", corrected_by="ali")

    assert page.text == "عقد إيجار بين الطرفين"
    assert page.original_text == "عقد ايجار بين الطرفين"
    assert found(container, "الطرفين") == [document.id]
