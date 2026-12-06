"""Arabic said with a document open (the night run, 2026-11-09): «ضيف قسم عن التحديات
والحلول» and «حط فاصل صفحات بعد المقدمة» made a new document instead of changing the one
open; «اكتبلي ... بالشات» is written in the chat."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.evaluation.requests import make_assistant
from offline_analyzer.services.assistant import Intent

HISTORY = [
    {"role": "user", "content": "اعمل لي تقرير بالعربي من 4 صفحات عن الطاقة الشمسية"},
    {"role": "assistant", "content": "أكتبه الآن."},
]
OPEN = "الطاقة الشمسية في لبنان.docx"


@pytest.mark.parametrize(
    "message",
    [
        "ضيف قسم عن التحديات والحلول",
        "حط فاصل صفحات بعد المقدمة",
        "شيل قسم الخاتمة",
        "زيد فقرة عن الكلفة",
        "أضف قسماً عن التحديات",
        "ضع جدولاً بالأرقام",
    ],
)
def test_a_change_said_in_arabic_is_made_to_the_open_document(tmp_path: Path, message: str) -> None:
    plan = make_assistant(None, tmp_path).plan(message, HISTORY, current=OPEN)  # type: ignore[arg-type]
    assert plan.intent is Intent.CHANGE_ARTIFACT


@pytest.mark.parametrize("current", [OPEN, None])
@pytest.mark.parametrize(
    "message",
    ["اكتبلي ملخص بالشات", "اكتبلي رسالة قصيرة لصاحب البيت بالشات", "write it here in the chat"],
)
def test_written_in_the_chat_is_an_answer_in_words(
    tmp_path: Path, message: str, current: str | None
) -> None:
    plan = make_assistant(None, tmp_path).plan(message, HISTORY, current=current)  # type: ignore[arg-type]
    assert plan.intent is Intent.ASK


def test_a_file_sent_in_the_chat_is_still_sent(tmp_path: Path) -> None:
    plan = make_assistant(None, tmp_path).plan("send me the lease in the chat", HISTORY)  # type: ignore[arg-type]
    assert plan.intent is not Intent.ASK


def test_a_new_document_is_still_new(tmp_path: Path) -> None:
    plan = make_assistant(None, tmp_path).plan(
        "اعمل لي تقرير جديد عن الرياح",
        HISTORY,
        current=OPEN,  # type: ignore[arg-type]
    )
    assert plan.intent is not Intent.CHANGE_ARTIFACT


@pytest.mark.parametrize("message", ["شو غيّرت؟", "what did you change?"])
def test_what_was_changed_is_the_documents_real_changes(tmp_path: Path, message: str) -> None:
    plan = make_assistant(None, tmp_path).plan(message, HISTORY, current=OPEN)  # type: ignore[arg-type]
    assert plan.intent is Intent.CHANGE_ARTIFACT and plan.brief == "what did you change?"


@pytest.mark.parametrize(
    ("said", "rule"),
    [
        ("حط فاصل صفحات بعد المقدمة", ("section", "1. المقدمة", "page_break_after", True)),
        ("شيل فاصل الصفحة بعد المقدمة", ("section", "1. المقدمة", "page_break_after", False)),
        ("خلي كل قسم يبلش بصفحة جديدة", ("headings", "", "page_break_before", True)),
    ],
)
def test_page_breaks_said_in_arabic_are_read(said: str, rule: tuple[str, str, str, bool]) -> None:
    """A4 of the night run: «حط فاصل صفحات بعد المقدمة» (the plural) did nothing."""
    from offline_analyzer.templates import word_format

    read = word_format.read_clause(said, ["المحتويات", "1. المقدمة", "2. الخاتمة"], None)
    assert [(r["target"], r["name"], r["prop"], r["value"]) for r in read.rules] == [rule]


class _AnyModel:
    name = "stub"

    def chat(self, *args: object, **kwargs: object) -> str:
        return "{}"

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


@pytest.mark.parametrize(
    ("message", "current", "kept"),
    [
        ("convert the lease to PDF", None, True),
        ("send me the lease as an md file", None, True),
        ("أعد صياغة عقد العمل في أقسام مرقّمة وواضحة", None, True),
        ("My details:\n- Phone: +961 71555136", OPEN, True),
        ("give me 7 facts about lebanon in a word file", None, True),
    ],
)
def test_the_models_make_a_document_does_not_override_a_precise_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, message: str, current: str | None, kept: bool
) -> None:
    """The request benchmark with the reader (2026-11-09): 34 wrong actions -- sending,
    converting, rewriting, exporting made into new documents; the details box answer for a
    CV drafted a second CV."""
    from offline_analyzer.services import reader

    monkeypatch.setattr(reader, "read", lambda *a, **k: reader.Reading("make_document", "create"))
    rules_only = make_assistant(None, tmp_path).plan(message, HISTORY, current=current)  # type: ignore[arg-type]
    with_reader = make_assistant(_AnyModel(), tmp_path, reader=True).plan(  # type: ignore[arg-type]
        message,
        HISTORY,
        current=current,  # type: ignore[arg-type]
    )
    assert (with_reader.intent is rules_only.intent) is kept, (
        rules_only.intent,
        with_reader.intent,
    )


def test_the_introduction_is_the_opening_section_when_none_bears_the_name() -> None:
    """5-after A4 (2026-11-09): «حط فاصل صفحات بعد المقدمة» on a report whose second section
    is «الخلفية والتطورات التاريخية» added a section titled «فاصل صفحات بعد المقدمة»."""
    from offline_analyzer.builder.service import _ADD_TOPIC
    from offline_analyzer.templates import word_format

    outline = ["المحتويات", "1. ملخص تنفيذي", "2. الخلفية والتطورات التاريخية", "3. الوضع الحالي"]
    read = word_format.read_clause("حط فاصل صفحات بعد المقدمة", outline, None)
    assert [(r["name"], r["prop"]) for r in read.rules] == [
        ("2. الخلفية والتطورات التاريخية", "page_break_after")
    ]
    assert _ADD_TOPIC.match("حط فاصل صفحات بعد المقدمة") is None
    assert _ADD_TOPIC.match("حط قسم عن الكلفة") is not None


def test_a_library_document_made_into_another_follows_the_models_make(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """5-after D2 (2026-11-09): «حوّل محضر الاجتماع … لمحضر رسمي بالعربي بملف وورد» sent the
    last answer as a Word file."""
    from offline_analyzer.services import reader

    monkeypatch.setattr(reader, "read", lambda *a, **k: reader.Reading("make_document", "convert"))
    plan = make_assistant(_AnyModel(), tmp_path, reader=True).plan(  # type: ignore[arg-type]
        "حوّل محضر الاجتماع لمحضر رسمي بالعربي بملف وورد", []
    )
    assert plan.intent is Intent.MAKE_DOCUMENT


@pytest.mark.parametrize(
    "message",
    [
        "pdf version of the kickoff deck please",
        "7awwel el lease la pdf",
        "the arabic minutes are a mess, restructure them into attendees, decisions and actions",
    ],
)
def test_a_library_document_sent_or_rewritten_is_not_made_new(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    """The request benchmark with the reader, second run (2026-11-09)."""
    from offline_analyzer.services import reader

    monkeypatch.setattr(reader, "read", lambda *a, **k: reader.Reading("make_document", "create"))
    with_reader = make_assistant(_AnyModel(), tmp_path, reader=True).plan(message, [])  # type: ignore[arg-type]
    assert with_reader.intent is not Intent.MAKE_DOCUMENT


def test_two_requests_the_model_test_had_are_read_by_the_rules(tmp_path: Path) -> None:
    """Moved from tests/integration/test_assistant_model.py (2026-11-09): the rules read these
    now, with no model."""
    from offline_analyzer.services.assistant import Assistant
    from tests.integration.test_assistant_model import CATEGORIES, DOCUMENTS, TEMPLATES

    for name in ("Desktop", "Documents", "Downloads"):
        (tmp_path / name).mkdir(exist_ok=True)
    (tmp_path / "Desktop" / "report.docx").write_bytes(b"docx")
    rules = Assistant(None, lambda: TEMPLATES, lambda: DOCUMENTS, lambda: CATEGORIES, tmp_path)
    plan = rules.plan(
        "could you hand me an empty copy of my certificate layout to email someone?", []
    )
    assert plan.intent is Intent.EXTRACT_TEMPLATE and plan.template_id == "t-cert"
    plan = rules.plan("can you get my report.docx looking like our company's documents?", [])
    assert plan.intent is Intent.RESTYLE and plan.files == (tmp_path / "Desktop/report.docx",)
