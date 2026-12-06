"""Every deletable thing has a delete: a template, a filled document, a source given
to it, a saved version. Each asks first; No deletes nothing; Yes deletes only that,
with its files in the data folder -- never the person's own files."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import ProjectNotFoundError, TemplateNotFoundError
from offline_analyzer.core.models import FieldKind

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    container.templates.add(TEMPLATES / "cover_letter.docx", name="Letter")
    return container


def _fill_all(projects, project_id: str) -> None:  # type: ignore[no-untyped-def]
    for item in projects.fields(projects.open(project_id)):
        if item.leave_blank:
            continue
        value: object = (
            [{c: "x" for c in item.columns}] if item.kind is FieldKind.TABLE_ROW else "Lina"
        )
        projects.set_value(project_id, item.key, value)


def _generated(app: Container, template: str = "CV") -> str:
    project = app.projects.start(template).project
    _fill_all(app.projects, project.id)
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    return project.id


def test_a_document_is_deleted_with_its_files(app: Container) -> None:
    project_id = _generated(app)
    folder = app.settings.paths.data / "projects" / project_id
    assert folder.exists()

    app.projects.delete(project_id)

    assert not folder.exists()
    with pytest.raises(ProjectNotFoundError):
        app.projects.open(project_id)
    assert app.templates.find("CV")  # the template stays


def test_a_version_is_deleted_and_the_rest_stays(app: Container) -> None:
    project_id = _generated(app)
    app.projects.approve(project_id)
    app.projects.generate(project_id)
    first = app.projects.versions(project_id)[0]

    app.projects.delete_version(project_id, 1)

    assert [v.number for v in app.projects.versions(project_id)] == [2]
    assert not (app.settings.paths.data / first.path).exists()
    assert app.projects.open(project_id).values  # the document and values stay


def test_a_template_is_deleted_with_its_documents_and_not_the_others(app: Container) -> None:
    cv_project = _generated(app, "CV")
    letter_project = _generated(app, "Letter")
    template_id = app.templates.find("CV").id

    gone = app.projects.delete_template("CV")

    assert gone == 1
    with pytest.raises(TemplateNotFoundError):
        app.templates.find("CV")
    with pytest.raises(ProjectNotFoundError):
        app.projects.open(cv_project)
    assert not (app.settings.paths.data / "templates" / template_id).exists()
    assert app.projects.open(letter_project)  # another template's document stays
    assert (TEMPLATES / "cv_modern.docx").exists()  # the file it came from is untouched


# --- in the window ---------------------------------------------------------------------

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def window(qapp, qtbot, monkeypatch):  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.demo_data import demo_services
    from offline_analyzer.interfaces.gui.shell.window import MainWindow
    from offline_analyzer.interfaces.gui.theme.apply import apply_theme
    from offline_analyzer.interfaces.gui.widgets import Toast

    apply_theme(qapp)
    monkeypatch.setattr(Toast, "show_in", classmethod(lambda cls, *_a, **_k: None))
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.resize(1440, 900)
    shell.show()
    return shell


def _pick(screen, name: str) -> None:  # type: ignore[no-untyped-def]
    screen.table.select_row([r.template.name for r in screen._rows].index(name))
