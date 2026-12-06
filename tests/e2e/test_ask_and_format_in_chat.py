"""In the window (Ali, 2026-11-09): any Word formatting by asking ("add a page break
after ..."), a new document asked for while another is open made new, and the box that
rises over the field to ask -- when it is not clear what is meant, and before a
document asked to be questioned about."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.services.file_delivery import FileDelivery
from tests.builder_support import ScriptedModel
from tests.e2e.conftest import App, MakeApp

pytestmark = pytest.mark.e2e
READY = "Ready: it is shown beside the chat."


def _app(make_app: MakeApp, kept: Path, model: ScriptedModel | None = None) -> App:
    builder = DocumentBuilder(model, counter=EstimatedPages())  # type: ignore[arg-type]
    return make_app(
        chat_files=kept,
        extra=lambda s: {"delivery": FileDelivery(s.documents, s.projects, None, builder=builder)},
    )


def _template(app: App) -> Path:
    app.ask("create a cv template")
    app.wait_card(READY, timeout=20000)
    path = app.window.chat_screen.file_panel.path
    assert path is not None
    return path


def test_a_page_break_after_a_section_by_asking(make_app: MakeApp, tmp_path: Path) -> None:
    app = _app(make_app, tmp_path / "chat")
    path = _template(app)
    headings = [p.text for p in Document(str(path)).paragraphs if p.style.name == "Heading 1"]
    first, second = headings[0], headings[1]

    app.ask(f"add a page break after {first.lower()}")
    app.wait_card(READY, timeout=20000)

    after = next(p for p in Document(str(path)).paragraphs if p.text == second)
    assert after.paragraph_format.page_break_before is True
    assert "page break after" in app.card_text()


def test_restyling_heading_one_by_asking(make_app: MakeApp, tmp_path: Path) -> None:
    app = _app(make_app, tmp_path / "chat")
    path = _template(app)

    app.ask("restyle heading 1 to Arial 14 and underline it")
    app.wait_card(READY, timeout=20000)

    style = Document(str(path)).styles["Heading 1"]
    assert style.font.name == "Arial" and style.font.size.pt == 14 and style.font.underline


def test_an_unclear_request_is_asked_in_the_box_and_a_choice_there_does_it(
    make_app: MakeApp, tmp_path: Path
) -> None:
    downloads = tmp_path / "chat"
    app = make_app(chat_files=downloads)
    chat = app.window.chat_screen

    app.ask("do something with the engagement letter")
    app.wait_for(lambda: chat.question_sheet.isVisible())
    assert not chat.composer.isVisible()
    shown = [b.text() for b in chat.question_sheet._option_buttons]
    chosen = next(n for n, text in enumerate(shown) if "Send it to me" in text)
    chat.question_sheet.pick(chosen)

    app.wait_for(lambda: not chat.answering)
    app.wait_card(READY)
    assert (downloads / "Engagement letter.pdf").is_file()
    assert chat.composer.isVisible() and not chat.question_sheet.isVisible()


def test_a_cv_asked_for_with_a_proposal_open_asks_questions_first(
    make_app: MakeApp, tmp_path: Path
) -> None:
    def reply(prompt: str) -> object:
        if "ask them a few questions first" in prompt:
            return {
                "questions": [
                    {
                        "header": "Role",
                        "question": "Which job is the CV for?",
                        "options": ["Engineer", "Analyst"],
                        "multi": False,
                    },
                    {
                        "header": "Contact",
                        "question": "Which email should it show?",
                        "options": [],
                        "multi": False,
                    },
                ]
            }
        return {}

    app = _app(make_app, tmp_path / "chat", ScriptedModel(reply))
    proposal = _template(app)  # a document open beside the chat
    chat = app.window.chat_screen

    app.ask(
        "make me a cv under my name Ali Darwish ask me about some questions and when answers "
        "are finalized create it"
    )
    app.wait_for(lambda: chat.question_sheet.isVisible(), timeout=20000)
    assert "A few questions before I write it" in app.answer_text()
    assert chat.question_sheet.question.text() == "Which job is the CV for?"
    assert chat.file_panel.path == proposal  # the open one was not changed

    chat.question_sheet.pick(0)
    chat.question_sheet.other.setText("ali@example.com")
    chat.question_sheet.next()

    app.wait_for(lambda: any(m["content"].startswith("My answers:") for m in chat._history))
    sent = next(m["content"] for m in chat._history if m["content"].startswith("My answers:"))
    assert sent == "My answers:\n- Role: Engineer\n- Contact: ali@example.com"
    assert chat.composer.isVisible()


def test_the_fields_left_empty_are_asked_in_the_box_and_filled(
    make_app: MakeApp, tmp_path: Path
) -> None:
    def reply(prompt: str) -> object:
        if "full_name" in prompt:  # the values found in the request: no name, no email
            return {"company": "COG Developers", "position": "Software Engineer"}
        return {}

    app = _app(make_app, tmp_path / "chat", ScriptedModel(reply))
    chat = app.window.chat_screen
    app.ask("write a cover letter for the Software Engineer job at COG Developers")
    app.wait_card(READY, timeout=20000)
    app.wait_for(lambda: chat.question_sheet.isVisible())
    headers = []
    while chat.question_sheet.isVisible() and len(headers) < 12:
        header = chat.question_sheet.header.text()
        headers.append(header)
        if header == "Full name":
            chat.question_sheet.other.setText("Ali Darwish")
        if header == "Email":
            chat.question_sheet.other.setText("ali@example.com")
        chat.question_sheet.next()
    assert "Full name" in headers and "Email" in headers

    app.wait_for(lambda: any(m["content"].startswith("My details:") for m in chat._history))
    app.wait_card(READY, timeout=20000)
    path = chat.file_panel.path
    assert path is not None
    lines = [p.text for p in Document(str(path)).paragraphs if p.text.strip()]
    assert lines[0] == "Ali Darwish" and "ali@example.com" in lines[1]
