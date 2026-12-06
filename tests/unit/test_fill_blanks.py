"""Nothing to write a document from: its empty places filled with placeholders or
filler text, as the person chooses (Ali, 2026-11-03)."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV", category="CV")
    return container


def test_placeholders_name_each_empty_place(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.set_value(project.id, "full_name", "Lina Haddad")

    filled = app.projects.fill_blanks(project.id, "placeholders")

    values = app.projects.open(project.id).values
    assert "full_name" not in filled and values["full_name"].value == "Lina Haddad"
    assert values["email"].value == "[Email]"
    assert values["experience"].value[0] == {
        "job_title": "[Job title]",
        "company": "[Company]",
        "job_years": "[Job years]",
    }


def test_fillers_are_lorem_ipsum_and_today(app: Container) -> None:
    project = app.projects.start("CV").project

    app.projects.fill_blanks(project.id, "fillers")

    values = app.projects.open(project.id).values
    assert values["city"].value == "Lorem ipsum"
    assert values["profile_summary"].value == "Lorem ipsum"  # one line in this CV
    assert len(values["experience"].value) == 2
    assert any(ch.isdigit() for ch in values["date"].value)


def test_only_placeholders_or_fillers(app: Container) -> None:
    project = app.projects.start("CV").project
    with pytest.raises(ValueError):
        app.projects.fill_blanks(project.id, "random")
