"""Chat knows who a question is about: the entity records, merges included.

Asked "how many people are named Ali?" after "Ali" and "Ali Haddad" had been merged on
the Entities screen, chat counted two: it only had the passages, which spell the one
person two ways. These tests hold the parts that fix that on a real database.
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
    FileType,
    Mention,
    SearchFilters,
)
from offline_analyzer.search.mentions import MentionIndex
from offline_analyzer.search.retrieval import _about_first
from offline_analyzer.services.chat_router import ChatRouter
from offline_analyzer.storage.sqlite.database import Database
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository
from tests.fakes import FakeChatModel

#: (document id, title, the one chunk's text, who it mentions)
LIBRARY = [
    ("d1", "lease_en", "The tenant, Ali, signs for twelve months.", ("Ali", "PERSON")),
    ("d2", "minutes_en", "Ali Haddad was appointed project manager.", ("Ali Haddad", "PERSON")),
    ("d3", "review", "Alice reviewed the budget.", ("Alice", "PERSON")),
]


@pytest.fixture
def library(settings: Settings) -> tuple[Database, SqliteEntityRepository, dict[str, Entity]]:
    database = build_container(settings).database
    documents = SqliteDocumentRepository(database)
    entities = SqliteEntityRepository(database)
    stored: dict[str, Entity] = {}
    for document_id, title, text, (name, kind) in LIBRARY:
        documents.upsert(
            Document(
                id=document_id,
                path=Path(f"{title}.txt"),
                sha256=document_id,
                file_type=FileType.TEXT,
                size_bytes=10,
                modified_at=datetime(2026, 1, 1, tzinfo=UTC),
                title=title,
                status=DocumentStatus.SUMMARIZED,
            )
        )
        documents.save_chunks(
            document_id,
            [
                Chunk(
                    document_id=document_id,
                    index=0,
                    text=text,
                    page_start=1,
                    page_end=1,
                    token_count=8,
                )
            ],
        )
        chunk_id = documents.get_chunks(document_id)[0].id
        entity = entities.upsert_entity(
            Entity(canonical_name=name, entity_type=kind, aliases=[name])
        )
        entities.record_mentions(
            [
                Mention(
                    text=name, entity_type=kind, document_id=document_id, chunk_id=chunk_id, page=1
                )
            ],
            [entity.id],
        )
        stored[name] = entity
    return database, entities, stored


def _names(found: list[Entity]) -> list[str]:
    return [entity.canonical_name for entity in found]


def test_a_first_name_finds_every_record_with_it_and_not_a_longer_word(library) -> None:  # type: ignore[no-untyped-def]
    _, entities, _ = library
    # The name said in full ranks first; "Alice" starts with "Ali" and is not him.
    assert _names(entities.entities_named_in("How many people named Ali are there?")) == [
        "Ali",
        "Ali Haddad",
    ]


def test_after_a_merge_the_two_names_are_one_record(library) -> None:  # type: ignore[no-untyped-def]
    _, entities, stored = library
    entities.merge_entities(stored["Ali"].id, stored["Ali Haddad"].id)
    found = entities.entities_named_in("How many people named Ali are there?")
    assert _names(found) == ["Ali"]
    assert "Ali Haddad" in found[0].aliases
    # And the other name still finds it, now through the record it was merged into.
    assert _names(entities.entities_named_in("What did Haddad do?")) == ["Ali"]


def test_a_question_naming_nobody_finds_nobody(library) -> None:  # type: ignore[no-untyped-def]
    _, entities, _ = library
    assert entities.entities_named_in("How many people are mentioned in the documents?") == []


def test_the_passages_naming_someone_include_every_name_merged_in(library) -> None:  # type: ignore[no-untyped-def]
    database, entities, stored = library
    entities.merge_entities(stored["Ali"].id, stored["Ali Haddad"].id)
    index = MentionIndex(database)
    documents = SqliteDocumentRepository(database)

    chunks = index.chunk_ids([stored["Ali"].id])
    assert {documents.get_chunk(c).document_id for c in chunks} == {"d1", "d2"}  # type: ignore[union-attr]
    # Inside the chat's scope only: three documents asked about never read a fourth.
    scoped = index.chunk_ids([stored["Ali"].id], SearchFilters(document_ids=["d2"]))
    assert {documents.get_chunk(c).document_id for c in scoped} == {"d2"}  # type: ignore[union-attr]


def test_the_record_says_one_person_by_every_name(library) -> None:  # type: ignore[no-untyped-def]
    database, entities, stored = library
    entities.merge_entities(stored["Ali"].id, stored["Ali Haddad"].id)
    router = ChatRouter(
        model=FakeChatModel(""),
        documents=SqliteDocumentRepository(database),
        entities=entities,
    )
    facts = router.entity_facts("How many people named Ali are there?")
    assert facts is not None
    assert facts.names == ["Ali"] and facts.entity_ids == [stored["Ali"].id]
    assert facts.text.count("<entity ") == 1
    assert 'also_written="Ali Haddad"' in facts.text
    assert 'mentions="2" documents="2"' in facts.text
    assert '<document name="lease_en" pages="1" mentions="1"/>' in facts.text
    assert facts.tokens > 0
    assert router.entity_facts("What is the rent?") is None


def test_passages_about_the_subject_go_first_without_crowding_out_the_ranking() -> None:
    ranked = ["rent", "ali-lease", "deposit"]
    mentioning = ["ali-lease", "ali-minutes", "ali-email"]
    # Ranked and naming him first; then the ranking; then the ones only naming him.
    assert _about_first(ranked, mentioning) == [
        "ali-lease",
        "rent",
        "deposit",
        "ali-minutes",
        "ali-email",
    ]


def test_which_documents_mention_a_name_answers_for_every_record_it_matches(library) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.services.chat_router import Intent, Route

    database, entities, stored = library
    router = ChatRouter(
        model=FakeChatModel(""), documents=SqliteDocumentRepository(database), entities=entities
    )
    before = router.answer(Route(Intent.ENTITY_LOOKUP, "Ali"))
    assert before is not None
    assert "Ali (PERSON) is mentioned in 1 document" in before.text
    assert "Ali Haddad (PERSON) is mentioned in 1 document" in before.text
    assert "Alice" not in before.text

    entities.merge_entities(stored["Ali"].id, stored["Ali Haddad"].id)
    after = router.answer(Route(Intent.ENTITY_LOOKUP, "Ali"))
    assert after is not None
    assert after.text.startswith("Ali (PERSON) is mentioned in 2 documents:")
    assert "Ali Haddad (PERSON)" not in after.text


def test_who_each_passage_mentions_is_the_record_after_a_merge(library) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.core.models import ContextChunk

    database, entities, stored = library
    entities.merge_entities(stored["Ali"].id, stored["Ali Haddad"].id)
    documents = SqliteDocumentRepository(database)
    context = [
        ContextChunk(
            n=n,
            chunk_id=documents.get_chunks(document_id)[0].id,
            document_id=document_id,
            title=document_id,
            page_start=1,
            page_end=1,
            text="",
            tokens=1,
        )
        for n, document_id in enumerate(["d1", "d2", "d3"], start=1)
    ]
    by_chunk = entities.entities_in_chunks([c.chunk_id for c in context])  # type: ignore[misc]
    assert [e.canonical_name for e in by_chunk[context[1].chunk_id]] == ["Ali"]  # "Ali Haddad"

    router = ChatRouter(model=FakeChatModel(""), documents=documents, entities=entities)
    found = router.passage_entities(context, known=None)
    # "How many people pay rent?" names nobody; the passages still say who they are.
    assert found.names == {1: ["Ali"], 2: ["Ali"], 3: ["Alice"]}
    assert found.facts is not None
    assert found.facts.names == ["Ali", "Alice"]  # one record for both leases
    assert found.facts.text.count("<entity ") == 2


def test_counting_people_is_not_counting_documents(library) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.services.chat_router import Intent, Route

    database, entities, _ = library
    router = ChatRouter(
        model=FakeChatModel(""), documents=SqliteDocumentRepository(database), entities=entities
    )

    def count(question: str) -> object:
        return router.answer(Route(Intent.CATEGORY_COUNT, "", question))

    for question in (
        "how many people pay rent in the documents",
        "How many tenants are there?",
        "كم شخصًا يدفع الإيجار؟",
        "Combien de personnes paient un loyer ?",
    ):
        assert count(question) is None, question  # left to retrieval
    for question in ("How many documents do I have?", "كم عدد المستندات؟", "How many are there?"):
        assert count(question) is not None, question


def test_everyone_named_comes_from_the_records_once_each(library) -> None:  # type: ignore[no-untyped-def]
    """ "List all the people in the documents" through retrieval named 7 of 9: the 8
    best passages for a question with no subject left two leases out. The records
    hold every one, and a merge makes two names one person."""
    from offline_analyzer.services.chat_router import Intent, Route

    database, entities, stored = library
    entities.merge_entities(stored["Ali"].id, stored["Ali Haddad"].id)
    router = ChatRouter(
        model=FakeChatModel(""), documents=SqliteDocumentRepository(database), entities=entities
    )
    question = "List all the people mentioned in the documents"
    answer = router.answer(Route(Intent.ENTITY_LIST, "people", question))

    assert answer is not None
    lines = answer.text.splitlines()
    assert lines[0] == "2 people are named in your documents:"
    assert lines[1].startswith("- Ali (also written Ali Haddad) — ")
    assert "lease_en" in lines[1] and "minutes_en" in lines[1]
    assert lines[2].startswith("- Alice")


def test_a_question_that_narrows_who_it_asks_for_is_left_to_retrieval(library) -> None:  # type: ignore[no-untyped-def]
    """ "Who are the accountants?" was routed to the list too, with subject "people":
    the whole list is not its answer."""
    from offline_analyzer.services.chat_router import Intent, Route

    database, entities, _ = library
    router = ChatRouter(
        model=FakeChatModel(""), documents=SqliteDocumentRepository(database), entities=entities
    )
    for question in ("Who are the accountants?", "List the software engineers."):
        assert router.answer(Route(Intent.ENTITY_LIST, "people", question)) is None
    arabic = "ما هي أسماء الأشخاص المذكورين في المستندات؟"
    assert router.answer(Route(Intent.ENTITY_LIST, "أشخاص", arabic)) is not None
