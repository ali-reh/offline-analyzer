"""Locked fields (TF24): sent to the model read-only, and whatever it returns for them
is refused and logged, so a locked value stays byte for byte as it was."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.services.fill_chat_service import FillChatService
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository
from tests.fakes import FakeChatModel

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def _row(app: Container, project_id: str, key: str) -> tuple[Any, ...]:
    """The field's stored row, as bytes would compare."""
    row = app.database.connection.execute(
        "SELECT * FROM project_fields WHERE project_id = ? AND key = ?", (project_id, key)
    ).fetchone()
    return tuple(row)


def test_a_model_told_to_change_a_locked_field_leaves_it_byte_identical(
    app: Container, caplog: pytest.LogCaptureFixture
) -> None:
    project = app.projects.start("CV").project
    app.projects.set_value(project.id, "city", "Beirut")
    app.projects.lock(project.id, ["city"])
    before = _row(app, project.id, "city")
    proposal = {"updates": [{"key": "city", "value": "Tripoli", "items": []}], "approve": []}
    model = FakeChatModel("Done.", structured_reply=json.dumps({**proposal, "style": ""}))
    chat = FillChatService(app.projects, SqliteProjectRepository(app.database), model)

    with caplog.at_level(logging.WARNING):
        turn = chat.ask(project.id, "Change my city to Tripoli")

    assert _row(app, project.id, "city") == before
    assert turn.updated == [] and turn.rejected == ["city is locked"]
    assert "locked field city rejected" in caplog.text
    # It went to the model marked read-only.
    sent = model.structured[-1][0]["content"] + model.conversations[-1][0]["content"]
    assert "(locked: read-only, never change it)" in sent


def test_extraction_and_typing_leave_a_locked_field_alone(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.set_value(project.id, "city", "Beirut")
    app.projects.lock(project.id, ["city"])

    with pytest.raises(PermissionError, match="city is locked"):
        app.projects.set_value(project.id, "city", "Tripoli")
    assert app.projects.open(project.id).values["city"].value == "Beirut"


def test_lock_and_unlock(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.set_value(project.id, "city", "Beirut")
    app.projects.approve_values(project.id, ["city"])

    assert app.projects.lock(project.id, ["email"]) == []  # nothing to lock: no value
    assert app.projects.lock_approved(project.id) == ["city"]
    assert app.projects.lock(project.id, ["city"]) == []  # already locked
    assert app.projects.lock(project.id, ["city"], locked=False) == ["city"]
    app.projects.set_value(project.id, "city", "Tripoli")
    with pytest.raises(KeyError):
        app.projects.lock(project.id, ["nope"])


def test_lock_from_the_terminal(app: Container, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from offline_analyzer.interfaces.cli.main import app as cli

    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: app.settings)
    monkeypatch.setattr("offline_analyzer.bootstrap._language_model", lambda _settings: None)
    project = app.projects.start("CV", name="Mine").project
    app.projects.set_value(project.id, "city", "Beirut")
    typed = "/lock city\n/set city=Tripoli\n/unlock city\n/quit\n"

    shown = (
        CliRunner()
        .invoke(
            cli, ["templates", "fill", "--project", "Mine"], input=typed, env={"COLUMNS": "200"}
        )
        .output
    )

    assert "Locked: city." in shown and "city is locked" in shown and "Unlocked: city." in shown


# --- in the window ----------------------------------------------------------------------

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
