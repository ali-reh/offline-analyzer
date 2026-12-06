"""Spoken Arabic questions put in standard Arabic for the search and the answer
(nlp/dialect.py; the history benchmark, 2026-11-11)."""

from __future__ import annotations

import pytest

from offline_analyzer.nlp.dialect import standard_arabic
from offline_analyzer.services.chat_service import ChatService
from tests.fakes import FakeChatModel
from tests.unit.test_chat_service import FakeRetriever


@pytest.mark.parametrize(
    ("typed", "standard"),
    [
        ("قديش كلّف الحكم عبد الله باشا؟", "كم كلّف الحكم عبد الله باشا؟"),
        ("مين أسّس «الاتحاد اللبناني» بالقاهرة وإيمتى؟", "من أسّس «الاتحاد اللبناني» بالقاهرة ومتى؟"),
        ("شو اسم الصانع المجري اللي صنع المدافع؟", "ما اسم الصانع المجري الذي صنع المدافع؟"),
        ("وين انولد صلاح الدين؟", "أين ولد صلاح الدين؟"),
        ("ليش انهزم قانصوه الغوري؟", "لماذا انهزم قانصوه الغوري؟"),
        ("بقديش اشترى إسماعيل أملاك أخوه؟", "بكم اشترى إسماعيل أملاك أخوه؟"),
        ("وببيت مين صارت الحادثة؟", "وببيت من صارت الحادثة؟"),
        ("إيمتى طلع تاني مرة؟", "متى طلع ثاني مرة؟"),
    ],
)
def test_spoken_words_are_put_in_standard_arabic(typed: str, standard: str) -> None:
    assert standard_arabic(typed) == standard


@pytest.mark.parametrize(
    "text",
    [
        # Standard Arabic stays as it is.
        "كم كان عدد الجيش العثماني سنة 1526؟",
        # The words only as whole words: «يمين», «أمين», «شوكة», «بدين» are words of their own.
        "من كان أمين الصندوق على يمين الشوكة؟",
        # «منو» is "from it" as often as "who".
        "على أي سفينة رجع منو على فرنسا؟",
        "How many scholars did Bonaparte take to Egypt?",
        "",
    ],
)
def test_other_text_is_left_alone(text: str) -> None:
    assert standard_arabic(text) == text


def test_the_chat_searches_the_standard_form_and_shows_the_model_both() -> None:
    retriever = FakeRetriever([])
    model = FakeChatModel("لم أجد إجابة لهذا السؤال في المستندات.")
    service = ChatService(retriever=retriever, model=model)  # type: ignore[arg-type]

    service.ask("قديش كلّف الحكم عبد الله باشا؟")

    assert retriever.calls[0][0] == "كم كلّف الحكم عبد الله باشا؟"
    asked = model.conversations[0][-1]["content"]
    assert "قديش كلّف الحكم عبد الله باشا؟ (كم كلّف الحكم عبد الله باشا؟)" in asked


def test_the_general_knowledge_answer_is_asked_in_standard_arabic_too() -> None:
    """Asked «إيمتى اغتالوا ...» as typed, qwen3:14b took «إيمتى» for a person's name."""
    not_found = "لم أجد إجابة لهذا السؤال في المستندات."

    class NotFoundThenGeneral(FakeChatModel):
        def chat(self, messages, **kwargs):  # type: ignore[no-untyped-def]
            reply = super().chat(messages, **kwargs)
            self.reply = "سنة 2005."
            return reply

    model = NotFoundThenGeneral(not_found)
    service = ChatService(retriever=FakeRetriever([]), model=model)  # type: ignore[arg-type]

    answer = service.ask("إيمتى اغتالوا رفيق الحريري؟")

    assert answer.text.startswith(not_found) and answer.text.endswith("سنة 2005.")
    asked = model.conversations[-1][-1]["content"]
    assert asked == "متى اغتالوا رفيق الحريري؟"
