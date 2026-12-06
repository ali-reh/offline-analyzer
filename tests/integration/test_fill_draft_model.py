"""The model fills a template's empty fields itself (asked "fill them"), on the real
template model.

    pytest -m integration tests/integration/test_fill_draft_model.py -s
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings, get_settings
from offline_analyzer.core.models import FieldStatus

pytestmark = pytest.mark.integration

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings) -> Container:
    real = get_settings()
    model = real.templates.model or real.llm.ollama_model
    try:
        with urllib.request.urlopen(f"{real.llm.ollama_url}/api/tags", timeout=3) as reply:
            have = {m["name"] for m in json.loads(reply.read())["models"]}
    except OSError:
        have = set()
    if real.llm.backend != "ollama" or model not in have:
        pytest.skip(f"Ollama with {model} is not available")
    settings.llm = real.llm
    settings.templates = real.templates.model_copy(update={"profile_with_model": False})
    container = build_container(settings)
    if container.fill_chat is None:
        pytest.skip("No template model")
    container.templates.add(TEMPLATES / "internship_report.docx", name="Internship report")
    return container


def test_fill_them_fills_every_field(app: Container) -> None:
    assert app.fill_chat is not None
    project = app.projects.start("Internship report").project
    app.projects.add_text(
        project.id,
        "I am Rana Aoun, student 20231187. I did my internship at Cedar Labs in Beirut "
        "from 1 July 2025 to 31 August 2025, in the software department, supervised by "
        "Karim Nassar (karim.nassar@cedarlabs.example). I built an invoice tool in Python.",
        name="My notes",
    )

    turn = app.fill_chat.ask(project.id, "fill them")

    values = app.projects.open(project.id).values
    fields = [f for f in app.projects.fields(app.projects.open(project.id)) if not f.leave_blank]
    empty = [f.key for f in fields if not (values.get(f.key) and values[f.key].value)]
    shown = {k: str(v.value)[:80] for k, v in values.items()}
    print("\n" + json.dumps(shown, ensure_ascii=True, indent=1) + "\nREPLY: " + turn.reply[:300])
    assert empty == [], empty
    assert "Rana Aoun" in str(values["student_name"].value)
    assert "Cedar Labs" in str(values["company_name"].value)
    assert all(v.status is FieldStatus.USER_ENTERED for v in values.values())
