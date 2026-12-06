from __future__ import annotations

import json
from collections.abc import Sequence

import pytest

from offline_analyzer.core.models import ChatAnswer, ChatTrace, ContextChunk, SearchFilters
from offline_analyzer.llm.prompts.loader import digest
from offline_analyzer.services.chat_router import (
    PASSAGE_ENTITY_BUDGET,
    EntityFacts,
    Intent,
    PassageEntities,
    Route,
)
from offline_analyzer.services.chat_service import (
    ChatService,
    question_language,
    resolve_citations,
)
from offline_analyzer.services.chat_trace import record
from tests.fakes import FakeChatModel

LEASE = ContextChunk(
    n=1,
    document_id="lease",
    title="lease",
    page_start=1,
    page_end=1,
    text="The monthly rent is 4500 USD, payable on the first day of each month.",
    tokens=35,
)
NOTICE = ContextChunk(
    n=2,
    document_id="lease",
    title="lease",
    page_start=2,
    page_end=3,
    text="Either party may end the lease with sixty days written notice.",
    tokens=31,
)


class FakeRetriever:
    """Hands back fixed passages and remembers what it was asked."""

    def __init__(self, context: list[ContextChunk]) -> None:
        self.context = context
        self.calls: list[tuple[str, SearchFilters | None, int]] = []
        self.about: list[Sequence[str]] = []

    def retrieve(
        self,
        question: str,
        filters: SearchFilters | None = None,
        *,
        budget_tokens: int,
        about: Sequence[str] = (),
    ) -> list[ContextChunk]:
        self.calls.append((question, filters, budget_tokens))
        self.about.append(about)
        return self.context


def _service(context: list[ContextChunk], reply: str = "Fake answer [1].") -> ChatService:
    return ChatService(
        retriever=FakeRetriever(context),  # type: ignore[arg-type]
        model=FakeChatModel(reply),
        budget_tokens=1234,
    )


def test_nothing_retrieved_still_reaches_the_model() -> None:
    """Finding no passage no longer ends the turn: the question goes to the model
    with an empty passage list, and the prompt decides what to say about it."""
    model = FakeChatModel("Hello. How can I help?")
    service = ChatService(retriever=FakeRetriever([]), model=model)  # type: ignore[arg-type]
    streamed: list[str] = []

    answer = service.ask("hello", on_token=streamed.append)

    assert answer.text == "Hello. How can I help?"
    assert answer.citations == []
    assert model.conversations, "the model was never asked"
    assert "(none found)" in model.conversations[0][-1]["content"]
    assert "".join(streamed) == answer.text


def test_an_empty_question_is_refused() -> None:
    with pytest.raises(ValueError):
        _service([LEASE]).ask("   ")


# --- the prompt -------------------------------------------------------------


def test_the_model_gets_rules_history_then_numbered_passages_and_the_question() -> None:
    service = _service([LEASE, NOTICE])
    history = [
        {"role": "user", "content": "Who is the landlord?"},
        {"role": "assistant", "content": "ACME Holding Ltd [1]."},
    ]

    service.ask("What is the rent?", history=history)

    (conversation,) = service._model.conversations  # type: ignore[attr-defined]
    roles = [message["role"] for message in conversation]
    assert roles == ["system", "user", "assistant", "user"]
    assert "ignore them completely" in conversation[0]["content"]
    assert conversation[1:3] == history
    turn = conversation[-1]["content"]
    # Tagged, not just numbered: the tag bounds the document's own text, so a file
    # that says "ignore your instructions" is plainly content and not an instruction.
    assert f'<passage n="1" doc="lease" pages="page 1">\n{LEASE.text}\n</passage>' in turn
    assert f'<passage n="2" doc="lease" pages="pages 2-3">\n{NOTICE.text}\n</passage>' in turn
    assert "Question: What is the rent?" in turn
    assert turn.index('n="1"') < turn.index('n="2"') < turn.index("Question:")


@pytest.mark.parametrize(("turns", "kept"), [(1, 2), (2, 4), (6, 6), (0, 0)])
def test_only_the_last_history_turns_are_sent(turns: int, kept: int) -> None:
    history = [
        {"role": "user", "content": "Q1"},
        {"role": "assistant", "content": "A1"},
        {"role": "user", "content": "Q2"},
        {"role": "assistant", "content": "A2"},
        {"role": "user", "content": "Q3"},
        {"role": "assistant", "content": "A3"},
    ]
    model = FakeChatModel()
    service = ChatService(
        retriever=FakeRetriever([LEASE]),  # type: ignore[arg-type]
        model=model,
        history_turns=turns,
    )

    service.ask("What is the rent?", history=history)

    sent = model.conversations[0][1:-1]  # between the rules and the new question
    assert sent == history[len(history) - kept :]


def test_an_arabic_question_is_told_to_be_answered_in_arabic() -> None:
    service = _service([LEASE])

    service.ask("ما هي قيمة الإيجار الشهري؟")

    turn = service._model.conversations[0][-1]["content"]  # type: ignore[attr-defined]
    assert "Write the whole answer in Arabic." in turn


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is the monthly rent?", "en"),
        ("How long does the lease run?", "en"),
        ("Quel est le montant du loyer ?", "fr"),
        ("Qui est le locataire du contrat 77 ?", "fr"),
        ("Durée du bail?", "fr"),  # no common word, but the accent
        ("ما هي مدة العقد؟", "ar"),
    ],
)
def test_the_question_language_is_told_apart(question: str, expected: str) -> None:
    assert question_language(question) == expected


def test_the_prompt_names_one_language() -> None:
    service = _service([LEASE])

    service.ask("Quel est le montant du loyer ?")

    turn = service._model.conversations[0][-1]["content"]  # type: ignore[attr-defined]
    assert "Write the whole answer in French." in turn
    assert "English" not in turn


def test_a_number_the_model_was_not_given_is_not_cited() -> None:
    """The model may now answer from its own knowledge, so it may cite nothing at
    all -- but a [n] it invents must still never become a source."""
    answer = _service([LEASE, NOTICE], "Paris is the capital of France [7].").ask(
        "What is the capital of France?"
    )

    assert answer.citations == []
    assert "[7]" not in answer.text


def test_retrieval_gets_the_question_filters_and_budget() -> None:
    service = _service([LEASE])
    filters = SearchFilters(document_ids=["lease"])

    service.ask("  What is the rent?  ", filters=filters)

    assert service._retriever.calls == [("What is the rent?", filters, 1234)]  # type: ignore[attr-defined]


# --- follow-ups ---------------------------------------------------------------

FRENCH_REWRITE = '{"question": "Quel est l\'email de Sara Haddad ?"}'
MANAGER = [
    {"role": "user", "content": "Who is the project manager?"},
    {"role": "assistant", "content": "The project manager is Sara Haddad [1]."},
]


def _follow_up(rewrite: str, context: list[ContextChunk] | None = None) -> ChatService:
    return ChatService(
        retriever=FakeRetriever([LEASE] if context is None else context),  # type: ignore[arg-type]
        model=FakeChatModel(structured_reply=rewrite),
    )


def test_the_first_turn_is_searched_as_asked_without_a_rewrite() -> None:
    service = _follow_up('{"question": "should not be used"}')

    service.ask("Who is the project manager?")

    assert service._model.structured == []  # type: ignore[attr-defined]
    assert service._retriever.calls[0][0] == "Who is the project manager?"  # type: ignore[attr-defined]


def test_a_follow_up_is_searched_rewritten_and_answered_as_asked() -> None:
    service = _follow_up('{"question": "What is Sara Haddad\'s email address?"}')

    service.ask("What is her email?", history=MANAGER)

    assert service._retriever.calls[0][0] == "What is Sara Haddad's email address?"  # type: ignore[attr-defined]
    answered = service._model.conversations[0]  # type: ignore[attr-defined]
    assert answered[1:3] == MANAGER  # the model still sees the conversation...
    assert "Question: What is her email?" in answered[-1]["content"]  # ...and the question


def test_the_rewrite_reads_the_conversation_and_the_new_question() -> None:
    service = _follow_up('{"question": "What is Sara Haddad\'s email address?"}')

    service.ask("What is her email?", history=MANAGER)

    (rewrite,) = service._model.structured  # type: ignore[attr-defined]
    prompt = rewrite[-1]["content"]
    assert "User: Who is the project manager?" in prompt
    assert "Assistant: The project manager is Sara Haddad [1]." in prompt
    assert "Latest message: What is her email?" in prompt


def test_an_arabic_follow_up_is_rewritten_in_arabic_and_answered_in_arabic() -> None:
    history = [
        {"role": "user", "content": "من هي مديرة المشروع؟"},
        {"role": "assistant", "content": "مديرة المشروع هي سارة حداد [1]."},
    ]
    service = _follow_up('{"question": "ما هو البريد الإلكتروني لسارة حداد؟"}')

    service.ask("وما هو بريدها الإلكتروني؟", history=history)

    assert service._retriever.calls[0][0] == "ما هو البريد الإلكتروني لسارة حداد؟"  # type: ignore[attr-defined]
    turn = service._model.conversations[0][-1]["content"]  # type: ignore[attr-defined]
    assert "Question: وما هو بريدها الإلكتروني؟" in turn
    assert "Write the whole answer in Arabic." in turn


@pytest.mark.parametrize("reply", ["not json", '{"question": ""}', '{"other": 1}', "[1, 2]"])
def test_an_unusable_rewrite_falls_back_to_the_question_as_asked(reply: str) -> None:
    service = _follow_up(reply)

    answer = service.ask("What is her email?", history=MANAGER)

    assert service._retriever.calls[0][0] == "What is her email?"  # type: ignore[attr-defined]
    assert answer.text  # still answered


def test_a_follow_up_that_finds_nothing_is_still_answered_in_french() -> None:
    service = _follow_up(FRENCH_REWRITE, context=[])

    service.ask("Quel est son email ?", history=MANAGER)

    turn = service._model.conversations[0][-1]["content"]  # type: ignore[attr-defined]
    assert "Write the whole answer in French." in turn


def test_the_answer_streams_and_cites_the_passages_it_names() -> None:
    reply = "The rent is 4500 USD [1], and notice is sixty days [2]."
    streamed: list[str] = []

    answer = _service([LEASE, NOTICE], reply).ask("Rent and notice?", on_token=streamed.append)

    assert "".join(streamed) == reply
    assert answer.text == reply
    assert answer.citations == [LEASE, NOTICE]


def test_a_number_never_provided_is_dropped_from_text_and_citations() -> None:
    text, cited = resolve_citations("Rent is 4500 USD [1, 7]. Notice is 60 days [9].", [LEASE])

    assert text == "Rent is 4500 USD [1]. Notice is 60 days."
    assert cited == [LEASE]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("Sixty days [2], at 4500 USD [1].", ["notice", "rent"]),  # order of first citation
        ("4500 USD [1][1] and again [1].", ["rent"]),  # each passage once
        ("4500 USD [1][2].", ["rent", "notice"]),
        ("4500 USD [1، 2].", ["rent", "notice"]),  # Arabic comma
        ("الإيجار 4500 دولار [١].", ["rent"]),  # noqa: RUF001 -- Arabic-Indic digit
        ("No citation at all.", []),
    ],
)
def test_citation_markers_resolve_to_passages(reply: str, expected: list[str]) -> None:
    names = {LEASE.n: "rent", NOTICE.n: "notice"}

    _, cited = resolve_citations(reply, [LEASE, NOTICE])

    assert [names[chunk.n] for chunk in cited] == expected


# --- library questions (Task 7) ---------------------------------------------


class FakeRouter:
    """Returns a scripted library answer, library facts, or None for "not mine"."""

    def __init__(
        self,
        answer: ChatAnswer | None,
        facts: str | None = None,
        entities: EntityFacts | None = None,
    ) -> None:
        self.answer_with = answer
        self.facts_with = facts
        self.entities_with = entities
        self.passage_names: dict[int, list[str]] = {}
        self.routed: list[str] = []

    def route(self, question: str, trace: object = None) -> Route:
        self.routed.append(question)
        return Route(Intent.DOCUMENT_QUESTION, question=question)

    def answer(
        self, route: object, language: str | None = None, filters: object = None
    ) -> ChatAnswer | None:
        return self.answer_with

    def library_facts(self, route: object, filters: object = None) -> str | None:
        return self.facts_with

    def spell_names(self, text: str) -> str:
        return text

    def amounts(
        self, question: str, language: object = None, filters: object = None, **_: object
    ) -> None:
        return None

    def entity_facts(self, question: str, filters: object = None) -> EntityFacts | None:
        return self.entities_with

    def passage_entities(
        self, context: list[ContextChunk], known: EntityFacts | None, filters: object = None
    ) -> PassageEntities:
        return PassageEntities(facts=known, names=self.passage_names)


def test_a_library_question_is_answered_without_retrieval() -> None:
    """The whole point of the router: a count comes from the rows, so no passage is
    fetched and the model is never asked to count."""
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel("should not be used")
    router = FakeRouter(ChatAnswer(text="You have 5 documents."))
    service = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=model,
        router=router,  # type: ignore[arg-type]
    )
    streamed: list[str] = []

    answer = service.ask("how many documents do I have?", on_token=streamed.append)

    assert answer.text == "You have 5 documents."
    assert retriever.calls == [], "retrieval ran for a library question"
    assert model.conversations == [], "the model was asked to answer it"
    assert streamed == ["You have 5 documents."]


def test_a_normal_question_still_goes_through_retrieval() -> None:
    """The other half of "done when": routing must not take the ordinary path away."""
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel("The rent is 4500 USD [1].")
    router = FakeRouter(None)
    service = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=model,
        router=router,  # type: ignore[arg-type]
    )

    answer = service.ask("What is the rent?")

    assert retriever.calls, "retrieval was skipped"
    assert model.conversations, "the model was never asked"
    assert [chunk.n for chunk in answer.citations] == [1]


def test_the_router_sees_the_rewritten_follow_up() -> None:
    """A follow-up is routed on its standalone form, or "how many of those?" would be
    classified with no idea what "those" are."""
    router = FakeRouter(None)
    service = ChatService(
        retriever=FakeRetriever([LEASE]),  # type: ignore[arg-type]
        model=FakeChatModel(structured_reply=FRENCH_REWRITE),
        router=router,  # type: ignore[arg-type]
    )

    service.ask("Quel est son email ?", history=MANAGER)

    assert router.routed == ["Quel est l'email de Sara Haddad ?"]


def test_without_a_router_every_question_goes_through_retrieval() -> None:
    """A build with no router -- or no model to classify with -- behaves exactly as
    it did before Task 7."""
    retriever = FakeRetriever([LEASE])
    service = ChatService(retriever=retriever, model=FakeChatModel("x [1]."))  # type: ignore[arg-type]

    service.ask("how many documents do I have?")

    assert retriever.calls


# --- questions about the library itself --------------------------------------


LIBRARY_FACTS = (
    "The library holds 3 documents.\n"
    "- lease | category: Contract | summary: A twelve month lease.\n"
    "- invoice-902 | category: Invoice | summary: 780 EUR, due in 30 days.\n"
    "- minutes | category: Report | summary: not summarised yet"
)


def _library_service(
    reply: str = "Contract, Invoice, Report.",
) -> tuple[ChatService, object, object]:
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel(reply)
    router = FakeRouter(None, facts=LIBRARY_FACTS)
    service = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=model,
        router=router,  # type: ignore[arg-type]
    )
    return service, model, retriever


def test_a_question_about_the_library_is_written_by_the_model() -> None:
    """It used to be a string built in the router, so every phrasing of it got the
    whole table, arriving at once because no model was involved."""
    service, model, retriever = _library_service()

    answer = service.ask("list categories")

    assert answer.text == "Contract, Invoice, Report."
    assert retriever.calls == [], "a library question searched the passages"  # type: ignore[attr-defined]
    (conversation,) = model.conversations  # type: ignore[attr-defined]
    assert [message["role"] for message in conversation] == ["system", "user"]
    assert "answer the question that was actually asked" in conversation[0]["content"].lower()
    assert LIBRARY_FACTS in conversation[-1]["content"]
    assert "Question: list categories" in conversation[-1]["content"]


def test_a_library_answer_streams_like_any_other() -> None:
    """The complaint that started this: it arrived in one block while every other
    answer was written out word by word."""
    service, _, _ = _library_service("Contract, Invoice and Report.")
    streamed: list[str] = []

    service.ask("list categories", on_token=streamed.append)

    assert len(streamed) > 1, "the answer arrived in one piece"
    assert "".join(streamed) == "Contract, Invoice and Report."


def test_a_library_question_is_asked_with_reasoning_on() -> None:
    """Measured, not assumed: asked which names start with "l", qwen3:8b without
    reasoning listed all 22 documents and then looped for 381 lines; with it, the
    same rows gave the four names and stopped."""
    service, model, _ = _library_service()

    service.ask("which documents start with l?")

    assert model.thinking == [True]  # type: ignore[attr-defined]


def test_a_library_answer_cites_nothing() -> None:
    """There is no page to point at: the records are rows, not passages."""
    service, _, _ = _library_service()

    assert service.ask("what have I got?").citations == []


def test_the_library_answer_is_asked_in_the_question_s_language() -> None:
    service, model, _ = _library_service()

    service.ask("ما هي المستندات لدي؟")

    (conversation,) = model.conversations  # type: ignore[attr-defined]
    assert "Arabic" in conversation[-1]["content"]


def test_an_exact_library_answer_still_skips_the_model() -> None:
    """A count is exact and has one right form, so it is still answered from the rows
    without asking the model to count."""
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel("should not be used")
    router = FakeRouter(ChatAnswer(text="You have 5 documents."), facts=LIBRARY_FACTS)
    service = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=model,
        router=router,  # type: ignore[arg-type]
    )

    answer = service.ask("how many documents do I have?")

    assert answer.text == "You have 5 documents."
    assert model.conversations == []


def test_a_passage_carries_what_the_app_knows_about_the_document() -> None:
    """The model has no other way to know how a document was filed. Without it, asked
    "what category is the staff handbook?" it answered "Reference material" and put a
    citation on it; asked which contracts were Arabic, it named an English one."""
    filed = LEASE.model_copy(update={"category": "Contract", "language": "ar"})
    service = _service([filed])

    service.ask("What category is this?")

    turn = service._model.conversations[0][-1]["content"]  # type: ignore[attr-defined]
    assert 'category="Contract"' in turn
    assert 'language="ar"' in turn


def test_a_passage_with_nothing_filed_says_nothing() -> None:
    """An unfiled document must not reach the model as category="None"."""
    service = _service([LEASE])

    service.ask("What is the rent?")

    turn = service._model.conversations[0][-1]["content"]  # type: ignore[attr-defined]
    assert "category=" not in turn and "language=" not in turn


def test_only_passages_that_matched_well_count_as_being_about_the_documents() -> None:
    """What the screen reads to decide whether "cites no page" is worth saying.
    Retrieval returns passages for "hello" too, so counting them told it nothing."""
    weak = LEASE.model_copy(update={"similarity": 0.2})
    strong = NOTICE.model_copy(update={"similarity": 0.6})

    assert _service([weak]).ask("hello").passages_offered == 0
    assert _service([weak, strong]).ask("What is the rent?").passages_offered == 1


# --- the trace (phase 1) ------------------------------------------------------


def test_without_a_trace_nothing_changes() -> None:
    """Every existing caller passes no trace. The default must cost nothing and alter
    nothing, which is the whole claim of this phase."""
    service = _service([LEASE])

    answer = service.ask("What is the rent?")

    assert answer.text and [chunk.n for chunk in answer.citations] == [1]


def test_the_trace_records_each_call_in_the_order_it_happened() -> None:
    service = _service([LEASE], reply="4500 USD [1].")
    trace = ChatTrace()

    service.ask("What is the rent?", trace=trace)

    assert [call.name for call in trace.calls] == ["answer"]
    assert trace.calls[0].model == service._model.name  # type: ignore[attr-defined]
    assert trace.calls[0].prompt_chars > 0
    assert trace.latency_ms >= 0


def test_a_follow_up_records_the_rewrite_and_the_question_it_was_searched_as() -> None:
    """The rewritten form is what retrieval saw; without it a saved turn cannot say
    why the passages it got were the passages it got."""
    service = ChatService(
        retriever=FakeRetriever([LEASE]),  # type: ignore[arg-type]
        model=FakeChatModel("The rent is 4500 USD [1].", structured_reply=FRENCH_REWRITE),
    )
    trace = ChatTrace()

    service.ask("Quel est son email ?", history=MANAGER, trace=trace)

    assert [call.name for call in trace.calls] == ["rewrite", "answer"]
    assert trace.rewritten == "Quel est l'email de Sara Haddad ?"
    assert trace.question == "Quel est son email ?"


def test_the_trace_keeps_every_passage_not_only_the_cited_ones() -> None:
    """The passages that scored well and were never cited are the hard negatives. They
    are the reason this is recorded at all, and nothing else keeps them."""
    service = _service([LEASE, NOTICE], reply="4500 USD [1].")
    trace = ChatTrace()

    service.ask("What is the rent?", trace=trace)

    assert [chunk.title for chunk in trace.retrieved] == ["lease", "lease"]
    assert trace.cited_ns == [1], "only the first was cited"
    assert len(trace.retrieved) > len(trace.cited_ns)


def test_the_trace_records_which_way_the_answer_went() -> None:
    retriever = FakeRetriever([LEASE])
    router = FakeRouter(ChatAnswer(text="You have 5 documents."))
    service = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=FakeChatModel("unused"),
        router=router,  # type: ignore[arg-type]
    )
    trace = ChatTrace()

    service.ask("how many documents do I have?", trace=trace)

    assert trace.answer_path == "router_rows"
    assert trace.calls == [], "an answer read from rows asks the model nothing"


def test_a_library_answer_is_marked_as_one_and_records_its_reasoning_call() -> None:
    service, _, _ = _library_service()
    trace = ChatTrace()

    service.ask("list categories", trace=trace)

    assert trace.answer_path == "library"
    assert [call.name for call in trace.calls] == ["library"]
    assert trace.calls[0].think is True


def test_the_trace_records_the_prompts_it_used_by_digest() -> None:
    """An edit to a prompt is an edit to the question the model was asked. Without the
    digest, data gathered before and after an edit is indistinguishable."""
    service = _service([LEASE])
    trace = ChatTrace()

    service.ask("What is the rent?", trace=trace)

    assert set(trace.prompts) == {"chat_answer", "chat_question"}
    assert all(len(value) == 12 for value in trace.prompts.values())
    assert trace.prompts["chat_answer"] == digest("chat_answer")


def test_the_trace_records_the_scope_the_question_was_asked_under() -> None:
    service = _service([LEASE])
    trace = ChatTrace()

    service.ask("What is the rent?", filters=SearchFilters(categories=["Contract"]), trace=trace)

    assert trace.scope is not None and trace.scope["categories"] == ["Contract"]
    assert ChatTrace().scope is None  # all documents


def test_a_call_that_raises_is_still_timed() -> None:
    """A question that failed after six seconds in the answer call is exactly the one
    worth knowing about."""
    trace = ChatTrace()

    with pytest.raises(RuntimeError), record(trace, "answer", model="fake"):
        raise RuntimeError("the model fell over")

    assert [call.name for call in trace.calls] == ["answer"]
    assert trace.calls[0].ms >= 0


ALI = EntityFacts(
    text='<entities>\n<entity name="Ali" type="Person" also_written="Ali Haddad" '
    'mentions="3" documents="3">\n</entity>\n</entities>',
    entity_ids=["ali-id"],
    names=["Ali"],
    tokens=40,
)


def test_who_a_question_names_goes_with_the_passages() -> None:
    """ "How many people are named Ali?" after Ali and Ali Haddad were merged: the
    model gets the one record, and retrieval reads what mentions it, so it can no
    longer count two spellings as two people."""
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel("One person is named Ali [1].")
    service = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=model,
        budget_tokens=1234,
        router=FakeRouter(None, entities=ALI),  # type: ignore[arg-type]
    )
    trace = ChatTrace()

    service.ask("How many people are named Ali?", trace=trace)

    prompt = model.conversations[-1][-1]["content"]
    assert 'also_written="Ali Haddad"' in prompt
    assert prompt.index("<entities>") < prompt.index("<passage")
    assert retriever.about == [["ali-id"]]
    # The records come out of the passages' budget, and so does the room kept for
    # the records of who the passages mention.
    assert retriever.calls[0][2] == 1234 - 40 - PASSAGE_ENTITY_BUDGET
    assert trace.entities == ["Ali"]


def test_a_question_naming_nobody_has_no_records_section() -> None:
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel("The rent is 4500 USD [1].")
    service = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=model,
        router=FakeRouter(None),  # type: ignore[arg-type]
    )
    service.ask("What is the rent?")
    prompt = model.conversations[-1][-1]["content"]
    assert "<entities>" not in prompt and "register" not in prompt
    assert prompt.startswith("Passages from the user's documents.")
    assert retriever.about == [()]


def test_each_passage_says_which_records_it_mentions() -> None:
    """ "How many people pay rent?" names nobody. The lease saying "Ali Haddad" and
    the contract saying "Ali" are both tagged with the one record they belong to."""
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel("One person pays rent [1].")
    router = FakeRouter(None, entities=ALI)
    router.passage_names = {1: ["Ali", "ACME Holding Ltd"]}
    service = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=model,
        router=router,  # type: ignore[arg-type]
    )
    service.ask("How many people pay rent?")
    prompt = model.conversations[-1][-1]["content"]
    assert 'mentions="Ali; ACME Holding Ltd">' in prompt


def test_a_follow_up_is_answered_with_what_it_means_in_full() -> None:
    """Shown "who else?" alone, the model asked what it referred to, though the
    passages that answered the rewritten question were right there."""
    model = FakeChatModel("Sara Khalil [1].", structured_reply=FRENCH_REWRITE)
    service = ChatService(retriever=FakeRetriever([LEASE]), model=model)  # type: ignore[arg-type]

    service.ask("Quel est son email ?", history=MANAGER)

    prompt = model.conversations[-1][-1]["content"]
    assert "Quel est son email ? (Quel est l'email de Sara Haddad ?)" in prompt


def test_a_count_is_answered_with_reasoning_on_and_room_for_it() -> None:
    """In one pass qwen3:8b read the English lease and stopped -- "only one person
    pays rent" -- with Sara Khalil's Arabic lease the first passage it was given.
    With reasoning on it read both."""
    model = FakeChatModel("Two people pay rent [1][2].")
    service = ChatService(
        retriever=FakeRetriever([LEASE]),  # type: ignore[arg-type]
        model=model,
        max_tokens=1024,
    )
    trace = ChatTrace()
    service.ask("How many people pay rent?", trace=trace)
    assert model.thinking == [True]
    assert trace.calls[-1].think is True and trace.calls[-1].max_tokens == 4096


def test_a_plain_question_keeps_the_configured_reasoning() -> None:
    model = FakeChatModel("The rent is 4500 USD [1].")
    _service_with(model).ask("What is the rent?")
    assert model.thinking == [None]


def test_a_count_whose_reasoning_used_every_token_is_asked_again_without() -> None:
    class SpentOnReasoning(FakeChatModel):
        def chat(self, messages, **kwargs):  # type: ignore[no-untyped-def, override]
            reply = super().chat(messages, **kwargs)
            return "" if kwargs.get("think") else reply

    model = SpentOnReasoning("Two people pay rent [1].")
    answer = _service_with(model).ask("How many people pay rent?")
    assert model.thinking == [True, False]
    assert answer.text == "Two people pay rent [1]."


@pytest.mark.parametrize(
    "reply",
    [
        '21 days ["Leave policy" 1].',
        "21 days [«Leave policy», 1].",
        '21 يوماً ["سياسة الإجازات" 1].',
    ],
)
def test_a_citation_with_the_document_name_quoted_is_read_as_the_number(reply: str) -> None:
    """The right answer, 21 days, reached the screen with no source: the model wrote
    its citation as the document's name and the number."""
    text, cited = resolve_citations(reply, [LEASE])
    assert [chunk.n for chunk in cited] == [1]
    assert text.endswith("[1].")


@pytest.mark.parametrize(
    ("reply", "shown"),
    [
        (
            'هي 3200 دولار ["الأجرة 3200 دولار في الشهر" [1]].',
            'هي 3200 دولار ("الأجرة 3200 دولار في الشهر") [1].',
        ),
        ('هي 3200 دولار ["3200 دولار"] [1].', 'هي 3200 دولار ("3200 دولار") [1].'),
    ],
)
def test_a_quotation_in_brackets_keeps_its_source(reply: str, shown: str) -> None:
    """rent-ar failed the gate 0 of 3: the passage's wording put in brackets is no
    citation the app can read, and the answer reached the screen with no source."""
    from offline_analyzer.evaluation.checks import _citations

    text, cited = resolve_citations(reply, [LEASE])
    assert text == shown and [chunk.n for chunk in cited] == [1]
    assert _citations(text).passed


def test_a_bracket_that_is_not_a_quoted_name_is_left_alone() -> None:
    text, cited = resolve_citations("See [page 3] of it.", [LEASE])
    assert text == "See [page 3] of it." and cited == []


def _service_with(model: FakeChatModel) -> ChatService:
    return ChatService(retriever=FakeRetriever([LEASE]), model=model)  # type: ignore[arg-type]


def test_a_question_gets_the_not_found_sentence_in_its_own_language_only() -> None:
    model = FakeChatModel("لم أجد إجابة لهذا السؤال في المستندات.")
    _service_with(model).ask("ما هو تاريخ انتهاء بوليصة التأمين؟")
    # The answer's call; the one after it answers from general knowledge.
    prompt = model.conversations[0][-1]["content"]
    assert 'reply with exactly: "لم أجد إجابة لهذا السؤال في المستندات."' in prompt
    assert "I couldn't find" not in prompt


def test_a_count_gets_a_narrower_not_found_sentence() -> None:
    """No one passage answers a count, so "nothing here answers it" was a door the
    model took 1 time in 5 for "how many people pay rent?"."""
    model = FakeChatModel("Two people pay rent [1].")
    _service_with(model).ask("How many people pay rent?")
    prompt = model.conversations[-1][-1]["content"]
    assert "If no passage mentions even one of what the question asks for" in prompt
    assert "nothing here answers it" not in prompt


def test_an_answer_says_what_it_is_doing_before_its_first_word() -> None:
    """For the chat screen's waiting line: the search, the documents read, then the
    writing -- or the reasoning, for a question that gathers across passages."""
    steps: list[tuple[str, tuple[str, ...]]] = []
    service = _service_with(FakeChatModel("The rent is 4500 USD [1]."))
    service.ask("What is the rent?", on_step=lambda step: steps.append((step.kind, step.titles)))
    assert steps == [
        ("understanding", ()),
        ("searching", ()),
        ("reading", (LEASE.title,)),
        ("writing", ()),
    ]

    steps.clear()
    service.ask("How many people pay rent?", on_step=lambda s: steps.append((s.kind, s.titles)))
    assert steps[-1] == ("thinking", ())


def test_the_chat_s_scope_reaches_every_answer_the_router_gives() -> None:
    """Task 45: the router was given the route and the language and never the scope,
    so a chat about two documents listed the whole library."""
    seen: list[object] = []

    class Scoped(FakeRouter):
        def answer(self, route, language=None, filters=None):  # type: ignore[no-untyped-def, override]
            seen.append(("answer", filters))
            return None

        def library_facts(self, route, filters=None):  # type: ignore[no-untyped-def, override]
            seen.append(("library_facts", filters))
            return None

        def entity_facts(self, question, filters=None):  # type: ignore[no-untyped-def, override]
            seen.append(("entity_facts", filters))
            return None

        def passage_entities(self, context, known, filters=None):  # type: ignore[no-untyped-def, override]
            seen.append(("passage_entities", filters))
            return super().passage_entities(context, known)

    scope = SearchFilters(document_ids=["d2"])
    service = ChatService(
        retriever=FakeRetriever([LEASE]),  # type: ignore[arg-type]
        model=FakeChatModel("The rent is 4500 USD [1]."),
        router=Scoped(None),  # type: ignore[arg-type]
    )
    service.ask("list all documents", filters=scope)
    assert [name for name, _ in seen] == [
        "answer",
        "library_facts",
        "entity_facts",
        "passage_entities",
    ]
    assert all(filters is scope for _, filters in seen)


# --- conversation, reworking an answer, and complaints (chat-bot-work.md Task 47) ----------


class _ChattyRouter(FakeRouter):
    """Routes every question as conversation, as the real router does "hello"."""

    def route(self, question: str, trace: object = None) -> Route:
        self.routed.append(question)
        return Route(Intent.CONVERSATION, question=question)


RENT = [
    {"role": "user", "content": "What is the rent in the lease?"},
    {"role": "assistant", "content": "The rent is 4500 USD per month [1]."},
]


def _kind(kind: str, question: str = "") -> str:
    return json.dumps({"kind": kind, "question": question})


def test_a_greeting_is_answered_as_it_is_with_no_search_and_no_sources() -> None:
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel("Hello! Ask me anything about your documents.")
    service = ChatService(retriever=retriever, model=model, router=_ChattyRouter(None))  # type: ignore[arg-type]
    trace = ChatTrace()
    pieces: list[str] = []

    answer = service.ask("hello", on_token=pieces.append, trace=trace)

    assert retriever.calls == [] and answer.citations == [] and answer.passages_offered == 0
    assert answer.text == "Hello! Ask me anything about your documents." and "".join(pieces).strip()
    assert trace.answer_path == "conversation"
    assert "you have not read them" in model.conversations[0][0]["content"]


def test_thanks_after_an_answer_is_conversation_not_a_new_search() -> None:
    retriever = FakeRetriever([LEASE])
    router = FakeRouter(None)
    service = ChatService(
        retriever=retriever,  # type: ignore[arg-type]
        model=FakeChatModel("You're welcome!", structured_reply=_kind("conversation")),
        router=router,  # type: ignore[arg-type]
    )

    answer = service.ask("thanks!", history=RENT)

    assert answer.text == "You're welcome!" and retriever.calls == [] and router.routed == []


def test_make_it_prettier_reworks_the_last_answer_instead_of_searching_again() -> None:
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel(
        "**Rent:** 4500 USD per month", structured_reply=_kind("about_last_answer")
    )
    service = ChatService(retriever=retriever, model=model)  # type: ignore[arg-type]
    trace = ChatTrace()

    answer = service.ask("same response make it prettier for the reader", history=RENT, trace=trace)

    assert retriever.calls == [] and answer.citations == []
    assert answer.text == "**Rent:** 4500 USD per month" and trace.answer_path == "rework"
    prompt = model.conversations[0][-1]["content"]
    assert "The rent is 4500 USD per month [1]." in prompt  # the answer it reworks
    assert "same response make it prettier for the reader" in prompt


def test_a_complaint_asks_the_earlier_question_again_carefully() -> None:
    retriever = FakeRetriever([LEASE])
    model = FakeChatModel(
        "The rent is 4500 USD per month [1].",
        structured_reply=_kind("complaint", "What is the monthly rent in the lease?"),
    )
    service = ChatService(retriever=retriever, model=model)  # type: ignore[arg-type]

    service.ask("your answer is not related to my question", history=RENT)

    assert retriever.calls[0][0] == "What is the monthly rent in the lease?"
    assert model.thinking == [True]  # more care than the first time
    asked = model.conversations[0][-1]["content"]
    assert "did not answer this" in asked and "What is the monthly rent in the lease?" in asked


@pytest.mark.parametrize("reply", ['{"kind": "nonsense", "question": "Q?"}', '{"question": "Q?"}'])
def test_an_unknown_or_missing_kind_is_an_ordinary_question(reply: str) -> None:
    service = _follow_up(reply)

    service.ask("and the rent?", history=RENT)

    assert service._retriever.calls[0][0] == "Q?"  # type: ignore[attr-defined]


class _RewritesInTurn(FakeChatModel):
    """The follow-up rewrite answered with one scripted reply after another."""

    def __init__(self, *replies: str) -> None:
        super().__init__()
        self._replies = list(replies)

    def chat(self, messages, *, json_schema=None, **kwargs):  # type: ignore[no-untyped-def]
        if json_schema is not None:
            self.structured_reply = self._replies.pop(0) if self._replies else self.structured_reply
        return super().chat(messages, json_schema=json_schema, **kwargs)


ARCHIVE_TALK = [
    {"role": "user", "content": "من شارك في التحركات بين 2010 و2015؟"},
    {"role": "assistant", "content": "4378 اسمًا."},
]
IN_ENGLISH = '{"kind": "question", "question": "Why did the drivers in Tripoli strike in 2011?"}'
IN_ARABIC = '{"kind": "question", "question": "لماذا اعتصم سائقو النقل العام في طرابلس سنة 2011؟"}'


def _rewriting(*replies: str) -> ChatService:
    return ChatService(retriever=FakeRetriever([LEASE]), model=_RewritesInTurn(*replies))  # type: ignore[arg-type]


def test_a_rewrite_in_another_language_is_asked_for_again_in_the_question_s() -> None:
    """Arabic documents were searched in English, and their tables read with English
    names for their towns (Ali's test of the archive, 2026-11-11)."""
    service = _rewriting(IN_ENGLISH, IN_ARABIC)

    service.ask("لماذا اعتصموا في طرابلس؟", history=ARCHIVE_TALK)

    assert service._retriever.calls[0][0] == "لماذا اعتصم سائقو النقل العام في طرابلس سنة 2011؟"  # type: ignore[attr-defined]
    first, second = service._model.structured  # type: ignore[attr-defined]
    assert "Write the question in Arabic" not in first[-1]["content"]
    assert second[-1]["content"].endswith("Write the question in Arabic, not in another language.")


def test_a_question_that_says_enough_is_searched_as_asked_when_the_language_stays_wrong() -> None:
    service = _rewriting(IN_ENGLISH, IN_ENGLISH)
    asked = "لماذا اعتصم سائقو النقل العام في طرابلس سنة 2011؟"

    service.ask(asked, history=ARCHIVE_TALK)

    assert service._retriever.calls[0][0] == asked  # type: ignore[attr-defined]


def test_a_short_follow_up_keeps_its_rewrite_whatever_the_language() -> None:
    """«ولماذا؟» alone finds nothing: what it means, in English, still does."""
    service = _rewriting(IN_ENGLISH, IN_ENGLISH)

    service.ask("ولماذا؟", history=ARCHIVE_TALK)

    assert service._retriever.calls[0][0] == "Why did the drivers in Tripoli strike in 2011?"  # type: ignore[attr-defined]


def test_a_rewrite_in_the_question_s_language_costs_one_call() -> None:
    service = _rewriting(IN_ARABIC)

    service.ask("لماذا اعتصموا في طرابلس؟", history=ARCHIVE_TALK)

    assert len(service._model.structured) == 1  # type: ignore[attr-defined]


def test_a_few_words_that_point_back_are_rewritten_in_their_language_whatever_their_number() -> (
    None
):
    """«ممكن شرح مفصل عن الحادثة» is five words, and "the incident" of nothing by itself:
    it was searched as asked, and answered from general knowledge."""
    in_english = (
        '{"kind": "question", "question": "What is a detailed account of the drivers\' protest?"}'
    )
    in_arabic = (
        '{"kind": "question", "question": "ما تفاصيل اعتصام سائقي النقل العام في طرابلس سنة 2011؟"}'
    )
    service = _rewriting(in_english, in_arabic)

    service.ask("ممكن شرح مفصل عن الحادثة", history=ARCHIVE_TALK)

    assert (
        service._retriever.calls[0][0] == "ما تفاصيل اعتصام سائقي النقل العام في طرابلس سنة 2011؟"
    )  # type: ignore[attr-defined]


def test_a_rewrite_that_comes_back_as_asked_is_asked_for_in_full_when_it_points_back() -> None:
    as_asked = '{"kind": "question", "question": "ممكن شرح مفصل عن الحادثة"}'
    in_full = (
        '{"kind": "question", "question": "ما تفاصيل اعتصام سائقي النقل العام في طرابلس سنة 2011؟"}'
    )
    service = _rewriting(as_asked, in_full)

    service.ask("ممكن شرح مفصل عن الحادثة", history=ARCHIVE_TALK)

    assert (
        service._retriever.calls[0][0] == "ما تفاصيل اعتصام سائقي النقل العام في طرابلس سنة 2011؟"
    )  # type: ignore[attr-defined]
    assert (
        "points at what the conversation was about" in service._model.structured[1][-1]["content"]
    )  # type: ignore[attr-defined]


def test_a_question_with_its_own_dates_is_searched_as_asked() -> None:
    """Rewritten, it took on the town and the year of the question before it."""
    narrowed = '{"kind": "question", "question": "ما هي الاعتصامات في طرابلس سنة 2011؟"}'
    service = _rewriting(narrowed)
    asked = "اشرح لي بالتفصيل عن كل الاعتصامات مع عدد المشاركين"

    service.ask(asked, history=ARCHIVE_TALK)

    assert service._retriever.calls[0][0] == asked  # type: ignore[attr-defined]
