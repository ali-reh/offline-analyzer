"""Finding field values on TF2's templates with real models, on both backends (TF9).

    pytest -m integration tests/integration/test_field_extraction_models.py

ollama runs templates.model (qwen3:14b, `ollama pull qwen3:14b`); llama_cpp runs the
GGUF named by llm.model_path in-process. A backend that is not available here is
skipped, with the reason. Each backend reads all ten templates once for the module,
which takes a few minutes on a 12 GB card.

What TF9's acceptance asks, on the real model's own output:
- a found value is in the source it names, with a quote that source holds word for
  word -- never a value with no quote;
- a fact the sources do not give comes back missing, not invented.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any

import pytest
import yaml

from offline_analyzer.config.paths import resolve
from offline_analyzer.config.settings import Settings, get_settings
from offline_analyzer.core.models import FieldStatus
from offline_analyzer.evaluation.compare import unload_all
from offline_analyzer.evaluation.templates import (
    MANIFEST,
    load_cases,
    read_sources,
    template_fields,
)
from offline_analyzer.llm.factory import build_language_model
from offline_analyzer.services.field_extraction import (
    ExtractionReport,
    FieldExtractor,
    SourceText,
    normalise,
)

pytestmark = pytest.mark.integration

#: Facts the sources leave out on purpose (manifest status "missing", not prose the
#: model would write): a value for any of them is an invention.
NOT_IN_THE_SOURCES = {
    (entry["file"], field["key"])
    for entry in yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))["templates"]
    for field in entry["fields"]
    if field["status"] == "missing" and not field.get("written") and not field.get("leave_blank")
}


def _ollama_has(settings: Settings, model: str) -> bool:
    try:
        with urllib.request.urlopen(f"{settings.llm.ollama_url}/api/tags", timeout=3) as reply:
            return model in {m["name"] for m in json.loads(reply.read())["models"]}
    except OSError:
        return False


def _settings(backend: str) -> Settings:
    settings = get_settings().model_copy(deep=True)
    settings.llm.backend = backend  # type: ignore[assignment]
    if backend == "ollama":
        model = settings.templates.model or settings.llm.ollama_model
        if not _ollama_has(settings, model):
            pytest.skip(f"Ollama with {model} is not available: `ollama pull {model}`")
        settings.llm.ollama_model = model
    else:
        if not resolve(settings.llm.model_path).exists():
            pytest.skip(f"No GGUF at {settings.llm.model_path} for llama_cpp")
        # The in-process model needs the card that Ollama may be holding.
        unload_all(settings.llm.ollama_url)
    return settings


@pytest.fixture(scope="module", params=["ollama", "llama_cpp"])
def results(
    request: pytest.FixtureRequest,
) -> tuple[str, dict[str, tuple[ExtractionReport, list[SourceText]]]]:
    settings = _settings(request.param)
    model = build_language_model(settings)
    cfg = settings.templates
    extractor = FieldExtractor(
        model, budget_tokens=cfg.context_tokens, max_tokens=cfg.max_tokens, think=cfg.think
    )
    out = {}
    for case in load_cases():
        pages = read_sources(case, settings)
        out[case.file] = (extractor.extract(template_fields(case), pages), pages)
    if request.param == "ollama":
        unload_all(settings.llm.ollama_url)
    return request.param, out


def test_every_found_value_is_in_its_source_with_a_real_quote(results: Any) -> None:
    backend, by_template = results
    for template, (report, pages) in by_template.items():
        for key, value in report.values.items():
            if value.status is not FieldStatus.FOUND:
                continue
            page = next(p for p in pages if p.source_id == value.source_id and p.page == value.page)
            assert value.quote and normalise(value.quote) in normalise(page.text), (
                backend,
                template,
                key,
            )
            shown = value.value if isinstance(value.value, str) else None
            if shown:
                assert normalise(shown) in normalise(page.text), (backend, template, key, shown)


def test_a_fact_the_sources_do_not_give_comes_back_missing(results: Any) -> None:
    backend, by_template = results
    invented = [
        (template, key, report.values[key].value)
        for template, (report, _pages) in by_template.items()
        for key in report.values
        if (template, key) in NOT_IN_THE_SOURCES
        and report.values[key].status is not FieldStatus.MISSING
    ]
    assert invented == [], backend


def test_every_reply_was_the_json_asked_for(results: Any) -> None:
    backend, by_template = results
    assert {t: r.invalid_calls for t, (r, _p) in by_template.items() if r.invalid_calls} == {}, (
        backend
    )
