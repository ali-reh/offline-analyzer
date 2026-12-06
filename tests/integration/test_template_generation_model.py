"""Generating templates with the real template model (TF34).

    ollama pull qwen3:14b
    pytest -m integration tests/integration/test_template_generation_model.py -s

Several long structured replies: a few minutes.
"""

from __future__ import annotations

import json
import urllib.request

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings, get_settings

pytestmark = pytest.mark.integration

FYP = "generate me a proposal template for an FYP project"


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
        templates={
            **real.templates.model_dump(),
            "profile_with_model": False,
            "check_pages": False,
        },
    )
    container = build_container(settings)
    if container.generator is None:
        pytest.skip("No template model")
    return container


def _say(draft) -> str:  # type: ignore[no-untyped-def]
    s = draft.structure
    parts = []
    for x in s.sections:
        keys = [f.key for f in x.fields] + [f"{t.key}(table x{t.rows})" for t in x.tables]
        parts.append(f"{x.heading}: {keys}")
    return (s.title + " | " + "; ".join(parts)).encode("ascii", "backslashreplace").decode()


def test_the_fyp_proposal_asks_drafts_and_refines(app: Container) -> None:
    assert app.generator is not None
    asked = app.generator.draft(FYP)
    print("\nQUESTIONS:", [q.question for q in asked.questions])
    assert asked.questions, "a short request asks first"

    draft = app.generator.draft(FYP, "just make it")
    print("DRAFT:", _say(draft))
    assert draft.missing == [] and draft.extra == [], (draft.missing, draft.extra)
    keys = set(draft.found)
    headings = " ".join(s.heading.casefold() for s in draft.structure.sections)  # type: ignore[union-attr]
    for word in ("abstract", "objective", "methodology", "timeline", "reference"):
        assert word in headings, word
    assert any("supervisor" in k for k in keys) and any("title" in k for k in keys)

    three = app.generator.refine(draft, "we are three students")
    print("THREE:", _say(three))
    assert three.missing == [] and three.extra == []

    before = {s.heading for s in three.structure.sections}  # type: ignore[union-attr]
    no_budget = app.generator.refine(three, "remove the budget")
    print("NO BUDGET:", _say(no_budget))
    after = {s.heading for s in no_budget.structure.sections}  # type: ignore[union-attr]
    assert not any("budget" in h.casefold() for h in after)
    assert {h for h in before if "budget" not in h.casefold()} <= after  # nothing else lost


@pytest.mark.parametrize(
    "request_text",
    [
        "a one-page CV with a profile, experience as a table, education and three skills",
        "a cover letter for a job application",
        "a business proposal for a website project with a budget table",
        "an internship report for an engineering student",
        "a simple service contract between a provider and a client",
        "meeting minutes with attendees and action items",
        "طلب إجازة سنوية لموظف",
    ],
)
def test_one_description_per_mode_builds_a_template_the_reader_agrees_with(
    app: Container, request_text: str
) -> None:
    assert app.generator is not None
    draft = app.generator.draft(request_text, "just make it")
    print("\n" + _say(draft))
    assert draft.missing == [] and draft.extra == [], (draft.missing, draft.extra)
    if "طلب" in request_text:
        assert draft.structure is not None and draft.structure.right_to_left
