"""Running statistics that never hold the records themselves.

Lengths are kept as compact integer arrays (4 bytes each), so medians and
percentiles are exact even for millions of records.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Distribution:
    """count / sum / min / max / mean / median / p10 / p90 of one measure."""

    values: array = field(default_factory=lambda: array("I"))
    total: int = 0

    def add(self, value: int) -> None:
        self.values.append(min(max(value, 0), 2**32 - 1))
        self.total += value

    @property
    def count(self) -> int:
        return len(self.values)

    def summary(self) -> dict[str, Any]:
        if not self.values:
            return {
                "count": 0,
                "total": 0,
                "mean": None,
                "min": None,
                "max": None,
                "median": None,
                "p10": None,
                "p90": None,
            }
        ordered = sorted(self.values)
        n = len(ordered)

        def pct(p: float) -> int:
            return ordered[min(n - 1, round(p * (n - 1)))]

        return {
            "count": n,
            "total": self.total,
            "mean": round(self.total / n, 2),
            "min": ordered[0],
            "max": ordered[-1],
            "median": pct(0.5),
            "p10": pct(0.1),
            "p90": pct(0.9),
        }


@dataclass
class TextStats:
    """Characters, words and UTF-8 bytes of a set of documents."""

    chars: Distribution = field(default_factory=Distribution)
    words: Distribution = field(default_factory=Distribution)
    bytes: Distribution = field(default_factory=Distribution)

    def add(self, text: str, words: int) -> None:
        self.chars.add(len(text))
        self.words.add(words)
        self.bytes.add(len(text.encode("utf-8")))

    def summary(self) -> dict[str, Any]:
        return {
            "documents": self.chars.count,
            "characters": self.chars.summary(),
            "words": self.words.summary(),
            "utf8_bytes": self.bytes.summary(),
        }


def sizes(n_bytes: int) -> dict[str, float | int]:
    return {"bytes": n_bytes, "kb": round(n_bytes / 1024, 2), "mb": round(n_bytes / 1024**2, 3)}


def human_size(n_bytes: int) -> str:
    for unit, factor in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if n_bytes >= factor:
            return f"{n_bytes / factor:.2f} {unit}"
    return f"{n_bytes} B"


def pct(part: int | float, whole: int | float) -> float:
    return round(100.0 * part / whole, 2) if whole else 0.0
