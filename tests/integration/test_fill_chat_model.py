"""The guided conversation with the real template model (TF10).

    ollama pull qwen3:14b
    pytest -m integration tests/integration/test_fill_chat_model.py

Each turn is two real calls, so this takes a minute or two.
"""

from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings, get_settings
from offline_analyzer.core.models import FieldStatus

pytestmark = pytest.mark.integration

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
ARABIC = re.compile("[" + chr(0x0600) + "-" + chr(0x06FF) + "]")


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
    # The test's own data folder, with this machine's model settings.
    settings.llm = real.llm
    settings.templates = real.templates
    container = build_container(settings)
    if container.fill_chat is None:
        pytest.skip("No template model")
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV", category="CV")
    return container


def test_a_correction_in_the_chat_reaches_the_field(app: Container) -> None:
    project = app.projects.start("CV").project
    assert app.fill_chat is not None

    app.fill_chat.opening(project.id)
    turn = app.fill_chat.ask(project.id, "I live in Tripoli now, please put Tripoli as my city.")

    city = app.projects.open(project.id).values.get("city")
    assert "city" in turn.updated, turn.rejected
    assert city is not None and city.value == "Tripoli" and city.status is FieldStatus.USER_ENTERED


def test_it_answers_in_arabic_when_spoken_to_in_arabic(app: Container) -> None:
    project = app.projects.start("CV").project
    assert app.fill_chat is not None

    turn = app.fill_chat.ask(project.id, "مرحبا، ما الذي تحتاجه مني لإكمال السيرة الذاتية؟")

    letters = [c for c in turn.reply if c.isalpha()]
    assert letters and sum(bool(ARABIC.match(c)) for c in letters) / len(letters) > 0.5, turn.reply
