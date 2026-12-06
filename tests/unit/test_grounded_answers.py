"""A question the search matched closely is said to be about the documents and answered
from the passages: left to decide, the small models took long questions for general ones
and answered from memory (the long-form benchmark and Ali's hand test, 2026-11-11)."""

from __future__ import annotations

from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import ContextChunk
from offline_analyzer.services.chat_service import (
    _GROUNDED_AT,
    _GROUNDING_RULE,
    NOT_FOUND,
    ChatService,
)
from tests.fakes import FakeChatModel
from tests.unit.test_chat_service import FakeRetriever


def _passages(similarity: float | None, count: int = _GROUNDED_AT) -> list[ContextChunk]:
    return [
        ContextChunk(
            n=n,
            document_id="book",
            title="book",
            page_start=n,
            page_end=n,
            text=f"Page {n} of the book.",
            tokens=10,
            similarity=similarity,
        )
        for n in range(1, count + 1)
    ]


def _turn(passages: list[ContextChunk], **service: bool) -> str:
    """The user turn the model is sent for a question over `passages`."""
    model = FakeChatModel("Selim won at Chaldiran [1].")
    chat = ChatService(
        retriever=FakeRetriever(passages),  # type: ignore[arg-type]
        model=model,
        budget_tokens=5000,
        **service,
    )
    chat.ask("Where was the decisive battle with the Shah?")
    return model.conversations[0][-1]["content"]


def test_a_closely_matched_question_is_said_to_be_about_the_documents() -> None:
    turn = _turn(_passages(0.6))

    assert _GROUNDING_RULE in turn
    assert turn.index("Question:") < turn.index(_GROUNDING_RULE), "after the question"
    assert NOT_FOUND["en"] in turn, "the way out stays: passages that do not say it"


def test_a_loosely_matched_question_is_left_to_the_model_as_before() -> None:
    for similarity in (0.2, None):  # a greeting's passages; keyword-only matches
        assert "match this question closely" not in _turn(_passages(similarity))


def test_two_close_passages_are_not_enough() -> None:
    passages = _passages(0.6, _GROUNDED_AT - 1) + _passages(0.2, 1)

    assert _GROUNDING_RULE not in _turn(passages)


def test_it_can_be_turned_off() -> None:
    assert _GROUNDING_RULE not in _turn(_passages(0.6), grounded=False)
    assert Settings().chat.grounded is True
