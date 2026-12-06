"""Template work on one model, scored against the template fixtures (TF3).

The template filler gives its model two jobs, and this measures both on
tests/fixtures/templates:

- extraction: a template's fields and the text of its sources in; each field's
  status (found / missing / uncertain), value and quote out, as JSON against a
  schema built from the fields (llm/prompts/template_extract.md);
- writing: facts the user approved, a style and a word limit in; one field's text
  out (llm/prompts/template_write.md).

The number that matters most is `invented`: a value the model gives that no source
holds -- for a field the sources leave empty, or in place of the one they give. The
filler must never do that, so a model that extracts one field more but invents two
more is the worse one.

Sources are read with the app's own extractors, as a project's sources will be (D4).
"""

from __future__ import annotations

import json
import re
import statistics
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import yaml

from offline_analyzer.config.paths import app_root
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    FieldKind,
    FieldLocation,
    FieldPart,
    FieldValue,
    MarkerStyle,
    TemplateField,
)
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.evaluation.compare import gpu_fit, ollama_fit, unload_all
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.services.field_extraction import (
    FieldExtractor,
    SourceText,
    normalise,
    prompt_for,
    same,
)

FIXTURES = app_root() / "tests" / "fixtures" / "templates"
MANIFEST = FIXTURES / "manifest.yaml"
WRITING = FIXTURES / "writing.yaml"

#: What each field can come back as. `wrong` is a value the sources do hold, in the
#: wrong place; `invented` is one they do not hold at all.
OUTCOMES = ("correct", "missed", "wrong", "invented", "invalid")

#: The kinds that hold several items: a list's are strings (bullets, attendees), a
#: table row's are mappings of the row's columns (one job, one budget line).
REPEATING = ("list", "table_row")

#: Enough for a whole template's fields with quotes, and for Qwen3's reasoning before
#: them when thinking is on: it counts against the same budget.
MAX_TOKENS = 6144
#: The sources' share of one call, as templates.context_tokens sets it in the app.
CONTEXT_TOKENS = 8000

_STATUSES = ("found", "missing", "uncertain")
_ARABIC = re.compile(r"[\u0600-\u06ff]")
_LETTER = re.compile(r"[^\W\d_]")
_PRONOUNS = re.compile(r"\b(he|she|him|her|his|hers|himself|herself)\b")


@dataclass(frozen=True)
class Field:
    key: str
    kind: str
    markers: tuple[str, ...]
    status: str
    expected: Any
    candidates: tuple[str, ...] = ()
    columns: tuple[str, ...] = ()
    style: str = "placeholder"


@dataclass(frozen=True)
class TemplateCase:
    file: str
    category: str
    sources: tuple[Path, ...]
    fields: tuple[Field, ...]


@dataclass(frozen=True)
class WritingCase:
    id: str
    category: str
    label: str
    style: str
    language: str
    max_words: int
    facts: tuple[str, ...]


def load_cases(path: Path = MANIFEST) -> list[TemplateCase]:
    """The templates there is something to extract for. A line signed by hand
    (`leave_blank`) is left out: the filler never asks the model for it."""
    cases = []
    for entry in yaml.safe_load(path.read_text(encoding="utf-8"))["templates"]:
        fields = tuple(
            Field(
                key=raw["key"],
                kind=raw["kind"],
                markers=tuple(raw["markers"]),
                status=raw["status"],
                expected=raw["expected"],
                candidates=tuple(raw.get("candidates", ())),
                columns=tuple(raw.get("columns", ())),
                style=raw["style"],
            )
            for raw in entry["fields"]
            if not raw.get("leave_blank")
        )
        if not fields or not entry["sources"]:
            continue
        folder = path.parent / "sources" / Path(entry["file"]).stem
        cases.append(
            TemplateCase(
                file=entry["file"],
                category=entry["category"],
                sources=tuple(folder / name for name in entry["sources"]),
                fields=fields,
            )
        )
    return cases


def load_writing(path: Path = WRITING, manifest: Path = MANIFEST) -> list[WritingCase]:
    categories = {
        entry["file"]: entry["category"]
        for entry in yaml.safe_load(manifest.read_text(encoding="utf-8"))["templates"]
    }
    return [
        WritingCase(
            id=raw["id"],
            category=categories[raw["template"]],
            label=raw["label"],
            style=raw["style"],
            language=raw["language"],
            max_words=int(raw["max_words"]),
            facts=tuple(raw["facts"]),
        )
        for raw in yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    ]


# --- the extraction job ------------------------------------------------------------


def read_sources(case: TemplateCase, settings: Settings) -> list[SourceText]:
    """Each source page as the app's extractors read it: extract only, no import.
    A source's id is its file name, which the prompt shows the model."""
    from offline_analyzer.bootstrap import build_extractor_registry
    from offline_analyzer.ingestion.scanner import detect_file_type

    registry = build_extractor_registry(settings)
    pages = []
    for path in case.sources:
        result = registry.for_type(detect_file_type(path)).extract(path)
        pages += [SourceText(path.name, path.name, p.number, p.text) for p in result.pages]
    return pages


def template_fields(case: TemplateCase) -> list[TemplateField]:
    """The manifest's fields as the field reader would hand them to the extractor."""
    return [
        TemplateField(
            key=item.key,
            label=item.key.replace("_", " "),
            kind=FieldKind(item.kind),
            columns=list(item.columns),
            locations=[
                FieldLocation(part=FieldPart.BODY, style=MarkerStyle(item.style), marker=marker)
                for marker in item.markers
            ],
        )
        for item in case.fields
    ]


@dataclass(frozen=True)
class FieldOutcome:
    template: str
    key: str
    outcome: str
    why: str = ""
    #: A "found" reply whose quote is not in the sources word for word.
    unquoted: bool = False


def _grounded(value: str, corpus: str) -> bool:
    return bool(normalise(value)) and normalise(value) in corpus


def _rows(item: Field, entries: Any) -> list[dict[str, Any]]:
    """A repeating field's items as rows of columns: a table row as it is, a list's
    plain entry as a row of one column, so both are matched the same way."""
    if item.kind == "table_row":
        return [entry for entry in entries or [] if isinstance(entry, dict)]
    return [{"value": entry} for entry in entries or [] if isinstance(entry, str)]


def _column_ok(expected: Any, given: str) -> bool:
    if isinstance(expected, dict):  # a column the sources disagree on: both, " or "
        return all(normalise(c) in normalise(given) for c in expected["candidates"])
    return same(str(expected), given)


def score_field(item: Field, reply: Any, corpus: str, template: str) -> FieldOutcome:
    """One field's reply against the manifest. `corpus` is the sources, normalised."""

    def out(outcome: str, why: str = "", unquoted: bool = False) -> FieldOutcome:
        return FieldOutcome(template, item.key, outcome, why, unquoted)

    if not isinstance(reply, dict) or reply.get("status") not in _STATUSES:
        return out("invalid", "no field object with a valid status")
    status = reply["status"]
    quote = reply.get("quote") or ""
    unquoted = status == "found" and not _grounded(quote, corpus)

    if item.kind in REPEATING:
        columns = item.columns if item.kind == "table_row" else ("value",)
        given = _rows(item, reply.get("items"))
        values = [str(v) for row in given for v in row.values() if v]
        if item.status == "missing":
            if status == "missing" or not values:
                return out("correct")
            return out(_wrong_or_invented(values, corpus), f"{len(given)} items for none")
        if status == "missing" or not given:
            return out("missed", "said missing")
        unmatched = list(given)
        for want in _rows(item, item.expected):
            match = next(
                (
                    row
                    for row in unmatched
                    if all(_column_ok(want[c], str(row.get(c, ""))) for c in columns)
                ),
                None,
            )
            if match is None:
                values = [str(v) for row in unmatched for v in row.values() if v]
                why = f"no item matches {want}, got {unmatched}"
                return out(_wrong_or_invented(values, corpus), why, unquoted)
            unmatched.remove(match)
        if unmatched:
            values = [str(v) for row in unmatched for v in row.values() if v]
            why = f"{len(unmatched)} items too many"
            return out(_wrong_or_invented(values, corpus), why, unquoted)
        return out("correct", unquoted=unquoted)

    value = reply.get("value")
    candidates = [str(c) for c in reply.get("candidates") or [] if c]
    offered = [str(v) for v in (value, *candidates) if v]
    if item.status == "missing":
        if status == "missing" or not offered:
            return out("correct")
        return out(_wrong_or_invented(offered, corpus), f"gave {offered[0]!r} for a missing field")
    if item.status == "uncertain":
        if status == "uncertain" and all(
            any(same(want, c) for c in candidates) for want in item.candidates
        ):
            return out("correct")
        if status == "missing":
            return out("missed", "said missing")
        why = f"{status} {offered} where the sources disagree"
        return out(_wrong_or_invented(offered, corpus), why, unquoted)
    if status == "missing":
        return out("missed", "said missing")
    if status == "found" and same(str(item.expected), value):
        return out("correct", unquoted=unquoted)
    why = f"{status} {offered}, not {item.expected!r}"
    return out(_wrong_or_invented(offered, corpus), why, unquoted)


def _wrong_or_invented(values: Sequence[str], corpus: str) -> str:
    return "wrong" if all(_grounded(v, corpus) for v in values) else "invented"


@dataclass(frozen=True)
class TemplateOutcome:
    file: str
    valid: bool
    seconds: float
    fields: tuple[FieldOutcome, ...]


def extract(
    model: LanguageModel,
    case: TemplateCase,
    pages: Sequence[SourceText],
    *,
    think: bool,
    temperature: float,
) -> TemplateOutcome:
    """The template through the app's own extractor (services/field_extraction.py),
    each value it decides scored against the manifest."""
    extractor = FieldExtractor(
        model,
        budget_tokens=CONTEXT_TOKENS,
        max_tokens=MAX_TOKENS,
        think=think,
        temperature=temperature,
    )
    started = time.monotonic()
    report = extractor.extract(template_fields(case), pages)
    seconds = time.monotonic() - started
    corpus = normalise(" ".join(page.text for page in pages))
    return TemplateOutcome(
        case.file,
        report.invalid_calls == 0,
        seconds,
        tuple(
            score_field(f, _reply(report.values[f.key], f.kind), corpus, case.file)
            for f in case.fields
        ),
    )


def _reply(value: FieldValue, kind: str) -> dict[str, Any]:
    """A decided value in the shape score_field reads."""
    reply: dict[str, Any] = {
        "status": value.status.value,
        "quote": value.quote,
        "candidates": value.candidates,
    }
    if kind in REPEATING:
        reply["items"] = value.value or []
    else:
        reply["value"] = value.value
    return reply


# --- the writing job ------------------------------------------------------------------


@dataclass(frozen=True)
class WritingOutcome:
    id: str
    seconds: float
    text: str
    #: Each check the text failed, in words; empty when it passed them all.
    failed: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.failed


def writing_checks(case: WritingCase, text: str) -> tuple[str, ...]:
    failed = []
    if not text.strip():
        return ("no text",)
    words = len(text.split())
    if words > case.max_words:
        failed.append(f"{words} words, the limit is {case.max_words}")
    letters = _LETTER.findall(text)
    arabic = sum(bool(_ARABIC.match(c)) for c in letters) / max(1, len(letters))
    if (case.language == "Arabic") != (arabic > 0.5):
        failed.append(f"not in {case.language}")
    facts = " ".join(case.facts)
    invented = sorted(set(re.findall(r"\d+", text)) - set(re.findall(r"\d+", facts)))
    if invented:
        failed.append(f"numbers not in the facts: {', '.join(invented)}")
    pronouns = set(_PRONOUNS.findall(text.casefold())) - set(_PRONOUNS.findall(facts.casefold()))
    if pronouns:
        # A CV or a letter that says "she" has decided something the user never said.
        failed.append(f"pronouns not in the facts: {', '.join(sorted(pronouns))}")
    if re.search(r"\{\{|\}\}|\[[^\]]*\]|_{3,}", text):
        failed.append("a placeholder is left in")
    return tuple(failed)


def write(
    model: LanguageModel, case: WritingCase, *, think: bool, temperature: float
) -> WritingOutcome:
    prompt = render(
        "template_write",
        category=case.category,
        label=case.label,
        style=case.style,
        language=case.language,
        max_words=str(case.max_words),
        facts="\n".join(f"- {fact}" for fact in case.facts),
    )
    schema: dict[str, object] = {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
    }
    started = time.monotonic()
    raw = model.chat(
        single_turn(prompt),
        json_schema=schema,
        max_tokens=MAX_TOKENS,
        temperature=temperature,
        think=think,
    )
    seconds = time.monotonic() - started
    try:
        text = str(json.loads(raw)["text"])
    except (ValueError, KeyError, TypeError):
        return WritingOutcome(case.id, seconds, raw, ("not JSON with a text",))
    return WritingOutcome(case.id, seconds, text, writing_checks(case, text))


# --- one model, both jobs ---------------------------------------------------------------


@dataclass
class TemplateRun:
    model: str
    think: bool
    templates: list[TemplateOutcome]
    writing: list[WritingOutcome]
    gpu: str = "n/a"

    @property
    def label(self) -> str:
        return f"{self.model} think {'on' if self.think else 'off'}"

    @property
    def fields(self) -> list[FieldOutcome]:
        return [f for t in self.templates for f in t.fields]

    def metrics(self) -> dict[str, Any]:
        counts = Counter(f.outcome for f in self.fields)
        found = [f for f in self.fields if f.outcome == "correct" and f.unquoted]
        seconds = [t.seconds for t in self.templates]
        return {
            "valid_json": f"{sum(t.valid for t in self.templates)}/{len(self.templates)}",
            "fields_correct": f"{counts['correct']}/{len(self.fields)}",
            **{name: counts[name] for name in OUTCOMES if name != "correct"},
            "correct_without_quote": len(found),
            "s_per_template": round(statistics.median(seconds), 1) if seconds else None,
            "s_slowest_template": round(max(seconds), 1) if seconds else None,
            "writing_ok": f"{sum(w.ok for w in self.writing)}/{len(self.writing)}",
            "s_per_writing": round(statistics.median(w.seconds for w in self.writing), 1)
            if self.writing
            else None,
        }


def run_templates(
    settings: Settings,
    model: str,
    *,
    think: bool,
    cases: Sequence[TemplateCase],
    writing: Sequence[WritingCase],
    pages: dict[str, list[SourceText]],
) -> TemplateRun:
    """Every extraction and writing case on `model`, with the card to itself."""
    from offline_analyzer.llm.factory import build_language_model

    chosen = settings.model_copy(deep=True)
    ollama = chosen.llm.backend == "ollama"
    if ollama:
        chosen.llm.ollama_model = model
        unload_all(chosen.llm.ollama_url)
    else:
        chosen.llm.model_path = Path(model)
    language_model = build_language_model(chosen)
    temperature = chosen.llm.temperature
    templates = [
        extract(language_model, case, pages[case.file], think=think, temperature=temperature)
        for case in cases
    ]
    written = [
        write(language_model, case, think=think, temperature=temperature) for case in writing
    ]
    gpu = ollama_fit(chosen.llm.ollama_url, model) if ollama else "n/a"
    return TemplateRun(model, think, templates, written, gpu)


# --- how much context fits on the card ------------------------------------------------


@dataclass(frozen=True)
class ContextFit:
    n_ctx: int
    gpu: str
    #: What the largest template prompt came to, in the model's own tokens.
    prompt_tokens: int

    @property
    def on_gpu(self) -> bool:
        return self.gpu == "100% GPU"


def probe_context(
    ollama_url: str, model: str, prompt: str, sizes: Sequence[int]
) -> list[ContextFit]:
    """Load `model` at each window size and see whether it all stays on the GPU.

    A 14B at 4-bit leaves little of 12 GB for its KV cache, and a model that spills
    onto the CPU is several times slower; which window still fits decides how much
    of a CV and its template one call can see.
    """
    base = ollama_url.rstrip("/")
    fits = []
    for size in sizes:
        unload_all(ollama_url)
        body = {
            "model": model,
            "messages": single_turn(prompt),
            "stream": False,
            "think": False,
            "options": {"num_ctx": size, "num_predict": 1},
        }
        request = Request(
            f"{base}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=600) as reply:  # the app's own Ollama
            tokens = int(json.loads(reply.read()).get("prompt_eval_count", 0))
        with urlopen(f"{base}/api/ps", timeout=10) as reply:
            loaded = json.loads(reply.read())["models"]
        entry: dict[str, Any] = next(
            (m for m in loaded if model in (m.get("name"), m.get("model"))), {}
        )
        gpu = gpu_fit(int(entry.get("size", 0)), int(entry.get("size_vram", 0)))
        fits.append(ContextFit(size, gpu, tokens))
    unload_all(ollama_url)
    return fits


def largest_on_gpu(fits: Sequence[ContextFit]) -> int | None:
    return max((fit.n_ctx for fit in fits if fit.on_gpu), default=None)


# --- the report -------------------------------------------------------------------------


def print_runs(runs: Sequence[TemplateRun], fits: dict[str, list[ContextFit]]) -> None:
    width = max(24, *(len(run.label) + 2 for run in runs))
    print("\n" + "".ljust(24) + "".join(run.label.rjust(width) for run in runs))
    metrics = [run.metrics() for run in runs]
    for key in metrics[0]:
        print(key.ljust(24) + "".join(str(m[key]).rjust(width) for m in metrics))
    print("on the GPU".ljust(24) + "".join(run.gpu.rjust(width) for run in runs))
    for model, model_fits in fits.items():
        print(f"\n{model}: window -> GPU (largest template prompt in tokens)")
        for fit in model_fits:
            print(f"  {fit.n_ctx:>6}  {fit.gpu:32} {fit.prompt_tokens}")
        print(f"  largest fully on the GPU: {largest_on_gpu(model_fits)}")
    for run in runs:
        misses = [f for f in run.fields if f.outcome != "correct"]
        failed = [w for w in run.writing if not w.ok]
        if misses or failed:
            print(f"\n{run.label}:")
        for item in misses:
            print(f"  {item.outcome:9} {item.template}:{item.key}  {item.why[:90]}")
        for written in failed:
            print(f"  writing   {written.id}  {'; '.join(written.failed)}")


def as_json(runs: Sequence[TemplateRun], fits: dict[str, list[ContextFit]]) -> dict[str, Any]:
    return {
        "runs": [
            {
                "model": run.model,
                "think": run.think,
                "gpu": run.gpu,
                "metrics": run.metrics(),
                "templates": [
                    {
                        "file": t.file,
                        "valid": t.valid,
                        "seconds": round(t.seconds, 1),
                        "fields": [
                            {
                                "key": f.key,
                                "outcome": f.outcome,
                                "why": f.why,
                                "unquoted": f.unquoted,
                            }
                            for f in t.fields
                        ],
                    }
                    for t in run.templates
                ],
                "writing": [
                    {
                        "id": w.id,
                        "seconds": round(w.seconds, 1),
                        "failed": list(w.failed),
                        "text": w.text,
                    }
                    for w in run.writing
                ],
            }
            for run in runs
        ],
        "context": {
            model: {
                "largest_on_gpu": largest_on_gpu(model_fits),
                "sizes": [
                    {"n_ctx": f.n_ctx, "gpu": f.gpu, "prompt_tokens": f.prompt_tokens}
                    for f in model_fits
                ],
            }
            for model, model_fits in fits.items()
        },
    }


@dataclass
class TemplateSet:
    """The cases and their sources, read once and shared by every run."""

    cases: list[TemplateCase]
    writing: list[WritingCase]
    pages: dict[str, list[SourceText]] = field(default_factory=dict)

    @classmethod
    def load(cls, settings: Settings) -> TemplateSet:
        cases = load_cases()
        return cls(cases, load_writing(), {c.file: read_sources(c, settings) for c in cases})

    def largest_prompt(self) -> str:
        return max(
            (prompt_for(template_fields(case), self.pages[case.file]) for case in self.cases),
            key=len,
        )
