"""Profile a dataset as it was downloaded, before anything is changed.

`DatasetProfile` is fed one record at a time and keeps only counters, so the same
code profiles the original and the cleaned data and the two are comparable.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .cleaning import count_words, dedup_key, invalid_char_count
from .discovery import Record
from .statistics import TextStats

#: Rows sampled per column to infer its type; enough to tell int from text.
TYPE_SAMPLE = 2000

_SCRIPTS = (
    ("arabic", re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]")),
    ("latin", re.compile(r"[A-Za-z\u00c0-\u024f]")),
    ("digit", re.compile(r"[0-9\u0660-\u0669\u06f0-\u06f9]")),
    ("whitespace", re.compile(r"\s")),
)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?.*)?$")


def char_distribution(text: str) -> Counter[str]:
    """Characters by kind: arabic / latin / digit / whitespace / punctuation / other."""
    counts: Counter[str] = Counter()
    rest = len(text)
    for name, pattern in _SCRIPTS:
        n = len(pattern.findall(text))
        counts[name] += n
        rest -= n
    punct = sum(1 for ch in text if unicodedata.category(ch).startswith("P"))
    counts["punctuation"] += punct
    counts["other"] += max(0, rest - punct)
    return counts


def value_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    s = str(value).strip()
    if s == "":
        return "empty"
    if re.fullmatch(r"[+-]?\d+", s):
        return "int"
    if re.fullmatch(r"[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?", s):
        return "float"
    if s.lower() in ("true", "false"):
        return "bool"
    if _DATE.match(s):
        return "date"
    return "string"


def is_missing(value: Any) -> bool:
    return (
        value is None
        or (isinstance(value, str) and value.strip() == "")
        or value == []
        or value == {}
    )


@dataclass
class ColumnProfile:
    present: int = 0
    missing: int = 0
    types: Counter[str] = field(default_factory=Counter)

    def dominant_type(self) -> str:
        real = {t: n for t, n in self.types.items() if t not in ("null", "empty")}
        if not real:
            return "empty"
        if set(real) <= {"int", "float"} and "float" in real:
            return "float"
        return max(real, key=real.get)  # type: ignore[arg-type]


@dataclass
class DatasetProfile:
    name: str
    records: int = 0
    malformed: int = 0
    empty: int = 0
    duplicates: int = 0
    invalid_text: int = 0  # records with replacement chars / controls / mojibake
    missing_text: int = 0
    encoding_errors: int = 0
    text: TextStats = field(default_factory=TextStats)
    chars: Counter[str] = field(default_factory=Counter)
    columns: dict[str, ColumnProfile] = field(default_factory=dict)
    text_sources: Counter[str] = field(default_factory=Counter)
    _seen: set[bytes] = field(default_factory=set, repr=False)
    _typed_rows: int = 0
    structured: int = 0  # records that had fields

    def add(self, record: Record, text: str | None = None) -> None:
        """Count one record. `text` overrides record.text (used for cleaned text)."""
        self.records += 1
        body = record.text if text is None else text
        if record.malformed is not None:
            self.malformed += 1
            return
        self.encoding_errors += record.encoding_errors
        if record.fields is not None:
            self._add_fields(record.fields)
        if record.text_source:
            self.text_sources[record.text_source] += 1
        if body is None:
            self.missing_text += 1
            return
        if not body.strip():
            self.empty += 1
        else:
            key = hashlib.sha1(dedup_key(body).encode("utf-8")).digest()
            if key in self._seen:
                self.duplicates += 1
            else:
                self._seen.add(key)
        if invalid_char_count(body) or record.encoding_errors:
            self.invalid_text += 1
        self.text.add(body, count_words(body))
        self.chars.update(char_distribution(body))

    def _add_fields(self, fields: dict[str, Any]) -> None:
        self.structured += 1
        sample = self._typed_rows < TYPE_SAMPLE
        self._typed_rows += 1
        for name, value in fields.items():
            col = self.columns.setdefault(name, ColumnProfile())
            col.present += 1
            if is_missing(value):
                col.missing += 1
            if sample:
                col.types[value_type(value)] += 1

    def column_missing(self, name: str) -> int:
        """Records where the field is absent, null or empty."""
        col = self.columns[name]
        return col.missing + (self.structured - col.present)

    def summary(self) -> dict[str, Any]:
        total_chars = sum(self.chars.values()) or 1
        return {
            "name": self.name,
            "records": self.records,
            "malformed_records": self.malformed,
            "empty_records": self.empty,
            "duplicate_records": self.duplicates,
            "records_with_invalid_text": self.invalid_text,
            "records_without_text": self.missing_text,
            "undecodable_bytes": self.encoding_errors,
            "length": self.text.summary(),
            "character_distribution": {
                k: {"count": v, "share": round(v / total_chars, 4)}
                for k, v in self.chars.most_common()
            },
            "text_taken_from": dict(self.text_sources),
            "columns": {
                name: {
                    "type": col.dominant_type(),
                    "missing": self.column_missing(name),
                    "missing_share": round(self.column_missing(name) / self.structured, 4)
                    if self.structured
                    else 0.0,
                    "types_seen": dict(col.types),
                }
                for name, col in self.columns.items()
            },
        }
