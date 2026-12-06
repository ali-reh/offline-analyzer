"""Comparing two versions of a document (TF26): by field, and by paragraph.

By field: each field's value in the two versions, as added, removed, changed or the
same. By paragraph: the two files' text, paragraph by paragraph, matched with
difflib; a changed paragraph also carries its words marked, so a screen can show
exactly which words went and came. Text is compared as written: Arabic and other
right-to-left text is never reordered, only marked.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field
from typing import Literal

from offline_analyzer.core.models import FieldValue, ProjectVersion, TemplateField

State = Literal["same", "added", "removed", "changed"]


@dataclass(frozen=True)
class FieldDiff:
    key: str
    label: str
    before: str
    after: str
    state: State


@dataclass(frozen=True)
class WordRun:
    text: str
    #: same, added (only in the newer version) or removed (only in the older).
    state: Literal["same", "added", "removed"]


@dataclass(frozen=True)
class ParagraphDiff:
    state: State
    before: str
    after: str
    #: For a changed paragraph: its words, each run marked.
    words: list[WordRun] = field(default_factory=list)


@dataclass(frozen=True)
class Comparison:
    older: ProjectVersion
    newer: ProjectVersion
    fields: list[FieldDiff]
    paragraphs: list[ParagraphDiff]

    @property
    def changed_fields(self) -> list[FieldDiff]:
        return [f for f in self.fields if f.state != "same"]


def compare_fields(
    fields: list[TemplateField], older: ProjectVersion, newer: ProjectVersion
) -> list[FieldDiff]:
    out = []
    for item in fields:
        if item.leave_blank:
            continue
        before = _shown(older.values.get(item.key))
        after = _shown(newer.values.get(item.key))
        state: State = (
            "same"
            if before == after
            else "added"
            if not before
            else "removed"
            if not after
            else "changed"
        )
        out.append(FieldDiff(item.key, item.label, before, after, state))
    return out


def compare_paragraphs(older: str, newer: str) -> list[ParagraphDiff]:
    before = [line for line in older.splitlines() if line.strip()]
    after = [line for line in newer.splitlines() if line.strip()]
    out: list[ParagraphDiff] = []
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    for op, a1, a2, b1, b2 in matcher.get_opcodes():
        if op == "equal":
            out += [ParagraphDiff("same", line, line) for line in before[a1:a2]]
        elif op == "delete":
            out += [ParagraphDiff("removed", line, "") for line in before[a1:a2]]
        elif op == "insert":
            out += [ParagraphDiff("added", "", line) for line in after[b1:b2]]
        else:  # replace: pair them up, the rest added or removed
            olds, news = before[a1:a2], after[b1:b2]
            for index in range(max(len(olds), len(news))):
                old = olds[index] if index < len(olds) else ""
                new = news[index] if index < len(news) else ""
                if old and new:
                    out.append(ParagraphDiff("changed", old, new, words(old, new)))
                elif old:
                    out.append(ParagraphDiff("removed", old, ""))
                else:
                    out.append(ParagraphDiff("added", "", new))
    return out


def words(old: str, new: str) -> list[WordRun]:
    """The two texts' words, with what went and what came marked."""
    a, b = old.split(), new.split()
    runs: list[WordRun] = []
    for op, a1, a2, b1, b2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "equal":
            runs.append(WordRun(" ".join(a[a1:a2]), "same"))
            continue
        if a2 > a1:
            runs.append(WordRun(" ".join(a[a1:a2]), "removed"))
        if b2 > b1:
            runs.append(WordRun(" ".join(b[b1:b2]), "added"))
    return runs


def _shown(value: FieldValue | None) -> str:
    if value is None or value.value in (None, "", []):
        return ""
    if isinstance(value.value, list):
        return "; ".join(
            json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v)
            for v in value.value
        )
    return str(value.value)
