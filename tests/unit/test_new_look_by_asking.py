# ruff: noqa: E501 -- test data, one record a line
"""A new look asked in general words (Ali, 2026-11-09: after "give this a new style",
"i dont like this one give me a new one", "different colors and new styling" and "on the
doc" were answered by the chat model with greetings in words)."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.builder import library, store
from offline_analyzer.builder.fill import filled
from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.services.assistant import Assistant, Intent

DOC = "Greeting Ali.docx"
STYLED = [
    {"role": "user", "content": "give this a new style"},
    {"role": "assistant", "content": "Changing Greeting Ali: give this a new style"},
]


def _assistant() -> Assistant:
    return Assistant(None, lambda: [], lambda: [], lambda: [])


@pytest.mark.parametrize(
    "message", ["different colors and new styling", "give it a fresh look", "change the colors"]
)
def test_a_new_look_goes_to_the_open_document(message: str) -> None:
    plan = _assistant().plan(message, STYLED, current=DOC)  # type: ignore[arg-type]
    assert plan.intent is Intent.CHANGE_ARTIFACT and plan.brief == message


def test_another_one_after_a_new_style_is_another_style() -> None:
    plan = _assistant().plan("i dont like this one give me a new one", STYLED, current=DOC)  # type: ignore[arg-type]
    assert plan.intent is Intent.CHANGE_ARTIFACT and plan.brief.startswith("a new style")


def test_on_the_doc_sends_what_was_asked_to_it() -> None:
    history = [*STYLED, {"role": "user", "content": "different colors and new styling"},
               {"role": "assistant", "content": "Sure! Here is a new styled greeting."}]  # fmt: skip
    plan = _assistant().plan("on the doc'", history, current=DOC)  # type: ignore[arg-type]
    assert (
        plan.intent is Intent.CHANGE_ARTIFACT and plan.brief == "different colors and new styling"
    )


def test_said_in_passing_is_no_new_look() -> None:
    plan = _assistant().plan(
        "I need the original CV (modern) file, empty, so I can change the design in Word"
    )
    assert plan.intent is not Intent.RESTYLE


def test_a_built_document_gets_the_next_accent_and_heading_font(tmp_path: Path) -> None:
    builder = DocumentBuilder(None, counter=EstimatedPages())
    path = tmp_path / "cv.docx"
    builder._saved(path, store.Record(filled(library.load("cv"), {"full_name": "Rami"})), "")
    first = builder.edit(path, "give it a new style")
    accent = builder.state(path).typography.accent
    second = builder.edit(path, "different colors")
    assert first.changed and second.changed
    assert builder.state(path).typography.accent not in (None, accent)


def test_a_designed_document_gets_the_next_theme_with_no_model(tmp_path: Path) -> None:
    from offline_analyzer.authoring.spec import DocumentSpec
    from offline_analyzer.services.document_maker import DocumentMaker
    from offline_analyzer.services.file_delivery import FileDelivery, kept_spec

    class NoModel:
        name = "none"

        def chat(self, *args: object, **kwargs: object) -> str:
            raise AssertionError("no model call for a new look")

    delivery = FileDelivery(None, None, None, maker=DocumentMaker(NoModel()))  # type: ignore[arg-type]
    spec = DocumentSpec.model_validate(
        {"kind": "brochure", "title": "Greeting Ali", "theme": "sunset",
         "sections": [{"heading": "Welcome", "blocks": [{"type": "paragraph", "text": "Hello."}]}]}
    )  # fmt: skip
    path = delivery._drawn(spec, tmp_path / "Greeting Ali.docx", "styled").path
    made = delivery.revise(path, "different colors and new styling", tmp_path)
    assert kept_spec(path).theme != "sunset"  # type: ignore[union-attr]
    assert "new look" in (made.summary or "")
