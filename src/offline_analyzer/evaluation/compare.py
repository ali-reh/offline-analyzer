"""Base models side by side on the evaluation set (trainplan.md Phase 9).

Comparing base models is the cheapest lever the plan has left after retrieval, the
prompts and the decode settings, and it often wins over training. But the score is
not the whole of "better": a 14B that answers two more questions and takes 90 s to
do it is not. So each model's run reports, beside its numbers, how long it took and
whether it fit on the GPU -- a model that spills onto the CPU is several times slower,
which is what an upgrade on a 12 GB card risks.

Each model is asked every question, failures again RETRIES times and judged by the
majority, as the gate does, so two models are compared on verdicts, not on one
lucky run each. Others are unloaded first, so a model is not squeezed by the one
before it still holding the card.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

from offline_analyzer.config.settings import Settings
from offline_analyzer.evaluation.gate import RETRIES, Verdict, settle
from offline_analyzer.evaluation.questions import Question
from offline_analyzer.evaluation.scoring import measure, percentile


@dataclass
class ModelRun:
    """One model over the whole set."""

    model: str
    metrics: dict[str, Any]
    verdicts: dict[str, Verdict]
    seconds: float
    #: How much of it sat on the GPU: "100% GPU", "61% GPU, the rest on the CPU", or
    #: "n/a" when there is no Ollama to ask.
    gpu: str = "n/a"
    latencies_ms: list[int] = field(default_factory=list)

    @property
    def passing(self) -> int:
        return sum(verdict.ok for verdict in self.verdicts.values())

    @property
    def p50_ms(self) -> int | None:
        return percentile(self.latencies_ms, 50)

    @property
    def p95_ms(self) -> int | None:
        return percentile(self.latencies_ms, 95)


def gpu_fit(size: int, size_vram: int) -> str:
    """How a loaded model sits, from Ollama's own sizes."""
    if size <= 0:
        return "n/a"
    share = round(100 * size_vram / size)
    return "100% GPU" if share >= 100 else f"{share}% GPU, the rest on the CPU"


def _get(url: str) -> dict[str, Any]:
    with urlopen(url, timeout=10) as reply:  # 127.0.0.1 only: the app's own Ollama
        return json.loads(reply.read())  # type: ignore[no-any-return]


def installed(ollama_url: str) -> set[str]:
    """The models this Ollama has, or none when it cannot be reached."""
    try:
        return {m["name"] for m in _get(f"{ollama_url.rstrip('/')}/api/tags")["models"]}
    except (URLError, OSError, KeyError, ValueError):
        return set()


def ollama_fit(ollama_url: str, model: str) -> str:
    try:
        loaded = _get(f"{ollama_url.rstrip('/')}/api/ps")["models"]
    except (URLError, OSError, KeyError, ValueError):
        return "n/a"
    for entry in loaded:
        if entry.get("name") == model or entry.get("model") == model:
            return gpu_fit(int(entry.get("size", 0)), int(entry.get("size_vram", 0)))
    return "n/a"


def unload_all(ollama_url: str) -> None:
    """Take every loaded model off the card, so the next one gets all of it."""
    base = ollama_url.rstrip("/")
    try:
        loaded = _get(f"{base}/api/ps")["models"]
    except (URLError, OSError, KeyError, ValueError):
        return
    for entry in loaded:
        body = json.dumps({"model": entry["name"], "keep_alive": 0}).encode()
        request = Request(f"{base}/api/generate", data=body, method="POST")
        request.add_header("Content-Type", "application/json")
        try:
            with urlopen(request, timeout=60):
                pass
        except (URLError, OSError):
            continue


def run_model(
    settings: Settings, model: str, questions: list[Question], *, retries: int = RETRIES
) -> ModelRun:
    """Ask every question on `model` -- the router, the rewrite and the answer -- and
    settle each one as the gate does."""
    from offline_analyzer.evaluation.runner import prepare, run, run_again

    chosen = settings.model_copy(deep=True)
    chosen.chat.model = model
    ollama = chosen.llm.backend == "ollama"
    if ollama:
        unload_all(chosen.llm.ollama_url)
    container = prepare(chosen, rebuild=False)
    top_k = chosen.chat.top_k
    started = time.monotonic()
    outcomes = run(container, questions, top_k)
    verdicts = settle(
        outcomes,
        lambda again: run_again(container, again, questions, top_k),
        retries=retries,
    )
    seconds = time.monotonic() - started
    ks = tuple(sorted({1, 3, top_k}))
    metrics = measure(outcomes, ks).as_dict(ks)
    gpu = ollama_fit(chosen.llm.ollama_url, model) if ollama else "n/a"
    container.database.close()
    return ModelRun(
        model=model,
        metrics=metrics,
        verdicts=verdicts,
        seconds=seconds,
        gpu=gpu,
        latencies_ms=[o.trace.latency_ms for o in outcomes if o.trace is not None],
    )


@dataclass
class Comparison:
    runs: list[ModelRun]
    #: For each model after the first: (id, why the first model failed it) for what
    #: only it gets right, and (id, why it failed) for what only the first does.
    gains: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    losses: dict[str, list[tuple[str, str]]] = field(default_factory=dict)


def compare(runs: list[ModelRun]) -> Comparison:
    """Each model against the first, question by question."""
    comparison = Comparison(runs=runs)
    base = runs[0]
    for other in runs[1:]:
        gains, losses = [], []
        for qid, verdict in other.verdicts.items():
            then = base.verdicts.get(qid)
            if then is None:
                continue
            if verdict.ok and not then.ok:
                gains.append((qid, then.why))
            elif then.ok and not verdict.ok:
                losses.append((qid, verdict.why))
        comparison.gains[other.model] = gains
        comparison.losses[other.model] = losses
    return comparison


def verdict_line(base: ModelRun, other: ModelRun) -> str:
    """What changing from `base` to `other` would mean, in score and in speed -- the
    plan's point that a higher score alone does not make a model better."""
    right = other.passing - base.passing
    line = f"{other.model} vs {base.model}: {right:+d} right ({other.passing} vs {base.passing})"
    if base.p50_ms and other.p50_ms:
        factor = other.p50_ms / base.p50_ms
        pace = "slower" if factor >= 1 else "faster"
        shown = factor if factor >= 1 else 1 / factor
        line += f", the median answer {shown:.1f}x {pace} ({other.p50_ms} ms vs {base.p50_ms} ms)"
    return line + f", {other.gpu}"


def print_comparison(comparison: Comparison) -> None:
    runs = comparison.runs
    width = max(22, *(len(run.model) for run in runs))
    print("\n" + "".ljust(24) + "".join(run.model.rjust(width) for run in runs))
    rows: list[tuple[str, list[str]]] = [
        ("questions right", [f"{r.passing}/{len(r.verdicts)}" for r in runs]),
        *[
            (key, [str(r.metrics.get(key, "-")) for r in runs])
            for key in runs[0].metrics
            if key not in ("latency_p50_ms", "latency_p95_ms")
        ],
        ("median answer", [f"{r.p50_ms} ms" for r in runs]),
        ("slowest 5%", [f"{r.p95_ms} ms" for r in runs]),
        ("whole run", [f"{r.seconds / 60:.1f} min" for r in runs]),
        ("on the GPU", [r.gpu for r in runs]),
    ]
    for name, values in rows:
        print(name.ljust(24) + "".join(value.rjust(width) for value in values))
    base = runs[0]
    for other in runs[1:]:
        print("\n" + verdict_line(base, other))
        for label, items in (
            (f"only {other.model} gets right", comparison.gains[other.model]),
            (f"only {base.model} gets right", comparison.losses[other.model]),
        ):
            if items:
                print(f"  {label}:")
                for qid, reason in items:
                    print(f"    {qid:28} {reason[:90]}")


def as_json(comparison: Comparison) -> dict[str, Any]:
    return {
        "models": [
            {
                "model": run.model,
                "passing": run.passing,
                "questions": len(run.verdicts),
                "metrics": run.metrics,
                "p50_ms": run.p50_ms,
                "p95_ms": run.p95_ms,
                "seconds": round(run.seconds, 1),
                "gpu": run.gpu,
                "verdicts": {
                    qid: {"ok": v.ok, "passes": v.passes, "runs": v.runs, "why": v.why}
                    for qid, v in run.verdicts.items()
                },
            }
            for run in comparison.runs
        ],
        "gains": comparison.gains,
        "losses": comparison.losses,
    }
