from __future__ import annotations

import json
import re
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
    Summary,
)
from offline_analyzer.services.chat_router import ChatRouter, Intent, Route
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository


class RoutingFakeModel:
    """Answers the routing prompt with whatever the test scripted, and records what
    it was asked."""

    name = "fake"

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        self.prompts.append(prompt)
        return self.reply

    def count_tokens(self, text: str) -> int:
        return len(text) // 2


def route_reply(intent: str, subject: str = "") -> str:
    return json.dumps({"intent": intent, "subject": subject})


def make_document(
    document_id: str, title: str, *, category: str | None = None, path: str = "x.txt"
) -> Document:
    return Document(
        id=document_id,
        path=Path(path),
        sha256=document_id,
        file_type=FileType.TEXT,
        size_bytes=10,
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
        title=title,
        category=category,
        status=DocumentStatus.SUMMARIZED,
    )


@pytest.fixture
def library(settings: Settings) -> tuple[SqliteDocumentRepository, SqliteEntityRepository]:
    """A seeded library: five documents across three categories, with Beirut
    mentioned in exactly two of them."""
    database = build_container(settings).database
    documents = SqliteDocumentRepository(database)
    entities = SqliteEntityRepository(database)

    seeded = [
        make_document("d1", "lease", category="Contract"),
        make_document("d2", "invoice-902", category="Invoice"),
        make_document("d3", "invoice-903", category="Invoice"),
        make_document("d4", "minutes", category="Report"),
        make_document("d5", "scrap", category=None),
    ]
    for document in seeded:
        documents.upsert(document)
        documents.save_chunks(
            document.id,
            [
                Chunk(
                    document_id=document.id,
                    index=0,
                    text=f"Body of {document.title}.",
                    page_start=1,
                    page_end=1,
                    token_count=5,
                )
            ],
        )

    # Beirut in d1 (pages 1 and 2, three mentions) and d4 (page 1, once). Not in d2.
    chunks = {d.id: documents.get_chunks(d.id)[0].id for d in seeded}
    beirut = _mentions([("d1", 1), ("d1", 1), ("d1", 2), ("d4", 1)], chunks, "Beirut", "LOCATION")
    unesco = _mentions([("d2", 1)], chunks, "UNESCO", "ORGANIZATION")
    for mentions in (beirut, unesco):
        entity = entities.upsert_entity(_entity(mentions[0].text, mentions[0].entity_type))
        entities.record_mentions(mentions, [entity.id] * len(mentions))

    documents.save_summary(
        Summary(
            document_id="d1",
            short="A twelve month lease with ACME.",
            detailed="Longer.",
            key_points=["Rent is 4500 USD", "Sixty days notice"],
            keywords=["lease"],
            model="fake",
        )
    )
    return documents, entities


def _entity(name: str, entity_type: str):  # type: ignore[no-untyped-def]
    from offline_analyzer.core.models import Entity

    return Entity(canonical_name=name, entity_type=entity_type, aliases=[name])


def _mentions(
    places: list[tuple[str, int]], chunks: dict[str, str], text: str, entity_type: str
) -> list[Mention]:
    return [
        Mention(
            text=text,
            entity_type=entity_type,
            document_id=document_id,
            chunk_id=chunks[document_id],
            page=page,
        )
        for document_id, page in places
    ]


def make_router(
    library: tuple[SqliteDocumentRepository, SqliteEntityRepository], reply: str
) -> tuple[ChatRouter, RoutingFakeModel]:
    documents, entities = library
    model = RoutingFakeModel(reply)
    return ChatRouter(model=model, documents=documents, entities=entities), model


# --- routing ----------------------------------------------------------------


@pytest.mark.parametrize(
    "intent",
    [
        Intent.DOCUMENT_QUESTION,
        Intent.ENTITY_LOOKUP,
        Intent.CATEGORY_COUNT,
        Intent.SUMMARY_OF,
        Intent.LIBRARY_OVERVIEW,
    ],
)
def test_each_intent_is_read_back(library, intent: Intent) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply(intent.value, "x"))

    assert router.route("anything").intent is intent


def test_the_question_reaches_the_routing_prompt(library) -> None:  # type: ignore[no-untyped-def]
    router, model = make_router(library, route_reply("category_count"))

    router.route("How many are in Invoice?")

    assert "How many are in Invoice?" in model.prompts[0]


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        "",
        "[1, 2]",
        '{"intent": "nonsense", "subject": "x"}',
        '{"subject": "x"}',
        '{"intent": null}',
    ],
)
def test_a_misrouted_reply_falls_back_to_a_document_question(library, reply: str) -> None:  # type: ignore[no-untyped-def]
    """The classifier is a shortcut. One that fails has to leave the ordinary path
    working, not take the answer down with it."""
    router, _ = make_router(library, reply)

    route = router.route("What does the lease say about notice?")

    assert route.intent is Intent.DOCUMENT_QUESTION
    assert router.answer(route) is None, "a document question must go to retrieval"


# --- entity_lookup ----------------------------------------------------------


def test_which_documents_mention_a_name_returns_exactly_those(library) -> None:  # type: ignore[no-untyped-def]
    """The ticket's own check: exactly the expected documents, not the ones a search
    would have ranked highest."""
    router, _ = make_router(library, route_reply("entity_lookup", "Beirut"))

    answer = router.answer(Route(Intent.ENTITY_LOOKUP, "Beirut"))

    assert answer is not None
    assert "lease" in answer.text
    assert "minutes" in answer.text
    assert "invoice-902" not in answer.text, "a document that never mentions it was listed"
    assert "2 documents" in answer.text


def test_the_pages_and_counts_come_from_the_mentions_table(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply("entity_lookup", "Beirut"))

    answer = router.answer(Route(Intent.ENTITY_LOOKUP, "Beirut"))

    assert answer is not None
    lease_line = next(line for line in answer.text.splitlines() if "lease" in line)
    assert "pages 1, 2" in lease_line
    assert "3 mentions" in lease_line


def test_an_unknown_name_goes_to_retrieval(library) -> None:  # type: ignore[no-untyped-def]
    """Better a search than a refusal: the chunks may still mention it even when no
    entity was ever extracted for it."""
    router, _ = make_router(library, route_reply("entity_lookup", "Reykjavik"))

    assert router.answer(Route(Intent.ENTITY_LOOKUP, "Reykjavik")) is None


def test_an_empty_subject_goes_to_retrieval(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply("entity_lookup", ""))

    assert router.answer(Route(Intent.ENTITY_LOOKUP, "")) is None


# --- category_count ---------------------------------------------------------


def test_a_category_count_matches_the_database(library) -> None:  # type: ignore[no-untyped-def]
    documents, _ = library
    router, _ = make_router(library, route_reply("category_count", "Invoice"))

    answer = router.answer(Route(Intent.CATEGORY_COUNT, "Invoice"))

    expected = sum(1 for d in documents.list_all() if d.category == "Invoice")
    assert answer is not None
    assert str(expected) in answer.text
    assert expected == 2


def test_a_category_count_ignores_case(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply("category_count", "invoice"))

    answer = router.answer(Route(Intent.CATEGORY_COUNT, "invoice"))

    assert answer is not None and "2" in answer.text


def test_no_subject_counts_every_category(library) -> None:  # type: ignore[no-untyped-def]
    documents, _ = library
    router, _ = make_router(library, route_reply("category_count", ""))

    answer = router.answer(Route(Intent.CATEGORY_COUNT, ""))

    assert answer is not None
    assert str(len(documents.list_all())) in answer.text
    assert "Invoice: 2" in answer.text
    assert "Contract: 1" in answer.text
    assert "not categorised: 1" in answer.text


def test_a_category_nothing_is_filed_under_goes_to_retrieval(library) -> None:  # type: ignore[no-untyped-def]
    """ "Finance" may be a word in the documents rather than a category, and a search
    answers that better than "no documents are in Finance"."""
    router, _ = make_router(library, route_reply("category_count", "Finance"))

    assert router.answer(Route(Intent.CATEGORY_COUNT, "Finance")) is None


# --- summary_of -------------------------------------------------------------


def test_a_summary_comes_from_the_stored_one(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply("summary_of", "lease"))

    answer = router.answer(Route(Intent.SUMMARY_OF, "lease"))

    assert answer is not None
    assert "A twelve month lease with ACME." in answer.text
    assert "Rent is 4500 USD" in answer.text
    assert "Contract" in answer.text


def test_a_document_named_loosely_is_still_found(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply("summary_of", "the lease contract"))

    answer = router.answer(Route(Intent.SUMMARY_OF, "the lease contract"))

    assert answer is not None and "A twelve month lease" in answer.text


def test_a_document_with_no_summary_says_so(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply("summary_of", "minutes"))

    answer = router.answer(Route(Intent.SUMMARY_OF, "minutes"))

    assert answer is not None and "not been summarised" in answer.text


def test_a_library_question_has_no_one_answer_so_the_router_writes_none(library) -> None:  # type: ignore[no-untyped-def]
    """ "List my documents" and "which categories do I have" both route here and want
    different answers, so the router hands over facts and the model writes the reply."""
    router, _ = make_router(library, route_reply("library_overview"))

    assert router.answer(Route(Intent.LIBRARY_OVERVIEW)) is None
    assert router.library_facts(Route(Intent.LIBRARY_OVERVIEW)) is not None


def test_the_library_facts_give_every_document_with_its_category_and_summary(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply("library_overview"))

    facts = router.library_facts(Route(Intent.LIBRARY_OVERVIEW))

    assert facts is not None
    for title in ("lease", "invoice-902", "invoice-903", "minutes", "scrap"):
        assert f'name="{title}"' in facts
    assert "A twelve month lease with ACME." in facts
    # A document with no summary carries no summary attribute at all. It used to say
    # "not summarised yet", which the model read back as a fact about the document
    # rather than about the record.
    minutes = next(line for line in facts.splitlines() if 'name="minutes"' in line)
    assert "summary=" not in minutes, "a document with no summary carries no summary"
    assert 'category="Report"' in minutes
    assert 'category="Contract"' in facts
    assert 'category="not categorised"' in facts


def test_the_library_facts_cover_every_chat_eval_document(settings: Settings) -> None:
    database = build_container(settings).database
    documents = SqliteDocumentRepository(database)
    entities = SqliteEntityRepository(database)
    fixture_dir = Path(__file__).parents[1] / "fixtures" / "chat_eval" / "documents"
    fixture_paths = sorted(fixture_dir.iterdir())
    for path in fixture_paths:
        documents.upsert(make_document(path.stem, path.stem, path=str(path)))
    router, _ = make_router((documents, entities), route_reply("library_overview"))

    facts = router.library_facts(Route(Intent.LIBRARY_OVERVIEW))

    assert facts is not None
    assert f'<library documents="{len(fixture_paths)}"' in facts
    for path in fixture_paths:
        assert f'name="{path.stem}"' in facts


def _crowded(library) -> None:  # type: ignore[no-untyped-def]
    """Twenty more documents, newer than the fixtures, so the summary cap bites."""
    documents, _ = library
    for index in range(20):
        document = make_document(f"extra-{index}", f"extra-{index}")
        documents.upsert(
            document.model_copy(update={"modified_at": datetime(2026, 1, index + 2, tzinfo=UTC)})
        )


def test_every_document_is_named_however_many_there_are(library) -> None:  # type: ignore[no-untyped-def]
    """Only the summaries are capped. A list with a document missing is the one
    failure that cannot be seen in the answer: "which names start with l" would
    quietly leave one out, and nothing downstream could tell."""
    _crowded(library)
    router, _ = make_router(library, route_reply("library_overview"))

    facts = router.library_facts(Route(Intent.LIBRARY_OVERVIEW))

    assert facts is not None
    assert '<library documents="25"' in facts
    assert sum(line.startswith("<document ") for line in facts.splitlines()) == 25
    assert 'name="extra-19"' in facts and 'name="lease"' in facts  # newest and oldest
    # The categories are counted over all 25, not over the records below them, so a
    # category only the oldest documents are in is still named.
    counted = [int(n) for n in re.findall(r"\((\d+)\)", facts.splitlines()[0])]
    assert sum(counted) == 25


def test_the_summaries_stop_at_the_cap_and_nothing_is_said_about_it(library) -> None:  # type: ignore[no-untyped-def]
    """How many summaries fit is a fact about the record, not about the library.
    Stated, the model repeated it: "list" ended with "Summaries are missing for 2
    documents", which answers nothing anyone asked."""
    _crowded(library)
    router, _ = make_router(library, route_reply("library_overview"))

    facts = router.library_facts(Route(Intent.LIBRARY_OVERVIEW))

    assert facts is not None
    assert sum("summary=" in line for line in facts.splitlines()) <= 20
    assert "summaries are included" not in facts.lower()
    assert "<note>" not in facts, "nothing was left out, so nothing should say so"


def test_a_budget_too_small_for_them_all_says_the_list_is_short(library) -> None:  # type: ignore[no-untyped-def]
    """A library of four hundred will not fit the prompt. What must not happen is
    that it silently does not fit: a filtered answer drawn from a short list is
    wrong, and only this sentence can tell the model so."""
    _crowded(library)
    documents, entities = library
    router = ChatRouter(
        model=RoutingFakeModel(route_reply("library_overview")),
        documents=documents,
        entities=entities,
        count_tokens=len,  # characters, so the budget below bites early
        facts_budget=400,
    )

    facts = router.library_facts(Route(Intent.LIBRARY_OVERVIEW))

    assert facts is not None
    listed = sum(line.startswith("<document ") for line in facts.splitlines())
    assert 0 < listed < 25
    assert f"<note>{25 - listed} older documents did not fit" in facts
    assert "may be incomplete" in facts
    assert '<library documents="25"' in facts  # the count is still the library's own


def test_an_empty_library_goes_to_retrieval(settings: Settings) -> None:
    database = build_container(settings).database
    documents = SqliteDocumentRepository(database)
    entities = SqliteEntityRepository(database)
    router = ChatRouter(model=RoutingFakeModel("{}"), documents=documents, entities=entities)

    assert router.answer(Route(Intent.LIBRARY_OVERVIEW)) is None
    assert router.library_facts(Route(Intent.LIBRARY_OVERVIEW)) is None


def test_facts_are_only_for_library_questions(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply("document_question"))

    assert router.library_facts(Route(Intent.DOCUMENT_QUESTION)) is None
    assert router.library_facts(Route(Intent.SUMMARY_OF, "lease")) is None


def test_a_name_matching_two_documents_goes_to_retrieval(library) -> None:  # type: ignore[no-untyped-def]
    """ "invoice" names both of them, so the question was vaguer than the library."""
    router, _ = make_router(library, route_reply("summary_of", "invoice"))

    assert router.answer(Route(Intent.SUMMARY_OF, "invoice")) is None


def test_an_unknown_document_goes_to_retrieval(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, route_reply("summary_of", "tax return"))

    assert router.answer(Route(Intent.SUMMARY_OF, "tax return")) is None


# --- language ---------------------------------------------------------------


def test_a_library_answer_is_written_in_the_questions_language(library) -> None:  # type: ignore[no-untyped-def]
    """The rows are the same in any language; only the words around them change."""
    router, _ = make_router(library, route_reply("category_count", "Invoice"))

    arabic = router.answer(Route(Intent.CATEGORY_COUNT, "Invoice"), "ar")
    french = router.answer(Route(Intent.CATEGORY_COUNT, "Invoice"), "fr")

    assert arabic is not None and "لديك" in arabic.text
    assert french is not None and "de vos" in french.text
    assert "2" in arabic.text and "2" in french.text


def test_a_library_answer_carries_no_citations(library) -> None:  # type: ignore[no-untyped-def]
    """It is read from rows, not from passages, so there is no [n] to point at."""
    router, _ = make_router(library, route_reply("entity_lookup", "Beirut"))

    answer = router.answer(Route(Intent.ENTITY_LOOKUP, "Beirut"))

    assert answer is not None and answer.citations == []


def test_the_names_a_document_mentions_are_in_its_record(library) -> None:  # type: ignore[no-untyped-def]
    """Asked to list the documents and the entities in them, the model answered with
    the documents and their categories and said nothing about the rest: the records
    held no names for it to give."""
    documents, entities = library
    person = entities.upsert_entity(Entity(entity_type="PERSON", canonical_name="Sara Khalil"))
    document = next(d for d in documents.list_all() if (d.title or "") == "lease")
    [chunk] = documents.get_chunks(document.id)[:1]
    entities.record_mentions(
        [
            Mention(
                text="Sara Khalil",
                entity_type="PERSON",
                document_id=document.id,
                chunk_id=chunk.id,
                page=1,
            )
        ],
        [person.id],
    )
    router, _ = make_router(library, route_reply("library_overview"))

    facts = router.library_facts(Route(Intent.LIBRARY_OVERVIEW))

    assert facts is not None
    lease = next(line for line in facts.splitlines() if 'name="lease"' in line)
    assert "mentions=" in lease and "Sara Khalil" in lease


def test_a_record_is_written_as_a_tag_not_as_a_line_of_prose(library) -> None:  # type: ignore[no-untyped-def]
    """The records used to read "- handbook | Policy | summary: ...", which looks like
    an answer, and the model copied them back: asked for the documents and their
    authors it returned every summary verbatim. Markup is plainly not prose, and the
    <passage> tags have never leaked into an answer."""
    router, _ = make_router(library, route_reply("library_overview"))

    facts = router.library_facts(Route(Intent.LIBRARY_OVERVIEW))

    assert facts is not None
    assert facts.startswith("<library ")
    for line in facts.splitlines()[1:]:
        assert line.startswith("<document ") and line.endswith("/>")
        assert "|" not in line


# --- who is listed, and how names in Arabic script are written ----------------------


def _sara(library) -> str:  # type: ignore[no-untyped-def]
    documents, entities = library
    chunk = documents.get_chunks("d1")[0].id
    sara = entities.upsert_entity(_entity("سارة خليل", "PERSON"))
    entities.record_mentions(
        _mentions([("d1", 1)], {"d1": chunk}, "سارة خليل", "PERSON"), [sara.id]
    )
    omar = entities.upsert_entity(_entity("Omar Nassar", "PERSON"))
    entities.record_mentions(
        _mentions([("d4", 1)], {"d4": documents.get_chunks("d4")[0].id}, "Omar Nassar", "PERSON"),
        [omar.id],
    )
    return sara.id


SPELLED = json.dumps({"names": [{"arabic": "سارة خليل", "latin": "Sara Khalil"}]})


@pytest.mark.parametrize("role", ["list all employees", "list all the staff", "list all tenants"])
def test_a_role_is_not_everyone(library, role: str) -> None:  # type: ignore[no-untyped-def]
    """ "List all employees" listed the tenants too: a role narrows who is asked for."""
    _sara(library)
    router, _ = make_router(library, "")
    route = Route(Intent.ENTITY_LIST, "people", role)
    assert router.answer(route, "en") is None  # retrieval reads who is an employee


def test_everyone_asked_for_in_arabic_is_listed(library) -> None:  # type: ignore[no-untyped-def]
    _sara(library)
    router, model = make_router(library, "")
    route = Route(Intent.ENTITY_LIST, "أشخاص", "اذكر كل الأشخاص في الوثائق")
    answer = router.answer(route, "ar")
    assert answer is not None and "سارة خليل" in answer.text and "Omar Nassar" in answer.text
    assert "Sara Khalil" not in answer.text and model.prompts == []  # Arabic keeps Arabic


def test_in_english_an_arabic_name_is_spelled_first_and_kept(library) -> None:  # type: ignore[no-untyped-def]
    sara = _sara(library)
    router, model = make_router(library, SPELLED)
    route = Route(Intent.ENTITY_LIST, "people", "list all people in the documents")

    answer = router.answer(route, "en")

    assert answer is not None
    assert "- Sara Khalil (سارة خليل) — lease" in answer.text
    assert "- Omar Nassar — minutes" in answer.text  # a Latin name as it is
    assert library[1].entity_picture(sara).entity.latin_name == "Sara Khalil"  # type: ignore[union-attr]
    # Known now: the next answer asks nothing.
    model.prompts.clear()
    assert "Sara Khalil (سارة خليل)" in router.answer(route, "fr").text  # type: ignore[union-attr]
    assert model.prompts == []


def test_a_model_answer_gets_the_spelling_too(library) -> None:  # type: ignore[no-untyped-def]
    _sara(library)
    router, _ = make_router(library, SPELLED)
    text = router.spell_names("The lease was signed by سارة خليل [1].")
    assert text == "The lease was signed by Sara Khalil (سارة خليل) [1]."
    # Already written that way: left alone.
    assert router.spell_names(text) == text


def test_a_spelling_the_model_cannot_give_leaves_the_name(library) -> None:  # type: ignore[no-untyped-def]
    _sara(library)
    for reply in ("not json", json.dumps({"names": [{"arabic": "سارة خليل", "latin": "سارة"}]})):
        router, _ = make_router(library, reply)
        assert router.spell_names("Signed by سارة خليل.") == "Signed by سارة خليل."


def test_the_library_s_own_latin_names_go_to_the_spelling(library) -> None:  # type: ignore[no-untyped-def]
    _sara(library)
    router, model = make_router(library, SPELLED)
    router.spell_names("Signed by سارة خليل.")
    (prompt,) = model.prompts
    known = prompt.rsplit("<known>", 1)[1].split("</known>")[0]
    assert "Omar Nassar" in known


# --- which documents hold money (Task 41) -------------------------------------------


def _money(library) -> None:  # type: ignore[no-untyped-def]
    """d1 a lease in USD, d2 an invoice in EUR, d3 an Arabic lease in دولار, d4 a
    rule with an amount in it; d5 has none."""
    documents, _ = library
    texts = {
        "d1": "The rent is 4500 USD per month. The lease runs twelve months.",
        "d2": "Parts and labour. Total due: 780 EUR.",
        "d3": "الأجرة 3200 دولار في الشهر. تدفع في بداية كل شهر.",
        "d4": "Receipts are required above 25 USD.",
        "d5": "Twelve people work in the Beirut office.",
    }
    for document_id, text in texts.items():
        documents.save_chunks(
            document_id,
            [
                Chunk(
                    document_id=document_id,
                    index=0,
                    text=text,
                    page_start=1,
                    page_end=1,
                    token_count=10,
                )
            ],
        )


@pytest.mark.parametrize(
    "question",
    [
        "list the line of every document that includes money",
        "ما هي الوثائق التي تذكر مبالغ مالية؟",
        "quels documents mentionnent de l'argent ?",
    ],
)
def test_every_document_with_an_amount_is_listed_with_its_line(library, question: str) -> None:  # type: ignore[no-untyped-def]
    """Answered in English whatever the question's language, to compare one text."""
    _money(library)
    router, model = make_router(library, "")
    answer = router.amounts(question, "en")

    assert answer is not None and model.prompts == []  # read from the text, no model
    assert answer.text.startswith("4 documents mention an amount of money:")
    for line in (
        "- lease [",
        '"The rent is 4500 USD per month."',
        "- invoice-902 [",
        '"Total due: 780 EUR."',
        '"⁨الأجرة 3200 دولار في الشهر.⁩"',  # isolated in an English line
        '"Receipts are required above 25 USD."',
    ):
        assert line in answer.text
    assert "scrap" not in answer.text and "twelve months" not in answer.text
    assert [c.title for c in answer.citations] == ["lease", "invoice-902", "invoice-903", "minutes"]


@pytest.mark.parametrize(
    "question",
    [
        "what is the total of the unpaid invoices?",  # a sum to work out
        "which invoices are over 500 USD?",  # a threshold
        "how much is the rent in the lease?",  # one document, not which
    ],
)
def test_a_question_about_some_amounts_is_the_model_s(library, question: str) -> None:  # type: ignore[no-untyped-def]
    _money(library)
    router, _ = make_router(library, "")
    assert router.amounts(question, "en") is None


def test_the_chat_scope_holds_for_the_money_list(library) -> None:  # type: ignore[no-untyped-def]
    _money(library)
    router, _ = make_router(library, "")
    answer = router.amounts(
        "which documents have money?", "en", SearchFilters(categories=["Invoice"])
    )
    assert answer is not None and [c.title for c in answer.citations] == [
        "invoice-902",
        "invoice-903",
    ]


@pytest.mark.parametrize(
    ("question", "gathers"),
    [
        ("list the line of every document that includes money", True),
        ("which documents mention Beirut?", True),
        ("documents that mention rent", True),
        ("ما هي الوثائق التي تذكر الإيجار؟", True),
        ("quels documents parlent du loyer ?", True),
        ("what is the rent in the lease?", False),
    ],
)
def test_asking_across_every_document_turns_reasoning_on(question: str, gathers: bool) -> None:
    from offline_analyzer.services.chat_router import gathers_across_passages

    assert gathers_across_passages(question) is gathers


def test_you_missed_some_asks_again_for_every_one() -> None:
    """Rewritten, "you missed 4 documents" became a question about the four it had
    found -- the opposite of what was meant."""
    from offline_analyzer.llm.prompts.loader import render

    prompt = render("chat_rewrite", conversation="", question="you missed 4 documents")
    assert "never narrow it to what the answer already named" in prompt
    assert "not only lease_en and lease_en_2" in prompt


def test_names_asked_for_are_names_only(library) -> None:  # type: ignore[no-untyped-def]
    _money(library)
    router, _ = make_router(library, "")
    answer = router.amounts("list the names of the documents that have money inside", "en")
    assert answer is not None
    assert answer.text.splitlines()[1:] == [
        "- lease [1]",
        "- invoice-902 [2]",
        "- invoice-903 [3]",
        "- minutes [4]",
    ]


def test_names_only_as_a_follow_up_is_heard(library) -> None:  # type: ignore[no-untyped-def]
    """ "names only" after the list was rewritten to the money question again, and got
    the same lines: what the user wrote is read too."""
    _money(library)
    router, _ = make_router(library, "")
    rewritten = "Which documents include money? List every one of them."
    assert '"' in router.amounts(rewritten, "en").text  # type: ignore[union-attr]
    answer = router.amounts(rewritten, "en", asked="names only")
    assert answer is not None and '"' not in answer.text and "- lease [1]" in answer.text


def test_a_line_in_the_other_script_is_isolated(library) -> None:  # type: ignore[no-untyped-def]
    """ "الأجرة 3200 دولار." quoted in an English line showed its full stop and quote on
    the wrong side; between U+2068 and U+2069 it keeps its own direction."""
    _money(library)
    router, _ = make_router(library, "")
    english = router.amounts("which documents mention money?", "en").text  # type: ignore[union-attr]
    assert '"⁨الأجرة 3200 دولار في الشهر.⁩"' in english
    assert '"The rent is 4500 USD per month."' in english  # its own script: as it is
    arabic = router.amounts("ما هي الوثائق التي تذكر مبالغ مالية؟", "ar").text  # type: ignore[union-attr]
    assert '"⁨The rent is 4500 USD per month.⁩"' in arabic
    assert '"الأجرة 3200 دولار في الشهر."' in arabic


def test_business_is_not_money() -> None:
    from offline_analyzer.processing.cleaning import fold_name
    from offline_analyzer.services.chat_router import _ASKS_FOR_MONEY

    assert not _ASKS_FOR_MONEY.search(fold_name("ما هي وثائق الأعمال؟"))
    assert _ASKS_FOR_MONEY.search(fold_name("ما هي الوثائق التي تذكر مبالغ مالية؟"))


# --- the chat's scope holds for the router's own answers (Task 45) ------------------

INVOICES = SearchFilters(document_ids=["d2", "d3"])


def test_list_all_documents_in_a_scoped_chat_is_those_documents(library) -> None:  # type: ignore[no-untyped-def]
    """It got the whole library: the overview read every document whatever the scope."""
    router, _ = make_router(library, "")
    facts = router.library_facts(Route(Intent.LIBRARY_OVERVIEW), INVOICES)
    assert facts is not None
    assert '<library documents="2" scope="2 of 5 documents"' in facts
    assert 'name="invoice-902"' in facts and 'name="invoice-903"' in facts
    assert 'name="lease"' not in facts and 'name="minutes"' not in facts
    # No scope: the whole library, as before.
    whole = router.library_facts(Route(Intent.LIBRARY_OVERVIEW))
    assert whole is not None and 'documents="5"' in whole and "scope=" not in whole


def test_a_count_in_a_scoped_chat_counts_the_scope(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, "")
    answer = router.answer(
        Route(Intent.CATEGORY_COUNT, "", "how many documents are there?"), "en", INVOICES
    )
    assert answer is not None
    assert answer.text.startswith("This chat is scoped to 2 of your 5 documents.")
    assert "Invoice: 2" in answer.text and "Contract" not in answer.text


def test_a_category_scope_is_a_scope_too(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, "")
    facts = router.library_facts(
        Route(Intent.LIBRARY_OVERVIEW), SearchFilters(categories=["Contract"])
    )
    assert facts is not None and 'name="lease"' in facts and 'name="invoice-902"' not in facts


def test_which_documents_mention_a_name_keeps_to_the_scope(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, "")
    scoped = router.answer(
        Route(Intent.ENTITY_LOOKUP, "Beirut"), "en", SearchFilters(document_ids=["d4"])
    )
    assert scoped is not None and "minutes" in scoped.text and "lease" not in scoped.text
    # Named only outside it: said so, not the whole library's list.
    outside = router.answer(Route(Intent.ENTITY_LOOKUP, "Beirut"), "en", INVOICES)
    assert outside is not None
    assert "is not mentioned in the documents this chat is scoped to" in outside.text
    assert "lease" not in outside.text


def test_everyone_listed_in_a_scoped_chat_is_who_the_scope_names(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, "")
    route = Route(Intent.ENTITY_LIST, "", "list everyone in the documents")
    answer = router.answer(route, "en", INVOICES)
    assert answer is not None and "UNESCO" in answer.text and "Beirut" not in answer.text


def test_a_summary_of_a_document_outside_the_scope_says_so(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, "")
    answer = router.answer(Route(Intent.SUMMARY_OF, "lease"), "en", INVOICES)
    assert answer is not None
    assert answer.text == "lease is not in this chat's scope. Change the scope to ask about it."
    inside = router.answer(
        Route(Intent.SUMMARY_OF, "lease"), "en", SearchFilters(document_ids=["d1"])
    )
    assert inside is not None and "twelve month lease" in inside.text


def test_the_records_sent_with_an_answer_keep_to_the_scope(library) -> None:  # type: ignore[no-untyped-def]
    router, _ = make_router(library, "")
    scoped = router.entity_facts("what happened in Beirut?", SearchFilters(document_ids=["d4"]))
    assert scoped is not None
    assert 'documents="1"' in scoped.text and '<document name="minutes"' in scoped.text
    assert '<document name="lease"' not in scoped.text
    assert router.entity_facts("what happened in Beirut?", INVOICES) is None  # not in scope
