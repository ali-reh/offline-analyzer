"""Targeted revisions with the real template model (TF25).

ollama pull qwen3:14b
pytest -m integration tests/integration/test_revision_model.py
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings, get_settings
from offline_analyzer.core.models import FieldKind

pytestmark = pytest.mark.integration

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
PROFILE = "i like computers and i did some projects at uni and i want a job in software"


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
    settings.templates = real.templates.model_copy(
        update={"profile_with_model": False, "check_pages": False}
    )
    container = build_container(settings)
    if container.revisions is None:
        pytest.skip("No template model")
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def test_a_more_formal_profile_changes_only_the_profile(app: Container) -> None:
    project = app.projects.start("CV").project
    values = {
        "full_name": "Lina Haddad",
        "email": "lina@example.org",
        "phone": "01 234 567",
        "city": "Beirut",
        "profile_summary": PROFILE,
        "experience": [{"job_title": "Intern", "company": "Cedar Labs", "job_years": "2025"}],
        "education": [{"degree": "BSc Computer Science", "institution": "LU", "year": "2026"}],
        "skills": "Python, SQL",
        "date": "3 November 2026",
    }
    fields = {f.key: f for f in app.projects.fields(project)}
    for key, value in values.items():
        if key in fields and not fields[key].leave_blank:
            app.projects.set_value(project.id, key, value)
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    assert app.revisions is not None

    revision = app.revisions.revise(
        project.id, "Make my profile summary more formal. Keep everything else unchanged."
    )

    print("\n" + json.dumps(revision.__dict__, default=str)[:600])
    assert revision.changed == ["profile_summary"], revision
    first, second = app.projects.versions(project.id)[-2:]
    for key in first.values.keys() - {"profile_summary"}:
        assert first.values[key].model_dump() == second.values[key].model_dump(), key
    new = str(second.values["profile_summary"].value)
    assert new != PROFILE and "software" in new.lower()
    assert all(fields[k].kind is not FieldKind.TABLE_ROW for k in revision.changed)
