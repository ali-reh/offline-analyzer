"""Recurring document updates (TF30): a finished project, a new source, and only the
fields that source changes are re-extracted and asked about -- a CV updated with one
new job changes only its experience."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    FieldKind,
    FieldStatus,
    FieldValue,
    ProjectStatus,
    TemplateField,
)
from offline_analyzer.services.field_extraction import ExtractionReport, SourceText

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
OLD_JOB = {"job_title": "Intern", "company": "Cedar Labs", "job_years": "2024"}
NEW_JOB = {"job_title": "Developer", "company": "Byblos Soft", "job_years": "2025 - 2026"}


class _Finds:
    """An extractor that finds the given values in whatever pages it is shown, and
    records which sources it was shown."""

    def __init__(self, **found: object) -> None:
        self.found = found
        self.shown: list[str] = []

    def extract(
        self, fields: Sequence[TemplateField], pages: Sequence[SourceText]
    ) -> ExtractionReport:
        self.shown += [p.source_id for p in pages]
        first = pages[0]
        values = {
            f.key: FieldValue(
                key=f.key,
                value=self.found[f.key],  # type: ignore[arg-type]
                status=FieldStatus.FOUND,
                source_id=first.source_id,
                page=first.page,
                quote=str(self.found[f.key]),
            )
            if f.key in self.found
            else FieldValue(key=f.key)
            for f in fields
        }
        return ExtractionReport(values=values)


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def _finished(app: Container) -> str:
    project = app.projects.start("CV").project
    app.projects.add_text(project.id, "my old CV", name="Old CV")
    for item in app.projects.fields(project):
        value: object = (
            [OLD_JOB]
            if item.key == "experience"
            else [{c: f"{c} 1" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else f"{item.label} of Lina"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    return project.id


def test_one_new_job_changes_only_the_experience(app: Container) -> None:
    project_id = _finished(app)
    before = app.projects.open(project_id).values
    new = app.projects.add_text(project_id, "I joined Byblos Soft as a developer", name="New job")
    extractor = _Finds(experience=[NEW_JOB])
    app.projects._extractor = extractor  # type: ignore[assignment]

    update = app.projects.update_from(project_id, [new.id])

    assert extractor.shown == [new.id]  # only the new source is read
    assert update.added == {"experience": 1} and update.filled == update.asked == []
    after = app.projects.open(project_id).values
    assert after["experience"].value == [OLD_JOB, NEW_JOB]
    for key in before.keys() - {"experience"}:
        assert after[key].model_dump() == before[key].model_dump(), key
    project = app.projects.open(project_id)
    assert project.status is ProjectStatus.READY and project.reopened_by == "experience"
    said = app.projects.messages(project_id)[-1].content
    assert said == "Added 1 to Experience."


def test_a_different_value_is_asked_about_not_overwritten(app: Container) -> None:
    project_id = _finished(app)
    new = app.projects.add_text(project_id, "My new number is 03 999 888", name="Note")
    app.projects._extractor = _Finds(phone="03 999 888", city="City of Lina")  # type: ignore[assignment]

    update = app.projects.update_from(project_id, [new.id])

    assert update.asked == ["phone"]  # the city it says is the one the CV has
    phone = app.projects.open(project_id).values["phone"]
    assert phone.status is FieldStatus.UNCERTAIN and phone.candidates == [
        "Phone of Lina",
        "03 999 888",
    ]
    assert (
        "something else for Phone. Which is right?" in app.projects.messages(project_id)[-1].content
    )
    assert any(i.kind == "disagree" for i in app.projects.checklist(project_id))


def test_locked_fields_and_unreadable_sources(app: Container) -> None:
    project_id = _finished(app)
    app.projects.lock(project_id, ["phone"])
    new = app.projects.add_text(project_id, "phone 03 999 888", name="Note")
    app.projects._extractor = _Finds(phone="03 999 888")  # type: ignore[assignment]

    update = app.projects.update_from(project_id, [new.id])

    assert update.locked == ["phone"] and update.asked == []
    assert app.projects.open(project_id).values["phone"].value == "Phone of Lina"
    with pytest.raises(ValueError, match="None of those sources could be read"):
        app.projects.update_from(project_id, ["no-such-source"])


def test_new_sources_are_the_ones_added_since_the_last_version(app: Container) -> None:
    project_id = _finished(app)
    assert app.projects.new_sources(project_id) == []

    new = app.projects.add_text(project_id, "a new job", name="New job")

    assert [s.id for s in app.projects.new_sources(project_id)] == [new.id]
