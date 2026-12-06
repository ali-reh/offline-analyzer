"""The reusable user profile (TF29): approved facts saved, offered to the next
project, never filled without the user accepting, editable and deletable from
Settings."""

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


def _approved_cv(app: Container) -> str:
    project = app.projects.start("CV").project
    for item in app.projects.fields(project):
        value: object = (
            [{c: f"{c} 1" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else ["Python"]
            if item.kind is FieldKind.LIST
            else f"{item.label} of Lina"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    app.projects.approve(project.id)
    return project.id


def test_only_confirmed_facts_are_saved(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.set_value(project.id, "email", "lina@example.org")
    app.projects.set_value(project.id, "city", "Beirut")
    app.projects.approve_values(project.id, ["email"])

    saved = app.user_profile.save_from_project(project.id)

    assert [e.key for e in saved] == ["email"]  # city was never confirmed


def test_an_approved_project_saves_its_facts_but_not_its_prose(app: Container) -> None:
    project_id = _approved_cv(app)
    fields = {f.key: f for f in app.projects.fields(app.projects.open(project_id))}

    saved = {e.key for e in app.user_profile.save_from_project(project_id)}

    assert {"full_name", "email", "phone", "city"} <= saved
    assert not {k for k in saved if fields[k].kind is FieldKind.PARAGRAPH}


def test_a_new_project_is_offered_the_details_and_nothing_is_filled_until_accepted(
    app: Container,
) -> None:
    app.user_profile.save_from_project(_approved_cv(app))
    other = app.projects.start("Classic CV").project

    offered = app.user_profile.suggestions(other.id)

    keys = [s.key for s in offered]
    assert {"full_name", "city", "email_address", "phone_number"} <= set(keys)
    assert app.projects.open(other.id).values.get("email_address") is None  # offered only

    used = app.user_profile.accept(other.id, ["email_address"])

    assert used == ["email_address"]
    value = app.projects.open(other.id).values["email_address"]
    assert value.value == "Email of Lina" and value.source_id is None and not value.approved


def test_details_are_edited_and_deleted(app: Container) -> None:
    app.user_profile.set("", "Full name", "Lina Haddad")
    app.user_profile.set("full_name", "Full name", "Lina H.")
    assert [(e.key, e.value) for e in app.user_profile.entries()] == [("full_name", "Lina H.")]

    with pytest.raises(ValueError):
        app.user_profile.set("x", "X", "")
    assert app.user_profile.delete("full_name") and app.user_profile.entries() == []
    app.user_profile.set("a", "A", "1")
    assert app.user_profile.clear() == 1


# --- in the window ---------------------------------------------------------------------

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _window(qapp, qtbot):  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.demo_data import demo_services
    from offline_analyzer.interfaces.gui.shell.window import MainWindow
    from offline_analyzer.interfaces.gui.theme.apply import apply_theme

    apply_theme(qapp)
    services = demo_services(seconds_per_stage=0.01)
    window = MainWindow(services)
    qtbot.addWidget(window)
    window.show()
    return window, services
