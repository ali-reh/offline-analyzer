"""A new document or a change, and to which one (Ali, 2026-11-09: "the model should
recognize whether i wanna edit the old one or create a new one ... and which one"); the
questions asked first when asked for ("ask me some questions and when the answers are
finalized create it"); the box they are asked in."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.interfaces.gui.widgets.question_sheet import QuestionSheet
from offline_analyzer.services import interview
from offline_analyzer.services.assistant import Assistant, Intent
from offline_analyzer.services.interview import Asking, Question
from tests.builder_support import ScriptedModel

OPEN = "C++ Project Proposal.docx"
CV_REQUEST = (
    "make me a cv under my name Ali Darwish ask me about some questions and when answers "
    "are finalized create it"
)


def _assistant(
    tmp_path: Path, titles: tuple[str, ...] = (), model: ScriptedModel | None = None
) -> tuple[Assistant, dict[str, Path]]:
    files = {}
    for title in (Path(OPEN).stem, *titles):
        path = tmp_path / f"{title}.docx"
        path.write_bytes(b"x")
        files[title] = path
    assistant = Assistant(model, lambda: [], lambda: [], lambda: [])  # type: ignore[arg-type]
    # The builder reads any "make ..." as a change to the open document: the case that
    # went wrong (a CV request changed the proposal).
    assistant.set_editor(lambda name, message: True)
    assistant.set_artifacts(lambda: [(t, p) for t, p in files.items()])
    return assistant, files


@pytest.mark.parametrize(
    "message",
    [
        CV_REQUEST,
        "write a cover letter for the analyst job",
        "create a new letter to the bank",
        "make me an article about solar energy",
        "a cover letter for the analyst job",
    ],
)
def test_a_new_document_is_made_whatever_is_open(tmp_path: Path, message: str) -> None:
    assistant, _ = _assistant(tmp_path)
    plan = assistant.plan(message, current=OPEN)
    assert plan.intent in (Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT)


@pytest.mark.parametrize(
    "message",
    [
        "add a page break after budget",
        "make a page break before the timeline",
        "add a references section",
        "make the title blue",
        "write a paragraph about our team",
        "make it one page",
    ],
)
def test_a_change_goes_to_the_open_document(tmp_path: Path, message: str) -> None:
    assistant, _ = _assistant(tmp_path, ("Ali Darwish CV",))
    plan = assistant.plan(message, current=OPEN)
    assert plan.intent is Intent.CHANGE_ARTIFACT
    assert plan.target is None


def test_a_change_to_another_document_named_goes_to_that_one(tmp_path: Path) -> None:
    assistant, files = _assistant(tmp_path, ("Ali Darwish CV",))
    plan = assistant.plan("make my cv one page", current=OPEN)
    assert plan.intent is Intent.CHANGE_ARTIFACT and plan.target == files["Ali Darwish CV"]


def test_two_documents_of_that_kind_are_asked_about(tmp_path: Path) -> None:
    assistant, files = _assistant(tmp_path, ("Ali Darwish CV", "Sara CV"))
    plan = assistant.plan("change the font of my cv to Arial", current=OPEN)
    assert plan.intent is Intent.CLARIFY
    sent = dict(plan.choices)
    assert sent["Change Sara CV"] == "In Sara CV: change the font of my cv to Arial"
    chosen = assistant.plan(sent["Change Sara CV"], current=OPEN)
    assert chosen.intent is Intent.CHANGE_ARTIFACT and chosen.target == files["Sara CV"]
    assert chosen.brief == "change the font of my cv to Arial"


def test_with_no_such_document_and_no_model_the_person_is_asked(tmp_path: Path) -> None:
    assistant, _ = _assistant(tmp_path)
    plan = assistant.plan("make the cv one page", current=OPEN)
    assert plan.intent is Intent.CLARIFY
    assert plan.question == "Should I change C++ Project Proposal, or make a new document?"
    assert [shown for shown, _ in plan.choices] == [
        "Change C++ Project Proposal",
        "Make a new document",
    ]


@pytest.mark.parametrize(
    ("said", "intent"),
    [("new", Intent.MAKE_DOCUMENT), ("open", Intent.CHANGE_ARTIFACT), ("ask", Intent.CLARIFY)],
)
def test_the_model_tells_which_when_the_rules_cannot(
    tmp_path: Path, said: str, intent: Intent
) -> None:
    model = ScriptedModel(
        lambda prompt: {"target": said} if "open beside the chat" in prompt else {}
    )
    assistant, _ = _assistant(tmp_path, model=model)
    plan = assistant.plan("make the cv one page", current=OPEN)
    assert plan.intent is intent
    assert any("open beside the chat" in p for p in model.prompts)


def test_asked_to_be_questioned_first_the_plan_says_so(tmp_path: Path) -> None:
    assistant, _ = _assistant(tmp_path)
    plan = assistant.plan(CV_REQUEST, current=OPEN)
    assert plan.intent is Intent.MAKE_DOCUMENT and plan.interview


def test_the_answers_make_the_document_asked_before(tmp_path: Path) -> None:
    assistant, _ = _assistant(tmp_path)
    history = [
        {"role": "user", "content": CV_REQUEST},
        {"role": "assistant", "content": "A few questions before I write it. Answer them ..."},
    ]
    answers = "My answers:\n- Role: Software engineer\n- Education: BS, LAU, 2024"
    plan = assistant.plan(answers, history, current=OPEN)  # type: ignore[arg-type]
    assert plan.intent is Intent.MAKE_DOCUMENT and not plan.interview
    assert plan.brief.startswith("make me a cv under my name Ali Darwish")
    assert "ask me" not in plan.brief
    assert "Software engineer" in plan.brief and "BS, LAU, 2024" in plan.brief


def test_a_request_of_its_own_after_the_questions_is_read_as_itself(tmp_path: Path) -> None:
    assistant, _ = _assistant(tmp_path)
    history = [
        {"role": "user", "content": CV_REQUEST},
        {"role": "assistant", "content": "A few questions before I write it."},
    ]
    plan = assistant.plan("export my documents", history, current=None)  # type: ignore[arg-type]
    assert plan.intent is Intent.EXPORT


# --- the questions ---------------------------------------------------------------------------


class _Builder:
    def __init__(self, reply: object) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def ask(self, prompt: str, schema: object, **_: object) -> object:
        self.prompts.append(prompt)
        return self.reply


def test_the_models_questions_are_asked() -> None:
    model = _Builder(
        {
            "questions": [
                {
                    "header": "Role",
                    "question": "Which job is it for?",
                    "options": ["Engineer", "Analyst"],
                    "multi": False,
                },
                {
                    "header": "Skills",
                    "question": "Which skills?",
                    "options": ["C++", "Python", "C++"],
                    "multi": True,
                },
                {"header": "", "question": "?", "options": [], "multi": False},
            ]
        }
    )
    found = interview.questions_for(CV_REQUEST, model, "cv")
    assert [q.header for q in found] == ["Role", "Skills"]
    assert found[1].options == ("C++", "Python") and found[1].multi
    assert "Ali Darwish" in model.prompts[0]


def test_with_no_model_a_cv_gets_the_usual_questions() -> None:
    found = interview.questions_for(CV_REQUEST, None, "cv")
    assert [q.header for q in found] == ["Role", "Experience", "Education", "Skills", "Contact"]
    arabic = interview.questions_for("اعمل لي سيرة ذاتية واسألني", None, "cv", arabic=True)
    assert arabic[0].header == "الوظيفة"


def test_the_answers_are_one_message() -> None:
    asking = Asking((Question("Role", "Which job?"), Question("Skills", "Which skills?")))
    said = interview.answers_message(asking, [["Engineer"], []])
    assert said == "My answers:\n- Role: Engineer\n- Skills: (skipped)"


# --- the box over the field --------------------------------------------------------------


def test_the_box_asks_one_question_at_a_time(qtbot) -> None:  # type: ignore[no-untyped-def]
    sheet = QuestionSheet()
    qtbot.addWidget(sheet)
    sheet.ask(
        [
            Question("Role", "Which job?", ("Engineer", "Analyst")),
            Question("Skills", "Which skills?", ("C++", "Python", "SQL"), multi=True),
            Question("Contact", "Which email?"),
        ]
    )
    assert sheet.isVisible() and sheet.step.text() == "Question 1 of 3"
    sheet.pick(1)  # one answer: picked, and on to the next
    assert sheet.step.text() == "Question 2 of 3"
    sheet.pick(0)
    sheet.pick(2)
    sheet.other.setText("Docker")
    sheet.next()
    assert sheet.next_button.text() == "Submit"
    sheet.other.setText("ali@example.com")
    with qtbot.waitSignal(sheet.submitted) as sent:
        sheet.next()
    assert sent.args[0] == [["Analyst"], ["C++", "SQL", "Docker"], ["ali@example.com"]]
    assert not sheet.isVisible()


def test_back_and_skip(qtbot) -> None:  # type: ignore[no-untyped-def]
    sheet = QuestionSheet()
    qtbot.addWidget(sheet)
    sheet.ask([Question("A", "First?", ("x", "y")), Question("B", "Second?", ("z",))])
    sheet.pick(0)
    sheet.back()
    assert sheet.step.text() == "Question 1 of 2" and sheet._option_buttons[0].isChecked()
    sheet.skip()
    with qtbot.waitSignal(sheet.submitted) as sent:
        sheet.skip()
    assert sent.args[0] == [[], []]


def test_escape_puts_it_away(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtCore import Qt

    sheet = QuestionSheet()
    qtbot.addWidget(sheet)
    sheet.ask([Question("A", "First?", ("x",))])
    with qtbot.waitSignal(sheet.dismissed):
        qtbot.keyClick(sheet, Qt.Key.Key_Escape)
    assert not sheet.isVisible()
