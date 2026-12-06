"""The run as a person reads it -- the table of numbers, then what to look at -- and
as a program reads it: one record per question."""

from __future__ import annotations

from typing import Any

from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import ContextChunk
from offline_analyzer.evaluation.scoring import (
    Metrics,
    Outcome,
    percentile,
    ratio,
    went_wrong,
    why,
)


def print_table(metrics: Metrics, ks: tuple[int, ...], settings: Settings) -> None:
    rows = [
        ("top_k", str(settings.chat.top_k)),
        ("context_tokens", str(settings.chat.context_tokens)),
        ("min_similarity", str(settings.chat.min_similarity)),
        ("", ""),
        *[(f"retrieval hit@{k}", _pct(metrics.hits.get(k, 0), metrics.answerable)) for k in ks],
        ("citation: document", _pct(metrics.cited_document, metrics.answerable)),
        ("citation: page", _pct(metrics.cited_page, metrics.answerable)),
        ("key facts present", _pct(metrics.facts, metrics.answerable)),
        ("not-found rate", _pct(metrics.declined, metrics.unanswerable)),
        ("library answers: facts", _pct(metrics.library_facts, metrics.library)),
        ("", ""),
        *[(f"check: {name}", _pct(*counts)) for name, counts in metrics.checks.items()],
        ("latency p50 / p95", _latency(metrics)),
    ]
    width = max(len(name) for name, _ in rows)
    print(f"\n{'metric'.ljust(width)}  value")
    print(f"{'-' * width}  {'-' * 12}")
    for name, value in rows:
        print(f"{name.ljust(width)}  {value}" if name else "")


def print_misses(outcomes: list[Outcome]) -> None:
    """Every question that went wrong, and in which ways: the table says how much is
    broken, this says what to look at."""
    problems = [(o, why(o)) for o in outcomes if went_wrong(o)]
    if not problems:
        print("\nNothing missed.")
        return
    print(f"\n{len(problems)} to look at:")
    for outcome, reason in problems:
        print(f"  {outcome.question.id:28} {reason}")
        print(f"  {'':28} {' '.join(outcome.answer.split())[:96]}")


def as_record(outcome: Outcome) -> dict[str, Any]:
    """One question's run, whole: enough to tell which question flipped between two
    runs and why, which the totals cannot."""
    trace = outcome.trace
    return {
        "id": outcome.question.id,
        "question": outcome.question.question,
        "follows": outcome.question.follows,
        "library": outcome.question.library,
        "answer": outcome.answer,
        "ok": not went_wrong(outcome),
        "why": why(outcome) if went_wrong(outcome) else "",
        "hit_rank": outcome.hit_ranks[0] if outcome.hit_ranks else None,
        "cited_page": outcome.cited_page,
        "facts_present": outcome.has_facts,
        "declined": outcome.declined,
        "checks": {check.name: check.passed for check in outcome.checks},
        "route": trace.intent if trace else None,
        "answer_path": trace.answer_path if trace else None,
        "rewritten": trace.rewritten if trace else None,
        "entities": list(trace.entities) if trace else [],
        "retrieved": [_passage(chunk) for chunk in outcome.retrieved],
        "cited": [_passage(chunk) for chunk in outcome.cited],
        "latency_ms": trace.latency_ms if trace else None,
        "calls": [{"name": call.name, "ms": call.ms} for call in trace.calls] if trace else [],
    }


def _passage(chunk: ContextChunk) -> dict[str, Any]:
    return {"doc": chunk.title, "pages": [chunk.page_start, chunk.page_end]}


def _latency(metrics: Metrics) -> str:
    p50, p95 = percentile(metrics.latencies_ms, 50), percentile(metrics.latencies_ms, 95)
    return "n/a" if p50 is None else f"{p50} ms / {p95} ms"


def _pct(count: int, total: int) -> str:
    return f"{count}/{total}  {ratio(count, total) * 100:5.1f}%" if total else "n/a"
