"""The guide reads each reply with the real template model: "antonine" for a
university becomes "Antonine University", a sentence becomes its value, and "skip
that" / "what does that mean?" / "change ..." are understood.

    pytest -m integration tests/integration/test_fill_guide_model.py -s
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings, get_settings

pytestmark = pytest.mark.integration

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture
def app(settings: Settings, tmp_path: Path) -> Container:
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
    if not container.fill_guide.reads_with_model:
        pytest.skip("No template model")
    container.templates.add(TEMPLATES / "internship_report.docx", name="Internship report")
    container.templates.add(_project_form(tmp_path), name="FYP proposal", category="Proposal")
    return container


def _project_form(folder: Path) -> Path:
    from docx import Document

    document = Document()
    document.add_paragraph("Project title: {{project_title}}")
    document.add_paragraph("University: {{university}}")
    document.add_paragraph("Supervisor: {{supervisor}}")
    path = folder / "fyp.docx"
    document.save(str(path))
    return path


@pytest.mark.parametrize(
    ("template", "key", "reply", "intent", "check"),
    [
        ("FYP proposal", "university", "Antonine", "answer", "Antonine University"),
        ("FYP proposal", "university", "i study at aub", "answer", "American University of Beirut"),
        ("FYP proposal", "project_title", "calculator", "answer", "Calculator"),
        ("Internship report", "company_name", "i did it at cedar labs", "answer", "Cedar Labs"),
        ("Internship report", "student_name", "rana aoun", "answer", "Rana Aoun"),
        ("Internship report", "start_date", "1st of july 2025", "answer", "1 July 2025"),
        ("Internship report", "department", "i'd rather leave this for later", "skip", ""),
        ("Internship report", "department", "what do they mean by department?", "help", ""),
    ],
)
def test_a_reply_is_read_into_what_the_document_needs(
    app: Container, template: str, key: str, reply: str, intent: str, check: str
) -> None:
    project = app.projects.start(template).project

    reading = app.fill_guide.read(project.id, key, reply)

    print(f"\n{reply!r} -> {reading}")
    assert reading.intent == intent
    if check:
        assert check.casefold() in str(reading.value).casefold()


def test_changing_another_field_is_understood(app: Container) -> None:
    project = app.projects.start("Internship report").project

    reading = app.fill_guide.read(
        project.id, "department", "oh and the supervisor's email is k.nassar@cedarlabs.example"
    )

    print(f"\n-> {reading}")
    assert (reading.intent, reading.key) == ("change", "supervisor_email")
    assert reading.value == "k.nassar@cedarlabs.example"
