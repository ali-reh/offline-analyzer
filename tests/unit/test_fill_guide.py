"""Filling a template one question at a time: made in code, so no model is needed."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldStatus, FieldValue
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV", category="CV")
    return container


def test_it_asks_each_open_field_in_order_and_stores_the_answers(app: Container) -> None:
    project = app.projects.start("CV").project
    guide = app.fill_guide

    first = guide.ask(project.id)
    assert first is not None and first.key == "full_name"
    assert first.progress == "Question 1 of 7"  # tables are left to the list of fields
    assert "Full name" in first.question

    guide.answer(project.id, "full_name", "Nadia Karam")
    second = guide.next(project.id)

    name = app.projects.open(project.id).values["full_name"]
    assert (name.value, name.status) == ("Nadia Karam", FieldStatus.USER_ENTERED)
    assert second is not None and second.key == "email" and second.progress == "Question 2 of 7"
    said = [(m.role, m.content) for m in app.projects.messages(project.id)]
    assert [role for role, _ in said] == ["assistant", "user"]
    assert said[0][1].startswith("Let's fill this in together")  # the first question says how
    assert said[0][1].endswith(f"(Question 1 of 7) {first.question}")
    assert said[1][1] == "Nadia Karam"


def test_skipping_moves_on_and_stores_nothing(app: Container) -> None:
    project = app.projects.start("CV").project
    guide = app.fill_guide

    assert guide.answer(project.id, "full_name", "skip") is None
    step = guide.next(project.id, skipped=["full_name"])

    assert "full_name" not in app.projects.open(project.id).values or _missing(app, project.id)
    assert step is not None and step.key == "email"
    assert step.progress == "Question 2 of 7"  # the skipped one still counts


def test_files_that_disagree_are_offered_as_choices(app: Container) -> None:
    project = app.projects.start("CV").project
    SqliteProjectRepository(app.database).set_value(
        project.id,
        FieldValue(key="full_name", status=FieldStatus.UNCERTAIN, candidates=["Nadia", "Nadine"]),
    )

    step = app.fill_guide.next(project.id)

    assert step is not None and step.choices == ["Nadia", "Nadine"]
    assert "different values" in step.question


def test_a_saved_detail_is_offered_and_a_list_is_split(app: Container) -> None:
    app.user_profile.set("email", "Email", "nadia@example.com")
    project = app.projects.start("CV").project
    guide = app.fill_guide

    step = guide.next(project.id, skipped=["full_name"])
    assert step is not None and step.key == "email"
    assert step.suggestion == "nadia@example.com" and "saved details" in step.suggestion_from


def test_when_every_field_is_answered_it_says_so(app: Container) -> None:
    project = app.projects.start("CV").project
    guide = app.fill_guide
    for key in guide.steps(project.id):
        guide.answer(project.id, key, "x")

    assert guide.ask(project.id) is None
    assert app.projects.messages(project.id)[-1].content.startswith("That's every question")


def _missing(app: Container, project_id: str) -> bool:
    value = app.projects.open(project_id).values.get("full_name")
    return value is None or value.status is FieldStatus.MISSING


# --- 2B: understanding what is typed mid-guide ----------------------------------------


@pytest.mark.parametrize(
    ("typed", "intent", "key"),
    [
        ("Lina Haddad", "answer", ""),
        ("skip", "skip", ""),
        ("go back", "back", ""),
        ("Back", "back", ""),
        ("رجوع", "back", ""),
        ("What should I write here?", "help", ""),
        ("I don't know", "help", ""),
        ("?", "help", ""),
        ("ماذا أكتب هنا؟", "help", ""),
        ("change the city", "jump", "city"),
        ("edit my email", "jump", "email"),
        ("change the weather", "answer", ""),  # no such field: taken as an answer
    ],
)
def test_what_is_typed_is_understood(app: Container, typed: str, intent: str, key: str) -> None:
    project = app.projects.start("CV").project
    reading = app.fill_guide.understand(project.id, typed)
    assert (reading.intent, reading.key) == (intent, key)


def test_going_back_asks_the_last_answer_again_and_says_what_it_was(app: Container) -> None:
    project = app.projects.start("CV").project
    guide = app.fill_guide
    guide.answer(project.id, "full_name", "Nadia Karam")
    guide.answer(project.id, "email", "nadia@example.com")

    back = guide.previous(project.id, current="phone")
    step = guide.ask(project.id, key=back, said="go back")

    assert back == "email" and step is not None and step.key == "email"
    assert "It now says: nadia@example.com" in step.question
    assert step.progress == "Question 2 of 7"
    said = [m.content for m in app.projects.messages(project.id)][-2:]
    assert said[0] == "go back" and said[1].endswith(step.question)
    guide.answer(project.id, "email", "nadia.k@example.com")
    assert app.projects.open(project.id).values["email"].value == "nadia.k@example.com"


def test_what_to_write_is_explained_by_the_model_word_by_word(app: Container) -> None:
    from offline_analyzer.services.fill_guide import FillGuide
    from tests.fakes import FakeChatModel

    model = FakeChatModel("Your full name as on your ID. Example: Nadia Karam.")
    guide = FillGuide(app.projects, SqliteProjectRepository(app.database), app.user_profile, model)
    project = app.projects.start("CV").project
    pieces: list[str] = []

    reply = guide.help(project.id, "full_name", "What should I write here?", on_token=pieces.append)

    assert reply == "Your full name as on your ID. Example: Nadia Karam."
    assert len(pieces) > 3 and "".join(pieces).strip() == reply  # streamed, not at once
    prompt = model.conversations[-1][0]["content"]
    assert '"Full name"' in prompt and "What should I write here?" in prompt
    roles = [m.role for m in app.projects.messages(project.id)]
    assert roles == ["user", "assistant"]
    assert "Full name" not in app.projects.open(project.id).values or _missing(app, project.id)


def test_without_a_model_the_explanation_comes_from_the_template(app: Container) -> None:
    project = app.projects.start("CV").project
    from offline_analyzer.services.fill_guide import FillGuide

    guide = FillGuide(app.projects, SqliteProjectRepository(app.database))  # no model
    reply = guide.help(project.id, "full_name", "help")
    assert reply.startswith('"Full name" is one of the places') and "Skip" in reply


# --- 2C: the end, and carrying on later -----------------------------------------------


def test_the_end_sums_up_what_is_filled_and_what_is_empty(app: Container) -> None:
    project = app.projects.start("CV").project
    guide = app.fill_guide
    guide.answer(project.id, "full_name", "Nadia Karam")
    skipped = [k for k in guide.steps(project.id)]

    assert guide.ask(project.id, skipped) is None
    summary = guide.summary(project.id)
    last = app.projects.messages(project.id)[-1].content

    assert summary.filled == ["Full name"] and "Email" in summary.empty
    assert last.startswith("That's every question")
    assert "- Full name: Nadia Karam" in last and "Still empty: Email" in last
    assert "Write the rest for me" in last


# --- smart answers: the model reads each reply ----------------------------------------


def _reading_guide(app: Container, reading: dict | str):  # type: ignore[no-untyped-def]
    import json

    from offline_analyzer.services.fill_guide import FillGuide
    from tests.fakes import FakeChatModel

    reply = reading if isinstance(reading, str) else json.dumps(reading)
    model = FakeChatModel("ok", structured_reply=reply)
    store = SqliteProjectRepository(app.database)
    return FillGuide(app.projects, store, app.user_profile, model), model


def test_a_short_answer_is_completed_and_the_chat_says_what_was_put_in(app: Container) -> None:
    guide, model = _reading_guide(
        app, {"intent": "answer", "field": "", "value": "Antonine University", "items": []}
    )
    project = app.projects.start("CV").project

    reading = guide.read(project.id, "city", "antonine")
    guide.answer(project.id, "city", "antonine", reading.value)

    assert (reading.intent, reading.value) == ("answer", "Antonine University")
    assert app.projects.open(project.id).values["city"].value == "Antonine University"
    said = [(m.role, m.content) for m in app.projects.messages(project.id)]
    assert said[-2:] == [("user", "antonine"), ("assistant", 'Put in "City": Antonine University')]
    prompt = model.structured[-1][0]["content"]
    assert '"City"' in prompt and '"antonine"' in prompt and "Antonine University" in prompt


def test_plain_commands_are_read_without_the_model(app: Container) -> None:
    guide, model = _reading_guide(app, {"intent": "answer", "value": "x"})
    project = app.projects.start("CV").project

    assert guide.read(project.id, "city", "skip").intent == "skip"
    assert guide.read(project.id, "city", "go back").intent == "back"
    assert model.structured == []  # instant: no model call


def test_changing_another_field_mid_guide_sets_it_and_says_so(app: Container) -> None:
    guide, _model = _reading_guide(
        app, {"intent": "change", "field": "email", "value": "lina@example.com", "items": []}
    )
    project = app.projects.start("CV").project

    reading = guide.read(project.id, "city", "oh and my email is lina@example.com")
    guide.change(project.id, reading.key, "oh and my email is lina@example.com", reading.value)

    assert (reading.intent, reading.key) == ("change", "email")
    assert app.projects.open(project.id).values["email"].value == "lina@example.com"


def test_when_the_model_fails_the_reply_is_stored_as_typed(app: Container) -> None:
    guide, _model = _reading_guide(app, "not json")
    project = app.projects.start("CV").project

    reading = guide.read(project.id, "city", "Beirut")
    guide.answer(project.id, "city", "Beirut", reading.value)

    assert reading.intent == "answer" and reading.value is None
    assert app.projects.open(project.id).values["city"].value == "Beirut"


def test_the_guide_asks_in_the_language_the_person_writes_in(app: Container) -> None:
    from offline_analyzer.services.fill_guide import FillGuide

    store = SqliteProjectRepository(app.database)
    guide = FillGuide(app.projects, store, interface_language=lambda: "Arabic")
    project = app.projects.start("CV").project

    first = guide.ask(project.id)
    assert first is not None and first.language == "Arabic"  # the app's language first
    guide.answer(project.id, first.key, "Lina Haddad")
    second = guide.ask(project.id)
    assert second is not None and second.language == "English"  # then the person's


def test_coming_back_starts_over_and_says_welcome_back(app: Container) -> None:
    project = app.projects.start("CV").project
    guide = app.fill_guide
    guide.ask(project.id)
    guide.answer(project.id, "full_name", "skip")

    step = guide.ask(project.id, again=True)  # the person left and came back

    assert step is not None and step.key == "full_name"  # the skipped one, again
    last = app.projects.messages(project.id)[-1].content
    assert last.startswith("Welcome back!") and last.endswith(step.question)
