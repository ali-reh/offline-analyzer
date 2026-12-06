"""Arabic edits read as the English rules read them (the night run, 2026-11-09)."""

from __future__ import annotations

import pytest

from offline_analyzer.builder import library, rules
from offline_analyzer.builder.arabic import in_arabic
from offline_analyzer.builder.arabic_edits import in_english


@pytest.mark.parametrize(
    ("said", "english"),
    [
        ("شيل أرقام الصفحات", "remove the page numbers"),
        ("حط أرقام الصفحات تحت عاليمين", "page numbers bottom right"),
        ("حط ترويسة فيها شركة سيدر لابز", "put a header saying شركة سيدر لابز"),
        ("اكتب «سري» بالتذييل", "put a footer saying سري"),
        ("حط خط تحت العناوين", "underline the headings"),
        ("خلي الصفحة بالعرض", "make the page landscape"),
        ("زيد الهوامش", "make the margins wider"),
        ("صغّر الهوامش", "make the margins narrower"),
        ("غيّر العنوان إلى تقرير الطاقة 2025", "change the title to تقرير الطاقة 2025"),
        ("بدّل كلمة النتائج بـ المخرجات", "replace النتائج with المخرجات"),
        ("غير اللون إلى أزرق", "غير اللون إلى أزرق"),  # a colour: the rules' own
        ("make it blue", "make it blue"),
    ],
)
def test_an_arabic_edit_is_said_in_english(said: str, english: str) -> None:
    assert in_english(said) == english


def test_removing_the_page_numbers_removes_them() -> None:
    """«شيل أرقام الصفحات» added page numbers."""
    state = in_arabic(library.load("report"))
    read = rules.read("شيل أرقام الصفحات", state)
    assert [r["value"] for op in read.ops for r in (op.rules or [])] == [False]


@pytest.mark.parametrize(
    ("said", "ops"),
    [
        ("حط الاسم بالنص وكبّر خطه", [("set_align", "title"), ("set_size", "title")]),
        ("خلي الاسم بالوسط", [("set_align", "title")]),
        ("كبّر خط الاسم", [("set_size", "title")]),
        ("شيل أرقام الصفحات وحط ترويسة فيها سيدر", [("format", None), ("format", None)]),
    ],
)
def test_the_name_and_two_edits_in_one_arabic_message(
    said: str, ops: list[tuple[str, str | None]]
) -> None:
    """Night run C4 (2026-11-09): «حط الاسم بالنص وكبّر خطه» made ALL the text bigger."""
    state = in_arabic(library.load("cv"))
    read = rules.read(said, state)
    assert [(op.op, getattr(op, "scope", None)) for op in read.ops] == ops


@pytest.mark.parametrize("said", ["خليه أحلى شكلاً", "غيّر الألوان", "make it prettier"])
def test_make_it_nicer_is_a_new_look(said: str) -> None:
    """Night run B2 (2026-11-09): «خليه أحلى شكلاً» re-applied the same colour."""
    from offline_analyzer.builder.service import _styled

    state = in_arabic(library.load("report"))
    _styled(state, "styled", None)
    read = rules.read(said, state)
    accents = [op.color for op in read.ops if op.op == "set_accent"]
    assert accents and accents[0] != state.typography.accent
