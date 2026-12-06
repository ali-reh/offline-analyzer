"""Document modes (TF27): presets for a CV, a cover letter, a business proposal, an
internship report, a contract, and anything else -- one TOML file each in
config/template_modes/ (see its README). Adding a mode is adding a file.

A mode gives a template its default writing style, a few lines added to what the
model is told about the document, the sections that must not be left empty, and
validation rules for the checklist (TF17). Rules are declarative: a file picks a
`kind` below and fills in its words, so a new mode never needs new code.
"""

from __future__ import annotations

import logging
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import (
    FieldKind,
    FieldValue,
    FillProject,
    TemplateField,
    TemplateProfile,
)
from offline_analyzer.services.template_validation import (
    CheckItem,
    Rule,
    Severity,
    parse_date,
)

logger = logging.getLogger(__name__)

GENERAL = "general"


@dataclass(frozen=True)
class DocumentMode:
    id: str
    name: str
    match: list[str] = field(default_factory=list)
    style: str | None = None
    prompt: str = ""
    required_sections: list[str] = field(default_factory=list)
    rules: list[dict[str, Any]] = field(default_factory=list)

    def checks(self, profile: TemplateProfile | None = None) -> list[Rule]:
        """The mode's rules, as checklist rules (template_validation.Rule)."""
        made = [_rule(self.name, spec) for spec in self.rules]
        if self.required_sections and profile is not None:
            made.append(_sections_rule(self.name, self.required_sections, profile))
        return [rule for rule in made if rule is not None]


class ModeCatalog:
    """The modes in a folder, and which one a template is."""

    def __init__(self, folder: Path) -> None:
        self.modes: dict[str, DocumentMode] = {}
        for path in sorted(folder.glob("*.toml")) if folder.is_dir() else []:
            try:
                raw = tomllib.loads(path.read_text(encoding="utf-8"))
                self.modes[path.stem] = DocumentMode(
                    id=path.stem,
                    name=str(raw.get("name") or path.stem),
                    match=[str(m).casefold() for m in raw.get("match") or []],
                    style=raw.get("style"),
                    prompt=str(raw.get("prompt") or "").strip(),
                    required_sections=[str(s) for s in raw.get("required_sections") or []],
                    rules=[r for r in raw.get("rules") or [] if isinstance(r, dict)],
                )
            except (OSError, tomllib.TOMLDecodeError, TypeError) as why:
                logger.warning("Document mode %s not read: %s", path.name, why)
        if GENERAL not in self.modes:
            self.modes[GENERAL] = DocumentMode(id=GENERAL, name="General")

    def for_template(
        self, name: str, category: str | None, profile: TemplateProfile | None
    ) -> DocumentMode:
        """The first mode (by file name, general last) whose words are in the
        template's category, name or profile's document type."""
        said = " ".join([category or "", name, profile.document_type if profile else ""]).casefold()
        for mode_id, mode in self.modes.items():
            if mode_id != GENERAL and any(word and word in said for word in mode.match):
                return mode
        return self.modes[GENERAL]


# --- rule kinds ---------------------------------------------------------------------


def _rule(mode: str, spec: dict[str, Any]) -> Rule | None:
    kind = spec.get("kind")
    severity = Severity.BLOCKING if spec.get("severity") == "blocking" else Severity.WARNING
    message = str(spec.get("message") or "does not pass the mode's check")
    words = [str(w).casefold() for w in spec.get("fields") or []]

    def item(field_: TemplateField, said: str) -> CheckItem:
        return CheckItem(
            field_.key,
            field_.label,
            severity,
            f"mode:{kind}",
            f"{field_.label} {said} ({mode}).",
            f"{field_.label} {said}. What should it be?",
        )

    if kind == "required":

        def required(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
            return [
                item(f, message)
                for f in _matching(fields, words)
                if not f.leave_blank and _blank(project.values.get(f.key))
            ]

        return required
    if kind == "pattern":
        try:
            pattern = re.compile(str(spec.get("regex") or ""))
        except re.error:
            logger.warning("Mode %s: bad regex %r", mode, spec.get("regex"))
            return None

        def matches(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
            out = []
            for f in _matching(fields, words):
                value = project.values.get(f.key)
                if value is None or _blank(value) or isinstance(value.value, list):
                    continue
                if not pattern.search(str(value.value).strip()):
                    out.append(item(f, message))
            return out

        return matches
    if kind == "max_words":
        limit = int(spec.get("limit") or 0)

        def short(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
            return [
                item(f, message)
                for f in _matching(fields, words)
                if limit and len(_text(project.values.get(f.key)).split()) > limit
            ]

        return short
    if kind == "same_value":
        groups = [[str(w).casefold() for w in g] for g in spec.get("groups") or []]

        def same(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
            out = []
            for group in groups:
                members = [f for f in fields if any(_is(f, w) for w in group)]
                held = {
                    f.key: " ".join(_text(project.values.get(f.key)).split()).casefold()
                    for f in members
                }
                filled = {v for v in held.values() if v}
                if len(filled) > 1:
                    first = members[0]
                    out.append(item(first, message + ": " + ", ".join(sorted(held))))
            return out

        return same
    if kind == "chronology":
        gap = int(spec.get("max_gap_months") or 0)

        def ordered(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
            out = []
            for f in _matching(fields, words):
                if f.kind is not FieldKind.TABLE_ROW:
                    continue
                rows = project.values.get(f.key)
                dates = _row_dates(rows.value if rows else None)
                if _out_of_order(dates, gap):
                    out.append(item(f, message))
            return out

        return ordered
    logger.warning("Mode %s: no rule kind %r", mode, kind)
    return None


def _sections_rule(mode: str, titles: list[str], profile: TemplateProfile) -> Rule:
    wanted = {t.casefold() for t in titles}

    def sections(fields: Sequence[TemplateField], project: FillProject) -> list[CheckItem]:
        out = []
        for section in profile.sections:
            if section.title.casefold() not in wanted or not section.keys:
                continue
            if all(_blank(project.values.get(k)) for k in section.keys):
                out.append(
                    CheckItem(
                        section.keys[0],
                        section.title,
                        Severity.BLOCKING,
                        "mode:section",
                        f"The {section.title} section is empty ({mode}).",
                        f"What should go in the {section.title} section?",
                    )
                )
        return out

    return sections


def _matching(fields: Sequence[TemplateField], words: list[str]) -> list[TemplateField]:
    return [f for f in fields if any(_is(f, w) for w in words)]


def _is(field_: TemplateField, word: str) -> bool:
    return word in field_.key.casefold() or word in field_.label.casefold()


def _blank(value: FieldValue | None) -> bool:
    return value is None or value.value in (None, "", [])


def _text(value: FieldValue | None) -> str:
    if value is None or value.value is None:
        return ""
    if isinstance(value.value, list):
        return " ".join(
            " ".join(str(v) for v in item.values()) if isinstance(item, dict) else str(item)
            for item in value.value
        )
    return str(value.value)


_YEAR = re.compile(r"(?:\d{1,2}[/.])?\d{4}|[A-Za-z]+\.? \d{4}")


def _row_dates(rows: object) -> list[tuple[int, int]]:
    """Each row's start and end as months since year 0, from the first and last date
    written in it ("2021 - 2023", "Mar 2022 - Jun 2024"). Rows with no date are left
    out."""
    if not isinstance(rows, list):
        return []
    found = []
    for row in rows:
        text = " ".join(str(v) for v in row.values()) if isinstance(row, dict) else str(row)
        # "Intern 2023" is not a month: then the year alone.
        dates = [
            parse_date(m.group(0)) or parse_date(m.group(0)[-4:]) for m in _YEAR.finditer(text)
        ]
        known = [d for d in dates if d is not None]
        if known:
            start, end = known[0], known[-1]
            found.append((start.year * 12 + start.month, end.year * 12 + end.month))
    return found


def _out_of_order(dates: list[tuple[int, int]], max_gap: int) -> bool:
    if len(dates) < 2:
        return False
    starts = [start for start, _end in dates]
    newest_first = all(a >= b for a, b in pairwise(starts))
    oldest_first = all(a <= b for a, b in pairwise(starts))
    if not (newest_first or oldest_first):
        return True
    if not max_gap:
        return False
    in_time = sorted(dates)
    return any(
        later_start - earlier_end > max_gap
        for (_s, earlier_end), (later_start, _e) in pairwise(in_time)
    )
