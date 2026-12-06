"""Scoring one run: what each answer got right, and the totals.

Pure, so it is tested with made-up outcomes: no model, no Ollama, no ingest.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from offline_analyzer.core.models import ChatTrace, ContextChunk
from offline_analyzer.evaluation.checks import Check, check_answer
from offline_analyzer.evaluation.questions import Fact, Question


@dataclass
class Outcome:
    question: Question
    answer: str
    retrieved: list[ContextChunk]
    cited: list[ContextChunk]
    #: What the answer did inside: its route, its calls and their cost. None for an
    #: outcome made up by hand, which then has no route or latency to judge.
    trace: ChatTrace | None = None

    @property
    def checks(self) -> list[Check]:
        return check_answer(self.question, self.answer, self.trace)

    @property
    def failed_checks(self) -> list[Check]:
        return [check for check in self.checks if not check.passed]

    @property
    def hit_ranks(self) -> list[int]:
        """1-based positions in the retrieved list that are the expected document."""
        return [
            rank
            for rank, chunk in enumerate(self.retrieved, start=1)
            if _titled(chunk.title) in self.question.documents
        ]

    def hit_at(self, k: int) -> bool:
        return any(rank <= k for rank in self.hit_ranks)

    @property
    def cited_document(self) -> bool:
        return any(_titled(c.title) in self.question.documents for c in self.cited)

    @property
    def cited_page(self) -> bool:
        """The citation has to cover the page the fact is on, not merely the document.
        A chunk spans a range, so the page counts as cited if it falls inside it."""
        return any(
            _titled(c.title) in self.question.documents
            and self.question.page is not None
            and c.page_start <= self.question.page <= c.page_end
            for c in self.cited
        )

    @property
    def has_facts(self) -> bool:
        return not self.missing_facts

    @property
    def missing_facts(self) -> list[Fact]:
        lowered = self.answer.casefold()
        return [fact for fact in self.question.facts if not _present(fact, lowered)]

    @property
    def declined(self) -> bool:
        """Did it say it could not find the answer, rather than producing one?

        Read from the answer rather than from a sentinel: since the chat may answer
        from its own knowledge, there is no fixed refusal string any more. A decline
        names the absence; an invention cites nothing and states a fact.
        """
        lowered = self.answer.casefold()
        return any(phrase in lowered for phrase in _DECLINED)


#: What a decline looks like, in the three languages the app answers in.
_DECLINED = (
    "could not find",
    "couldn't find",
    "not find",
    "no information",
    "does not mention",
    "doesn't mention",
    "do not mention",
    "don't mention",
    "do not contain",
    "does not contain",
    "no information",
    "not mentioned",
    "not specified",
    "no mention",
    "cannot be answered",
    "can't be answered",
    "cannot answer",
    "is not available in",
    "لم أجد",
    "لم يتم العثور",
    "لا يوجد",
    "لا يذكر",
    "غير مذكور",
    "لا توجد",
    "pas trouvé",
    "ne mentionne",
)


@dataclass
class Metrics:
    answerable: int = 0
    unanswerable: int = 0
    hits: dict[int, int] = field(default_factory=dict)
    cited_document: int = 0
    cited_page: int = 0
    facts: int = 0
    declined: int = 0
    #: Questions answered from the library's records, and how many had their facts.
    library: int = 0
    library_facts: int = 0
    #: Each check by name: [passed, run]. A check runs on the questions it applies to.
    checks: dict[str, list[int]] = field(default_factory=dict)
    #: Each question's whole answer time, for the ones that carry a trace.
    latencies_ms: list[int] = field(default_factory=list)

    def as_dict(self, ks: tuple[int, ...]) -> dict[str, Any]:
        """Every value a number, so two runs compare: the latency is left out when no
        answer carried a trace, rather than written as null."""
        timed = (
            {
                "latency_p50_ms": percentile(self.latencies_ms, 50),
                "latency_p95_ms": percentile(self.latencies_ms, 95),
            }
            if self.latencies_ms
            else {}
        )
        return {
            "answerable": self.answerable,
            "unanswerable": self.unanswerable,
            **{f"hit@{k}": ratio(self.hits.get(k, 0), self.answerable) for k in ks},
            "citation_document": ratio(self.cited_document, self.answerable),
            "citation_page": ratio(self.cited_page, self.answerable),
            "facts_present": ratio(self.facts, self.answerable),
            "not_found_rate": ratio(self.declined, self.unanswerable),
            "library": self.library,
            "library_facts": ratio(self.library_facts, self.library),
            **{f"check_{name}": ratio(*counts) for name, counts in self.checks.items()},
            **timed,
        }


def measure(outcomes: list[Outcome], ks: tuple[int, ...]) -> Metrics:
    metrics = Metrics(hits=dict.fromkeys(ks, 0))
    for outcome in outcomes:
        for check in outcome.checks:
            counts = metrics.checks.setdefault(check.name, [0, 0])
            counts[0] += int(check.passed)
            counts[1] += 1
        if outcome.trace is not None:
            metrics.latencies_ms.append(outcome.trace.latency_ms)
        if outcome.question.library:
            # No passage to fetch or page to cite: the answer is the library's rows.
            metrics.library += 1
            metrics.library_facts += int(outcome.has_facts)
            continue
        if not outcome.question.answerable:
            metrics.unanswerable += 1
            metrics.declined += int(outcome.declined)
            continue
        metrics.answerable += 1
        for k in ks:
            metrics.hits[k] += int(outcome.hit_at(k))
        metrics.cited_document += int(outcome.cited_document)
        metrics.cited_page += int(outcome.cited_page)
        metrics.facts += int(outcome.has_facts)
    return metrics


def went_wrong(outcome: Outcome) -> bool:
    """Whether this answer belongs in the list of misses: any of the three numbers
    missed, or any check failed."""
    if outcome.failed_checks:
        return True
    if outcome.question.library:
        return not outcome.has_facts
    if outcome.question.answerable:
        return not (outcome.cited_page and outcome.has_facts)
    return not outcome.declined


def why(outcome: Outcome) -> str:
    """Which of the ways it went wrong, the first of the three numbers to look at
    and then every check that failed."""
    question = outcome.question
    reasons: list[str] = []
    if question.library:
        # No passage or page to miss: only its facts.
        if outcome.missing_facts:
            reasons.append(_missing(outcome))
    elif not question.answerable:
        if not outcome.declined:
            reasons.append("answered a question nothing in the corpus answers")
    elif not outcome.hit_ranks:
        reasons.append(f"retrieval never fetched {question.document}")
    elif not outcome.cited_document:
        reasons.append(f"cited no passage from {question.document}")
    elif not outcome.cited_page:
        reasons.append(f"cited {question.document} but not page {question.page}")
    elif outcome.missing_facts:
        reasons.append(_missing(outcome))
    reasons.extend(check.detail for check in outcome.failed_checks)
    return "; ".join(reasons)


def _missing(outcome: Outcome) -> str:
    ways = [fact if isinstance(fact, str) else " / ".join(fact) for fact in outcome.missing_facts]
    return f"missing fact(s): {', '.join(ways)}"


def percentile(values: list[int], pct: int) -> int | None:
    """The nearest-rank percentile, or None with nothing measured."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, -(-pct * len(ordered) // 100))  # ceil, and at least the first
    return ordered[rank - 1]


def _present(fact: Fact, lowered: str) -> bool:
    ways = (fact,) if isinstance(fact, str) else fact
    return any(way.casefold() in lowered for way in ways)


def _titled(title: str | None) -> str:
    return (title or "").strip()


def ratio(count: int, total: int) -> float:
    return round(count / total, 3) if total else 0.0
