"""Smart suggestions (TF32): shown apart from the facts, and no suggestion reaches a
generated document unless the user accepts it."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldKind, FieldStatus
from offline_analyzer.services.suggestion_service import SuggestionService
from offline_analyzer.storage.sqlite.suggestion_repository import SqliteSuggestionRepository
from offline_analyzer.templates.output_checks import docx_text

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
BETTER = "Software engineer with three years of backend experience."


class _Reviewer:
    name = "fake-reviewer"

    def __init__(self, *suggestions: dict[str, Any]) -> None:
        self.suggestions = list(suggestions)
        self.prompts: list[str] = []

    def chat(self, messages: Any, **_: Any) -> str:
        self.prompts.append(messages[-1]["content"])
        return json.dumps({"suggestions": self.suggestions})


SAID = [
    {"kind": "wording", "key": "profile_summary", "note": "Say what you do.", "proposed": BETTER},
    {"kind": "dates", "key": "", "note": "The education year is after the date.", "proposed": ""},
    {"kind": "unclear", "key": "nope", "note": "A field that is not there.", "proposed": ""},
    {"kind": "wording", "key": "city", "note": "Spell it out.", "proposed": "Beirut, Lebanon"},
]


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def _approved(app: Container) -> str:
    project = app.projects.start("CV").project
    for item in app.projects.fields(project):
        value: object = (
            [{c: f"{c} 1" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else "i do computers"
            if item.key == "profile_summary"
            else f"{item.label} text"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    app.projects.lock(project.id, ["city"])
    app.projects.approve(project.id)
    return project.id


def _service(app: Container, *said: dict[str, Any]) -> SuggestionService:
    return SuggestionService(
        app.projects,
        SqliteSuggestionRepository(app.database),
        _Reviewer(*said),  # type: ignore[arg-type]
    )


def test_suggestions_are_kept_apart_and_checked(app: Container) -> None:
    project_id = _approved(app)
    service = _service(app, *SAID)

    made = service.suggest(project_id)

    assert [(s.kind, s.key) for s in made] == [
        ("wording", "profile_summary"),
        ("dates", ""),
        ("wording", "city"),
    ]  # the unknown field is dropped
    assert made[2].proposed is None  # city is locked: nothing proposed for it
    assert app.projects.open(project_id).values["profile_summary"].value == "i do computers"


def test_no_suggestion_reaches_the_document_unless_accepted(app: Container) -> None:
    project_id = _approved(app)
    service = _service(app, *SAID)
    service.suggest(project_id)

    first = app.projects.generate(project_id)
    assert BETTER not in docx_text(app.settings.paths.data / first.path)

    wording = next(s for s in service.pending(project_id) if s.key == "profile_summary")
    service.accept(wording.id)
    value = app.projects.open(project_id).values["profile_summary"]
    assert value.value == BETTER and value.status is FieldStatus.USER_ENTERED
    app.projects.approve(project_id)
    second = app.projects.generate(project_id)
    assert BETTER in docx_text(app.settings.paths.data / second.path)


def test_a_dismissed_suggestion_changes_nothing_and_is_gone(app: Container) -> None:
    project_id = _approved(app)
    service = _service(app, *SAID)
    service.suggest(project_id)
    wording = next(s for s in service.pending(project_id) if s.key == "profile_summary")

    service.dismiss(wording.id)

    assert app.projects.open(project_id).values["profile_summary"].value == "i do computers"
    assert wording.id not in [s.id for s in service.pending(project_id)]
    with pytest.raises(KeyError):
        service.accept(wording.id)


# --- in the window ---------------------------------------------------------------------

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
