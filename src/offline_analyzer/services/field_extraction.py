"""Find each field's value in a project's sources (TF9).

The model is asked for evidence, not verdicts: every place in the sources where a
field's value appears, with the words it was read from. Whether a field is found,
uncertain or missing is then decided here, in code:

- the values it reports are checked against the sources, and one no source holds is
  dropped as invented -- a field left with nothing is missing, not guessed;
- a quote that is not in its source word for word is replaced by the value itself,
  which is; a found value always has a real source, page and quote (FieldValue
  refuses one without);
- two different values for one field make it uncertain, with both kept. The model
  is never left to pick one: on TF3's set, Qwen3-14B silently chose between two
  totals that disagreed (docs/templates/model-choice.md).

Sources longer than one call's budget are read in batches, and the evidence from
every batch is pooled before any of this is decided, so a value on the first page
and a different one on the last still make the field uncertain.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from offline_analyzer.core.models import (
    FieldKind,
    FieldStatus,
    FieldValue,
    TemplateField,
)
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.prompts.loader import render

logger = logging.getLogger(__name__)

_DASHES = str.maketrans({chr(c): "-" for c in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2212)})
#: How two sources write one value when they disagree about it in a table cell.
_OR = re.compile(r"\s+or\s+", re.I)
#: What stands between two items of one list in a sentence.
_LIST_GAP = re.compile(r"\s*(?:,|;|/|&|and)?\s*(?:and\s*)?")


def normalise(text: str) -> str:
    """For comparing values: case, dashes, spacing and edge punctuation aside."""
    text = unicodedata.normalize("NFKC", text).translate(_DASHES).casefold()
    return " ".join(text.split()).strip(" .,;:")


def same(expected: str, given: str | None) -> bool:
    """`given` is `expected`, or it with a little around it ("Beirut, Lebanon")."""
    want, got = normalise(expected), normalise(given or "")
    return bool(got) and (want == got or (want in got and len(got) <= len(want) + 12))


def _contains(longer: str, shorter: str) -> bool:
    """`shorter` is in `longer` as whole words: "Dana Aziz" in "Ms. Dana Aziz"."""
    return bool(re.search(rf"(?<!\w){re.escape(shorter)}(?!\w)", longer))


@dataclass(frozen=True)
class SourceText:
    """One page of one source, as the extractor reads it."""

    source_id: str
    name: str
    page: int
    text: str


@dataclass
class ExtractionReport:
    values: dict[str, FieldValue]
    #: What the model said that no source holds, in words: dropped, never stored.
    dropped: list[str] = field(default_factory=list)
    calls: int = 0
    #: Calls whose reply was not the JSON asked for, even when asked again.
    invalid_calls: int = 0
    #: Fields whose value the user typed, approved or locked, so it was not replaced.
    kept: list[str] = field(default_factory=list)

    def count(self, status: FieldStatus) -> int:
        return sum(value.status is status for value in self.values.values())


@dataclass
class _Evidence:
    value: str
    source_id: str
    page: int
    quote: str


class FieldExtractor:
    def __init__(
        self,
        model: LanguageModel,
        *,
        budget_tokens: int,
        max_tokens: int,
        think: bool,
        temperature: float | None = None,
        count_tokens: Callable[[str], int] | None = None,
    ) -> None:
        """`budget_tokens` is the sources' share of one call: the rest of the window
        holds the prompt and the reply (`max_tokens`, thinking included)."""
        self.model = model
        self._budget = budget_tokens
        self._max_tokens = max_tokens
        self._think = think
        self._temperature = temperature
        self._count = count_tokens or model.count_tokens

    def extract(
        self, fields: Sequence[TemplateField], pages: Sequence[SourceText]
    ) -> ExtractionReport:
        # A line signed by hand after printing is never the model's to fill.
        wanted = [item for item in fields if not item.leave_blank]
        report = ExtractionReport(values={})
        evidence: dict[str, list[Any]] = {item.key: [] for item in wanted}
        if wanted and pages:
            for batch in self._batches(pages):
                reply = self._ask(wanted, batch, report)
                for item in wanted:
                    found = reply.get(item.key) if isinstance(reply, dict) else None
                    if isinstance(found, dict):
                        evidence[item.key] += found.get(_listed(item)) or []
        for item in wanted:
            report.values[item.key] = _decide(item, evidence[item.key], pages, report.dropped)
        return report

    # --- one call -------------------------------------------------------------

    def _ask(
        self, fields: Sequence[TemplateField], batch: Sequence[SourceText], report: ExtractionReport
    ) -> Any:
        """The model's reply as JSON, asked once more if it was not; None if it
        never was, and that batch then adds no evidence."""
        prompt = prompt_for(fields, batch)
        for _attempt in range(2):
            report.calls += 1
            raw = self.model.chat(
                single_turn(prompt),
                json_schema=schema_for(fields),
                max_tokens=self._max_tokens,
                temperature=self._temperature,
                think=self._think,
            )
            try:
                return json.loads(raw)
            except ValueError:
                logger.info("Extraction reply was not JSON; asking again")
        report.invalid_calls += 1
        return None

    def _batches(self, pages: Sequence[SourceText]) -> Iterator[list[SourceText]]:
        """Pages packed in order into batches within the budget. A page too long for
        one batch is cut between paragraphs, each piece keeping its page number."""
        batch: list[SourceText] = []
        used = 0
        for piece in self._pieces(pages):
            size = self._count(piece.text)
            if batch and used + size > self._budget:
                yield batch
                batch, used = [], 0
            batch.append(piece)
            used += size
        if batch:
            yield batch

    def _pieces(self, pages: Sequence[SourceText]) -> Iterator[SourceText]:
        for page in pages:
            if self._count(page.text) <= self._budget:
                yield page
                continue
            piece = ""
            for paragraph in re.split(r"\n\s*\n|\n", page.text):
                joined = f"{piece}\n{paragraph}" if piece else paragraph
                if piece and self._count(joined) > self._budget:
                    yield SourceText(page.source_id, page.name, page.page, piece)
                    piece = paragraph
                else:
                    piece = joined
            if piece.strip():
                yield SourceText(page.source_id, page.name, page.page, piece)


# --- what the model is asked ---------------------------------------------------------


def _listed(item: TemplateField) -> str:
    """The key the model lists a field's evidence under."""
    return {FieldKind.LIST: "items", FieldKind.TABLE_ROW: "rows"}.get(item.kind, "occurrences")


def schema_for(fields: Sequence[TemplateField]) -> dict[str, object]:
    """One object per field key, all required: a reply that skips a field is not the
    JSON asked for, rather than a silent "missing"."""
    cited = {
        "source": {"type": "string"},
        "page": {"type": "integer"},
        "quote": {"type": "string"},
    }
    properties: dict[str, object] = {}
    for item in fields:
        if item.kind is FieldKind.TABLE_ROW:
            entry: dict[str, object] = {
                "cells": {
                    "type": "object",
                    "properties": {column: {"type": "string"} for column in item.columns},
                    "required": list(item.columns),
                },
                **cited,
            }
        else:
            entry = {"value": {"type": "string"}, **cited}
        listed = {
            "type": "array",
            "items": {"type": "object", "properties": entry, "required": list(entry)},
        }
        properties[item.key] = {
            "type": "object",
            "properties": {_listed(item): listed},
            "required": [_listed(item)],
        }
    return {"type": "object", "properties": properties, "required": [f.key for f in fields]}


def prompt_for(fields: Sequence[TemplateField], pages: Sequence[SourceText]) -> str:
    lines = []
    for item in fields:
        shown = ", ".join(dict.fromkeys(f'"{location.marker}"' for location in item.locations))
        shown = f": shown as {shown}" if shown else ""
        if item.kind is FieldKind.TABLE_ROW:
            lines.append(f"- {item.key} (table rows; columns: {', '.join(item.columns)}){shown}")
        else:
            lines.append(f"- {item.key} ({item.kind.value}){shown}")
    sources = "\n".join(
        f'<source id="{page.source_id}" file="{page.name}" page="{page.page}">\n'
        f"{page.text.strip()}\n</source>"
        for page in pages
    )
    return render("template_extract", fields="\n".join(lines), sources=sources)


# --- deciding, in code ---------------------------------------------------------------


def _decide(
    item: TemplateField, listed: list[Any], pages: Sequence[SourceText], dropped: list[str]
) -> FieldValue:
    if item.kind is FieldKind.LIST:
        return _decide_list(item, listed, pages, dropped)
    if item.kind is FieldKind.TABLE_ROW:
        return _decide_rows(item, listed, pages, dropped)
    kept = _joined(_grounded_evidence(item.key, listed, pages, dropped, "value"))
    groups: list[list[_Evidence]] = []
    for evidence in kept:
        value = normalise(evidence.value)
        group = next(
            (g for g in groups if _same_value(value, normalise(g[0].value))),
            None,
        )
        if group is None:
            groups.append([evidence])
        else:
            group.append(evidence)
    if not groups:
        return FieldValue(key=item.key, status=FieldStatus.MISSING)
    if len(groups) > 1:
        return FieldValue(
            key=item.key,
            status=FieldStatus.UNCERTAIN,
            candidates=[_shortest(group).value for group in groups],
        )
    best = _shortest(groups[0])
    return FieldValue(
        key=item.key,
        value=best.value,
        status=FieldStatus.FOUND,
        source_id=best.source_id,
        page=best.page,
        quote=best.quote,
    )


def _joined(kept: list[_Evidence]) -> list[_Evidence]:
    """Pieces of one mention put back together. A model sometimes lists "Python,
    SQL, Git, Docker" as four values quoted from the same line; read as four values
    they would look like four sources disagreeing. Pieces are joined only when they
    share a source, page and quote and stand next to each other in it as a list --
    "a, b and c" -- so "graduation 2025, now 2026" stays two values."""
    by_quote: dict[tuple[str, int, str], list[_Evidence]] = {}
    for evidence in kept:
        by_quote.setdefault(
            (evidence.source_id, evidence.page, normalise(evidence.quote)), []
        ).append(evidence)
    joined: list[_Evidence] = []
    for (_source, _page, quote), group in by_quote.items():
        values = list(dict.fromkeys(normalise(e.value) for e in group))
        spots = [quote.find(v) for v in values]
        ordered = sorted(zip(spots, values, strict=True))
        listed = (
            len(values) > 1
            and all(spot >= 0 for spot in spots)
            and all(
                _LIST_GAP.fullmatch(quote[a + len(v) : b]) for (a, v), (b, _w) in pairwise(ordered)
            )
        )
        if not listed:
            joined += group
            continue
        first = group[0]
        originals = {normalise(e.value): e.value for e in group}
        text = ", ".join(originals[v] for _spot, v in ordered)
        joined.append(_Evidence(text, first.source_id, first.page, first.quote))
    return joined


def _same_value(one: str, other: str) -> bool:
    """One value written two ways -- "Dana Aziz" and "Ms. Dana Aziz" -- is one value;
    "2025" and "2026" are two."""
    return one == other or _contains(one, other) or _contains(other, one)


def _shortest(group: list[_Evidence]) -> _Evidence:
    """The barest way the value was written, which is what goes in the template."""
    return min(group, key=lambda evidence: len(evidence.value))


def _grounded_evidence(
    key: str, listed: list[Any], pages: Sequence[SourceText], dropped: list[str], name: str
) -> list[_Evidence]:
    """The model's evidence that the sources bear out, each pointing at a page that
    holds its value, with a quote that page holds word for word."""
    kept = []
    for entry in listed:
        if not isinstance(entry, dict):
            continue
        value = str(entry.get(name) or "").strip()
        if not value:
            continue
        evidence = _ground(value, entry, pages)
        if evidence is None:
            dropped.append(f"{key}: {value!r} is in no source")
            logger.info("Dropped an invented value for %s: %r", key, value)
            continue
        kept.append(evidence)
    return kept


def _ground(value: str, entry: dict[str, Any], pages: Sequence[SourceText]) -> _Evidence | None:
    """Where `value` really is: the page the model named if it is there, else the
    first page that holds it. None when no page does."""
    wanted = normalise(value)
    if not wanted:
        return None
    cited = [
        p for p in pages if p.source_id == str(entry.get("source")) and p.page == entry.get("page")
    ]
    holding = [p for p in (*cited, *pages) if wanted in normalise(p.text)]
    if not holding:
        return None
    page = holding[0]
    quote = str(entry.get("quote") or "").strip()
    if not quote or normalise(quote) not in normalise(page.text) or wanted not in normalise(quote):
        quote = value  # the value itself is on the page, word for word
    return _Evidence(value, page.source_id, page.page, quote)


def _decide_list(
    item: TemplateField, listed: list[Any], pages: Sequence[SourceText], dropped: list[str]
) -> FieldValue:
    kept = _grounded_evidence(item.key, listed, pages, dropped, "value")
    unique: dict[str, _Evidence] = {}
    for evidence in kept:
        unique.setdefault(normalise(evidence.value), evidence)
    if not unique:
        return FieldValue(key=item.key, status=FieldStatus.MISSING)
    first = next(iter(unique.values()))
    return FieldValue(
        key=item.key,
        value=[evidence.value for evidence in unique.values()],
        status=FieldStatus.FOUND,
        source_id=first.source_id,
        page=first.page,
        quote=first.quote,
    )


def _decide_rows(
    item: TemplateField, listed: list[Any], pages: Sequence[SourceText], dropped: list[str]
) -> FieldValue:
    """Rows whose every cell the sources hold. A cell two sources disagree on comes
    back as "2025 or 2026"; each side must be in a source, and the field is then
    uncertain, with the disputed cell as its candidates."""
    corpus = [normalise(page.text) for page in pages]
    rows: dict[tuple[str, ...], dict[str, str]] = {}
    disputed: list[str] = []
    first: _Evidence | None = None
    for entry in listed:
        cells = entry.get("cells") if isinstance(entry, dict) else None
        if not isinstance(cells, dict):
            continue
        row = {column: str(cells.get(column) or "").strip() for column in item.columns}
        if not any(row.values()):
            continue
        missing = [
            text
            for text in row.values()
            if text
            and not all(any(normalise(part) in page for page in corpus) for part in _OR.split(text))
        ]
        if missing:
            dropped.append(f"{item.key}: a row with {missing[0]!r} is in no source")
            continue
        disputed += [text for text in row.values() if len(_OR.split(text)) > 1]
        rows.setdefault(tuple(normalise(v) for v in row.values()), row)
        if first is None:
            anchor = next(v for v in row.values() if v)
            first = _ground(_OR.split(anchor)[0], entry, pages)
    if not rows or first is None:
        return FieldValue(key=item.key, status=FieldStatus.MISSING)
    merged = _merge_disputed_rows(list(rows.values()), item.columns)
    disputed = [text for row in merged for text in row.values() if len(_OR.split(text)) > 1]
    status = FieldStatus.UNCERTAIN if disputed else FieldStatus.FOUND
    return FieldValue(
        key=item.key,
        value=merged,
        status=status,
        candidates=disputed,
        source_id=first.source_id,
        page=first.page,
        quote=first.quote,
    )


def _merge_disputed_rows(
    rows: list[dict[str, str]], columns: Sequence[str]
) -> list[dict[str, str]]:
    """Two rows that agree on every column but one are one row the sources disagree
    on: the old CV's BSc graduating "2025" and the notes' same BSc graduating "2026"
    are one degree, its year "2025 or 2026" -- not two degrees."""
    merged: list[dict[str, str]] = []
    for row in rows:
        target = next((m for m in merged if len(_differing(m, row, columns)) == 1), None)
        if target is None:
            merged.append(dict(row))
            continue
        (column,) = _differing(target, row, columns)
        target[column] = f"{target[column]} or {row[column]}"
    return merged


def _differing(one: dict[str, str], other: dict[str, str], columns: Sequence[str]) -> list[str]:
    """The columns two rows disagree on, when both rows give that column a value."""
    return [
        c
        for c in columns
        if one.get(c) and other.get(c) and normalise(one[c]) != normalise(other[c])
    ]
