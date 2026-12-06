"""The checklist a project is read against before it is approved (TF17).

Each item names a field and says what is wrong with it, and is either blocking --
approval waits until it is settled -- or a warning, shown but not in the way:

- a required field with no value (blocking);
- the sources disagree on a value (blocking);
- an end date before its start date, in two fields or in one table row (blocking);
- a value that is not the user's and has no source to check it against (warning);
- a value the user typed that was never confirmed (warning).

Each item carries the question to put in the conversation ("Back to chat"). More
rules plug in as functions of (fields, project): document modes (TF27) and the
checks on a generated file (TF22) add theirs the same way.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from offline_analyzer.core.models import (
    FieldKind,
    FieldStatus,
    FieldValue,
    FillProject,
    TemplateField,
)


class Severity(StrEnum):
    BLOCKING = "blocking"
    WARNING = "warning"


@dataclass(frozen=True)
class CheckItem:
    #: The field it is about ("" for the document as a whole).
    key: str
    label: str
    severity: Severity
    #: missing, disagree, date_order, no_source, unconfirmed, or a rule's own word.
    kind: str
    message: str
    #: What to ask the user in the conversation to settle it.
    question: str

    @property
    def blocking(self) -> bool:
        return self.severity is Severity.BLOCKING


#: A rule: what it finds wrong with a project, given the fields of its template.
Rule = Callable[[Sequence[TemplateField], FillProject], list[CheckItem]]


def missing_required(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
    items = []
    for item in fields:
        value = project.values.get(item.key)
        empty = (
            value is None
            or value.status is FieldStatus.MISSING
            or (
                value.status is not FieldStatus.UNCERTAIN and _blank(value)  # disagree says it
            )
        )
        if item.required and not item.leave_blank and empty:
            items.append(
                CheckItem(
                    item.key,
                    item.label,
                    Severity.BLOCKING,
                    "missing",
                    f"{item.label} is required and has no value.",
                    f"What should go in {item.label}?",
                )
            )
    return items


def disagreements(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
    items = []
    for item in fields:
        value = project.values.get(item.key)
        if value is not None and value.status is FieldStatus.UNCERTAIN:
            said = " or ".join(value.candidates) or "different things"
            items.append(
                CheckItem(
                    item.key,
                    item.label,
                    Severity.BLOCKING,
                    "disagree",
                    f"The sources disagree on {item.label}: {said}.",
                    f"The sources disagree on {item.label} ({said}). Which is right?",
                )
            )
    return items


def date_order(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
    """An end before its start: two fields named as a pair (start_date / end_date,
    from / to), or the same pair of columns in one row of a table."""
    items = []
    by_key = {f.key: f for f in fields}
    for item in fields:
        end_key = _partner(item.key)
        if end_key is None or end_key not in by_key:
            continue
        start, end = _value(project, item.key), _value(project, end_key)
        if _before(end, start):
            label = by_key[end_key].label
            items.append(
                CheckItem(
                    end_key,
                    label,
                    Severity.BLOCKING,
                    "date_order",
                    f"{label} ({end}) is before {item.label} ({start}).",
                    f"{label} is {end}, before {item.label} ({start}). Which date is wrong?",
                )
            )
    for item in fields:
        if item.kind is not FieldKind.TABLE_ROW:
            continue
        rows = _value(project, item.key)
        if not isinstance(rows, list):
            continue
        pairs = [(c, p) for c in item.columns if (p := _partner(c)) in item.columns]
        for number, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                continue
            for start_column, end_column in pairs:
                start, end = row.get(start_column), row.get(end_column)
                if _before(end, start):
                    items.append(
                        CheckItem(
                            item.key,
                            item.label,
                            Severity.BLOCKING,
                            "date_order",
                            f"{item.label}, row {number}: {end_column} ({end}) is before "
                            f"{start_column} ({start}).",
                            f"In {item.label}, row {number} ends ({end}) before it starts "
                            f"({start}). Which date is wrong?",
                        )
                    )
    return items


def unsourced(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
    """A value that is not the user's word and can no longer be traced: the source
    it was found in was taken out of the project."""
    sources = {source.id for source in project.sources}
    items = []
    for item in fields:
        value = project.values.get(item.key)
        if (
            value is not None
            and value.status is FieldStatus.FOUND
            and value.source_id not in sources
            and not _blank(value)
        ):
            items.append(_no_source(item))
    return items


def unconfirmed(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
    items = []
    for item in fields:
        value = project.values.get(item.key)
        if (
            value is not None
            and value.status is FieldStatus.USER_ENTERED
            and not value.approved
            and not _blank(value)
        ):
            items.append(
                CheckItem(
                    item.key,
                    item.label,
                    Severity.WARNING,
                    "unconfirmed",
                    f"{item.label} was typed in and not confirmed (no source to check it).",
                    f"Is {item.label} right as it is: {_shown(value)}?",
                )
            )
    return items


RULES: tuple[Rule, ...] = (missing_required, disagreements, date_order, unsourced, unconfirmed)


class TemplateValidator:
    """Reads a project against its rules. Blocking items come first."""

    def __init__(self, rules: Sequence[Rule] = RULES) -> None:
        self._rules = list(rules)

    def with_rules(self, *more: Rule) -> TemplateValidator:
        return TemplateValidator([*self._rules, *more])

    def check(self, fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
        found = [item for rule in self._rules for item in rule(fields, project)]
        return sorted(found, key=lambda item: not item.blocking)


# --- dates ---------------------------------------------------------------------------

_PAIRS = (("start", "end"), ("from", "to"), ("begin", "finish"))
_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}


def _partner(key: str) -> str | None:
    """end_date for start_date, to for from: the key that should come later."""
    parts = key.split("_")
    for first, second in _PAIRS:
        if first in parts:
            return "_".join(second if p == first else p for p in parts)
    return None


def parse_date(text: object) -> date | None:
    """A date as people write them in documents: 2024-03-01, 01/03/2024 (day first),
    March 2024, Mar 2024, 2024. "Present" and anything else is None, never a guess."""
    if not isinstance(text, str):
        return None
    words = text.strip().lower().replace(",", " ")
    if match := re.fullmatch(r"(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", words):
        return _date(int(match[1]), int(match[2]), int(match[3] or 1))
    if match := re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", words):
        return _date(int(match[3]), int(match[2]), int(match[1]))
    if match := re.fullmatch(r"(\d{1,2})[/.](\d{4})", words):
        return _date(int(match[2]), int(match[1]), 1)
    if match := re.fullmatch(r"(?:(\d{1,2})\s+)?([a-z]+)\.?\s+(\d{4})", words):
        month = _MONTHS.get(match[2])
        return _date(int(match[3]), month, int(match[1] or 1)) if month else None
    if match := re.fullmatch(r"(\d{4})", words):
        return _date(int(match[1]), 1, 1)
    return None


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _before(end: object, start: object) -> bool:
    first, last = parse_date(start), parse_date(end)
    return first is not None and last is not None and last < first


def _value(project: FillProject, key: str) -> object:
    value = project.values.get(key)
    return None if value is None else value.value


def _blank(value: FieldValue) -> bool:
    return value.value is None or value.value == "" or value.value == []


def _shown(value: FieldValue) -> str:
    if isinstance(value.value, list):
        return ", ".join(str(v) for v in value.value)
    return str(value.value)


def _no_source(item: TemplateField) -> CheckItem:
    return CheckItem(
        item.key,
        item.label,
        Severity.WARNING,
        "no_source",
        f"{item.label} has no source to check it against.",
        f"Where does {item.label} come from? Is it right?",
    )
