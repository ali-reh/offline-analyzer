"""The evaluation set, end to end against the real model (Task 10).

Needs Ollama running with the configured chat model, and ingests seven documents the
first time:

    pytest -m integration tests/integration/test_eval_chat.py

Slow by nature. The scoring itself is tested without a model in
`tests/unit/test_eval_chat.py`; what this adds is proof that the script runs against
a real library and that the numbers it prints are not all zero.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

import pytest

from offline_analyzer.config.settings import get_settings

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "eval_chat.py"


def ollama_is_up() -> bool:
    settings = get_settings()
    if settings.llm.backend != "ollama":
        return False
    try:
        with urlopen(f"{settings.llm.ollama_url.rstrip('/')}/api/tags", timeout=1.0) as reply:
            return reply.status == 200
    except OSError:
        return False


@pytest.fixture(scope="module")
def metrics() -> dict[str, float]:
    if not ollama_is_up():
        pytest.skip("Ollama is not running with the configured chat model")
    finished = subprocess.run(
        [sys.executable, str(SCRIPT), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ROOT,
        timeout=1800,
    )
    if finished.returncode != 0:
        pytest.fail(f"eval_chat.py failed:\n{finished.stderr[-2000:]}")
    return json.loads(finished.stdout)


def test_one_command_prints_the_metrics(metrics: dict[str, float]) -> None:
    """Task 10's "done when": the script runs on the fixtures and reports all three
    numbers."""
    assert metrics["answerable"] >= 5
    assert metrics["unanswerable"] >= 3
    assert "citation_document" in metrics
    assert "not_found_rate" in metrics


def test_retrieval_finds_most_of_what_it_should(metrics: dict[str, float]) -> None:
    """A floor, not a target. It is here to catch a change that breaks retrieval
    outright -- a wrong index, a broken fold, an empty corpus -- not to freeze
    today's number, which would fail on every prompt edit."""
    hit_at_top = next(v for k, v in metrics.items() if k.startswith("hit@") and k != "hit@1")

    assert hit_at_top >= 0.7, f"the right document came back only {hit_at_top:.0%} of the time"


def test_answers_carry_the_facts_they_were_given(metrics: dict[str, float]) -> None:
    assert metrics["facts_present"] >= 0.7


def test_questions_with_no_answer_are_mostly_declined(metrics: dict[str, float]) -> None:
    """The half that catches invention. A model that answers everything confidently
    scores well on the others and zero here."""
    assert metrics["not_found_rate"] >= 0.5
