"""The guided conversation in a project (TF10), on the real container with a
scripted model: the first call says what a message changes, the second answers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldStatus, FieldValue
from offline_analyzer.services.fill_chat_service import FillChatService, language_of
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository
from tests.fakes import FakeChatModel

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV", category="CV")
    return container


def _chat(app: Container, updates: Any = None, reply: str = "Thanks. What is your phone number?"):
    """A chat whose model proposes `updates` and answers `reply`."""
    proposal = (
        updates
        if isinstance(updates, str)
        else json.dumps(updates or {"updates": [], "approve": [], "style": ""})
    )
    model = FakeChatModel(reply, structured_reply=proposal)
    store = SqliteProjectRepository(app.database)
    return FillChatService(app.projects, store, model), model, store


def _system(model: FakeChatModel) -> str:
    return model.conversations[-1][0]["content"]


def test_the_opening_says_what_is_needed_and_is_saved(app: Container) -> None:
    project = app.projects.start("CV").project
    chat, model, store = _chat(app, reply="This CV needs your name and phone.")
    pieces: list[str] = []

    turn = chat.opening(project.id, on_token=pieces.append)

    assert (
        turn.reply == "This CV needs your name and phone." and "".join(pieces).strip() == turn.reply
    )
    assert "start of the conversation" in _system(model)
    assert model.structured == []  # nothing from the user to apply yet
    assert [m.role for m in store.messages(project.id)] == ["assistant"]


def test_a_correction_in_the_chat_changes_the_field(app: Container) -> None:
    project = app.projects.start("CV").project
    proposal = {
        "updates": [{"key": "city", "value": "Tripoli", "items": []}],
        "approve": [],
        "style": "",
    }
    chat, _model, store = _chat(app, proposal)

    turn = chat.ask(project.id, "Actually I live in Tripoli now")

    city = app.projects.open(project.id).values["city"]
    assert turn.updated == ["city"] and (city.value, city.status) == (
        "Tripoli",
        FieldStatus.USER_ENTERED,
    )
    messages = store.messages(project.id)
    assert [m.role for m in messages] == ["user", "assistant"]
    assert messages[1].field_updates == ["city"]


def test_a_value_the_user_did_not_say_is_not_applied(app: Container) -> None:
    project = app.projects.start("CV").project
    proposal = {
        "updates": [{"key": "phone", "value": "+961 70 555 300", "items": []}],
        "approve": [],
        "style": "",
    }
    chat, model, _store = _chat(app, proposal)

    turn = chat.ask(project.id, "I'd rather not give my phone number")

    assert turn.updated == [] and "phone" in turn.rejected[0]
    assert "phone" not in app.projects.open(project.id).values
    assert "Not applied" in _system(model)


def test_picking_one_of_the_values_the_sources_disagree_on_settles_it(app: Container) -> None:
    project = app.projects.start("CV").project
    SqliteProjectRepository(app.database).set_value(
        project.id,
        FieldValue(key="date", status=FieldStatus.UNCERTAIN, candidates=["2025", "2026"]),
    )
    proposal = {
        "updates": [{"key": "date", "value": "2026", "items": []}],
        "approve": [],
        "style": "",
    }
    chat, _model, _store = _chat(app, proposal)

    chat.ask(project.id, "the second one")  # 2026 is not in the message, but is a candidate

    assert app.projects.open(project.id).values["date"].value == "2026"


def test_a_locked_field_is_not_changed_by_the_chat(app: Container) -> None:
    project = app.projects.start("CV").project
    SqliteProjectRepository(app.database).set_value(
        project.id,
        FieldValue(key="city", value="Beirut", status=FieldStatus.USER_ENTERED, locked=True),
    )
    proposal = {
        "updates": [{"key": "city", "value": "Tripoli", "items": []}],
        "approve": [],
        "style": "",
    }
    chat, _model, _store = _chat(app, proposal)

    turn = chat.ask(project.id, "Tripoli")

    assert turn.rejected == ["city is locked"]
    assert app.projects.open(project.id).values["city"].value == "Beirut"


def test_confirmed_fields_are_never_in_what_it_may_ask_about(app: Container) -> None:
    project = app.projects.start("CV").project
    store = SqliteProjectRepository(app.database)
    store.set_value(
        project.id, FieldValue(key="city", value="Beirut", status=FieldStatus.USER_ENTERED)
    )
    store.set_value(
        project.id,
        FieldValue(key="date", status=FieldStatus.UNCERTAIN, candidates=["2025", "2026"]),
    )
    proposal = {"updates": [], "approve": ["city", "phone"], "style": ""}
    chat, model, _store = _chat(app, proposal)

    turn = chat.ask(project.id, "Yes, Beirut is right")

    assert turn.approved == ["city"]  # phone has no value to confirm
    ask_about = _system(model).split("only these")[1].split("Rules:")[0]
    assert "- city:" not in ask_about and "- phone: missing" in ask_about
    assert "- date: the sources disagree: 2025 or 2026" in ask_about
    assert '"Beirut" (confirmed)' in _system(model)


def test_a_writing_style_asked_for_is_kept_on_the_project(app: Container) -> None:
    project = app.projects.start("CV").project
    chat, _model, _store = _chat(app, {"updates": [], "approve": [], "style": "formal"})

    turn = chat.ask(project.id, "Please keep it formal")

    assert turn.style == "formal" and app.projects.open(project.id).style == "formal"


def test_it_replies_in_the_users_language(app: Container) -> None:
    project = app.projects.start("CV").project
    chat, model, _store = _chat(app)

    chat.ask(project.id, "رقم هاتفي غير متوفر الآن")
    assert "Reply in Arabic" in _system(model)
    chat.ask(project.id, "My phone is not available yet")
    assert "Reply in English" in _system(model)


def test_the_conversation_so_far_goes_with_each_turn(app: Container) -> None:
    project = app.projects.start("CV").project
    chat, model, _store = _chat(app)

    chat.opening(project.id)
    chat.ask(project.id, "Hello")
    chat.ask(project.id, "Next")

    sent = model.conversations[-1]
    assert [m["role"] for m in sent] == ["system", "assistant", "user", "assistant", "user"]
    assert sent[-1]["content"] == "Next"


def test_a_reply_that_is_not_json_changes_nothing_and_still_answers(app: Container) -> None:
    project = app.projects.start("CV").project
    chat, _model, _store = _chat(app, "not json")

    turn = chat.ask(project.id, "I live in Tripoli")

    assert turn.updated == [] and turn.reply
    assert app.projects.open(project.id).values == {}


def test_an_empty_message_is_refused(app: Container) -> None:
    project = app.projects.start("CV").project
    chat, model, _store = _chat(app)

    with pytest.raises(ValueError, match="no message"):
        chat.ask(project.id, "  ")
    assert model.structured == [] and model.conversations == []


def test_the_language_follows_the_letters() -> None:
    assert language_of("الاسم الكامل") == "Arabic"
    assert language_of("Full name 2026") == "English"
    assert language_of("") == "English"


def test_a_message_that_changes_nothing_is_said_to_by_code(app: Container) -> None:
    """Asked to "fill them" with no values, qwen3 wrote a whole made-up proposal and
    said every field was filled; none was. The reply now ends by saying so."""
    project = app.projects.start("CV").project
    chat, _model, store = _chat(app, reply="All fields are now filled!")
    shown: list[str] = []

    turn = chat.ask(project.id, "fill them", on_token=shown.append)

    assert turn.updated == [] and turn.reply.endswith("or with Revise.)")
    assert "".join(shown).endswith("or with Revise.)")
    assert store.messages(project.id)[-1].content == turn.reply
    assert app.projects.open(project.id).values == {}


def test_a_message_that_changes_a_field_gets_no_such_note(app: Container) -> None:
    project = app.projects.start("CV").project
    proposal = {
        "updates": [{"key": "city", "value": "Tripoli", "items": []}],
        "approve": [],
        "style": "",
    }
    chat, _model, _store = _chat(app, proposal)

    turn = chat.ask(project.id, "I live in Tripoli")

    assert "No field was changed" not in turn.reply


class _Drafter:
    """Changes nothing from the message itself; asked to draft, writes a value for
    every field it is given; otherwise answers in a line."""

    name = "drafter"

    def __init__(self, reply: str = "Done.") -> None:
        self.reply = reply
        self.drafts = 0

    def chat(
        self, messages: Any, *, json_schema: Any = None, on_token: Any = None, **_: Any
    ) -> str:
        if json_schema and "updates" in json_schema["properties"]:
            return json.dumps({"updates": [], "approve": [], "style": ""})
        if json_schema:
            self.drafts += 1
            out: dict[str, Any] = {}
            for key, spec in json_schema["properties"].items():
                shape = spec["properties"]
                if "items" in shape:
                    out[key] = {"items": ["First", "Second"]}
                elif "rows" in shape:
                    columns = list(shape["rows"]["items"]["properties"])
                    out[key] = {"rows": [{c: f"{c} example" for c in columns}]}
                else:
                    out[key] = {"value": f"Draft {key}"}
            return json.dumps(out)
        if on_token:
            on_token(self.reply)
        return self.reply

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


def test_fill_them_makes_the_model_fill_every_empty_field(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.set_value(project.id, "city", "Tripoli")
    app.projects.set_value(project.id, "phone", "01 234 567")
    app.projects.lock(project.id, ["phone"])
    model = _Drafter()
    chat = FillChatService(app.projects, SqliteProjectRepository(app.database), model)  # type: ignore[arg-type]

    turn = chat.ask(project.id, "fill them")

    values = app.projects.open(project.id).values
    fields = [f for f in app.projects.fields(app.projects.open(project.id)) if not f.leave_blank]
    assert all(values.get(f.key) and values[f.key].value for f in fields)
    assert values["city"].value == "Tripoli" and values["phone"].value == "01 234 567"
    assert values["full_name"].value == "Draft full_name" and not values["full_name"].approved
    assert values["experience"].value == [
        {
            "job_title": "job_title example",
            "company": "company example",
            "job_years": "job_years example",
        }
    ]
    assert "city" not in turn.updated and "full_name" in turn.updated
    assert "No field was changed" not in turn.reply
    assert any(i.kind == "unconfirmed" for i in app.projects.checklist(project.id))


def test_a_message_with_its_own_values_is_not_drafted_over(app: Container) -> None:
    project = app.projects.start("CV").project
    proposal = {
        "updates": [{"key": "city", "value": "Tripoli", "items": []}],
        "approve": [],
        "style": "",
    }
    chat, _model, _store = _chat(app, proposal)

    chat.ask(project.id, "fill in my city: Tripoli")

    assert app.projects.open(project.id).values.get("full_name") is None


class _Streamer(_Drafter):
    """The drafter's reply, streamed a few characters at a time; what was stored is
    noted at each piece, to see the fields arrive while the reply is still coming."""

    def __init__(self, app: Container, project_id: str) -> None:
        super().__init__()
        self.app, self.project_id = app, project_id
        self.seen: list[int] = []

    def chat(
        self, messages: Any, *, json_schema: Any = None, on_token: Any = None, **options: Any
    ) -> str:
        whole = super().chat(messages, json_schema=json_schema, **options)
        if on_token is not None and json_schema:
            for start in range(0, len(whole), 7):
                on_token(whole[start : start + 7])
                held = self.app.projects.open(self.project_id).values
                self.seen.append(sum(1 for v in held.values() if v.value not in (None, "", [])))
        return whole


def test_a_streamed_draft_stores_each_field_as_it_is_written(app: Container) -> None:
    """The chat's page fills in while the draft is written (Ali, 2026-11-04): each
    field is stored, and said, the moment its part of the reply is complete."""
    project = app.projects.start("CV").project
    model = _Streamer(app, project.id)
    chat = FillChatService(app.projects, SqliteProjectRepository(app.database), model)  # type: ignore[arg-type]
    written: list[str] = []

    filled = chat.draft_empty(project.id, on_field=written.append)

    assert written == filled and len(filled) > 3
    # Values were there before the reply ended, one after another.
    assert model.seen[len(model.seen) // 2] > 0 and model.seen[0] < model.seen[-1]


def test_a_field_still_being_written_is_not_read_yet() -> None:
    from offline_analyzer.services.fill_chat_service import _closed_fields

    partial = '{"full_name": {"value": "Lina \\"L\\" Haddad"}, "city": {"value": "Trip'
    keys = {"full_name": None, "city": None}

    assert _closed_fields(partial, keys, []) == [("full_name", {"value": 'Lina "L" Haddad'})]
    assert _closed_fields(partial, keys, ["full_name"]) == []


def test_draft_empty_from_the_button(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.add_text(project.id, "Lina Haddad, BSc 2026", name="Notes")
    model = _Drafter()
    chat = FillChatService(app.projects, SqliteProjectRepository(app.database), model)  # type: ignore[arg-type]

    filled = chat.draft_empty(project.id)

    assert "full_name" in filled and model.drafts == 1
    assert chat.draft_empty(project.id) == []  # nothing left empty


def test_an_arabic_template_is_drafted_in_arabic_whatever_the_request(
    app: Container, tmp_path: Path
) -> None:
    """An Arabic population report, asked "fill them" in English, came back filled in
    English. The draft follows the template's language."""
    from offline_analyzer.services.template_generation import clean
    from offline_analyzer.templates.docx_builder import DocxBuilder
    from offline_analyzer.templates.docx_fields import slug

    label = "المقدمة"  # introduction
    structure = clean(
        {
            "title": "تقرير",
            "language": "ar",
            "sections": [
                {
                    "heading": label,
                    "fields": [{"key": "intro", "label": label, "kind": "paragraph"}],
                }
            ],
        },
        slug,
    )
    app.templates.add(DocxBuilder().build(structure, tmp_path / "ar.docx"), name="Arabic report")
    project = app.projects.start("Arabic report").project
    model = _Drafter()
    prompts: list[str] = []
    original = model.chat

    def chat(messages: Any, **kwargs: Any) -> str:
        prompts.append(messages[-1]["content"])
        return original(messages, **kwargs)

    model.chat = chat  # type: ignore[method-assign]
    FillChatService(app.projects, SqliteProjectRepository(app.database), model).draft_empty(  # type: ignore[arg-type]
        project.id, "fill them"
    )

    assert "in Arabic, in the style" in prompts[-1]
