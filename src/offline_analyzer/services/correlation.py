"""How a set of documents relate: which are about the same thing, who and what they
share, which figures they state alike and which they contradict.

Three readings, each from what the library already holds where it can:
- **similar**: each document's meaning is the mean of its passages' embeddings (the
  vectors semantic search uses); two documents are as related as the cosine of theirs,
  and documents are grouped by average linkage until no two groups are close enough.
- **shared**: people, organisations and places found in two or more of the documents,
  from the entity mentions the import recorded -- one entity, however many documents.
- **figures**: the model lists the key figures and dates each document states (what,
  value, the words quoted), then groups those that are about the same thing across
  documents. Whether a group agrees is decided here, in code, by comparing the values:
  a model asked "do these agree?" tends to say yes.
`report` turns the result into a document spec, drawn by the design engine.
"""

from __future__ import annotations

import json
import logging
import math
import re
import struct
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from offline_analyzer.authoring.spec import (
    Block,
    Chart,
    DocumentSpec,
    Event,
    Kpi,
    Series,
    Table,
)
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.factory import single_turn

logger = logging.getLogger(__name__)

#: Two groups of documents closer than this (mean cosine) are one group.
GROUP_AT = 0.62
#: Most passages read from one document when listing its figures, and most characters
#: (about 6,000 tokens: the model's window keeps room for its reply).
FACT_PASSAGES = 24
FACT_CHARACTERS = 24_000
#: Most facts listed from one document, and most names of the earlier documents' facts
#: shown when listing the next one's (so a fact several documents state has one name).
FACTS_PER_DOCUMENT = 25
KNOWN_NAMES = 80
#: Most names of one kind of value (money, dates ...) the model is asked to merge at once.
MERGED_NAMES = 100
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
#: A number and the scale written after it: "4.2M", "4.2 million", "350k" agree with
#: "4,200,000" and "350,000".
_SCALED = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*(k|m|bn|b|thousand|million|billion)?(?![a-z])")
_SCALES = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}
_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]


@dataclass
class Member:
    id: str
    title: str
    name: str


@dataclass
class Shared:
    name: str
    type: str
    documents: list[str]


@dataclass
class Claim:
    document_id: str
    value: str
    quote: str = ""


@dataclass
class Figure:
    about: str
    claims: list[Claim]
    agree: bool


@dataclass
class Correlation:
    members: list[Member]
    #: similarity[i][j]: cosine of documents i and j (members' order).
    similarity: list[list[float]]
    groups: list[list[str]]
    entities: list[Shared] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)
    #: What each document states (about, value, quote), by document id.
    facts: dict[str, list[dict[str, str]]] = field(default_factory=dict)

    def conflicts(self) -> list[Figure]:
        return [f for f in self.figures if not f.agree]

    def related(self, top: int = 10) -> list[tuple[str, str, float]]:
        """The closest pairs of documents, closest first."""
        pairs = []
        ids = [m.id for m in self.members]
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                pairs.append((ids[i], ids[j], self.similarity[i][j]))
        return sorted(pairs, key=lambda p: p[2], reverse=True)[:top]


class CorrelationService:
    def __init__(
        self,
        connection: Callable[[], Any],
        model: LanguageModel | None = None,
        *,
        max_tokens: int = 4096,
        think: bool = False,
    ) -> None:
        """`connection` gives the library's SQLite connection (with sqlite-vec loaded
        when there are vectors); without `model` there are no figures."""
        self._connection = connection
        self._model = model
        self._max_tokens = max_tokens
        self._think = think

    # --- the whole reading ------------------------------------------------------------

    def analyse(
        self,
        document_ids: Sequence[str],
        *,
        figures: bool = True,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Correlation:
        members = self.members(document_ids)
        ids = [m.id for m in members]
        vectors = self.vectors(ids)
        similarity = [[_cosine(vectors.get(a), vectors.get(b)) for b in ids] for a in ids]
        result = Correlation(members, similarity, group(ids, similarity))
        result.entities = self.shared_entities(ids)
        if figures and self._model is not None:
            facts: dict[str, list[dict[str, str]]] = {}
            for n, member in enumerate(members, 1):
                if on_progress is not None:
                    on_progress(n, len(members) + 1, member.title)
                facts[member.id] = self.facts(member.id, known_names(facts))
            if on_progress is not None:
                on_progress(len(members) + 1, len(members) + 1, "comparing figures")
            result.figures = self.compare(facts, {m.id: m.title for m in members})
            result.facts = facts
        return result

    # --- from the library -------------------------------------------------------------

    def members(self, document_ids: Sequence[str]) -> list[Member]:
        conn = self._connection()
        found = []
        for doc_id in document_ids:
            row = conn.execute(
                "SELECT id, COALESCE(title, ''), path FROM documents WHERE id = ?", (doc_id,)
            ).fetchone()
            if row is not None:
                name = re.split(r"[\\/]", row[2])[-1]
                found.append(Member(row[0], row[1] or name, name))
        return found

    def vectors(self, document_ids: Sequence[str]) -> dict[str, list[float]]:
        """Each document's mean passage embedding, unit length."""
        conn = self._connection()
        found: dict[str, list[float]] = {}
        for doc_id in document_ids:
            try:
                rows = conn.execute(
                    "SELECT v.embedding FROM chunks c JOIN chunk_vectors v "
                    "ON v.chunk_seq = c.seq WHERE c.document_id = ?",
                    (doc_id,),
                ).fetchall()
            except Exception:  # no vector table: no semantic similarity
                logger.info("No passage vectors; documents are compared by entities only")
                return {}
            total: list[float] | None = None
            for (blob,) in rows:
                values = _floats(blob)
                total = (
                    values
                    if total is None
                    else [a + b for a, b in zip(total, values, strict=False)]
                )
            if total:
                norm = math.sqrt(sum(v * v for v in total)) or 1.0
                found[doc_id] = [v / norm for v in total]
        return found

    def shared_entities(self, document_ids: Sequence[str], *, least: int = 2) -> list[Shared]:
        conn = self._connection()
        marks = ",".join("?" for _ in document_ids)
        if not marks:
            return []
        rows = conn.execute(
            f"SELECT e.canonical_name, e.entity_type, m.document_id FROM mentions m "
            f"JOIN entities e ON e.id = m.entity_id WHERE m.document_id IN ({marks})",
            tuple(document_ids),
        ).fetchall()
        by_entity: dict[tuple[str, str], set[str]] = {}
        for name, kind, doc_id in rows:
            by_entity.setdefault((name, kind), set()).add(doc_id)
        order = {doc_id: n for n, doc_id in enumerate(document_ids)}
        shared = [
            Shared(name, kind, sorted(docs, key=order.__getitem__))
            for (name, kind), docs in by_entity.items()
            if len(docs) >= least
        ]
        return sorted(shared, key=lambda s: (-len(s.documents), s.name))

    def text(self, document_id: str) -> str:
        rows = (
            self._connection()
            .execute(
                "SELECT text FROM chunks WHERE document_id = ? ORDER BY idx LIMIT ?",
                (document_id, FACT_PASSAGES),
            )
            .fetchall()
        )
        return "\n".join(r[0] for r in rows)[:FACT_CHARACTERS]

    # --- figures ----------------------------------------------------------------------

    def facts(self, document_id: str, known: Sequence[str] = ()) -> list[dict[str, str]]:
        """The figures and dates one document states, as the model lists them; a fact
        among `known` (the names given to the earlier documents' facts) keeps its name."""
        assert self._model is not None
        text = self.text(document_id)
        if not text.strip():
            return []
        prompt = (
            "List the key facts this document states: figures (money, counts, "
            f"percentages, quantities) and dates of events, at most {FACTS_PER_DOCUMENT}, "
            "most important first. For each: `about` -- what it is, specific enough to "
            'compare with another document ("2025 total revenue", "Tripoli hub opening '
            'date", "number of member farms"), never its value or which version it is '
            '("Saida cafe opening date", not "Saida cafe opening in May 2026" or "Saida '
            'cafe opening (revised)"); `value` -- the value alone with its unit, as written '
            '("$4.6M", "14 September 2026", "38%"), not the words around it; `quote` -- the '
            "words of the document that state it. Only what the document says; nothing "
            "computed, and no fact it does not give."
        )
        if known:
            prompt += (
                "\n\nOther documents on the same subject state these facts:\n"
                + "\n".join(f"- {name}" for name in known)
                + "\nWhen this document states one of them -- the same quantity for the "
                "same subject and period, or the same event -- list it first, under "
                "exactly that name, even when its value is different. Name other facts "
                "your own way."
            )
        reply = self._ask(prompt + "\n\nThe document:\n" + text, _facts_schema())
        found = []
        for item in reply.get("facts", []) if isinstance(reply, dict) else []:
            if not isinstance(item, dict):
                continue
            value = str(item.get("value", "")).strip()
            about = _bare_name(str(item.get("about", "")).strip(), value)
            if about and value and not _UNSTATED.match(value):
                found.append(
                    {"about": about, "value": value, "quote": str(item.get("quote", "")).strip()}
                )
        return found[:FACTS_PER_DOCUMENT]

    def compare(
        self, facts: dict[str, list[dict[str, str]]], titles: dict[str, str]
    ) -> list[Figure]:
        """Facts about the same thing in two or more documents: those under one name
        (the documents' facts are named alike, see `facts`, and names that mean one fact
        are merged, see `_aliases`) with values of one kind; a group whose values differ
        is checked with the model, which keeps the lines truly about one thing. Each
        group agrees when its values do."""
        figures = []
        for about, claims in _by_name(facts, self._aliases(facts)):
            if same_values([c.value for c in claims]):
                figures.append(Figure(about, claims, True))
                continue
            for name, kept in self._confirmed(about, claims, titles):
                figures.append(Figure(name, kept, same_values([c.value for c in kept])))
        return figures

    def _aliases(self, facts: dict[str, list[dict[str, str]]]) -> dict[str, str]:
        """Names of one fact said in other words ("Saida cafe opening date", "2026
        Saida opening"), merged by the model: one short call per kind of value, with the
        names alone. {name key: the key it is merged into}."""
        if self._model is None:
            return {}
        by_kind: dict[str, dict[str, str]] = {}
        for items in facts.values():
            for item in items:
                kind = _kind(item.get("value", ""))
                if kind != "text":
                    by_kind.setdefault(kind, {}).setdefault(_name_key(item["about"]), item["about"])
        aliases: dict[str, str] = {}
        for names in by_kind.values():
            keys = list(names)[:MERGED_NAMES]
            if len(keys) < 2:
                continue
            prompt = (
                "Below are names given to facts in several documents on one subject, one "
                'per line. Some name the same fact in other words ("Saida cafe opening '
                'date", "Opening of the Saida franchise cafe"). Group the names that mean '
                "exactly the same fact -- the same quantity of the same thing for the same "
                "period, or the same event. Names of another place, product, period or part "
                "are other facts. Return each group of two or more with the numbers of its "
                "names; leave the others out.\n\n"
                + "\n".join(f"{n}. {names[key]}" for n, key in enumerate(keys))
            )
            reply = self._ask(prompt, _groups_schema())
            for group in reply.get("groups", []) if isinstance(reply, dict) else []:
                lines = group.get("lines", []) if isinstance(group, dict) else []
                picked = [keys[i] for i in lines if isinstance(i, int) and 0 <= i < len(keys)]
                for key in picked[1:]:
                    if key != picked[0]:
                        aliases.setdefault(key, picked[0])
        return aliases

    def _confirmed(
        self, about: str, claims: list[Claim], titles: dict[str, str]
    ) -> list[tuple[str, list[Claim]]]:
        """The parts of a group named alike that state one thing, as the model reads
        their quotes; the whole group when there is no model or no answer. Thinking
        first made it worse: qwen3:14b then answered groups with no lines in them, and
        the planted conflicts went from the report (run2b)."""
        if self._model is None:
            return [(about, claims)]
        lines = [
            f'{n}. [{titles.get(c.document_id, c.document_id)}] {c.value} -- "{c.quote}"'
            for n, c in enumerate(claims)
        ]
        prompt = (
            f'These facts from different documents were all listed as "{about}". Group '
            "the lines that state the same thing -- the same quantity for the same subject "
            "and period, or the same event's date -- whether their values match or not: "
            "a plan and its revision (a date moved, a price changed) are the same thing. "
            "A line about something else -- another place, product or part, or another "
            "period (2025 against H1 2026) -- stays out. Return each group with a short "
            "name and the numbers of its lines.\n\n" + "\n".join(lines)
        )
        reply = self._ask(prompt, _groups_schema())
        groups = reply.get("groups") if isinstance(reply, dict) else None
        if not isinstance(groups, list):
            return [(about, claims)]
        parts, numbered = [], False
        for item in groups:
            if not isinstance(item, dict):
                continue
            numbers = [i for i in item.get("lines", []) if isinstance(i, int)]
            numbered = numbered or bool(numbers)
            picked = [claims[i] for i in dict.fromkeys(numbers) if 0 <= i < len(claims)]
            if len({c.document_id for c in picked}) >= 2:
                parts.append((str(item.get("about", "")).strip() or about, picked))
        if not numbered:  # groups with no lines in them: no answer
            return [(about, claims)]
        return [(about, parts[0][1])] if len(parts) == 1 else parts

    def _ask(self, prompt: str, schema: dict[str, Any], *, think: bool | None = None) -> Any:
        assert self._model is not None
        for _ in range(2):
            raw = self._model.chat(
                single_turn(prompt),
                json_schema=schema,
                max_tokens=self._max_tokens,
                temperature=0.0,
                think=self._think if think is None else think,
            )
            try:
                return json.loads(raw)
            except ValueError:
                continue
        return {}

    # --- the report ---------------------------------------------------------------------

    def report(
        self, result: Correlation, *, title: str, organization: str = "", date: str = ""
    ) -> DocumentSpec:
        """The correlation as a Word report: how many, which groups, the closest
        pairs, who is shared, what is stated alike and what is contradicted."""
        names = {m.id: m.title for m in result.members}
        short = {m.id: f"D{n}" for n, m in enumerate(result.members, 1)}
        conflicts = result.conflicts()
        blocks: list[Block] = [
            Block(type="heading", text="Summary", level=1),
            Block(
                type="kpis",
                kpis=[
                    Kpi(value=str(len(result.members)), label="Documents read"),
                    Kpi(value=str(len(result.groups)), label="Groups of related documents"),
                    Kpi(
                        value=str(len(result.entities)),
                        label="People, places, organisations shared",
                    ),
                    Kpi(value=str(len(conflicts)), label="Figures that disagree"),
                ],
            ),
        ]
        if conflicts:
            blocks.append(
                Block(
                    type="callout",
                    tone="warning",
                    title="Check these figures",
                    items=[
                        f"**{f.about}**: "
                        + " vs ".join(
                            f"{value} ({', '.join(docs)})" for value, docs in _sides(f, short)
                        )
                        for f in conflicts[:6]
                    ],
                )
            )
        blocks.append(Block(type="heading", text="The documents", level=1))
        blocks.append(
            Block(
                type="table",
                caption="Documents read, with their short names",
                table=Table(
                    columns=["", "Document"], rows=[[short[m.id], m.title] for m in result.members]
                ),
            )
        )
        blocks.append(Block(type="heading", text="Which documents belong together", level=1))
        if len(result.groups) == 1:
            blocks.append(Block(type="paragraph", text="All the documents are about one subject."))
        else:
            for n, members in enumerate(result.groups, 1):
                count = "1 document" if len(members) == 1 else f"{len(members)} documents"
                blocks.append(
                    Block(
                        type="paragraph",
                        text=f"**Group {n}** ({count}): " + ", ".join(short[i] for i in members),
                    )
                )
        blocks.append(
            Block(
                type="table",
                caption="Most closely related pairs (similarity of meaning, 0-100)",
                table=Table(
                    columns=["Document", "Document", "Score"],
                    rows=[
                        [f"{short[a]} {names[a]}", f"{short[b]} {names[b]}", f"{round(s * 100)}"]
                        for a, b, s in result.related(8)
                    ],
                ),
            )
        )
        if result.entities:
            ids = [m.id for m in result.members]
            top = result.entities[:15]
            counts = [sum(1 for e in result.entities if i in e.documents) for i in ids]
            blocks.append(Block(type="heading", text="Who and what they share", level=1))
            blocks.append(
                Block(
                    type="chart",
                    caption="How many of the shared names each document mentions",
                    chart=Chart(
                        type="column",
                        categories=[short[i] for i in ids],
                        series=[Series(name="Shared names", values=[float(c) for c in counts])],
                    ),
                )
            )
            blocks.append(
                Block(
                    type="table",
                    caption="Named in the documents marked",
                    table=Table(
                        columns=["Name", "Kind"] + [short[i] for i in ids],
                        rows=[
                            [e.name, e.type.lower()]
                            + ["\u25cf" if i in e.documents else "" for i in ids]
                            for e in top
                        ],
                    ),
                )
            )
        events = timeline(result.facts)
        if events:
            blocks.append(Block(type="heading", text="Timeline", level=1))
            blocks.append(
                Block(
                    type="timeline",
                    events=[
                        Event(
                            date=value,
                            title=about,
                            text=", ".join(short[d] for d in docs if d in short),
                        )
                        for _, value, about, docs in events[:14]
                    ],
                )
            )
        agreeing = [f for f in result.figures if f.agree]
        if agreeing:
            blocks.append(Block(type="heading", text="Figures stated alike", level=1))
            blocks.append(
                Block(
                    type="table",
                    table=Table(
                        columns=["Figure", "Value", "Documents"],
                        rows=[
                            [
                                f.about,
                                f.claims[0].value,
                                ", ".join(dict.fromkeys(short[c.document_id] for c in f.claims)),
                            ]
                            for f in agreeing[:15]
                        ],
                    ),
                )
            )
        if conflicts:
            blocks.append(Block(type="heading", text="Figures that disagree", level=1))
            for figure in conflicts:
                blocks.append(
                    Block(
                        type="table",
                        caption=figure.about,
                        table=Table(
                            columns=["", "Value", "In its words"],
                            rows=[
                                [short[c.document_id], c.value, " ".join(c.quote.split())]
                                for c in figure.claims
                            ],
                        ),
                    )
                )
        return DocumentSpec(
            format="docx",
            kind="report",
            theme="graphite",
            title=title,
            subtitle=f"{len(result.members)} documents read side by side",
            organization=organization,
            date=date,
            blocks=blocks,
        )


# --- grouping -----------------------------------------------------------------------------


def group(
    ids: Sequence[str], similarity: list[list[float]], at: float = GROUP_AT
) -> list[list[str]]:
    """Average-linkage groups: the two closest groups merge until none are `at` close."""
    groups = [[n] for n in range(len(ids))]

    def closeness(a: list[int], b: list[int]) -> float:
        return sum(similarity[i][j] for i in a for j in b) / (len(a) * len(b))

    while len(groups) > 1:
        best, pair = -1.0, (0, 1)
        for x in range(len(groups)):
            for y in range(x + 1, len(groups)):
                value = closeness(groups[x], groups[y])
                if value > best:
                    best, pair = value, (x, y)
        if best < at:
            break
        x, y = pair
        groups[x] = groups[x] + groups[y]
        del groups[y]
    return [[ids[i] for i in sorted(g)] for g in sorted(groups, key=lambda g: (-len(g), g[0]))]


# --- the timeline -------------------------------------------------------------------------


def timeline(
    facts: dict[str, list[dict[str, str]]],
) -> list[tuple[tuple[int, int, int], str, str, list[str]]]:
    """The dated facts of all the documents, oldest first, each date and subject once:
    (sortable date, the date as written, what happened, the documents that state it)."""
    found: dict[tuple[tuple[int, int, int], str], tuple[str, str, list[str]]] = {}
    for doc_id, items in facts.items():
        for item in items:
            if _kind(item.get("value", "")) != "date":
                continue
            when = when_of(item.get("value", ""))
            assert when is not None
            about = item.get("about", "").strip()
            event = found.setdefault((when, _name_key(about)), (item.get("value", ""), about, []))
            if doc_id not in event[2]:
                event[2].append(doc_id)
    ordered = sorted(found.items(), key=lambda kv: kv[0][0])
    return [(key[0], value, about, docs) for key, (value, about, docs) in ordered]


def when_of(value: str) -> tuple[int, int, int] | None:
    """A date written as "14 September 2026", "July 2026", "Q1 2027" or "2026-03-10", as
    (year, month, day); None when the value is no date."""
    text = value.lower()
    iso = re.search(r"\b(20\d\d|19\d\d)-(\d\d)-(\d\d)\b", text)
    if iso:
        return int(iso.group(1)), int(iso.group(2)), int(iso.group(3))
    year = re.search(r"\b(19|20)\d\d\b", text)
    if year is None:
        return None
    quarter = re.search(r"\bq([1-4])\b", text)
    named = _months_in(text)
    month = _MONTHS.index(named[0]) + 1 if named else None
    if month is None and quarter is None:
        return None
    if month is None and quarter is not None:
        month = (int(quarter.group(1)) - 1) * 3 + 1
    day = re.search(r"\b([0-3]?\d)\s+[a-z]{3}", text)
    return int(year.group(0)), month or 1, int(day.group(1)) if day else 0


def _months_in(text: str) -> list[str]:
    """The months a lower-case text names ("sep", "sept", "september"), in the order
    written; "market" or "decrease" name none."""
    named = []
    for word in re.findall(r"[a-z]+", text):
        month = next((m for m in _MONTHS if len(word) >= 3 and m.startswith(word)), None)
        if month is not None:
            named.append(month)
    return named


# --- values -------------------------------------------------------------------------------


def same_values(values: Sequence[str]) -> bool:
    """Whether stated values agree, each with each: dates in the same month and year
    (and day, when both give one); figures when the first figure of one is among the
    other's (4.2M and $4.2 million agree, "$1.48M" and "$1.48M, 47% spent" agree; 4.2M
    and 4.0M do not); otherwise the same words."""
    stated = [v for v in values if v.strip()]
    return all(_alike(a, b) for n, a in enumerate(stated) for b in stated[n + 1 :])


def _sides(figure: Figure, short: dict[str, str]) -> list[tuple[str, list[str]]]:
    """A disagreeing figure's values, each once, with the documents that state it."""
    sides: list[tuple[str, list[str]]] = []
    for claim in figure.claims:
        side = next((s for s in sides if _alike(s[0], claim.value)), None)
        if side is None:
            sides.append((claim.value, [short.get(claim.document_id, claim.document_id)]))
        else:
            side[1].append(short.get(claim.document_id, claim.document_id))
    return sides


def _alike(a: str, b: str) -> bool:
    if _kind(a) == _kind(b) == "date":
        x, y = when_of(a), when_of(b)
        assert x is not None and y is not None
        return x[:2] == y[:2] and (not x[2] or not y[2] or x[2] == y[2])
    first, second = _figures(a), _figures(b)
    if first and second:
        return first[0] in second or second[0] in first
    return _words(a) == _words(b)


def _figures(value: str) -> list[str]:
    found = []
    for raw, scale in _SCALED.findall(value.lower().replace("\u00a0", " ")):
        try:
            found.append(f"{float(raw.replace(',', '')) * _SCALES.get(scale, 1):g}")
        except ValueError:
            continue
    return found


def _words(value: str) -> str:
    return re.sub(r"\W+", " ", value.lower()).strip()


def _kind(value: str) -> str:
    """money, percent, date, number or text: values of two kinds are never one fact."""
    text = value.lower()
    if re.search(r"[$\u20ac\u00a3]|\b(?:usd|lbp|eur|gbp|dollars?)\b", text):
        return "money"
    if re.search(r"%|\bpercent\b|\bper cent\b", text):
        return "percent"
    if when_of(text) is not None:
        return "date"
    return "number" if re.search(r"\d", text) else "text"


# --- facts under one name -----------------------------------------------------------------

#: Words a fact's name can drop without naming another fact.
_NAME_GLUE = {"the", "of", "for", "and", "in", "on", "at", "to", "by", "with", "from", "its"}
#: A value that says the document gives none.
_UNSTATED = re.compile(
    r"\s*(?:not (?:stated|given|mentioned|specified|available|disclosed|provided)|n/?a\b"
    r"|unknown\b|none\b|-+\s*$)",
    re.IGNORECASE,
)
#: A bracket that only says which version of the fact it is, not which fact.
_VERSION = re.compile(
    r"\b(?:other|revised|original|updated|initial|earlier|previous|latest|references?|"
    r"as stated|stated)\b",
    re.IGNORECASE,
)
#: A bracket that names a period ("(2025)", "(Q3 2026)", "(FY2025)"): part of the fact.
_PERIOD_ONLY = re.compile(
    r"(?:fy\s?)?(?:19|20)\d\d(?:\s*[-/]\s*(?:19|20)?\d\d)?|[qh][1-4](?:\s+(?:19|20)\d\d)?",
    re.IGNORECASE,
)


def _bare_name(about: str, value: str) -> str:
    """A fact's name without its value in it: "Saida cafe opening in May 2026" (May
    2026) is "Saida cafe opening"; "Tripoli opening date (14 September 2026)" and
    "Tripoli opening date (other references)" are "Tripoli opening date". A bracket
    naming a period or a part ("(2025)", "(Tripoli)") stays."""
    name = about
    if len(value.strip()) >= 4:
        name = re.sub(rf"(?<!\w){re.escape(value.strip())}(?!\w)", " ", name, flags=re.IGNORECASE)

    def bracket(match: re.Match[str]) -> str:
        inside = match.group(1).strip()
        if _PERIOD_ONLY.fullmatch(inside):
            return match.group(0)
        if not inside or _VERSION.search(inside) or re.search(r"\d", inside):
            return " "
        return match.group(0)

    name = re.sub(r"\(([^)]*)\)", bracket, name)
    name = re.sub(r"(?:\s+(?:in|on|at|of|by|from|to|for|as|was|is|-|:))+\s*$", "", name.strip())
    return " ".join(name.split()) or about


def known_names(facts: dict[str, list[dict[str, str]]], most: int = KNOWN_NAMES) -> list[str]:
    """The names given to the facts listed so far, those of several documents first."""
    seen: dict[str, tuple[str, set[str]]] = {}
    for doc_id, items in facts.items():
        for item in items:
            name = item.get("about", "").strip()
            if name:
                seen.setdefault(_name_key(name), (name, set()))[1].add(doc_id)
    ranked = sorted(seen.values(), key=lambda kept: -len(kept[1]))
    return [name for name, _ in ranked[:most]]


def _name_key(name: str) -> str:
    """A fact's name without case, punctuation, glue words or word order: "Opening date
    of the Tripoli hub" and "Tripoli hub opening date" are one name."""
    words = {w for w in re.findall(r"[^\W_]+", name.lower()) if w not in _NAME_GLUE}
    return " ".join(sorted(words))


def _by_name(
    facts: dict[str, list[dict[str, str]]], aliases: dict[str, str] | None = None
) -> list[tuple[str, list[Claim]]]:
    """The facts two or more documents state under one name (or names `aliases` merges):
    each document once, and only the values of the group's commonest kind (a date is no
    budget)."""
    aliases = aliases or {}
    named: dict[str, tuple[str, dict[str, Claim]]] = {}
    merged: set[tuple[str, str]] = set()  # (name, document) taken through an alias
    for doc_id, items in facts.items():
        for item in items:
            own = _name_key(item.get("about", ""))
            key = aliases.get(own, own)
            if not key or not item.get("value", "").strip():
                continue
            by_document = named.setdefault(key, (item["about"], {}))[1]
            claim = Claim(doc_id, item["value"], item.get("quote", ""))
            # A document's fact under the name itself wins over one merged into it: run2b
            # took t01-d04's "Saida lease signed 28 May" for its Saida opening date.
            if doc_id not in by_document or ((key, doc_id) in merged and own == key):
                by_document[doc_id] = claim
                if own != key:
                    merged.add((key, doc_id))
                else:
                    merged.discard((key, doc_id))
    grouped = []
    for about, stated in named.values():
        kinds = [_kind(c.value) for c in stated.values()]
        common = max(kinds, key=kinds.count)
        claims = [c for c, k in zip(stated.values(), kinds, strict=True) if k == common]
        if len(claims) >= 2:
            grouped.append((about, claims))
    return grouped


def _floats(blob: Any) -> list[float]:
    if isinstance(blob, list | tuple):
        return [float(v) for v in blob]
    data = bytes(blob)
    return list(struct.unpack(f"{len(data) // 4}f", data))


def _cosine(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b:
        return 0.0
    return round(sum(x * y for x, y in zip(a, b, strict=False)), 4)


def _facts_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "facts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "about": {"type": "string"},
                        "value": {"type": "string"},
                        "quote": {"type": "string"},
                    },
                    "required": ["about", "value", "quote"],
                },
            }
        },
        "required": ["facts"],
    }


def _groups_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "groups": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "about": {"type": "string"},
                        "lines": {"type": "array", "items": {"type": "integer"}, "minItems": 1},
                    },
                    "required": ["about", "lines"],
                },
            }
        },
        "required": ["groups"],
    }
