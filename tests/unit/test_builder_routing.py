"""What the chat sends to the builder (Task 28): with a built document open, a change to
it -- not a question; with nothing open, a template or a template-shaped document."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.services.assistant import Assistant, Intent
from offline_analyzer.services.file_delivery import FileDelivery
from tests.builder_support import ScriptedModel, built_cv

CHANGES = [
    "undo", "redo", "what did you change?", "what changed", "make it a one page cv",
    "tighter spacing", "make the font Georgia", "move skills above experience",
    "remove the languages section", "I also worked at Zain in 2017", "I also speak German",
    "my phone is 555 1234", "add Tableau to skills", "change Beirut to Dubai",
    "make the summary more punchy", "rename summary to Profile", "use dashes for bullets",
    "two columns",
]  # fmt: skip
QUESTIONS = [
    "what is a good summary for an analyst?", "how long should a cv be?", "hello",
    "who is the CEO of Murex?", "can you explain what a cover letter is?",
    "why do CVs have a summary?",
]  # fmt: skip


@pytest.fixture
def cv(tmp_path: Path) -> Path:
    return built_cv(tmp_path)[1]


@pytest.mark.parametrize("message", CHANGES)
def test_a_change_to_the_open_document_goes_to_it(message: str, cv: Path) -> None:
    assert DocumentBuilder.reads_as_change(cv, message)
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    assistant.set_editor(lambda _name, said: DocumentBuilder.reads_as_change(cv, said))
    assert assistant.plan(message, current=cv.name).intent is Intent.CHANGE_ARTIFACT


@pytest.mark.parametrize("message", QUESTIONS)
def test_a_question_is_not_a_change(message: str, cv: Path) -> None:
    assert not DocumentBuilder.reads_as_change(cv, message)


def test_a_file_the_builder_did_not_make_is_not_its_own(tmp_path: Path) -> None:
    other = tmp_path / "notes.docx"
    other.write_bytes(b"")
    assert not DocumentBuilder.reads_as_change(other, "make the font Georgia")


@pytest.mark.parametrize(
    ("request_text", "built"),
    [
        ("create a cv template", True),
        ("an invoice template", True),
        ("a template for a rental agreement", True),
        ("create a cv for Lina Haddad", True),
        ("write a cover letter for the analyst job", True),
        ("a certificate of completion for Sara", True),
        ("write a letter to the municipality", True),
        ("meeting notes for today's sync", True),
        ("an internship report for my training at Aramex", True),
        ("create a report about Q3 sales with charts", False),
        ("make a 10-slide presentation about solar", False),
        ("a proposal for a new website with a budget chart", False),
        ("write a one-pager about our product", True),  # drafted (2026-11-06)
        ("arabic proposal for a politics conference", True),
    ],
)
def test_which_requests_the_builder_makes(request_text: str, built: bool) -> None:
    with_model = DocumentBuilder(ScriptedModel())  # type: ignore[arg-type]
    delivery = FileDelivery(None, None, None, builder=with_model)  # type: ignore[arg-type]
    assert delivery.builds(request_text) is built


def test_without_a_builder_nothing_is_built() -> None:
    assert not FileDelivery(None, None, None).builds("create a cv template")  # type: ignore[arg-type]
