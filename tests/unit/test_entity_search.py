"""Search inside one entity (OA-51).

The ticket's "Done when" is `test_lease_inside_one_company_returns_only_its_documents`:
the same query answers differently inside an entity than outside it.

Three things this pins down beyond that:

* the narrowing reaches all three modes, because it goes through the one predicate
  builder keyword and semantic already share;
* a result from inside an entity is an ordinary `SearchResult`, so the screen keeps
  one result list;
* the entity's own facts -- roles, connections, and the dates they were true -- are
  matchable, and each one resolves to the chunk that evidenced it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DocumentStatus,
    Entity,
    EntityRelation,
    EntityState,
    FileType,
    Mention,
    SearchFilters,
    SearchMode,
    SearchResult,
)
from offline_analyzer.search.keyword import KeywordSearch
from offline_analyzer.search.semantic import SemanticSearch
from offline_analyzer.services.entity_service import EntityService
from offline_analyzer.services.search_service import SearchService
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository
from tests.fakes import BagOfWordsEmbedder

LEASE = "Lease agreement. The tenant shall pay rent of 4500 monthly."
INVOICE = "Invoice. The amount due is 4500 on receipt."
GLOBEX_LEASE = "Lease agreement for the Globex premises."
UNRELATED = "Lease of a photocopier, nothing to do with anyone."


@pytest.fixture
def container(settings: Settings):  # type: ignore[no-untyped-def]
    return build_container(settings)


@pytest.fixture
def documents(container) -> SqliteDocumentRepository:  # type: ignore[no-untyped-def]
    return SqliteDocumentRepository(container.database)


@pytest.fixture
def entities(container) -> SqliteEntityRepository:  # type: ignore[no-untyped-def]
    return SqliteEntityRepository(container.database)


@pytest.fixture
def search(container, documents: SqliteDocumentRepository) -> SearchService:  # type: ignore[no-untyped-def]
    return SearchService(
        documents=documents,
        keyword=KeywordSearch(container.database, documents),
        semantic=SemanticSearch(container.database, BagOfWordsEmbedder()),
    )


def add(
    documents: SqliteDocumentRepository,
    name: str,
    text: str,
    *,
    category: str = "Contract",
    file_type: FileType = FileType.TEXT,
    modified: datetime = datetime(2024, 5, 1, tzinfo=UTC),
) -> tuple[Document, Chunk]:
    document = Document(
        id=name,
        path=Path(f"/in/{name}.txt"),
        sha256=f"sha-{name}",
        file_type=file_type,
        size_bytes=len(text.encode()),
        modified_at=modified,
        title=name,
        language="en",
        category=category,
        status=DocumentStatus.INDEXED,
    )
    chunk = Chunk(
        id=f"chunk-{name}",
        document_id=document.id,
        index=0,
        text=text,
        page_start=1,
        page_end=1,
        token_count=len(text.split()),
    )
    documents.save_document(document, chunks=[chunk])
    return document, chunk


def mention(entity_type: str, document_id: str, chunk_id: str, text: str) -> Mention:
    return Mention(
        text=text,
        entity_type=entity_type,
        document_id=document_id,
        chunk_id=chunk_id,
        page=1,
        char_start=0,
        char_end=len(text),
        confidence=0.95,
    )


@pytest.fixture
def library(
    documents: SqliteDocumentRepository, entities: SqliteEntityRepository
) -> dict[str, str]:
    """Two companies, a document each, one they share nothing with, and facts on the
    first: a role that was true from 2019 and a signatory from 2024."""
    acme = entities.upsert_entity(
        Entity(entity_type="ORGANIZATION", canonical_name="Acme Holdings")
    )
    globex = entities.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Globex"))
    ahmed = entities.upsert_entity(Entity(entity_type="PERSON", canonical_name="Ahmed Al-Masri"))

    lease_doc, lease_chunk = add(documents, "acme-lease", LEASE)
    invoice_doc, invoice_chunk = add(documents, "acme-invoice", INVOICE, category="Invoice")
    globex_doc, globex_chunk = add(documents, "globex-lease", GLOBEX_LEASE)
    add(documents, "photocopier", UNRELATED, category="Invoice")

    entities.record_mentions(
        [
            mention("ORGANIZATION", lease_doc.id, lease_chunk.id, "Acme Holdings"),
            mention("ORGANIZATION", invoice_doc.id, invoice_chunk.id, "Acme Holdings"),
            mention("ORGANIZATION", globex_doc.id, globex_chunk.id, "Globex"),
        ],
        [acme.id, acme.id, globex.id],
    )
    entities.record_state(
        EntityState(
            entity_id=acme.id,
            attributes={"role": "landlord", "sector": "property"},
            valid_from=datetime(2019, 1, 1, tzinfo=UTC),
            source_document_id=lease_doc.id,
            source_chunk_id=lease_chunk.id,
        )
    )
    entities.record_relation(
        EntityRelation(
            source_entity_id=ahmed.id,
            target_entity_id=acme.id,
            relation_type="SIGNATORY_OF",
            valid_from=datetime(2024, 3, 1, tzinfo=UTC),
            source_document_id=lease_doc.id,
            confidence=0.9,
        )
    )
    return {"acme": acme.id, "globex": globex.id, "ahmed": ahmed.id}


@pytest.fixture
def service(
    documents: SqliteDocumentRepository,
    entities: SqliteEntityRepository,
    search: SearchService,
    container,  # type: ignore[no-untyped-def]
) -> EntityService:
    from offline_analyzer.config.settings import LlmSection, NerSection
    from offline_analyzer.nlp.ner.llm_ner import LlmEntityExtractor
    from tests.fakes import ScriptedModel

    return EntityService(
        documents=documents,
        entities=entities,
        extractor=LlmEntityExtractor(ScriptedModel("{}"), llm=LlmSection(), ner=NerSection()),
        match_threshold=0.87,
        candidate_threshold=0.75,
        search=search,
    )


def ids(results: list[SearchResult]) -> list[str]:
    return [r.document_id for r in results]


# --- the ticket's "Done when" ---------------------------------------------------


def test_lease_inside_one_company_returns_only_its_documents(
    service: EntityService, search: SearchService, library: dict[str, str]
) -> None:
    everywhere = search.search("lease", mode=SearchMode.KEYWORD)

    inside = service.search_within(library["acme"], "lease", mode=SearchMode.KEYWORD)

    assert ids(inside) == ["acme-lease"]
    # The same query outside the entity returns more, which is the point.
    assert set(ids(everywhere)) > set(ids(inside))
    assert "globex-lease" in ids(everywhere) and "photocopier" in ids(everywhere)


def test_the_other_company_gets_its_own_answer(
    service: EntityService, library: dict[str, str]
) -> None:
    inside = service.search_within(library["globex"], "lease", mode=SearchMode.KEYWORD)

    assert ids(inside) == ["globex-lease"]


def test_an_entity_with_no_documents_finds_nothing(
    service: EntityService, entities: SqliteEntityRepository, library: dict[str, str]
) -> None:
    lonely = entities.upsert_entity(Entity(entity_type="ORGANIZATION", canonical_name="Nobody"))

    assert service.search_within(lonely.id, "lease", mode=SearchMode.KEYWORD) == []


# --- the same shape, modes and filters ------------------------------------------


def test_a_result_is_an_ordinary_search_result(
    service: EntityService, library: dict[str, str]
) -> None:
    """Requirement 3: the screen reuses one result list."""
    [result] = service.search_within(library["acme"], "lease", mode=SearchMode.KEYWORD)

    assert isinstance(result, SearchResult)
    assert result.title == "acme-lease"
    assert result.path == Path("/in/acme-lease.txt")
    assert result.page_count >= 0
    assert result.match_type in set(SearchMode)


@pytest.mark.parametrize("mode", list(SearchMode))
def test_every_mode_narrows_to_the_entity(
    service: EntityService, library: dict[str, str], mode: SearchMode
) -> None:
    """The narrowing rides the predicate builder keyword and semantic already share,
    so no mode can quietly search the whole library."""
    inside = service.search_within(library["acme"], "lease", mode=mode)

    assert "globex-lease" not in ids(inside)
    assert "photocopier" not in ids(inside)


def test_the_filter_bar_still_applies_inside_an_entity(
    service: EntityService, library: dict[str, str]
) -> None:
    both = service.search_within(library["acme"], "4500", mode=SearchMode.KEYWORD)
    assert set(ids(both)) == {"acme-lease", "acme-invoice"}

    invoices = service.search_within(
        library["acme"],
        "4500",
        mode=SearchMode.KEYWORD,
        filters=SearchFilters(categories=["Invoice"]),
    )

    assert ids(invoices) == ["acme-invoice"]


def test_a_date_filter_narrows_inside_an_entity(
    service: EntityService, documents: SqliteDocumentRepository, library: dict[str, str]
) -> None:
    add(documents, "acme-old", LEASE, modified=datetime(2019, 1, 1, tzinfo=UTC))

    recent = service.search_within(
        library["acme"],
        "lease",
        mode=SearchMode.KEYWORD,
        filters=SearchFilters(modified_from=datetime(2024, 1, 1, tzinfo=UTC)),
    )

    assert "acme-old" not in ids(recent)


def test_the_caller_is_not_asked_to_set_the_entity_filter(
    service: EntityService, library: dict[str, str]
) -> None:
    """Passing filters must not silently drop the narrowing: the entity is the one
    thing a search inside an entity cannot be without."""
    inside = service.search_within(
        library["acme"],
        "lease",
        mode=SearchMode.KEYWORD,
        filters=SearchFilters(categories=["Contract"]),
    )

    assert ids(inside) == ["acme-lease"]


def test_the_filter_can_be_used_directly_on_a_plain_search(
    search: SearchService, library: dict[str, str]
) -> None:
    """`SearchFilters.entity_id` is the whole mechanism, so it works without the
    entity service too -- which is what keeps all three modes honest."""
    inside = search.search(
        "lease", mode=SearchMode.KEYWORD, filters=SearchFilters(entity_id=library["acme"])
    )

    assert ids(inside) == ["acme-lease"]


# --- the entity's own facts ------------------------------------------------------


def test_a_role_the_documents_never_say_is_still_matchable(
    service: EntityService, search: SearchService, library: dict[str, str]
) -> None:
    """Requirement 4. No document text contains "landlord"; the entity's recorded
    state does, and that is a real answer to a question asked inside the entity."""
    assert search.search("landlord", mode=SearchMode.KEYWORD) == []

    inside = service.search_within(library["acme"], "landlord", mode=SearchMode.KEYWORD)

    assert ids(inside) == ["acme-lease"]  # resolved to the chunk that evidenced it


def test_a_connection_is_matchable_by_its_nature(
    service: EntityService, library: dict[str, str]
) -> None:
    inside = service.search_within(library["acme"], "signatory", mode=SearchMode.KEYWORD)

    assert ids(inside) == ["acme-lease"]


def test_a_connection_is_matchable_by_who_it_is_with(
    service: EntityService, library: dict[str, str]
) -> None:
    """ "which minutes mention them" starts from the other party's name."""
    inside = service.search_within(library["acme"], "Ahmed", mode=SearchMode.KEYWORD)

    assert "acme-lease" in ids(inside)


def test_a_fact_is_matchable_by_the_year_it_was_true(
    service: EntityService, library: dict[str, str]
) -> None:
    """ "what did we sign with them in 2024"."""
    inside = service.search_within(library["acme"], "2024", mode=SearchMode.KEYWORD)

    assert "acme-lease" in ids(inside)


def test_a_fact_says_what_it_matched(service: EntityService, library: dict[str, str]) -> None:
    """The row has to read as an answer, not as a chunk that happened to be nearby."""
    [result] = service.search_within(library["acme"], "landlord", mode=SearchMode.KEYWORD)

    assert "landlord" in result.snippet.lower()


def test_facts_belong_to_the_entity_they_are_recorded_against(
    service: EntityService, library: dict[str, str]
) -> None:
    assert service.search_within(library["globex"], "landlord", mode=SearchMode.KEYWORD) == []


def test_a_document_hit_is_not_duplicated_by_a_fact_on_the_same_chunk(
    service: EntityService, library: dict[str, str]
) -> None:
    """ "lease" matches the chunk's text, and the state that cites that same chunk.
    One row, not two."""
    inside = service.search_within(library["acme"], "lease", mode=SearchMode.KEYWORD)

    assert len(ids(inside)) == len(set(ids(inside)))


# --- Arabic ----------------------------------------------------------------------


def test_an_arabic_name_searches_inside_its_entity(
    service: EntityService,
    documents: SqliteDocumentRepository,
    entities: SqliteEntityRepository,
) -> None:
    company = entities.upsert_entity(
        Entity(entity_type="ORGANIZATION", canonical_name="شركة أكمي القابضة")
    )
    document, chunk = add(documents, "arabic-lease", "عقد إيجار بين الطرفين. المبلغ 4500")
    add(documents, "other-arabic", "عقد إيجار آخر لا علاقة له")
    entities.record_mentions(
        [mention("ORGANIZATION", document.id, chunk.id, "شركة أكمي القابضة")], [company.id]
    )

    inside = service.search_within(company.id, "إيجار", mode=SearchMode.KEYWORD)

    assert ids(inside) == ["arabic-lease"]
