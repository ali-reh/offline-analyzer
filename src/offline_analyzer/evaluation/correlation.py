"""How well the app reads a set of related documents, against the doc lab's ground
truth (doc-lab/corpus/<topic>/truth.json: the entities each document names, the
figures several state, the contradictions planted between two of them, and questions
that need more than one document).

- grouping: do a document's nearest neighbours (by meaning) come from its own topic?
- entities: is each person / place / organisation found in the documents that name it,
  as one entity?
- figures: are the planted contradictions flagged, and the shared figures matched?
- questions: does the chat's answer hold the answer's figures and names, cite the
  documents it needs, and -- for a contradiction -- give both values?
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
#: A number standing on its own: not inside "H1", "Q2", "Batch-1" or a code.
_FIGURE = re.compile(r"(?<![A-Za-z\d-])(\d[\d,]*(?:\.\d+)?)(?![A-Za-z]{2,}\d|-\d)")
_DOC_ID = re.compile(r"\b(?:t\d\d-)?d\d\d\b|\b[A-Z]{2,}[A-Z0-9]*(?:-[A-Z0-9]+)+\b")
_MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)"
)
_DATE = re.compile(rf"\b\d{{1,2}}\s+{_MONTH}(?:\s+\d{{4}})?\b|\b{_MONTH}\s+\d{{4}}\b")
_NAME = re.compile(r"\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})*\b")
_SKIP = {
    "The",
    "This",
    "That",
    "These",
    "There",
    "Yes",
    "Both",
    "According",
    "Which",
    "What",
    "When",
    "Where",
    "Who",
    "How",
    "And",
    "But",
    "For",
    "From",
    "With",
    "Its",
    "Their",
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
    "Q1",
    "Q2",
    "Q3",
    "Q4",
}


def load_truths(root: Path) -> dict[str, dict[str, Any]]:
    return {
        path.parent.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(root.glob("t*/truth.json"))
    }


def corpus_id(name: str) -> str | None:
    """The corpus id a library file was named with ("t01-d03 Q3 review.pptx")."""
    match = re.match(r"(t\d\d-d\d\d)", name)
    return match.group(1) if match else None


def numbers(text: str) -> set[str]:
    found = set()
    for raw in _NUMBER.findall(text):
        plain = raw.replace(",", "")
        if "." in plain:
            plain = plain.rstrip("0").rstrip(".")
        found.add(plain)
    return found


def key_terms(answer: str, names: Sequence[str] = ()) -> list[str]:
    """The figures, dates and names an answer must contain to be the same answer:
    numbers that stand alone (not "H1", "Batch 1", a document id "t01-d03"), dates as
    phrases ("14 September", "July 2026"), names of two or more words or among
    `names` (the topic's entities)."""
    text = _DOC_ID.sub(" ", answer)
    dates = [m.group(0).lower() for m in _DATE.finditer(text)]
    rest = _DATE.sub(" ", text)
    figures = []
    for match in _FIGURE.finditer(rest):
        number = match.group(1).replace(",", "")
        if "." in number:
            number = number.rstrip("0").rstrip(".")
        if len(number) == 4 and number.startswith(("19", "20")):
            continue
        figures.append(number)
    found_names = [m for m in _NAME.findall(rest) if " " in m and m.split()[0] not in _SKIP]
    known = [n for n in names if n and n.lower() in answer.lower()]
    return list(dict.fromkeys(figures + dates + found_names + known))


# --- grouping -------------------------------------------------------------------------


def neighbour_precision(
    ids: Sequence[str], similarity: list[list[float]], topic_of: dict[str, str]
) -> float:
    """For each document, the share of its k nearest documents from its own topic (k =
    the topic's size - 1), averaged."""
    scores = []
    for i, doc in enumerate(ids):
        k = sum(1 for other in ids if topic_of[other] == topic_of[doc]) - 1
        if k <= 0:
            continue
        ranked = sorted((j for j in range(len(ids)) if j != i), key=lambda j: -similarity[i][j])
        same = sum(1 for j in ranked[:k] if topic_of[ids[j]] == topic_of[doc])
        scores.append(same / k)
    return round(sum(scores) / len(scores), 3) if scores else 0.0


def group_purity(groups: Sequence[Sequence[str]], topic_of: dict[str, str]) -> float:
    """Share of documents whose group's main topic is their own."""
    right = 0
    total = 0
    for members in groups:
        topics = [topic_of[m] for m in members]
        main = max(set(topics), key=topics.count)
        right += topics.count(main)
        total += len(members)
    return round(right / total, 3) if total else 0.0


# --- entities ----------------------------------------------------------------------------


@dataclass
class EntityScore:
    name: str
    wanted: list[str]
    found: list[str]
    split: int  # how many app entities it was spread over

    @property
    def recall(self) -> float:
        return len(set(self.found) & set(self.wanted)) / len(self.wanted) if self.wanted else 0.0


def score_entities(
    truth: dict[str, Any], app_entities: Sequence[tuple[str, str, set[str]]]
) -> list[EntityScore]:
    """Each truth entity named in 2+ documents, against the app's entities (name, type,
    corpus ids) whose name matches it: the documents found, and over how many entities."""
    scored = []
    for entity in truth.get("entities", []):
        wanted = list(dict.fromkeys(entity.get("documents", [])))
        if len(wanted) < 2:
            continue
        name = str(entity.get("name", ""))
        matches = [docs for app_name, _kind, docs in app_entities if _same_name(name, app_name)]
        found = sorted(set().union(*matches)) if matches else []
        scored.append(EntityScore(name, wanted, found, len(matches)))
    return scored


def _same_name(truth: str, app: str) -> bool:
    a = re.sub(r"[^\w\s]", "", truth.lower()).split()
    b = re.sub(r"[^\w\s]", "", app.lower()).split()
    if not a or not b:
        return False
    if a == b:
        return True
    # "Maya Haddad" and "Haddad"; "Cedar Logistics" and "Cedar Logistics SAL".
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 1 and all(w in long for w in short) and len(short[-1]) > 3


# --- figures --------------------------------------------------------------------------------


@dataclass
class FigureScore:
    contradictions: int
    contradictions_found: int
    flagged: int
    flagged_true: int
    shared: int
    shared_found: int
    details: list[str] = field(default_factory=list)


def score_figures(truth: dict[str, Any], figures: Sequence[dict[str, Any]]) -> FigureScore:
    """`figures`: the app's groups, each {about, agree, claims: [{document, value}]} with
    corpus ids. A planted contradiction is found when a disagreeing group holds two of
    its documents that say different things, each with what it says (the same headline
    figure or date, as the app compares values); a flagged disagreement is true when it
    is one of the planted ones."""
    from offline_analyzer.services.correlation import same_values

    planted = truth.get("contradictions", [])
    flagged = [f for f in figures if not f.get("agree", True)]
    found = 0
    true_flags: set[int] = set()
    details = []
    for item in planted:
        says = {c.get("document"): str(c.get("says", "")) for c in item.get("claims", [])}
        hit = None
        for n, figure in enumerate(flagged):
            caught = [
                c.get("document")
                for c in figure.get("claims", [])
                if c.get("document") in says
                and same_values([says[c.get("document")], str(c.get("value", ""))])
            ]
            if any(
                not same_values([says[a], says[b]])
                for i, a in enumerate(caught)
                for b in caught[i + 1 :]
            ):
                hit = n
                break
        if hit is not None:
            found += 1
            true_flags.add(hit)
        details.append(f"{'FOUND' if hit is not None else 'missed'}: {item.get('about')}")
    shared = [s for s in truth.get("shared_facts", []) if len(s.get("documents", [])) >= 2]
    shared_found = 0
    for fact in shared:
        value = numbers(str(fact.get("value", "")))
        docs = set(fact.get("documents", []))
        for figure in figures:
            have_docs = {c.get("document") for c in figure.get("claims", [])}
            have = numbers(" ".join(str(c.get("value", "")) for c in figure.get("claims", [])))
            if len(docs & have_docs) >= 2 and value and value <= have:
                shared_found += 1
                break
    return FigureScore(
        len(planted), found, len(flagged), len(true_flags), len(shared), shared_found, details
    )


# --- questions ------------------------------------------------------------------------------


def _said(term: str, plain: str) -> bool:
    """A date or a name in the answer, as written or with the month abbreviated."""
    term = term.lower()
    if term in plain:
        return True
    short = re.sub(
        r"(january|february|march|april|june|july|august|september|october|"
        r"november|december)",
        lambda m: m.group(0)[:3],
        term,
    )
    return short in re.sub(
        r"(january|february|march|april|june|july|august|september|"
        r"october|november|december)",
        lambda m: m.group(0)[:3],
        plain,
    )


@dataclass
class AnswerScore:
    topic: str
    question: str
    kind: str
    expected: str
    answer: str
    terms: list[str]
    found: list[str]
    cited: list[str]
    needed: list[str]

    @property
    def term_recall(self) -> float:
        return len(self.found) / len(self.terms) if self.terms else 1.0

    @property
    def right(self) -> bool:
        return self.term_recall >= 0.6

    @property
    def cited_all(self) -> bool:
        return set(self.needed) <= set(self.cited)


def score_answer(
    topic: str,
    question: dict[str, Any],
    answer: str,
    cited: Sequence[str],
    names: Sequence[str] = (),
) -> AnswerScore:
    expected = str(question.get("answer", ""))
    terms = key_terms(expected, names)
    have_numbers = numbers(answer)
    plain = answer.lower()
    found = [t for t in terms if (t in have_numbers if _NUMBER.fullmatch(t) else _said(t, plain))]
    return AnswerScore(
        topic,
        str(question.get("question", "")),
        str(question.get("kind", "")),
        expected,
        answer,
        terms,
        found,
        sorted(set(cited)),
        list(question.get("documents", [])),
    )
