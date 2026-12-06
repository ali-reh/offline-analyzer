"""Version history and restore (TF20): every generation is a version with a name the
user can change; restoring makes a new version, nothing is deleted, and a restore is
undone the same way."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldKind, ProjectStatus

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def _generated(app: Container, city: str = "Beirut") -> str:
    """A project with every field set, approved and generated once."""
    project = app.projects.start("CV").project
    for item in app.projects.fields(project):
        if item.leave_blank:
            continue
        value: object = (
            ["Python"]
            if item.kind is FieldKind.LIST
            else [{c: "x" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else f"{item.key} value"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    app.projects.set_value(project.id, "city", city)
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    return project.id


def _second(app: Container, project_id: str) -> None:
    app.projects.set_value(project_id, "city", "Tripoli")
    app.projects.set_value(project_id, "phone", "01 234 567")
    app.projects.approve(project_id)
    app.projects.generate(project_id)


def _sha(app: Container, relative: Path) -> str:
    return hashlib.sha256((app.settings.paths.data / relative).read_bytes()).hexdigest()


def test_the_history_says_how_many_fields_each_version_changed(app: Container) -> None:
    project_id = _generated(app)
    _second(app, project_id)

    history = app.projects.history(project_id)

    assert [e.version.name for e in history] == ["Draft 1", "Draft 2"]
    assert len(history[0].changed) == len(history[0].version.values)
    assert history[1].changed == ["city", "phone"]


def test_a_version_is_renamed(app: Container) -> None:
    project_id = _generated(app)

    app.projects.rename_version(project_id, 1, "  Sent to   HR ")

    assert app.projects.versions(project_id)[0].name == "Sent to HR"
    with pytest.raises(ValueError, match="needs a name"):
        app.projects.rename_version(project_id, 1, " ")
    with pytest.raises(ValueError, match="no version 9"):
        app.projects.rename_version(project_id, 9, "x")


def test_restoring_makes_a_new_version_and_brings_the_values_back(app: Container) -> None:
    project_id = _generated(app)
    _second(app, project_id)
    first = app.projects.versions(project_id)[0]

    restored = app.projects.restore(project_id, 1)

    versions = app.projects.versions(project_id)
    assert [v.number for v in versions] == [1, 2, 3]  # nothing deleted
    assert restored.name == "Restored from Draft 1" and restored.restored_from == 1
    assert _sha(app, restored.path) == _sha(app, first.path)
    project = app.projects.open(project_id)
    assert project.values["city"].value == "Beirut" and project.status is ProjectStatus.APPROVED
    assert app.projects.history(project_id)[2].changed == ["city", "phone"]


def test_a_restore_is_undone_by_restoring_what_was_latest(app: Container) -> None:
    project_id = _generated(app)
    _second(app, project_id)
    app.projects.restore(project_id, 1)

    undone = app.projects.undo_restore(project_id)

    assert undone.restored_from == 2 and len(app.projects.versions(project_id)) == 4
    assert app.projects.open(project_id).values["city"].value == "Tripoli"


def test_undo_with_no_restore_says_so(app: Container) -> None:
    project_id = _generated(app)
    with pytest.raises(ValueError, match="not a restore"):
        app.projects.undo_restore(project_id)


def test_versions_from_the_terminal(app: Container, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from offline_analyzer.interfaces.cli.main import app as cli

    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: app.settings)
    project_id = _generated(app)
    _second(app, project_id)
    runner = CliRunner()

    def run(*args: str) -> str:
        result = runner.invoke(
            cli, ["templates", "versions", project_id[:8], *args], env={"COLUMNS": "200"}
        )
        assert result.exit_code == 0, result.output
        return result.output

    assert "Draft 2" in run() and "2 fields" in run()
    assert "Version 2 is now Final" in run("--rename", "2", "Final")
    assert "Restored from Draft 1 is version 3" in run("--restore", "1")
    assert "Undone: Restored from Final is version 4" in run("--undo")
