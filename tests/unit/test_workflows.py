"""Multi-template workflows (TF31): one set of approved facts fills a CV and its cover
letter; a value corrected in one is pushed to the linked one only when the user
confirms."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldKind

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    container.templates.add(TEMPLATES / "cv_classic.docx", name="Classic CV")
    return container


def _cv(app: Container) -> str:
    project = app.projects.start("CV").project
    app.projects.add_text(project.id, "Lina Haddad, Beirut", name="Notes")
    for item in app.projects.fields(project):
        value: object = (
            [{c: f"{c} 1" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else f"{item.label} of Lina"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    app.projects.approve_values(project.id, ["full_name", "email"])
    return project.id


def test_one_set_of_facts_fills_a_second_template(app: Container) -> None:
    cv = _cv(app)

    other = app.workflows.start_together(cv, "Classic CV")

    assert other.workflow_id is not None
    assert other.workflow_id == app.projects.open(cv).workflow_id
    assert [p.id for p in app.workflows.linked(cv)] == [other.id]
    assert [s.name for s in other.sources] == ["Notes"]
    values = other.values
    assert values["full_name"].value == "Full name of Lina" and values["full_name"].approved
    assert values["email_address"].value == "Email of Lina"  # "email" -> "email address"
    assert values["city"].value == "City of Lina" and not values["city"].approved


def test_a_correction_is_pushed_only_where_the_user_says(app: Container) -> None:
    cv = _cv(app)
    other = app.workflows.start_together(cv, "Classic CV")
    app.projects.set_value(cv, "city", "Tripoli")

    targets = app.workflows.push_preview(cv, "city")

    assert [(t.project_id, t.key, t.current) for t in targets] == [
        (other.id, "city", "City of Lina")
    ]
    assert app.projects.open(other.id).values["city"].value == "City of Lina"  # not yet

    assert app.workflows.push(cv, "city", []) == []  # the user chose none
    assert app.projects.open(other.id).values["city"].value == "City of Lina"
    assert app.workflows.push(cv, "city", [other.id]) == [other.name]
    assert app.projects.open(other.id).values["city"].value == "Tripoli"
    assert app.workflows.push_preview(cv, "city") == []  # the same now


def test_a_locked_field_in_the_linked_document_is_not_offered(app: Container) -> None:
    cv = _cv(app)
    other = app.workflows.start_together(cv, "Classic CV")
    app.projects.lock(other.id, ["city"])
    app.projects.set_value(cv, "city", "Tripoli")

    assert app.workflows.push_preview(cv, "city") == []


# --- in the window ---------------------------------------------------------------------

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
