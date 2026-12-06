"""Template profiles from the real template model (TF18): every TF2 template is
understood without the user explaining it.

    ollama pull qwen3:14b
    pytest -m integration tests/integration/test_template_profile_model.py

One call per template, so this takes a few minutes.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import _language_model, _with_model
from offline_analyzer.config.settings import get_settings
from offline_analyzer.services.template_profile import TemplateProfiler
from offline_analyzer.templates.docx_fields import DocxFieldReader, field_headings, template_text

pytestmark = pytest.mark.integration

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture(scope="module")
def profiler() -> TemplateProfiler:
    real = get_settings()
    model = real.templates.model or real.llm.ollama_model
    try:
        with urllib.request.urlopen(f"{real.llm.ollama_url}/api/tags", timeout=3) as reply:
            have = {m["name"] for m in json.loads(reply.read())["models"]}
    except OSError:
        have = set()
    if real.llm.backend != "ollama" or model not in have:
        pytest.skip(f"Ollama with {model} is not available")
    language_model = _language_model(_with_model(real, model))
    if language_model is None:
        pytest.skip("No template model")
    return TemplateProfiler(language_model, max_tokens=real.templates.max_tokens)


@pytest.mark.parametrize("path", sorted(TEMPLATES.glob("*.docx")), ids=lambda p: p.stem)
def test_every_template_is_understood_without_explaining_it(
    profiler: TemplateProfiler, path: Path
) -> None:
    fields = DocxFieldReader().read(path)
    profile, labelled = profiler.profile(fields, template_text(path), field_headings(path, fields))

    assert profile.made_by == "model", "the model's reply was not usable"
    assert profile.document_type and profile.sections
    assert {f.key for f in labelled} == {f.key for f in fields}
    # A readable label for every field: not the bare key.
    # A one-word key (Arabic "city") is already readable as it is.
    assert all(f.label and (f.label != f.key or "_" not in f.key) for f in labelled)
    said = "; ".join(f"{f.key}={f.label}{'' if f.required else ' (optional)'}" for f in labelled)
    line = f"{path.stem}: {profile.document_type} | {said}"
    # Escaped: the Windows console cannot print Arabic.
    print(line.encode("ascii", "backslashreplace").decode())
