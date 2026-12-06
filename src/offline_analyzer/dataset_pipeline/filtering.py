"""Decide, record by record, whether a cleaned record is kept -- and if not, why.

Every reason that applies is recorded, not only the first, so a report can say
"412 records were too short, 37 of them also duplicates". The record's primary
reason (the first in REASON_ORDER) is what the summary counts it under.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from offline_analyzer.processing.language import detect_language

from .cleaning import count_words, dedup_key, invalid_char_count
from .config import FilterConfig

#: Order in which a record's reasons are ranked. Structural failures come first:
#: a malformed record is reported as malformed, not also as "empty".
REASON_ORDER = (
    "malformed",
    "invalid_encoding",
    "missing_metadata",
    "empty",
    "duplicate",
    "near_duplicate",
    "too_short_chars",
    "too_long_chars",
    "too_few_words",
    "too_many_words",
    "language",
)

#: Summary groups, matching the terminal report.
REASON_GROUP = {
    "malformed": "invalid",
    "invalid_encoding": "invalid",
    "missing_metadata": "invalid",
    "empty": "empty",
    "duplicate": "duplicate",
    "near_duplicate": "duplicate",
    "too_short_chars": "filtered",
    "too_long_chars": "filtered",
    "too_few_words": "filtered",
    "too_many_words": "filtered",
    "language": "filtered",
}


@dataclass
class Verdict:
    keep: bool
    reasons: list[str]
    details: dict[str, object]

    @property
    def primary(self) -> str | None:
        return self.reasons[0] if self.reasons else None


def length_reasons(text: str, config: FilterConfig) -> list[str]:
    chars, words = len(text), count_words(text)
    reasons = []
    if config.min_chars and chars < config.min_chars:
        reasons.append("too_short_chars")
    if config.max_chars and chars > config.max_chars:
        reasons.append("too_long_chars")
    if config.min_words and words < config.min_words:
        reasons.append("too_few_words")
    if config.max_words and words > config.max_words:
        reasons.append("too_many_words")
    return reasons


def invalid_ratio(text: str) -> float:
    return invalid_char_count(text) / len(text) if text else 0.0


class RecordFilter:
    """Stateful because duplicates are: the first copy is kept, later ones rejected.

    Duplicate detection is global across all files of a run, which is what "duplicate
    records in the dataset" means. Keys are SHA-1 digests (20 bytes each), so millions
    of records fit in memory.
    """

    def __init__(self, config: FilterConfig) -> None:
        self.config = config
        self._seen: dict[bytes, str] = {}

    def check(
        self,
        text: str | None,
        *,
        malformed: str | None = None,
        encoding_errors: int = 0,
        missing_metadata: list[str] | None = None,
        reject_missing_metadata: bool = False,
        near_duplicate_of: str | None = None,
        location: str = "",
    ) -> Verdict:
        cfg = self.config
        found: list[str] = []
        details: dict[str, object] = {}
        if malformed is not None or text is None:
            found.append("malformed")
            details["malformed"] = malformed or "no text field"
        else:
            ratio = (invalid_char_count(text) + encoding_errors) / max(1, len(text))
            if text and ratio > cfg.max_invalid_char_ratio:
                found.append("invalid_encoding")
                details["invalid_char_ratio"] = round(ratio, 4)
            if missing_metadata and reject_missing_metadata:
                found.append("missing_metadata")
                details["missing_metadata"] = missing_metadata
            if not text.strip():
                found.append("empty")
            else:
                key = hashlib.sha1(dedup_key(text).encode("utf-8")).digest()
                first = self._seen.get(key)
                if first is not None:
                    found.append("duplicate")
                    details["duplicate_of"] = first
                else:
                    self._seen[key] = location
                if near_duplicate_of is not None:
                    found.append("near_duplicate")
                    details["near_duplicate_of"] = near_duplicate_of
                found.extend(length_reasons(text, cfg))
                if cfg.languages:
                    lang = detect_language(text)
                    details["language"] = lang
                    if lang is not None and lang not in cfg.languages:
                        found.append("language")
        found.sort(key=REASON_ORDER.index)
        return Verdict(keep=not self._is_rejected(found), reasons=found, details=details)

    def _is_rejected(self, reasons: list[str]) -> bool:
        cfg = self.config
        for reason in reasons:
            if reason in ("malformed", "missing_metadata"):
                return True
            if reason == "invalid_encoding" and cfg.drop_invalid:
                return True
            if reason == "empty" and cfg.drop_empty:
                return True
            if reason == "duplicate" and cfg.drop_duplicates:
                return True
            if reason == "near_duplicate" and cfg.drop_near_duplicates:
                return True
            if reason in (
                "too_short_chars",
                "too_long_chars",
                "too_few_words",
                "too_many_words",
                "language",
            ):
                return True
        return False
