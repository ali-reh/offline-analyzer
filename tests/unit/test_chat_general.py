"""Answers from general knowledge when the documents do not answer (Ali, 2026-11-05:
"sometimes its 'not in documents' let the model answer on general knowledge not just
trapped inside the documents")."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from offline_analyzer.core.models import ChatTrace
from offline_analyzer.services.chat_service import NOT_FOUND, ChatService, says_not_found
from tests.unit.test_chat_service import LEASE, FakeRetriever

FACTS = "From general knowledge: 1. Beirut is the capital. 2. The cedar is on the flag."


class _Scripted:
    """Says each reply in turn, streamed in one piece; keeps what it was sent."""

    name = "scripted"

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.sent: list[list[dict[str, str]]] = []

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
        on_token: Callable[[str], None] | None = None,
        think: bool | None = None,
    ) -> str:
        self.sent.append([dict(m) for m in messages])
        reply = self.replies.pop(0)
        if on_token is not None:
            on_token(reply)
        return reply

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


def _service(model: _Scripted, **options: object) -> ChatService:
    return ChatService(
        retriever=FakeRetriever([LEASE]),  # type: ignore[arg-type]
        model=model,  # type: ignore[arg-type]
        budget_tokens=1234,
        **options,  # type: ignore[arg-type]
    )


def test_not_in_the_documents_is_said_then_answered_from_general_knowledge() -> None:
    model = _Scripted(NOT_FOUND["en"], FACTS)
    streamed: list[str] = []
    trace = ChatTrace()

    answer = _service(model).ask(
        "give me 7 facts about lebanon", on_token=streamed.append, trace=trace
    )

    assert answer.text == f"{NOT_FOUND['en']}\n\n{FACTS}"
    assert "".join(streamed) == answer.text  # what streamed is what is kept
    assert not answer.citations and trace.answer_path == "general"
    system = model.sent[1][0]["content"]
    assert "general knowledge" in system and NOT_FOUND["en"] in system
    assert model.sent[1][-1] == {"role": "user", "content": "give me 7 facts about lebanon"}


def test_an_answer_from_the_documents_is_kept_as_it_is() -> None:
    model = _Scripted("The rent is 4500 USD [1].")

    answer = _service(model).ask("how much is the rent?")

    assert answer.text == "The rent is 4500 USD [1]." and len(model.sent) == 1


def test_a_question_only_the_files_answer_stays_not_found() -> None:
    """The general answer says it cannot know (its own words): kept. Said as the
    not-found sentence again: the first one stands, once."""
    model = _Scripted(NOT_FOUND["en"], NOT_FOUND["en"])

    answer = _service(model).ask("when does my lease end?")

    assert answer.text == NOT_FOUND["en"]


def test_documents_only_when_asked() -> None:
    model = _Scripted(NOT_FOUND["en"])

    answer = _service(model, general_knowledge=False).ask("give me 7 facts about lebanon")

    assert answer.text == NOT_FOUND["en"] and len(model.sent) == 1


def test_the_sentence_is_known_in_each_language() -> None:
    assert all(says_not_found(sentence) for sentence in NOT_FOUND.values())
    assert says_not_found(f' "{NOT_FOUND["ar"]}" ')
    assert not says_not_found(f"{NOT_FOUND['en']} But the lease says [1].")


def test_a_key_mash_is_asked_about_and_nothing_is_searched() -> None:
    """Ali (2026-11-05): "dhajkhdasjkdhajkhdkasd" got "not in your documents"."""
    from offline_analyzer.services.chat_service import looks_unclear

    model = _Scripted()
    service = _service(model)
    streamed: list[str] = []

    answer = service.ask("dhajkhdasjkdhajkhdkasd", on_token=streamed.append)

    assert answer.text.startswith("I didn't understand") and "say it another way" in answer.text
    assert "".join(streamed) == answer.text and model.sent == []  # no model, no search
    assert service._retriever.calls == []  # type: ignore[attr-defined]
    for word in ("hello", "strengths", "rhythm", "knightsbridge", "brb", "ما هذا", "17*23"):
        assert not looks_unclear(word), word
    for mash in ("asdfgh", "jfjfjfjf", "sdfsdf sdfsdf", "kdjfhgkdjfhg"):
        assert looks_unclear(mash), mash


def test_a_message_to_write_in_the_chat_is_written_not_searched_for() -> None:
    """The night run (2026-11-09): «اكتبلي رسالة قصيرة لصاحب البيت بالشات» came back about
    "the invoice" -- the library's passages were put in it."""
    model = _Scripted("مرحبا أستاذ، ...")
    service = _service(model)

    service.ask("اكتبلي رسالة قصيرة لصاحب البيت بالشات، بدي انسخها")

    assert service._retriever.calls == []  # type: ignore[attr-defined]
    assert LEASE.text not in str(model.sent)


def test_a_message_from_a_document_is_still_searched_for() -> None:
    model = _Scripted("Dear landlord, as the lease says [1] ...")
    service = _service(model)

    service.ask("write me a short email to my landlord based on the lease")

    assert service._retriever.calls  # type: ignore[attr-defined]


def test_a_question_naming_a_document_is_answered_from_it_alone() -> None:
    """Night run E1/E2 (2026-11-09): "the total of invoices_q3" added up every invoice in
    the library (15,300.5, not 3,255); "what does the handbook say about leave?" answered
    "21 days" from another document's passage."""
    from offline_analyzer.core.models import ContextChunk
    from offline_analyzer.services.chat_service import _computed_total, _of_the_named

    def chunk(n: int, title: str, text: str) -> ContextChunk:
        return ContextChunk(
            n=n, document_id=title, title=title, page_start=1, page_end=1, text=text, tokens=20
        )

    context = [
        chunk(
            1,
            "invoices_q3",
            "Invoice 311: 420 USD.\nInvoice 317: 1250 USD.\nInvoice 322: 610 USD.\n"
            "Invoice 330: 95 USD.\nInvoice 334: 880 USD.",
        ),
        chunk(2, "Commercial_Invoice_1092", "Total due: 9,800 USD."),
        chunk(3, "handbook", "The working day runs from 09:00 to 17:00."),
        chunk(4, "policy_ar", "يستحق الموظف إجازة سنوية مدتها 21 يومًا."),
    ]
    named = _of_the_named("شو مجموع الفواتير بـ invoices_q3؟", context)
    assert [c.title for c in named] == ["invoices_q3"] and named[0].n == 1
    assert "= 3,255 USD" in _computed_total("شو مجموع الفواتير بـ invoices_q3؟", named)
    assert [c.title for c in _of_the_named("شو بيقول الـ handbook عن الإجازات؟", context)] == [
        "handbook"
    ]
    assert len(_of_the_named("how long is the annual leave?", context)) == 4


def test_a_named_document_that_does_not_say_it_is_not_answered_from_general_knowledge() -> None:
    """5-after E2 (2026-11-09): the handbook says nothing about leave; the answer said so,
    then general knowledge wrote what "the handbook" says about leave and cited it [1]."""
    from offline_analyzer.core.models import ContextChunk

    def chunk(n: int, title: str, text: str) -> ContextChunk:
        return ContextChunk(
            n=n, document_id=title, title=title, page_start=1, page_end=1, text=text, tokens=20
        )

    model = _Scripted(NOT_FOUND["ar"], "يمنح الكتيب إجازة من 10 إلى 15 يومًا [1].")
    service = ChatService(
        retriever=FakeRetriever(  # type: ignore[arg-type]
            [chunk(1, "handbook", "The working day runs from 09:00 to 17:00."),
             chunk(2, "policy_ar", "يستحق الموظف إجازة سنوية مدتها 21 يومًا.")]
        ),
        model=model,  # type: ignore[arg-type]
        budget_tokens=1234,
    )  # fmt: skip
    answer = service.ask("شو بيقول الـ handbook عن الإجازات؟")
    assert says_not_found(answer.text) and len(model.sent) == 1  # no second, general answer
    assert "21" not in str(model.sent)  # policy_ar's passage was not given
