# ruff: noqa: E501 -- the letter is pasted as Ali pasted it, a paragraph a line
"""Ali's cover-letter chat of 2026-11-09, error by error: what was said in the chat now
reaches the letter, a pasted letter is put in part by part, corrections and details are
made, "fill the page" fills it, an undo takes the wrong copy away, and nothing is done to
a document nobody named."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from offline_analyzer.builder import library, store
from offline_analyzer.builder.fill import filled
from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.service import MANY_CHANGES, DocumentBuilder
from offline_analyzer.services import interview
from offline_analyzer.services.assistant import Assistant, Intent
from offline_analyzer.services.chat_naming import cleaned
from offline_analyzer.services.chat_service import _asked_them
from tests.builder_support import ScriptedModel

LETTER = """Ali Darwish
Achrafieh, Lebanon
ali@example.com
71555136
November 9, 2026
COG Developers
Azadea Street, Beirut Jnah
Dear Hiring Manager,
I am excited to apply for the Software Engineer position at COG Developers. As a Computer Science graduate from Antonine University, I build web applications.
With proficiency in Python, TypeScript, React, and Node.js, I build full-stack applications.
Thank you for considering my application.
Sincerely,
Ali Darwish"""


def _letter(tmp_path: Path, values: dict[str, str] | None = None) -> tuple[DocumentBuilder, Path]:
    """A cover letter made with only some of its fields given -- as the chat made it."""
    builder = DocumentBuilder(None, counter=EstimatedPages())
    given = values or {
        "company": "COG Developers",
        "date": "November 9, 2026",
        "opening": "I am excited to apply for the Software Engineer position at COG Developers.",
        "body": "As a Computer Science graduate from Antonine University, I build web apps.",
        "closing": "Thank you for considering my application.",
        "position": "Software Engineer",
    }
    state = filled(library.load("cover_letter"), given, template_name="Cover letter")
    path = tmp_path / "Cover letter.docx"
    builder._saved(path, store.Record(state), "")
    return builder, path


def _lines(path: Path) -> list[str]:
    return [p.text for p in Document(str(path)).paragraphs if p.text.strip()]


# --- the letter ------------------------------------------------------------------------------


def test_a_pasted_letter_is_put_in_part_by_part(tmp_path: Path) -> None:
    builder, path = _letter(tmp_path)
    result = builder.edit(path, "put this response into it\n" + LETTER)
    assert result.changed
    lines = _lines(path)
    assert lines[0] == "Ali Darwish"  # the name at the top
    assert "ali@example.com" in lines[1] and "71555136" in lines[1] and "Achrafieh" in lines[1]
    assert lines[2:5] == ["November 9, 2026", "COG Developers", "Azadea Street, Beirut Jnah"]
    assert "Dear Hiring Manager," in lines
    assert lines[-2:] == ["Sincerely,", "Ali Darwish"]  # signed
    assert builder.state(path).placeholders() == []


def test_a_letter_pasted_without_a_word_of_instruction_too(tmp_path: Path) -> None:
    builder, path = _letter(tmp_path)
    assert builder.edit(path, LETTER).changed
    assert _lines(path)[-1] == "Ali Darwish"


@pytest.mark.parametrize(
    "request_",
    [
        "computer and communication engineering, not computer science",
        "computer and communication engineering, not computer sciebnce",
        "Computer Science becomes Computer and Communication Engineering",
        "change computer science to computer and communication engineering",
    ],
)
def test_a_correction_replaces_the_words_as_the_document_writes_them(
    tmp_path: Path, request_: str
) -> None:
    builder, path = _letter(tmp_path)
    result = builder.edit(path, request_)
    assert result.changed, result.reply
    text = "\n".join(_lines(path))
    assert "Computer and Communication Engineering" in text and "Computer Science" not in text


def test_an_abbreviation_is_read_by_its_initials(tmp_path: Path) -> None:
    builder, path = _letter(tmp_path)
    assert builder.edit(path, "change cs to cce").changed
    assert "As a CCE graduate" in "\n".join(_lines(path))
    # ... and the full name put in for the short one.
    assert builder.edit(
        path, "computer and communication engineering, not computer science"
    ).changed
    assert "As a Computer and Communication Engineering graduate" in "\n".join(_lines(path))


def test_a_correction_already_made_says_so(tmp_path: Path) -> None:
    builder, path = _letter(tmp_path)
    builder.edit(path, "CCE not CS")
    result = builder.edit(path, "CCE not CS")
    assert not result.changed and "It already says 'CCE'" in result.reply


def test_one_line_is_removed_by_its_words_and_a_part_of_one_is_said(tmp_path: Path) -> None:
    builder, path = _letter(tmp_path)
    builder.edit(
        path, LETTER.replace("Azadea Street, Beirut Jnah", "Azadea Street, Beirut Jnah\nBeirut")
    )
    assert "Beirut" in _lines(path)
    result = builder.edit(path, 'remove the "Beirut" line')
    assert result.changed and "Beirut" not in _lines(path)
    again = builder.edit(path, 'remove the "Beirut" line')
    assert not again.changed and "part of 'Azadea Street, Beirut Jnah'" in again.reply
    assert "Lines under section headings" not in again.reply


def test_fill_the_page_grows_the_text_and_keeps_one_page(tmp_path: Path) -> None:
    builder, path = _letter(tmp_path)
    before = builder.state(path).typography.body_size
    result = builder.edit(path, "make it fill the whole page")
    state = builder.state(path)
    assert result.changed and state.typography.body_size > before
    assert "Fills the page" in result.reply
    assert EstimatedPages().pages(state) == 1


def test_details_fill_the_fields_still_empty(tmp_path: Path) -> None:
    builder, path = _letter(tmp_path)
    result = builder.edit(path, "My details:\n- Full name: Ali Darwish\n- Email: ali@example.com")
    assert result.changed
    lines = _lines(path)
    assert lines[0] == "Ali Darwish" and "ali@example.com" in lines[1]
    assert "full_name" not in builder.state(path).placeholders()


def test_changes_said_in_turn_are_made_in_turn(tmp_path: Path) -> None:
    builder, path = _letter(tmp_path)
    result = builder.edit(path, MANY_CHANGES + "CCE not CS\n---\nmake it fill the page")
    assert result.changed
    assert "CCE graduate" in "\n".join(_lines(path))


def test_no_name_to_greet_is_dear_hiring_manager(tmp_path: Path) -> None:
    model = ScriptedModel(
        lambda prompt: (
            {"full_name": "Ali Darwish", "company": "COG Developers"}
            if "full_name" in prompt
            else {}
        )
    )
    builder = DocumentBuilder(model, counter=EstimatedPages())  # type: ignore[arg-type]
    made = builder.make_document(
        "a cover letter for COG Developers, I am Ali Darwish", tmp_path, "docx"
    )
    assert "Dear Hiring Manager," in _lines(made.path)


# --- the chat's reading ----------------------------------------------------------------------

FIRST = (
    "ask me some questions and make me a cover letter for this company https://cogdevelopers.com/"
)


def _assistant(tmp_path: Path, model: ScriptedModel | None = None) -> Assistant:
    copy = tmp_path / "lease_ar (changed).txt"
    copy.write_text("x", encoding="utf-8")
    assistant = Assistant(
        model,
        lambda: [],
        lambda: [("d1", "lease_ar"), ("d2", "staff_list")],
        lambda: [],  # type: ignore[arg-type]
    )
    assistant.set_artifacts(lambda: [("lease_ar (changed)", copy)])
    return assistant


def test_ask_me_questions_and_make_me_a_cover_letter_asks_first(tmp_path: Path) -> None:
    plan = _assistant(tmp_path).plan(FIRST)
    assert plan.intent is Intent.MAKE_DOCUMENT and plan.interview


@pytest.mark.parametrize(
    "message",
    [
        "CCE not CS",
        "computer and communication engineering, not computer sciebnce",
        "Computer Science becomes Computer and Communication Engineering",
        "my address: achrafieh\nemail: ali@example.com",
        LETTER,
        "it still says As a Computer Science graduate from Antonine University,",
    ],
)
def test_said_with_the_letter_open_it_changes_the_letter(tmp_path: Path, message: str) -> None:
    plan = _assistant(tmp_path).plan(message, current="Cover letter.docx")
    assert plan.intent is Intent.CHANGE_ARTIFACT and plan.target is None


def test_update_the_letter_makes_what_was_said_in_words(tmp_path: Path) -> None:
    history = [
        {"role": "assistant", "content": "Changing Cover letter: make it fill the page"},
        {"role": "user", "content": "CCE not CS"},
        {"role": "assistant", "content": "The correct term is CCE."},
        {"role": "user", "content": "my address: achrafieh"},
        {"role": "assistant", "content": "Your address is Achrafieh."},
    ]
    plan = _assistant(tmp_path).plan(
        "update the cover letter", history, current="Cover letter.docx"
    )  # type: ignore[arg-type]
    assert plan.intent is Intent.CHANGE_ARTIFACT
    assert plan.brief == MANY_CHANGES + "CCE not CS\n---\nmy address: achrafieh"


def test_it_still_says_makes_the_corrections_again(tmp_path: Path) -> None:
    history = [
        {"role": "user", "content": "change cs to cce"},
        {"role": "assistant", "content": "Changing Cover letter: change cs to cce"},
    ]
    plan = _assistant(tmp_path).plan(
        "it still says As a Computer Science graduate",
        history,
        current="Cover letter.docx",  # type: ignore[arg-type]
    )
    assert plan.brief == MANY_CHANGES + "change cs to cce"


def test_go_on_after_the_chat_offered_to_draft_makes_it(tmp_path: Path) -> None:
    history = [
        {"role": "user", "content": FIRST},
        {"role": "assistant", "content": "What is your name?"},
        {"role": "user", "content": "Ali Darwish, CCE at Antonine University"},
        {
            "role": "assistant",
            "content": "Yes, I have all the details. Let me proceed with drafting it.",
        },
    ]
    plan = _assistant(tmp_path).plan("go on", history)  # type: ignore[arg-type]
    assert plan.intent is Intent.MAKE_DOCUMENT
    assert "Ali Darwish, CCE at Antonine University" in plan.brief


def test_a_document_made_takes_what_was_said_about_it(tmp_path: Path) -> None:
    history = [
        {"role": "user", "content": FIRST},
        {"role": "assistant", "content": "What is your name?"},
        {"role": "user", "content": "Ali Darwish\nCCE at antonine university"},
        {
            "role": "assistant",
            "content": "Dear Hiring Manager,\n"
            + "As a Computer Science graduate. " * 20
            + "\nSincerely",
        },
        {"role": "user", "content": "my address: achrafieh"},
    ]
    plan = _assistant(tmp_path).plan("make the cover letter", history)  # type: ignore[arg-type]
    assert "CCE at antonine university" in plan.brief and "my address: achrafieh" in plan.brief
    assert "Computer Science graduate" not in plan.brief  # the chat's draft made the degree up


def test_undo_takes_the_changed_copy_away(tmp_path: Path) -> None:
    plan = _assistant(tmp_path).plan(
        "no not on lease_ar undo what you did i meant add jnah to the cover letter"
    )
    assert plan.intent is Intent.CHANGE_ARTIFACT and plan.brief == "undo"
    assert plan.target is not None and plan.target.name == "lease_ar (changed).txt"


def test_the_model_cannot_change_a_document_nobody_named(tmp_path: Path) -> None:
    model = ScriptedModel(lambda prompt: {"intent": "edit_document", "document": "lease_ar"})
    history = [
        {"role": "user", "content": "make me a cover letter"},
        {"role": "assistant", "content": "COG Developers, Azadea Street, Beirut"},
    ]
    plan = _assistant(tmp_path, model).plan("add jnah to beirut", history)  # type: ignore[arg-type]
    assert plan.intent is not Intent.EDIT_DOCUMENT


def test_answers_to_the_chats_questions_are_not_searched() -> None:
    asked = [{"role": "assistant", "content": "1. What is your name?\n2. What is your degree?"}]
    assert _asked_them(asked)  # type: ignore[arg-type]
    assert not _asked_them([{"role": "assistant", "content": "The rent is 4500 USD."}])  # type: ignore[arg-type]


# --- the box, and the name -------------------------------------------------------------------


def test_the_empty_fields_are_asked_and_sent_as_details() -> None:
    asking = interview.details_asked([("full_name", ""), ("email", "applicant's email")])
    assert [q.header for q in asking.questions] == ["Full name", "Email"]
    said = interview.answers_message(asking, [["Ali Darwish"], []])
    assert said == "My details:\n- Full name: Ali Darwish"


def test_a_question_answered_in_words_is_sent_with_what_it_asked() -> None:
    asking = interview.free_answer("What should I add?", "In Cover letter: add some content -- ")
    assert asking.mode == "choice" and asking.extra["prefix"].startswith("In Cover letter:")


def test_a_glued_small_word_in_a_chat_name_is_parted() -> None:
    assert cleaned("Cover letter forCogdevelopers") == "Cover letter for Cogdevelopers"


# --- the "Cog Developers" chat (2026-11-09, 10:23) ------------------------------------------

FORM = "Personal Information Submission.docx"
CV = [("Ali_DARWISH_Resume.pdf", Path("Ali_DARWISH_Resume.pdf"))]
ASKED = "make me a cover letter so i can apply there i attached my cv for any info"


def test_make_the_cover_letter_now_with_a_form_open_makes_one(tmp_path: Path) -> None:
    plan = _assistant(tmp_path).plan("make the cover letter now", current=FORM)
    assert plan.intent is Intent.MAKE_DOCUMENT


def test_a_new_one_makes_the_document_asked_for(tmp_path: Path) -> None:
    history = [
        {"role": "user", "content": ASKED},
        {"role": "assistant", "content": "I'm not sure what to change."},
    ]
    plan = _assistant(tmp_path).plan("a new one", history, current=FORM)  # type: ignore[arg-type]
    assert plan.intent is Intent.MAKE_DOCUMENT and plan.brief.startswith(ASKED)


def test_put_it_into_a_word_doc_makes_the_letter_just_written(tmp_path: Path) -> None:
    history = [
        {"role": "user", "content": ASKED},
        {"role": "assistant", "content": "Dear Hiring Manager,\n" + "I am writing to apply. " * 30},
    ]
    plan = _assistant(tmp_path).plan("put it into a word doc", history, current=FORM)  # type: ignore[arg-type]
    assert plan.intent is Intent.MAKE_DOCUMENT and plan.make_format == "docx"
    assert "Use this text:\nDear Hiring Manager," in plan.brief


def test_a_letter_pasted_with_a_form_open_is_made_a_letter(tmp_path: Path) -> None:
    plan = _assistant(tmp_path).plan("[Your Name]\n[Your Address]\n" + LETTER, current=FORM)
    assert plan.intent is Intent.MAKE_DOCUMENT and plan.brief.startswith("Make this cover letter:")


def test_a_change_from_the_cv_takes_the_cv_attached(tmp_path: Path) -> None:
    assistant = _assistant(tmp_path)
    assistant.set_editor(lambda name, message: True)
    plan = assistant.plan("fill my personal details as shown in the cv", (), CV, current=FORM)
    assert plan.intent is Intent.CHANGE_ARTIFACT and plan.files == (CV[0][1],)


def test_what_was_said_goes_with_what_the_model_writes(tmp_path: Path) -> None:
    history = [{"role": "user", "content": ASKED}, {"role": "assistant", "content": "Sure."}]
    plan = _assistant(tmp_path).plan("you have my info put them", history)  # type: ignore[arg-type]
    assert ASKED in plan.notes


def test_blanks_in_a_pasted_letter_are_not_put_in(tmp_path: Path) -> None:
    builder, path = _letter(tmp_path)
    builder.edit(path, LETTER)
    builder.edit(
        path,
        "[Your Name]\n[Your Address]\n[Date]\nHiring Manager\n[Company Name]\n"
        + LETTER.split("\n", 7)[7],
    )
    lines = _lines(path)
    assert not any(line.startswith("[") for line in lines)
    assert lines[0] == "Ali Darwish"  # the name it had is kept


def test_the_empty_fields_are_filled_from_the_cv(tmp_path: Path) -> None:
    model = ScriptedModel(lambda prompt: {"full_name": "Ali Darwish", "email": "ali@example.com"})
    builder = DocumentBuilder(model, counter=EstimatedPages())  # type: ignore[arg-type]
    _, path = _letter(tmp_path)
    result = builder.fill_missing(path, [("cv.pdf", "Ali Darwish\nali@example.com\nBeirut")])
    assert result.changed and _lines(path)[0] == "Ali Darwish"


# --- "Cover letter for COG Developers" (2026-11-09, 10:51) -----------------------------------

SENT = "this is my cv i wanna send to COG Developers make me a cover letter to send them too"


def test_a_document_asked_for_after_other_words_is_made(tmp_path: Path) -> None:
    assistant = _assistant(tmp_path)
    assert assistant.asks_document(SENT)  # what sends a message with a file to be read
    plan = assistant.plan(SENT, (), CV)
    assert plan.intent is Intent.MAKE_DOCUMENT and plan.brief == SENT


@pytest.mark.parametrize(
    "message", ["how do I make me a cover letter?", "can you tell me what a cover letter is?"]
)
def test_a_question_about_a_document_is_still_a_question(tmp_path: Path, message: str) -> None:
    assert not _assistant(tmp_path).asks_document(message)


@pytest.mark.parametrize(
    "message", ["put it into a new word document", "put it into a word document"]
)
def test_the_letter_written_is_made_a_word_file_past_short_replies(
    tmp_path: Path, message: str
) -> None:
    history = [
        {"role": "user", "content": SENT},
        {"role": "assistant", "content": "Dear Hiring Team,\n" + "I am writing to apply. " * 30},
        {"role": "user", "content": "put it into a new word document"},
        {"role": "assistant", "content": "Done: Restyle a Word file."},
    ]
    plan = _assistant(tmp_path).plan(message, history)  # type: ignore[arg-type]
    assert plan.intent is Intent.MAKE_DOCUMENT and plan.make_format == "docx"
    assert "Use this text:\nDear Hiring Team," in plan.brief


def test_a_letter_written_from_the_files_is_not_warned_about() -> None:
    from offline_analyzer.interfaces.gui.screens.chat import _WRITTEN_PIECE

    assert _WRITTEN_PIECE.search("Ali Darwish\n\nDear Hiring Team,\nI am writing ...")
    assert not _WRITTEN_PIECE.search("The rent is 4500 USD per month.")
