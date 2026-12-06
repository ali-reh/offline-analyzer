"""The answer from general knowledge that only says the question back is left out: under
"not found" it read as an answer (Ali's test of the archive, 2026-11-11)."""

from __future__ import annotations

import pytest

from offline_analyzer.services.chat_service import ChatService
from tests.fakes import FakeChatModel
from tests.unit.test_chat_service import FakeRetriever

_NOT_FOUND = "لم أجد إجابة لهذا السؤال في المستندات."


class _NotFoundThen(FakeChatModel):
    """Says "not found" to the question over the passages, then `general` from its own
    knowledge."""

    def __init__(self, general: str) -> None:
        super().__init__(_NOT_FOUND)
        self._general = general

    def chat(self, messages, **kwargs):  # type: ignore[no-untyped-def]
        reply = super().chat(messages, **kwargs)
        self.reply = self._general
        return reply


@pytest.mark.parametrize(
    "said_back",
    [
        "من شارك في التحركات بين 2010 و2015؟",
        "من شارك في التحركات بين 2010 و2015",
        "«من شارك في التحركات بين 2010 و2015؟»",
    ],
)
def test_the_question_said_back_is_not_an_answer(said_back: str) -> None:
    chat = ChatService(retriever=FakeRetriever([]), model=_NotFoundThen(said_back))  # type: ignore[arg-type]

    answer = chat.ask("من شارك في التحركات بين 2010 و2015؟")

    assert answer.text == _NOT_FOUND


def test_a_real_answer_from_general_knowledge_is_kept() -> None:
    chat = ChatService(retriever=FakeRetriever([]), model=_NotFoundThen("عاصمة لبنان هي بيروت."))  # type: ignore[arg-type]

    answer = chat.ask("ما عاصمة لبنان؟")

    assert answer.text.startswith(_NOT_FOUND) and answer.text.endswith("عاصمة لبنان هي بيروت.")
