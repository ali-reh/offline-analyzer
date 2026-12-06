"""How close a document the app made comes to a reference document made from the same
brief (the doc lab corpus: doc-lab/corpus/<topic>/<id>.json, each a brief, the facts
any good version must contain, and the reference spec).

Scored per document, out of 100:
- facts (40): the reference's facts found in the made document's text;
- visuals (25): charts, and tables or KPI cards, as many as the reference has;
- variety (10): as many different slide layouts / block types as the reference;
- length (10): about as many slides / blocks as the reference;
- clean (15): no text overflowing its box, nothing left broken, no invented numbers.
The reference scores 100 against itself by construction. What a score cannot see --
whether the page looks right -- is judged on the pictures of the pages.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from offline_analyzer.authoring.spec import DocumentSpec

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_WORD = re.compile(r"[^\W\d_]{4,}")


@dataclass
class CorpusDoc:
    id: str
    topic: str
    brief: str
    facts: list[str]
    spec: DocumentSpec
    path: Path

    @property
    def format(self) -> str:
        return self.spec.format


def load_corpus(root: Path, topics: Sequence[str] = (), ids: Sequence[str] = ()) -> list[CorpusDoc]:
    docs = []
    for path in sorted(root.glob("t*/t*-d*.json")):
        if topics and path.parent.name not in topics:
            continue
        if ids and path.stem not in ids:
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        docs.append(
            CorpusDoc(
                id=raw["id"],
                topic=raw.get("topic", path.parent.name),
                brief=raw["brief"],
                facts=[str(f) for f in raw.get("facts", [])],
                spec=DocumentSpec.model_validate(raw["spec"]),
                path=path,
            )
        )
    return docs


@dataclass
class Shape:
    """What a spec is made of, counted."""

    units: int  # slides (with the cover) or blocks
    charts: int
    visuals: int  # tables + KPI groups
    kinds: int  # distinct layouts / block types
    chart_types: list[str] = field(default_factory=list)


def shape(spec: DocumentSpec) -> Shape:
    layouts: list[str]
    if spec.slides:
        layouts = [s.layout for s in spec.slides]
        visuals = sum(1 for s in spec.slides if s.table is not None or s.kpis)
        units = len(spec.slides) + 1
    else:
        layouts = [b.type for b in spec.blocks]
        visuals = sum(1 for b in spec.blocks if b.table is not None or b.kpis)
        units = len(spec.blocks)
    charts = spec.charts()
    return Shape(units, len(charts), visuals, len(set(layouts)), [c.type for c in charts])


def text_of(spec: DocumentSpec) -> str:
    """Every word and number the document shows."""
    return spec.model_dump_json()


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("\u00a0", " "))


def _numbers(text: str, *, lists: bool = True) -> set[str]:
    """The numbers in `text`; with `lists`, "180,170,200" counts as the list and as
    one number."""
    found = set()
    for raw in _NUMBER.findall(text):
        parts = raw.split(",")
        forms = [raw]
        if lists and len(parts) > 1 and all(1 <= len(p.split(".")[0]) <= 3 for p in parts):
            forms.extend(parts)
        for form in forms:
            plain = form.replace(",", "")
            if "." in plain:
                plain = plain.rstrip("0").rstrip(".")
            found.add(plain)
    return found


def fact_found(fact: str, text: str, numbers: set[str] | None = None) -> bool:
    """`fact` in `text`, word for word, or by its numbers and its long words ("$14.2M"
    is found in "14.2" with unit "$M"; "Maya Haddad" in "maya haddad, coo")."""
    plain = _norm(text)
    if _norm(fact) in plain:
        return True
    wanted = _numbers(fact, lists=False)
    have = numbers if numbers is not None else _numbers(text)
    if wanted and not wanted <= have:
        return False
    words = [w.lower() for w in _WORD.findall(fact)]
    if not wanted and not words:
        return False
    return all(w in plain for w in words)


@dataclass
class Score:
    id: str
    topic: str
    format: str
    total: float
    facts: float
    visuals: float
    variety: float
    length: float
    clean: float
    facts_found: int
    facts_all: int
    made: dict[str, Any]
    reference: dict[str, Any]
    invented: list[str]
    warnings: list[str]
    seconds: float = 0.0
    error: str = ""


def score(
    doc: CorpusDoc,
    made: DocumentSpec | None,
    *,
    invented: Sequence[str] = (),
    warnings: Sequence[str] = (),
    seconds: float = 0.0,
    error: str = "",
) -> Score:
    reference = shape(doc.spec)
    if made is None:
        return Score(
            doc.id,
            doc.topic,
            doc.format,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            len(doc.facts),
            {},
            asdict(reference),
            list(invented),
            list(warnings),
            seconds,
            error,
        )
    have = shape(made)
    text = text_of(made)
    numbers = _numbers(text)
    found = sum(fact_found(f, text, numbers) for f in doc.facts)
    facts = 40 * found / max(len(doc.facts), 1)
    charts = min(1.0, have.charts / reference.charts) if reference.charts else 1.0
    tables = min(1.0, have.visuals / reference.visuals) if reference.visuals else 1.0
    visuals = 15 * charts + 10 * tables
    variety = 10 * min(1.0, have.kinds / max(reference.kinds, 1))
    length = 10 * max(0.0, 1 - abs(have.units - reference.units) / max(reference.units, 1))
    overflow = sum(1 for w in warnings if "does not fit" in w)
    broken = len(warnings) - overflow
    clean = max(0.0, 15 - 3 * overflow - 3 * broken - 1.5 * len(invented))
    total = facts + visuals + variety + length + clean
    return Score(
        doc.id,
        doc.topic,
        doc.format,
        round(total, 1),
        round(facts, 1),
        round(visuals, 1),
        round(variety, 1),
        round(length, 1),
        round(clean, 1),
        found,
        len(doc.facts),
        asdict(have),
        asdict(reference),
        list(invented),
        list(warnings),
        round(seconds, 1),
    )


def summary(scores: Sequence[Score]) -> dict[str, Any]:
    done = [s for s in scores if not s.error]
    if not scores:
        return {}

    def mean(values: Sequence[float]) -> float:
        return round(sum(values) / len(values), 1) if values else 0.0

    by_format: dict[str, list[float]] = {}
    for s in scores:
        by_format.setdefault(s.format, []).append(s.total)
    return {
        "documents": len(scores),
        "failed": len(scores) - len(done),
        "score": mean([s.total for s in scores]),
        "facts_pct": round(
            100 * sum(s.facts_found for s in done) / max(sum(s.facts_all for s in done), 1), 1
        ),
        "visuals": mean([s.visuals for s in done]),
        "variety": mean([s.variety for s in done]),
        "length": mean([s.length for s in done]),
        "clean": mean([s.clean for s in done]),
        "invented_per_doc": mean([len(s.invented) for s in done]),
        "overflow_per_doc": mean([sum(1 for w in s.warnings if "does not fit" in w) for s in done]),
        "charts_made": sum(s.made.get("charts", 0) for s in done),
        "charts_reference": sum(s.reference.get("charts", 0) for s in done),
        "seconds_per_doc": mean([s.seconds for s in done]),
        "by_format": {k: mean(v) for k, v in sorted(by_format.items())},
    }
