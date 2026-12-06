"""The regression gate (trainplan.md Phase 5): a baseline of which questions pass, and
a run that fails when one that passed no longer does.

The totals cannot gate anything. One flipped answer in 81 moves facts_present a point
and a half, and a fix that rescues two questions while breaking a third raises the
number it should fail on. The gate is per question: it names the one that broke.

It has to live with a model that does not answer the same way twice. A question that
fails is asked RETRIES more times and judged by the majority, and the baseline is
judged the same way, so neither side is decided by one unlucky or lucky run. What is
still left is a real change, or a question too unsteady to gate on -- which its
`passes` / `runs` in the baseline says.

Kept out of pytest, as the plan says: it needs the GPU, takes minutes, and is not
deterministic. `make eval-baseline` saves the baseline; `make eval-gate` checks.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from offline_analyzer.evaluation.questions import FIXTURES, QUESTIONS, Question
from offline_analyzer.evaluation.scoring import Outcome, went_wrong, why

BASELINE = FIXTURES / "baseline.json"
#: How many more times a failing question is asked before its verdict stands.
RETRIES = 2


@dataclass(frozen=True, slots=True)
class Verdict:
    """One question's result over however many times it was asked."""

    id: str
    question: str
    passes: int
    runs: int
    #: Why it went wrong, from the first run that did.
    why: str = ""

    @property
    def ok(self) -> bool:
        """Passed in most of its runs: 2 of 3, or 1 of 1."""
        return self.passes * 2 > self.runs


def settle(
    outcomes: Sequence[Outcome],
    ask_again: Callable[[list[Question]], list[Outcome]],
    *,
    retry: Callable[[Outcome], bool] | None = None,
    retries: int = RETRIES,
) -> dict[str, Verdict]:
    """Each question's verdict, by id.

    The questions `retry` picks -- every one that went wrong, unless told otherwise --
    are asked `retries` more times through `ask_again`, and judged by the majority.
    """
    pick = retry or went_wrong
    verdicts = {o.question.id: _first(o) for o in outcomes}
    again = [o.question for o in outcomes if pick(o)]
    for _ in range(retries if again else 0):
        for outcome in ask_again(again):
            verdict = verdicts[outcome.question.id]
            good = not went_wrong(outcome)
            verdicts[verdict.id] = replace(
                verdict,
                passes=verdict.passes + int(good),
                runs=verdict.runs + 1,
                why=verdict.why or ("" if good else why(outcome)),
            )
    return verdicts


def _first(outcome: Outcome) -> Verdict:
    good = not went_wrong(outcome)
    return Verdict(
        id=outcome.question.id,
        question=outcome.question.question,
        passes=int(good),
        runs=1,
        why="" if good else why(outcome),
    )


def questions_digest(path: Path = QUESTIONS) -> str:
    """Which version of the set a baseline was taken on, as a hash of its file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def save_baseline(
    verdicts: dict[str, Verdict],
    *,
    setup: dict[str, Any],
    metrics: dict[str, Any],
    path: Path = BASELINE,
) -> None:
    """Write the baseline: each question's verdict, and what it was measured on."""
    document = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "questions_digest": questions_digest(),
        "setup": setup,
        "metrics": metrics,
        "questions": {
            verdict.id: {
                "question": verdict.question,
                "ok": verdict.ok,
                "passes": verdict.passes,
                "runs": verdict.runs,
                "why": verdict.why,
            }
            for verdict in verdicts.values()
        },
    }
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_baseline(path: Path = BASELINE) -> dict[str, Any]:
    if not path.is_file():
        raise SystemExit(
            f"No baseline at {path}. Save one first: python scripts/eval_chat.py --save-baseline"
        )
    return json.loads(path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


@dataclass
class GateResult:
    """What changed since the baseline. Only `regressions` fails the gate."""

    #: (id, why, "passes/runs") for each question that passed then and fails now.
    regressions: list[tuple[str, str, str]] = field(default_factory=list)
    fixed: list[str] = field(default_factory=list)
    still_failing: list[str] = field(default_factory=list)
    #: Not in the baseline, or asked differently since: no verdict to compare with.
    new: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    #: Model or settings that differ from the baseline's, which makes it an unfair
    #: comparison: said, not failed on.
    setup_changes: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.regressions


def compare(
    baseline: dict[str, Any], verdicts: dict[str, Verdict], *, setup: dict[str, Any]
) -> GateResult:
    result = GateResult()
    before: dict[str, Any] = baseline.get("questions", {})
    for verdict in verdicts.values():
        then = before.get(verdict.id)
        if then is None or then.get("question") != verdict.question:
            result.new.append(verdict.id)
        elif then["ok"] and not verdict.ok:
            result.regressions.append((verdict.id, verdict.why, f"{verdict.passes}/{verdict.runs}"))
        elif not then["ok"] and verdict.ok:
            result.fixed.append(verdict.id)
        elif not verdict.ok:
            result.still_failing.append(verdict.id)
    result.removed = [qid for qid in before if qid not in verdicts]
    for key, value in setup.items():
        then_value = baseline.get("setup", {}).get(key)
        if then_value != value:
            result.setup_changes.append(f"{key}: {then_value!r} then, {value!r} now")
    return result


def print_gate(result: GateResult) -> None:
    for line in result.setup_changes:
        print(f"! setup differs from the baseline -- {line}")
    if result.regressions:
        print(
            f"\nFAILED: {len(result.regressions)} question(s) passed in the baseline and fail now:"
        )
        for qid, reason, record in result.regressions:
            print(f"  {qid:28} {record} runs  {reason}")
    else:
        print("\nPASSED: every question that passed in the baseline still passes.")
    for label, ids in (
        ("fixed since the baseline", result.fixed),
        ("still failing, as in the baseline", result.still_failing),
        ("new, no baseline to compare", result.new),
        ("in the baseline, gone from the set", result.removed),
    ):
        if ids:
            print(f"  {label}: {', '.join(ids)}")
