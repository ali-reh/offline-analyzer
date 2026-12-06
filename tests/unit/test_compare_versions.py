"""Comparing versions (TF26): by field and by paragraph, with what was added,
removed and changed marked; Arabic stays right to left; restoring from the
comparison makes a new version (TF20)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldKind
from offline_analyzer.services.version_compare import compare_paragraphs, words

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


def test_words_mark_what_went_and_what_came() -> None:
    runs = words("I like computers a lot", "I enjoy computers a lot")
    assert [(r.text, r.state) for r in runs] == [
        ("I", "same"),
        ("like", "removed"),
        ("enjoy", "added"),
        ("computers a lot", "same"),
    ]


def test_paragraphs_added_removed_and_changed() -> None:
    older = "Title\nKept line\nOld line one\nGone line"
    newer = "Title\nKept line\nNew line one\nBrand new"

    diffs = compare_paragraphs(older, newer)

    assert [d.state for d in diffs] == ["same", "same", "changed", "changed"]
    assert diffs[2].words and diffs[2].before == "Old line one"
    assert [d.state for d in compare_paragraphs("A", "A\nB")] == ["same", "added"]
    assert [d.state for d in compare_paragraphs("A\nB", "A")] == ["same", "removed"]


def test_arabic_is_compared_as_written() -> None:
    old, new = "المدينة بيروت", "المدينة طرابلس"
    runs = words(old, new)
    assert [r.state for r in runs] == ["same", "removed", "added"]
    assert "".join(r.text for r in runs if r.state != "added").replace(" ", "") == old.replace(
        " ", ""
    )


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    container.templates.add(TEMPLATES / "arabic_cv.docx", name="Arabic CV")
    return container


def _two_versions(app: Container, template: str, change: tuple[str, str]) -> str:
    project = app.projects.start(template).project
    for item in app.projects.fields(project):
        if item.leave_blank:
            continue
        value: object = (
            ["Python"]
            if item.kind is FieldKind.LIST
            else [{c: f"{c} 1" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else f"{item.label} 1"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    app.projects.set_value(project.id, *change)
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    return project.id


def test_two_versions_compared_by_field_and_paragraph(app: Container) -> None:
    project_id = _two_versions(app, "CV", ("city", "Tripoli"))

    comparison = app.projects.compare(project_id, 1)

    assert comparison.newer.number == 2
    assert [(f.key, f.state, f.after) for f in comparison.changed_fields] == [
        ("city", "changed", "Tripoli")
    ]
    changed = [p for p in comparison.paragraphs if p.state == "changed"]
    assert changed and any(r.text == "Tripoli" and r.state == "added" for r in changed[0].words)


def test_an_arabic_cv_compares(app: Container) -> None:
    fields = app.projects.fields(app.projects.start("Arabic CV").project)
    city = next(f for f in fields if f.label == "المدينة")
    project_id = _two_versions(app, "Arabic CV", (city.key, "طرابلس"))

    comparison = app.projects.compare(project_id, 1)

    assert [f.key for f in comparison.changed_fields] == [city.key]


# --- the window -------------------------------------------------------------------------

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_compare_from_the_terminal(app: Container, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from offline_analyzer.interfaces.cli.main import app as cli

    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: app.settings)
    project_id = _two_versions(app, "CV", ("city", "Tripoli"))

    result = CliRunner().invoke(
        cli, ["templates", "versions", project_id[:8], "--compare", "1"], env={"COLUMNS": "200"}
    )

    assert result.exit_code == 0, result.output
    assert "Draft 1 -> Draft 2" in result.output and "-> Tripoli" in result.output
