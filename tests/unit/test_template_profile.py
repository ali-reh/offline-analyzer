"""The template profile (TF18): made once when a template comes in, by a model or by
rules, kept with the version, editable, and what the conversation asks by."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.services.fill_chat_service import FillChatService
from offline_analyzer.services.template_profile import TemplateProfiler, rule_profile
from offline_analyzer.services.template_service import TemplateService
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository
from offline_analyzer.templates.docx_fields import DocxFieldReader, field_headings, template_text
from tests.fakes import FakeChatModel

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
DOCX = sorted(TEMPLATES.glob("*.docx"))


class _ProfileModel:
    """Answers the profile prompt: a label and a hint for every field it is shown,
    the first one optional, plus a field the template does not have."""

    name = "fake-profile"

    def __init__(self) -> None:
        self.calls = 0

    def chat(self, messages: Any, *, json_schema: Any = None, **_: Any) -> str:
        self.calls += 1
        keys = json_schema["properties"]["fields"]["items"]["properties"]["key"]["enum"]
        fields = [
            {
                "key": key,
                "label": f"Label of {key}",
                "required": index != 0,
                "hint": f"what {key} holds",
                "one_line": False,
                "max_words": 12,
                "max_items": 3,
            }
            for index, key in enumerate(keys)
        ]
        fields.append({"key": "invented", "label": "Invented", "required": True, "hint": ""})
        return json.dumps(
            {
                "document_type": "CV",
                "summary": "A one-page CV.",
                "sections": [{"title": "All", "purpose": "everything", "keys": keys}],
                "fields": fields,
            }
        )

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


@pytest.mark.parametrize("path", DOCX, ids=lambda p: p.stem)
def test_every_fixture_template_gets_a_profile_by_rules(path: Path) -> None:
    fields = DocxFieldReader().read(path)
    profile = rule_profile(fields, field_headings(path, fields))

    assert set(profile.fields) == {f.key for f in fields}
    placed = [k for section in profile.sections for k in section.keys]
    assert sorted(placed) == sorted(f.key for f in fields)  # each field in one section
    assert profile.made_by == "rules"


def test_rules_find_the_sections_under_the_headings() -> None:
    path = TEMPLATES / "cv_modern.docx"
    fields = DocxFieldReader().read(path)
    sections = {
        s.title: s.keys for s in rule_profile(fields, field_headings(path, fields)).sections
    }

    assert sections["Experience"] == ["experience"] and sections["Skills"] == ["skills"]
    assert sections["Footer"] == ["date"]
    assert "## Profile" in template_text(path)


def test_the_model_writes_labels_hints_and_sections_and_cannot_add_a_field() -> None:
    path = TEMPLATES / "cv_modern.docx"
    fields = DocxFieldReader().read(path)

    profile, labelled = TemplateProfiler(_ProfileModel()).profile(
        fields, template_text(path), field_headings(path, fields)
    )

    assert profile.made_by == "model" and profile.document_type == "CV"
    assert "invented" not in profile.fields and len(labelled) == len(fields)
    assert labelled[0].label == f"Label of {fields[0].key}" and not labelled[0].required
    assert profile.fields["experience"].max_items == 3  # a repeated row
    assert profile.fields["full_name"].max_items is None  # not a list


def test_a_model_that_fails_falls_back_to_rules() -> None:
    class _Broken:
        name = "broken"

        def chat(self, *_: Any, **__: Any) -> str:
            raise RuntimeError("no GPU")

    path = TEMPLATES / "cv_modern.docx"
    fields = DocxFieldReader().read(path)

    profile, labelled = TemplateProfiler(_Broken()).profile(fields, template_text(path))  # type: ignore[arg-type]

    assert profile.made_by == "rules" and labelled == fields


def _library(data: Path, model: Any = None) -> TemplateService:
    from tests.fakes import FakeTemplateRepository

    return TemplateService(
        FakeTemplateRepository(), lambda: data, DocxFieldReader(), TemplateProfiler(model)
    )


def test_the_profile_is_made_once_on_upload_and_kept(tmp_path: Path) -> None:
    model = _ProfileModel()
    library = _library(tmp_path, model)

    template = library.add(TEMPLATES / "cv_modern.docx", name="CV").template
    copy = library.duplicate(template.id)

    assert model.calls == 1  # the duplicate reuses it
    latest = library.profile(copy.id)
    assert latest.profile is not None and latest.profile.document_type == "CV"


def test_editing_the_profile_is_kept_over_a_new_analysis(tmp_path: Path) -> None:
    library = _library(tmp_path, _ProfileModel())
    template = library.add(TEMPLATES / "cv_modern.docx", name="CV").template

    library.edit_field(template.id, "city", label="Town", required=False, hint="where you live")
    again = library.analyse(template.id)

    city = next(f for f in again.fields if f.key == "city")
    assert (city.label, city.required) == ("Town", False)
    assert again.profile is not None and again.profile.fields["city"].hint == "where you live"
    assert library.analyse(template.id, force=True).profile.edited is False  # type: ignore[union-attr]
    with pytest.raises(KeyError):
        library.edit_field(template.id, "nope", label="x")


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def test_the_profile_is_stored_with_the_version(app: Container) -> None:
    version = app.templates.profile("CV")
    assert version.profile is not None and version.profile.sections


def test_editing_the_profile_changes_what_the_conversation_asks_for(app: Container) -> None:
    app.templates.edit_field("CV", "city", label="Home town", hint="the town, not the country")
    project = app.projects.start("CV").project
    model = FakeChatModel("What is your home town?")
    chat = FillChatService(app.projects, SqliteProjectRepository(app.database), model)

    chat.opening(project.id)

    prompt = model.conversations[-1][0]["content"]
    assert "Home town" in prompt and "the town, not the country" in prompt


def test_an_arabic_template_keeps_its_arabic_labels() -> None:
    path = TEMPLATES / "arabic_cv.docx"
    fields = DocxFieldReader().read(path)

    class _InEnglish(_ProfileModel):
        def chat(self, messages: Any, **kwargs: Any) -> str:
            reply = json.loads(super().chat(messages, **kwargs))
            for entry in reply["fields"]:
                entry["label"] = "In English"
            return json.dumps(reply)

    _profile, labelled = TemplateProfiler(_InEnglish()).profile(fields, template_text(path))

    arabic = [f for f in fields if any(0x0600 <= ord(c) <= 0x06FF for c in f.label)]
    assert arabic  # the fixture's labels are Arabic
    kept = {f.key: f.label for f in labelled}
    assert all(kept[f.key] == f.label for f in arabic)
    assert kept["email"] == "In English"  # an English label on an English key is taken
