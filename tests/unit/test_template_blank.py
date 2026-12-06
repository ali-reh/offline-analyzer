"""Templates picked in the sidebar (Ali, 2026-11-10): Qwen asks, then writes the document
in that template -- a proposal, a report, an article by the long writer in the template's
sections and look; the rest filled. The library holds Arabic templates of their own; the
details box asks and fills in Arabic."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.builder import library
from offline_analyzer.builder.long_doc import LongWriter
from offline_analyzer.builder.model import BuilderModel
from offline_analyzer.builder.service import DocumentBuilder, _details_given
from offline_analyzer.services.file_delivery import FileDelivery
from offline_analyzer.services.interview import answers_message, details_asked
from tests.builder_support import ScriptedModel


def test_the_details_box_asks_and_fills_in_arabic() -> None:
    """It asked «ما هو Company name؟», and «رقم الفاتورة: ...» filled nothing."""
    state = library.load("invoice", arabic=True)
    state.role = "document"
    asked = details_asked([(f, state.hints.get(f, "")) for f in state.placeholders()], arabic=True)
    questions = [q.question for q in asked.questions]
    assert "رقم الفاتورة؟" in questions and not any("ما هو" in q for q in questions)
    answers = [["INV-2027-001"] if q == "رقم الفاتورة؟" else [] for q in questions]
    filled = _details_given(state, answers_message(asked, answers))
    assert filled is not None and filled[1] == ["Invoice number: INV-2027-001"]


def test_a_kind_has_an_arabic_template_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = library.load("memo").model_dump(mode="json", exclude={"id"})
    (tmp_path / "memo.json").write_text(json.dumps(base), encoding="utf-8")
    arabic = {**base, "language": "ar", "name": "مذكرة داخلية"}
    (tmp_path / "memo.ar.json").write_text(json.dumps(arabic), encoding="utf-8")
    monkeypatch.setattr(library, "FOLDER", tmp_path)
    library._raw.cache_clear()
    try:
        assert library.names() == ["memo"] and library.has_arabic("memo")
        assert library.load("memo", arabic=True).name == "مذكرة داخلية"
        assert library.load("memo").language != "ar"
    finally:
        library._raw.cache_clear()


def test_the_outline_follows_the_templates_sections() -> None:
    structure = ["الملخص التنفيذي", "خلفية المشروع", "خطة العمل", "الميزانية", "المراجع"]

    def outline(prompt: str) -> Any:
        assert "1. الملخص التنفيذي" in prompt and "5. المراجع" in prompt
        return {
            "title": "مقترح",
            "subtitle": "",
            "facts": [],
            "sections": [
                {"title": t, "purpose": t, "words": 200, "table": None} for t in structure[:4]
            ],
        }

    plan = LongWriter(BuilderModel(ScriptedModel(outline)), None).outline(  # type: ignore[arg-type]
        "اكتب مقترح مشروع", True, 4, "", False, structure
    )
    # In its order, with its titles -- the references the model left out kept too.
    assert [s["title"] for s in plan["sections"]] == structure


@pytest.mark.parametrize(
    ("kind", "long"),
    [("project_proposal", True), ("report", True), ("invoice", False), ("cv", False)],
)
def test_writing_kinds_go_to_the_long_writer_and_forms_are_filled(
    tmp_path: Path, kind: str, long: bool
) -> None:
    builder = DocumentBuilder(ScriptedModel(), counter=None)  # type: ignore[arg-type]
    called: list[str] = []
    builder.long_document = lambda *a, **k: called.append(f"long:{k['template']}")  # type: ignore[method-assign]
    builder.make_document = lambda *a, **k: called.append(f"fill:{k['use_template']}")  # type: ignore[method-assign]
    delivery = FileDelivery(None, None, None, builder=builder)  # type: ignore[arg-type]
    with pytest.raises(AttributeError):  # the stubs return no result: what was called is enough
        delivery.make(
            f"Write a {kind} with this template\n\nWhat they told me:\n- Budget: 6,400",
            tmp_path,
            "docx",
            template=kind,
        )
    assert called == [f"{'long' if long else 'fill'}:{kind}"]
