"""Questions the analysis benchmark's baseline took for something else (2026-11-10): 35
of 380 -- events put in date order organised the library, a colour in a company's name
restyled a document, «بدي ملخّص عن عرض» made a deck, "Do the documents agree ...?" was a
document to write, and "who chaired GymBuddy's board meeting?" listed where GymBuddy
is named. Each is answered in the chat now; what they were mistaken for still works."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.services import assistant as rules
from offline_analyzer.services.assistant import Assistant, Intent
from offline_analyzer.services.chat_router import Intent as RouteIntent
from offline_analyzer.services.chat_router import Route, _asks_where_named
from tests.unit.test_chat_router import library, make_router, route_reply  # noqa: F401

DOCUMENTS = [("d-board", "Board minutes March 2024"), ("d-lease", "Lease agreement")]


def _assistant(tmp_path: Path) -> Assistant:
    return Assistant(None, lambda: [], lambda: DOCUMENTS, lambda: ["Contract", "Report"], tmp_path)


@pytest.mark.parametrize(
    "message",
    [
        "رتّبلي بالتواريخ محطات برنامج المراكز التلاتة لسيدار: موافقة المجلس، عقد الشاحنات",
        "رتبلي الأحداث من توقيع اتفاقية صيدا لحد افتتاح المقهى",
        "رتبلي بالتسلسل: قرار لجنة الائتمان، توقيع عقد قلم، وإطلاق نهر نور",
        "رتّبلي أهم محطات برنامج المدارس الشمسية بالتواريخ، من المقترح لحد الموعد الجديد",
        "put these events in chronological order: the signing, the launch, the audit",
        "Do GymBuddy's documents agree on what a GymBuddy Pass costs members per month?",
        "براد زحلة تبع الوادي الأخضر إيمتى بيفتح بالزبط؟ حاسس الملفات مش متفقة عالتاريخ",
        "بدي ملخص لمحضر الجمعية العمومية تبع الوادي الأخضر، 14 آذار 2026",
        "بدي ملخّص عن عرض الـ seed تبع GymBuddy للمستثمرين (حزيران 2025)",
        "مين ترأّس اجتماع مجلس إدارة GymBuddy تبع 10 شباط 2026؟",
    ],
)
def test_answered_in_the_chat(tmp_path: Path, message: str) -> None:
    assert _assistant(tmp_path).plan(message, []).intent is Intent.ASK


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("رتب الملفات حسب التاريخ", Intent.ORGANIZE),
        ("sort my documents by date", Intent.ORGANIZE),
        ("organize my files", Intent.ORGANIZE),
        ("اعملي عرض تقديمي عن الطاقة الشمسية", Intent.MAKE_DOCUMENT),
    ],
)
def test_what_they_were_mistaken_for_still_works(
    tmp_path: Path, message: str, intent: Intent
) -> None:
    assert _assistant(tmp_path).plan(message, []).intent is intent


@pytest.mark.parametrize(
    ("typed", "kept"),
    [
        ("خلي العناوين باللون الأخضر", True),
        ("اجعل العناوين حمراء", True),
        ("الخط الأسود والعناوين الزرقاء", True),
        ("make the headings green", True),
        ("براد زحلة تبع الوادي الأخضر إيمتى بيفتح", False),
        ("شو صار بالبحر الأحمر سنة 1517", False),
        ("when did the Red Sea trade start", False),
    ],
)
def test_a_colour_in_a_name_is_no_look(typed: str, kept: bool) -> None:
    from offline_analyzer.services.house_style import look_of

    assert bool(look_of(rules._without_colour_names(typed))) is kept


@pytest.mark.parametrize(
    ("question", "subject", "where"),
    [
        ("Which documents mention UNESCO?", "UNESCO", True),
        ("Where is Ali Haddad mentioned?", "Ali Haddad", True),
        ("In which files does the name Ali appear?", "Ali", True),
        ("أي مستندات تذكر اليونسكو؟", "اليونسكو", True),
        ("وين مذكور علي حداد", "علي حداد", True),
        ("مين ترأّس اجتماع مجلس إدارة GymBuddy تبع 10 شباط 2026؟", "GymBuddy", False),
        ("Who runs Cedar Logistics' Tripoli and Zahle hubs?", "Cedar Logistics", False),
    ],
)
def test_where_a_name_is_asked(question: str, subject: str, where: bool) -> None:
    assert _asks_where_named(question, subject) is where


def test_a_question_about_a_named_one_goes_to_retrieval(library) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    router, _ = make_router(library, route_reply("entity_lookup", "Beirut"))

    asked = "Who signed the lease in Beirut and for how long?"
    assert router.answer(Route(RouteIntent.ENTITY_LOOKUP, "Beirut", asked)) is None
    where = "Which documents mention Beirut?"
    assert router.answer(Route(RouteIntent.ENTITY_LOOKUP, "Beirut", where)) is not None
