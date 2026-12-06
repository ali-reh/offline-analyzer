"""A document asked for after questions in the chat (Ali, 2026-11-10): eight questions about
his leases, then «اعمل لي تقرير بالعربي من 10 صفحات عن عقود الإيجار ... من هذا كله» -- the
report held nothing the chat had found (the 14,500 of the commercial lease, the 5% he told
it), and «اعملي» / «هلّق اعمل لي» were taken for questions."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.core.ports import ChatMessage
from offline_analyzer.evaluation.requests import make_assistant
from offline_analyzer.services.assistant import FROM_THIS_CHAT, Intent

HISTORY: list[ChatMessage] = [
    {"role": "user", "content": "قديش الإيجار الشهري بكل عقد؟"},
    {
        "role": "assistant",
        "content": "• Commercial_Lease_Contract: 14,500 دولار شهريًا [1]\n• lease_en: 4,500 [2, 3]",
    },
    {"role": "user", "content": "سجّل عندك: عقد lease_en_2 رح يتجدد السنة الجاية بزيادة 5%"},
    {"role": "assistant", "content": "تمام، سجّلت أن عقد lease_en_2 سيتجدد بزيادة 5%."},
]


@pytest.mark.parametrize(
    "message",
    [
        "اعمل لي تقرير بالعربي من 10 صفحات عن عقود الإيجار من كل هالمعلومات",
        "اعمل لي تقرير بالعربي من 10 صفحات عن عقود الإيجار بمكتبتي lease_ar و lease_en من هذا كله",
        "هلق اعملي تقرير عن عقود الإيجار من المعلومات اللي فوق",
        "make me a 10 page report about my leases from all this",
        "write a report on my leases based on what we discussed",
    ],
)
def test_a_document_from_all_this_takes_the_chats_findings(tmp_path: Path, message: str) -> None:
    plan = make_assistant(None, tmp_path).plan(message, HISTORY)
    assert plan.intent in (Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT)
    findings = plan.notes.split(FROM_THIS_CHAT, 1)[1]
    assert "14,500" in findings and "5%" in findings  # the chat's figure, and his own
    assert "[1]" not in findings and "[2, 3]" not in findings  # no source marks
    assert "\n\nNotes:\n" + FROM_THIS_CHAT in plan.notes  # what the writers write from


def test_a_document_on_its_own_takes_none(tmp_path: Path) -> None:
    plan = make_assistant(None, tmp_path).plan(
        "اعمل لي تقرير بالعربي من 10 صفحات عن الطاقة الشمسية", HISTORY
    )
    assert FROM_THIS_CHAT not in plan.brief and FROM_THIS_CHAT not in plan.notes


def test_the_findings_start_after_the_last_document_made(tmp_path: Path) -> None:
    history: list[ChatMessage] = [
        {"role": "user", "content": "شو عاصمة فرنسا؟"},
        {"role": "assistant", "content": "عاصمة فرنسا هي باريس."},
        {"role": "user", "content": "اعمل لي تقرير عن فرنسا"},
        {"role": "assistant", "content": "أكتبه الآن. سيظهر على اليمين عندما يجهز"},
        *HISTORY,
    ]
    plan = make_assistant(None, tmp_path).plan(
        "اعمل لي تقرير عن عقود الإيجار من كل هالمعلومات", history
    )
    findings = plan.notes.split(FROM_THIS_CHAT, 1)[1]
    assert "14,500" in findings and "باريس" not in findings


@pytest.mark.parametrize(
    "message",
    [
        "اعملي تقرير بالعربي من 10 صفحات عن عقود الإيجار",
        "هلق اعمل لي تقرير بالعربي من 10 صفحات عن عقود الإيجار",
        "هلّق اعملي تقرير عن عقود الإيجار",
        "الحين اكتب لي تقرير عن الطاقة الشمسية",
    ],
)
def test_now_and_a_glued_for_me_still_ask_for_a_document(tmp_path: Path, message: str) -> None:
    plan = make_assistant(None, tmp_path).plan(message, [])
    assert plan.intent in (Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT)


def test_now_before_a_question_is_still_a_question(tmp_path: Path) -> None:
    plan = make_assistant(None, tmp_path).plan("هلق شو عقود الإيجار اللي عندي؟", [])
    assert plan.intent is Intent.ASK


def test_a_report_from_the_chats_findings_is_the_long_writers() -> None:
    from offline_analyzer.builder.service import DocumentBuilder
    from offline_analyzer.services.file_delivery import FileDelivery
    from tests.builder_support import ScriptedModel

    delivery = FileDelivery(None, None, None, builder=DocumentBuilder(ScriptedModel()))  # type: ignore[arg-type]
    findings = "\n\nNotes:\n" + FROM_THIS_CHAT + "\nAsked: ...\nAnswered: ..."
    assert delivery._long("اعمل لي تقرير عن عقود الإيجار" + findings)
    assert not delivery._long("اعمل لي رسالة لصاحب البيت" + findings)


class _AnyModel:
    name = "stub"

    def chat(self, *args: object, **kwargs: object) -> str:
        return "{}"

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


def _read_as(monkeypatch: pytest.MonkeyPatch, intent: str, action: str) -> None:
    from offline_analyzer.services import reader

    monkeypatch.setattr(reader, "read", lambda *a, **k: reader.Reading(intent, action))


def test_a_detail_of_the_report_to_come_makes_no_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reader read «التقرير رح يروح لمدير الشركة، بدي ياه رسمي» as a new document, and an
    «تقرير داخلي» of [brackets] was made."""
    _read_as(monkeypatch, "make_document", "create a formal report")
    assistant = make_assistant(_AnyModel(), tmp_path, reader=True)  # type: ignore[arg-type]
    told = assistant.plan("التقرير رح يروح لمدير الشركة، بدي ياه رسمي", HISTORY)
    assert told.intent is Intent.ASK
    asked = assistant.plan("a cover letter for the bank please", [])
    assert asked.intent is Intent.MAKE_DOCUMENT  # a document asked for still is


def test_in_the_chat_is_no_change_to_the_open_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _read_as(monkeypatch, "change_document", "format as table")
    assistant = make_assistant(_AnyModel(), tmp_path, reader=True)  # type: ignore[arg-type]
    plan = assistant.plan("رتبلي كل هالمعلومات بجدول هون بالشات", HISTORY, current="تقرير.docx")
    assert plan.intent is Intent.ASK


@pytest.mark.parametrize(
    ("said", "told"),
    [
        ("سجّل عندك: عقد lease_en_2 رح يتجدد السنة الجاية بزيادة 5%", True),
        ("التقرير رح يروح لمدير الشركة، بدي ياه رسمي", True),
        ("للعلم الإيجار صار بالدولار", True),
        ("note that the lease renews in June", True),
        ("قديش الإيجار الشهري بكل عقد؟", False),
        ("what is the notice period?", False),
    ],
)
def test_what_is_told_to_keep_is_not_searched_for(said: str, told: bool) -> None:
    from offline_analyzer.services.chat_service import _TOLD

    assert bool(_TOLD.search(said)) is told


@pytest.mark.parametrize(
    ("question", "language"),
    [
        ("هل lease_copy نفس lease_ar؟", "ar"),
        ("شو بيقول report_final.docx عن الأرباح؟", "ar"),
        ("is lease_copy the same as lease_ar?", "en"),
    ],
)
def test_document_names_do_not_decide_the_answers_language(question: str, language: str) -> None:
    from offline_analyzer.services.chat_service import question_language

    assert question_language(question) == language


def test_a_total_across_documents_is_not_added_up_from_every_amount() -> None:
    """«قديش مجموع الإيجارات بالشهر؟» came to 43,605: deposits, invoices and fees added in
    with five rents of 27,400."""
    from offline_analyzer.core.models import ContextChunk
    from offline_analyzer.services.chat_service import _computed_total

    def chunk(n: int, title: str, text: str) -> ContextChunk:
        return ContextChunk(
            n=n, document_id=title, title=title, page_start=1, page_end=1, text=text, tokens=20
        )

    context = [
        chunk(1, "lease_en", "The rent is 4500 USD per month."),
        chunk(2, "Residential_Lease_Agreement", "Rent 2,450 USD; deposit 2,450 USD."),
        chunk(3, "Commercial_Invoice_1092", "Total due: 9,800 USD."),
    ]
    said = _computed_total("قديش مجموع الإيجارات بالشهر؟", context)
    assert "=" not in said and "each amount" in said
    one = _computed_total("what is the total in lease_en?", context)
    assert one == ""  # one amount: nothing to add up


def test_the_chats_totals_are_not_carried(tmp_path: Path) -> None:
    """The chat said 40,350 for rents of 27,400, and the report took it (2026-11-10)."""
    history: list[ChatMessage] = [
        *HISTORY,
        {"role": "user", "content": "قديش مجموع الإيجارات بالشهر؟"},
        {"role": "assistant", "content": "مجموع الإيجارات الشهرية هو 40,350 دولارًا [1][2]."},
    ]
    plan = make_assistant(None, tmp_path).plan(
        "اعمل لي تقرير عن عقود الإيجار من كل هالمعلومات", history
    )
    findings = plan.notes.split(FROM_THIS_CHAT, 1)[1]
    assert "14,500" in findings and "40,350" not in findings


CAMP = "بدي حضّر مقترح لمخيم صيفي يعلّم البرمجة للأولاد بجبيل، رح عطيك التفاصيل شوي شوي"


@pytest.mark.parametrize("reader_on", [False, True])
def test_a_document_whose_details_are_to_come_waits_for_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reader_on: bool
) -> None:
    """The coding-camp test (2026-11-10): «... رح عطيك التفاصيل شوي شوي» began the
    proposal before a single detail was given."""
    _read_as(monkeypatch, "make_document", "create a proposal")
    model = _AnyModel() if reader_on else None
    assistant = make_assistant(model, tmp_path, reader=reader_on)  # type: ignore[arg-type]
    assert assistant.plan(CAMP, []).intent is Intent.ASK
    assert (
        assistant.plan("I want a business plan for my bakery, I'll give you the numbers", []).intent
        is Intent.ASK
    )
    made = assistant.plan("اعمل لي تقرير عن الطاقة الشمسية وبعدين حوله PDF", [])
    assert made.intent in (Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT)


def test_findings_go_with_a_request_that_matches_a_template(tmp_path: Path) -> None:
    """«اعملي مقترح مشروع ...» matched the "Java Project Proposal" template, and the
    findings were left out; the model writes the document all the same."""
    plan = make_assistant(None, tmp_path).plan(
        "هلق اعملي مقترح مشروع بالعربي من 10 صفحات من كل هالمعلومات", HISTORY
    )
    assert "14,500" in plan.notes.split(FROM_THIS_CHAT, 1)[1]


def test_a_total_asked_keeps_its_figures_but_not_the_chats_sum(tmp_path: Path) -> None:
    history: list[ChatMessage] = [
        {
            "role": "user",
            "content": "إذا 30 ولد بيدفعوا 250 والبنك بيدفع 2000، قديش الإيراد الكلي؟",
        },
        {"role": "assistant", "content": "الإيراد الكلي 11,500 دولار."},
    ]
    plan = make_assistant(None, tmp_path).plan("اعمل لي مقترح من كل هالمعلومات", history)
    findings = plan.notes.split(FROM_THIS_CHAT, 1)[1]
    assert "30 ولد" in findings and "11,500" not in findings


def test_a_total_of_the_questions_own_figures_is_not_taken_from_a_passage() -> None:
    from offline_analyzer.core.models import ContextChunk
    from offline_analyzer.services.chat_service import _TOLD, _computed_total

    one = [
        ContextChunk(
            n=1,
            document_id="i",
            title="invoices_q3",
            page_start=1,
            page_end=1,
            text="Invoice 311: 420 USD.\nInvoice 317: 1250 USD.",
            tokens=9,
        )
    ]
    said = _computed_total("إذا 30 ولد بيدفعوا 250 دولار، قديش الإيراد الكلي؟ total", one)
    assert "=" not in said
    assert "= 1,670 USD" in _computed_total("what is the total of invoices_q3?", one)
    assert _TOLD.search(CAMP)


def test_details_to_come_open_no_questions_box(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reader read «... رح عطيك التفاصيل شوي شوي» as "ask me first": five questions in
    the box, and the proposal written from their answers (Ali, 2026-11-10)."""
    _read_as(monkeypatch, "ask_me_first", "ask questions before writing")
    assistant = make_assistant(_AnyModel(), tmp_path, reader=True)  # type: ignore[arg-type]
    plan = assistant.plan(CAMP, [])
    assert plan.intent is Intent.ASK and not plan.interview
