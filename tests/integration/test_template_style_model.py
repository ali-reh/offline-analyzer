"""Changing a drafted template's look by chatting, on the real template model.

pytest -m integration tests/integration/test_template_style_model.py -s
"""

from __future__ import annotations

import json
import urllib.request

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings, get_settings

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Container:
    real = get_settings()
    model = real.templates.model or real.llm.ollama_model
    try:
        with urllib.request.urlopen(f"{real.llm.ollama_url}/api/tags", timeout=3) as reply:
            have = {m["name"] for m in json.loads(reply.read())["models"]}
    except OSError:
        have = set()
    if real.llm.backend != "ollama" or model not in have:
        pytest.skip(f"Ollama with {model} is not available")
    settings = Settings(
        app={"data_dir": tmp_path_factory.mktemp("data")},
        graph={"enabled": False},
        llm=real.llm.model_dump(),
        templates={**real.templates.model_dump(), "profile_with_model": False},
    )
    container = build_container(settings)
    if container.generator is None:
        pytest.skip("No template model")
    return container


def test_colour_font_column_and_chart_by_asking(app: Container) -> None:
    assert app.generator is not None
    draft = app.generator.draft("a CV template", "just make it")
    before = {t.key: list(t.columns) for s in draft.structure.sections for t in s.tables}  # type: ignore[union-attr]

    blue = app.generator.refine(draft, "make the headings dark red and use Arial")
    print("\nSTYLE:", blue.structure.style)  # type: ignore[union-attr]
    assert blue.structure is not None and blue.structure.style.font == "Arial"
    red = int(blue.structure.style.heading_color[1:3], 16)
    assert red > 2 * int(blue.structure.style.heading_color[3:5], 16), "headings not red"

    chart = app.generator.refine(blue, "add a bar chart of my skills by years of experience")
    labels = [t.label for s in chart.structure.sections for t in s.tables]  # type: ignore[union-attr]
    print("TABLES:", labels, "BEFORE:", before)
    assert any("chart" in label.casefold() for label in labels)
    assert chart.structure.style.font == "Arial"  # the look kept  # type: ignore[union-attr]
    assert chart.missing == [] and chart.extra == []
