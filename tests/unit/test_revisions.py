"""Targeted revisions (TF25): the model edits only the fields a request names, and
the next version is identical everywhere else -- on a CV and on a proposal."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldKind, ProjectStatus
from offline_analyzer.services.revision_service import RevisionService

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


class _Edits:
    """Returns the edits it was given, and keeps the prompt."""

    name = "fake-revise"

    def __init__(self, *edits: dict[str, Any]) -> None:
        self.edits = list(edits)
        self.prompts: list[str] = []

    def chat(self, messages: Any, **_: Any) -> str:
        self.prompts.append(messages[-1]["content"])
        return json.dumps({"edits": self.edits})

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    container.templates.add(TEMPLATES / "business_proposal.docx", name="Proposal")
    return container


def _approved(app: Container, template: str) -> str:
    """Every field set, approved and generated once: version 1."""
    project = app.projects.start(template).project
    for item in app.projects.fields(project):
        if item.leave_blank:
            continue
        value: object = (
            ["Python"]
            if item.kind is FieldKind.LIST
            else [{c: f"{c} 1" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else f"{item.key} value"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    return project.id


def _unchanged_but(app: Container, project_id: str, changed: set[str]) -> None:
    first, second = app.projects.versions(project_id)[-2:]
    for key in first.values.keys() - changed:
        assert first.values[key].model_dump() == second.values[key].model_dump(), key
    for key in changed:
        assert first.values[key].value != second.values[key].value, key


def test_a_cv_profile_made_more_formal_changes_only_the_profile(app: Container) -> None:
    project_id = _approved(app, "CV")
    model = _Edits({"key": "profile_summary", "mode": "replace", "value": "A formal profile."})

    revision = RevisionService(app.projects, model).revise(  # type: ignore[arg-type]
        project_id, "Make the profile more formal; keep everything else unchanged"
    )

    assert revision.changed == ["profile_summary"] and revision.version is not None
    assert revision.version.number == 2 and revision.version.name.startswith("Revised: Make")
    _unchanged_but(app, project_id, {"profile_summary"})
    assert "Make the profile more formal" in model.prompts[0]


def test_adding_the_new_internship_keeps_the_jobs_already_there(app: Container) -> None:
    project_id = _approved(app, "CV")
    new_job = {"job_title": "Intern", "company": "Cedar Labs", "job_years": "2026"}
    model = _Edits({"key": "experience", "mode": "add", "rows": [new_job]})

    RevisionService(app.projects, model).revise(project_id, "Add the new internship")  # type: ignore[arg-type]

    rows = app.projects.versions(project_id)[-1].values["experience"].value
    assert rows == [
        {"job_title": "job_title 1", "company": "company 1", "job_years": "job_years 1"},
        new_job,
    ]
    _unchanged_but(app, project_id, {"experience"})


def test_a_proposal_budget_line_added_changes_nothing_else(app: Container) -> None:
    project_id = _approved(app, "Proposal")
    line = {"item": "Hosting", "quantity": "1", "unit_price": "100", "total": "100"}
    model = _Edits(
        {"key": "budget", "mode": "add", "rows": [line]},
        {"key": "grand_total", "mode": "replace", "value": "1100"},
    )

    revision = RevisionService(app.projects, model).revise(  # type: ignore[arg-type]
        project_id, "Add hosting at 100 to the budget and update the total"
    )

    assert sorted(revision.changed) == ["budget", "grand_total"]
    _unchanged_but(app, project_id, {"budget", "grand_total"})


def test_a_locked_field_and_an_unknown_one_are_refused(app: Container) -> None:
    project_id = _approved(app, "CV")
    app.projects.lock(project_id, ["city"])
    model = _Edits(
        {"key": "city", "mode": "replace", "value": "Tripoli"},
        {"key": "nope", "mode": "replace", "value": "x"},
        {"key": "skills", "mode": "replace", "value": ""},
    )

    revision = RevisionService(app.projects, model).revise(project_id, "Move me to Tripoli")  # type: ignore[arg-type]

    assert revision.changed == [] and revision.version is None
    assert revision.rejected == [
        "city is locked",
        "nope: not a field of this document",
        "skills: no new text given",
    ]
    assert len(app.projects.versions(project_id)) == 1


def test_a_project_not_yet_approved_waits_for_approval(app: Container) -> None:
    project = app.projects.start("CV").project
    model = _Edits({"key": "city", "mode": "replace", "value": "Tripoli"})

    revision = RevisionService(app.projects, model).revise(project.id, "I live in Tripoli")  # type: ignore[arg-type]

    assert revision.changed == ["city"] and revision.version is None
    assert revision.waiting is not None and "Approve" in revision.waiting
    assert app.projects.open(project.id).status is not ProjectStatus.APPROVED


def test_revise_from_the_terminal(app: Container, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from offline_analyzer.interfaces.cli.main import app as cli

    project_id = _approved(app, "CV")
    model = _Edits({"key": "profile_summary", "mode": "replace", "value": "Formal."})
    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: app.settings)
    monkeypatch.setattr("offline_analyzer.bootstrap._language_model", lambda _settings: model)
    name = app.projects.open(project_id).name

    result = CliRunner().invoke(
        cli,
        ["templates", "fill", "--project", name],
        input="/revise make the profile formal\n/quit\n",
        env={"COLUMNS": "200"},
    )

    assert result.exit_code == 0, (result.output, result.exception)
    assert "Changed: profile_summary." in result.output and "(version 2)" in result.output
