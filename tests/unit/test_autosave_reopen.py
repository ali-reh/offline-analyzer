"""Autosave and reopen (TF19): everything is written as it happens, so stopping the
app mid-conversation loses at most the answer being streamed; and the app opens
again on the document and field the person was on."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.interfaces.gui.memory import Place, PlaceMemory
from offline_analyzer.services.fill_chat_service import FillChatService
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


class _Killed(Exception):
    """The process going away in the middle of an answer."""


class _DiesMidAnswer:
    """Proposes city = Tripoli, then streams three words of its answer and dies."""

    name = "dies"

    def chat(
        self, messages: Any, *, json_schema: Any = None, on_token: Any = None, **_: Any
    ) -> str:
        if json_schema:
            update = {"key": "city", "value": "Tripoli", "items": []}
            return json.dumps({"updates": [update], "approve": [], "style": ""})
        for word in ("Noted, ", "Tripoli ", "it "):
            on_token(word)
        raise _Killed

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def test_stopping_mid_answer_keeps_the_message_and_the_change(app: Container) -> None:
    project = app.projects.start("CV").project
    store = SqliteProjectRepository(app.database)
    chat = FillChatService(app.projects, store, _DiesMidAnswer())  # type: ignore[arg-type]

    with pytest.raises(_Killed):
        chat.ask(project.id, "I live in Tripoli", on_token=lambda _piece: None)

    # What a fresh start reads back from the database.
    reopened = build_container(app.settings).projects.open(project.id)
    assert reopened.values["city"].value == "Tripoli"
    said = store.messages(project.id)
    assert [(m.role, m.content) for m in said] == [
        ("user", "I live in Tripoli")
    ]  # only the answer lost


def test_the_place_is_kept_in_a_file(tmp_path: Path) -> None:
    path = tmp_path / "ui" / "last_place.json"
    PlaceMemory(path).remember(Place("p1", "city"))

    assert PlaceMemory(path).last() == Place("p1", "city")
    PlaceMemory(path).forget()
    assert PlaceMemory(path).last() is None


def test_a_damaged_place_file_means_starting_as_usual(tmp_path: Path) -> None:
    path = tmp_path / "last_place.json"
    path.write_text("{not json", encoding="utf-8")
    assert PlaceMemory(path).last() is None


# --- the window ---------------------------------------------------------------------

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _window(qtbot, services):  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.shell.window import MainWindow

    window = MainWindow(services)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    return window


@pytest.fixture
def services(tmp_path: Path, qapp):  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.demo_data import demo_services
    from offline_analyzer.interfaces.gui.theme.apply import apply_theme

    apply_theme(qapp)
    return replace(
        demo_services(seconds_per_stage=0.01), places=PlaceMemory(tmp_path / "place.json")
    )
