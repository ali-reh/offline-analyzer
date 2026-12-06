"""Approval before generation (TF11): draft -> ready -> approved, and any change after
approval sends a project back to ready, saying what changed."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import NotApprovedError
from offline_analyzer.core.models import FieldKind, FieldStatus, FieldValue, ProjectStatus
from offline_analyzer.services.field_extraction import FieldExtractor
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    container.templates.add(TEMPLATES / "service_contract.docx", name="Contract")
    return container


def _fill_everything(app: Container, project_id: str) -> None:
    """A value for every field the template has, typed by the user."""
    project = app.projects.open(project_id)
    for item in app.projects.fields(project):
        if item.leave_blank:
            continue
        if item.kind is FieldKind.LIST:
            value: Any = ["one"]
        elif item.kind is FieldKind.TABLE_ROW:
            value = [{column: "x" for column in item.columns}]
        else:
            value = f"{item.key} value"
        app.projects.set_value(project_id, item.key, value)


def _approved(app: Container, template: str = "CV") -> str:
    project = app.projects.start(template).project
    _fill_everything(app, project.id)
    app.projects.approve(project.id)
    return project.id


def test_a_project_is_a_draft_until_every_required_field_has_a_value(app: Container) -> None:
    project = app.projects.start("CV").project
    assert project.status is ProjectStatus.DRAFT

    _fill_everything(app, project.id)

    assert app.projects.open(project.id).status is ProjectStatus.READY


def test_a_draft_cannot_be_approved_and_is_told_what_is_open(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.set_value(project.id, "city", "Beirut")

    with pytest.raises(NotApprovedError, match="phone") as refused:
        app.projects.approve(project.id)

    assert "city" not in str(refused.value).split("yet:")[1]
    assert app.projects.open(project.id).status is ProjectStatus.DRAFT


def test_an_uncertain_field_keeps_the_project_a_draft(app: Container) -> None:
    project = app.projects.start("CV").project
    _fill_everything(app, project.id)
    SqliteProjectRepository(app.database).set_value(
        project.id,
        FieldValue(key="date", status=FieldStatus.UNCERTAIN, candidates=["2025", "2026"]),
    )

    with pytest.raises(NotApprovedError, match="date"):
        app.projects.approve(project.id)


def test_lines_signed_by_hand_never_keep_a_project_a_draft(app: Container) -> None:
    project_id = _approved(app, "Contract")  # its signature and date lines stay empty

    assert app.projects.open(project_id).status is ProjectStatus.APPROVED


def test_generation_is_refused_unless_approved(app: Container) -> None:
    project = app.projects.start("CV").project

    with pytest.raises(NotApprovedError, match="still open"):
        app.projects.require_approved(project.id)
    _fill_everything(app, project.id)
    with pytest.raises(NotApprovedError, match="approve it first"):
        app.projects.require_approved(project.id)
    app.projects.approve(project.id)

    assert app.projects.require_approved(project.id).status is ProjectStatus.APPROVED


def test_changing_a_value_after_approval_makes_it_ready_and_says_which(app: Container) -> None:
    project_id = _approved(app)

    app.projects.set_value(project_id, "city", "Tripoli")

    project = app.projects.open(project_id)
    assert (project.status, project.reopened_by) == (ProjectStatus.READY, "city")
    with pytest.raises(NotApprovedError, match="since city changed"):
        app.projects.require_approved(project_id)
    assert app.projects.approve(project_id).reopened_by is None


def test_setting_the_same_value_again_does_not_undo_the_approval(app: Container) -> None:
    project_id = _approved(app)

    app.projects.set_value(project_id, "city", "city value")
    app.projects.approve_values(project_id, ["city"])

    assert app.projects.open(project_id).status is ProjectStatus.APPROVED


def test_a_new_writing_style_undoes_the_approval(app: Container) -> None:
    project_id = _approved(app)

    app.projects.set_style(project_id, "formal")

    assert app.projects.open(project_id).reopened_by == "style"


def test_removing_a_source_a_value_came_from_undoes_the_approval(app: Container) -> None:
    project = app.projects.start("CV").project
    notes = app.projects.add_text(project.id, "Maya lives in Beirut", name="Notes")
    _fill_everything(app, project.id)
    SqliteProjectRepository(app.database).set_value(
        project.id,
        FieldValue(
            key="city", value="Beirut", status=FieldStatus.FOUND, source_id=notes.id, quote="Beirut"
        ),
    )
    app.projects.approve(project.id)

    app.projects.remove_source(project.id, notes.id)

    project = app.projects.open(project.id)
    # The city it gave is missing again, so the project is a draft, not just ready.
    assert (project.status, project.reopened_by) == (ProjectStatus.DRAFT, "Notes")
    assert project.values["city"].status is FieldStatus.MISSING


class _Says:
    """An extraction model that reports one city, on the first source's first page."""

    name = "says"

    def __init__(self, city: str) -> None:
        self.city = city

    def chat(self, messages: Any, **options: Any) -> str:
        source = messages[-1]["content"].split('<source id="')[1].split('"')[0]
        seen = {"value": self.city, "source": source, "page": 1, "quote": self.city}
        return json.dumps({"city": {"occurrences": [seen]}})

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


def test_finding_a_different_value_again_undoes_the_approval(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.add_text(project.id, "Maya lived in Beirut, then moved to Tripoli.", name="Notes")
    _fill_everything(app, project.id)
    extractor = lambda city: FieldExtractor(  # noqa: E731
        _Says(city), budget_tokens=4000, max_tokens=500, think=False
    )
    SqliteProjectRepository(app.database).set_value(
        project.id, FieldValue(key="city", status=FieldStatus.MISSING)
    )
    app.projects._extractor = extractor("Beirut")
    app.projects.extract(project.id)
    app.projects.approve(project.id)

    app.projects._extractor = extractor("Beirut")  # the same again: nothing changes
    app.projects.extract(project.id)
    assert app.projects.open(project.id).status is ProjectStatus.APPROVED

    app.projects._extractor = extractor("Tripoli")
    app.projects.extract(project.id)
    project = app.projects.open(project.id)
    assert (project.status, project.reopened_by) == (ProjectStatus.READY, "city")


def test_the_reason_an_approval_was_undone_survives_closing_the_app(
    app: Container, settings: Settings
) -> None:
    project_id = _approved(app)
    app.projects.set_value(project_id, "phone", "+961 70 555 300")
    app.database.close()

    project = build_container(settings).projects.open(project_id)

    assert (project.status, project.reopened_by) == (ProjectStatus.READY, "phone")
