"""Quality signals beyond exact duplicates: near-duplicates, boilerplate, OCR
artifacts and documents that look cut off.

Near-duplicates are found with MinHash over word 5-grams and banded LSH, then every
candidate pair is confirmed by its MinHash similarity estimate, so the result does
not depend on the order documents arrive in beyond "the first one is the original".
numpy is used when present (it ships with the app's dev environment); without it a
pure-Python path gives identical results, only slower.

The heuristics here (boilerplate, OCR artifacts, incompleteness) are *indicators*:
the reports label them as estimates, never as measured defects.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501

from __future__ import annotations

import re
import zlib
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

try:  # optional acceleration
    import numpy as _np
except ImportError:  # pragma: no cover - exercised only without numpy
    _np = None

_WORDS = re.compile(r"\w+", re.UNICODE)
_PRIME = (1 << 31) - 1  # Mersenne prime; a*h + b stays below 2**62, so uint64 never wraps
NUM_PERM = 64
BANDS, ROWS = 16, 4  # 16 bands x 4 rows: pairs above ~0.6 Jaccard almost always meet
SHINGLE = 5


def _shingles(text: str, size: int = SHINGLE) -> set[int]:
    words = [w.casefold() for w in _WORDS.findall(text)]
    if len(words) < size:
        return {zlib.crc32(" ".join(words).encode("utf-8"))} if words else set()
    return {
        zlib.crc32(" ".join(words[i : i + size]).encode("utf-8"))
        for i in range(len(words) - size + 1)
    }


def _permutations(seed: int = 1234) -> tuple[list[int], list[int]]:
    """Fixed seed: the same documents always give the same signatures."""
    import random

    rng = random.Random(seed)
    return (
        [rng.randrange(1, _PRIME) for _ in range(NUM_PERM)],
        [rng.randrange(0, _PRIME) for _ in range(NUM_PERM)],
    )


# h -> (a*h + b) mod p with a, b < p and h reduced mod p: a universal hash family. With
# p = 2**31 - 1 every product is below 2**62, so numpy's uint64 arithmetic is exact and
# the numpy and pure-Python paths give identical signatures. (A 61-bit prime with
# 32-bit inputs would almost never wrap, and every "permutation" would pick the same
# minimum -- signatures of unrelated documents would then look alike.)
_A, _B = _permutations()


def minhash(shingles: set[int]) -> tuple[int, ...]:
    if not shingles:
        return tuple([_PRIME] * NUM_PERM)
    if _np is not None:
        hs = _np.fromiter((h % _PRIME for h in shingles), dtype=_np.uint64, count=len(shingles))
        a = _np.array(_A, dtype=_np.uint64)
        b = _np.array(_B, dtype=_np.uint64)
        vals = (hs[:, None] * a[None, :] + b[None, :]) % _np.uint64(_PRIME)
        return tuple(int(v) for v in vals.min(axis=0))
    reduced = [h % _PRIME for h in shingles]
    return tuple(
        min((h * ai + bi) % _PRIME for h in reduced) for ai, bi in zip(_A, _B, strict=True)
    )


def similarity(sig1: tuple[int, ...], sig2: tuple[int, ...]) -> float:
    return sum(x == y for x, y in zip(sig1, sig2, strict=True)) / NUM_PERM


@dataclass
class NearDuplicates:
    duplicate_of: dict[str, str] = field(
        default_factory=dict
    )  # later doc -> first doc of its cluster
    clusters: int = 0
    pairs_checked: int = 0


def find_near_duplicates(
    docs: Iterable[tuple[str, str]], threshold: float = 0.85
) -> NearDuplicates:
    """`docs` yields (id, text) in a stable order. Exact duplicates are left to the
    exact check: two identical texts are reported here too, but callers count exact
    duplicates first."""
    buckets: dict[tuple[int, bytes], list[int]] = defaultdict(list)
    ids: list[str] = []
    sigs: list[tuple[int, ...]] = []
    parent: list[int] = []

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    result = NearDuplicates()
    for doc_id, text in docs:
        sh = _shingles(text)
        if not sh:
            continue
        sig = minhash(sh)
        idx = len(ids)
        ids.append(doc_id)
        sigs.append(sig)
        parent.append(idx)
        candidates: set[int] = set()
        for band in range(BANDS):
            key = (band, repr(sig[band * ROWS : (band + 1) * ROWS]).encode())
            candidates.update(buckets[key])
            buckets[key].append(idx)
        for other in sorted(candidates):
            result.pairs_checked += 1
            if similarity(sig, sigs[other]) >= threshold:
                ri, ro = find(idx), find(other)
                if ri != ro:
                    parent[max(ri, ro)] = min(ri, ro)  # the earlier document stays the root
    members: dict[int, list[int]] = defaultdict(list)
    for i in range(len(ids)):
        members[find(i)].append(i)
    for root, group in members.items():
        if len(group) > 1:
            result.clusters += 1
            for i in group:
                if i != root:
                    result.duplicate_of[ids[i]] = ids[root]
    return result


_SEPARATOR_LINE = re.compile(r"^[=\-_*#~]{3,}$")


class BoilerplateCounter:
    """Lines repeated across many documents (agency letterheads, sign-offs, "===")."""

    def __init__(self, min_len: int = 8) -> None:
        self.min_len = min_len
        self.docs = 0
        self.line_docs: Counter[str] = Counter()
        self._line_chars: Counter[str] = Counter()
        self.total_chars = 0

    def add(self, text: str) -> None:
        self.docs += 1
        self.total_chars += len(text)
        seen = set()
        for line in text.split("\n"):
            line = line.strip()
            if line and _SEPARATOR_LINE.match(line):
                line = "=== (separator line)"
            if len(line) >= self.min_len or (line and set(line) <= set("=-_*#~ .")):
                if line not in seen:
                    seen.add(line)
                    self.line_docs[line] += 1
                self._line_chars[line] += len(line)

    def report(self, min_share: float, top: int = 20) -> dict[str, object]:
        threshold = max(2, int(self.docs * min_share))
        common = [(line, n) for line, n in self.line_docs.most_common() if n >= threshold]
        chars = sum(self._line_chars[line] for line, _ in common)
        return {
            "documents": self.docs,
            "repeated_lines": len(common),
            "min_documents_for_boilerplate": threshold,
            "boilerplate_char_share": round(chars / self.total_chars, 4)
            if self.total_chars
            else 0.0,
            "documents_with_boilerplate_estimate": None,  # filled by the caller in a second look
            "top": [
                {"line": line[:160], "documents": n, "share": round(n / self.docs, 4)}
                for line, n in common[:top]
            ],
        }


_SINGLE_CHARS = re.compile(r"(?:^|\s)(\S)(?=\s|$)")
_ODD_SYMBOLS = re.compile(
    r"[|\u00a6\u00a7\u00a4~^`]{2,}|[^\w\s.,;:!?()\[\]{}\"'\u00ab\u00bb\u060c\u061b\u061f\-\u2013\u2014/%&@#*+=<>\u2026\u2018\u2019\u201c\u201d]{3,}"
)


def ocr_artifact_score(text: str) -> float:
    """Share of tokens that look like OCR debris: isolated single characters and
    runs of stray symbols. Clean prose scores near 0; a bad scan well above 0.1."""
    tokens = text.split()
    if not tokens:
        return 0.0
    singles = sum(1 for t in tokens if len(t) == 1 and t.isalpha())
    odd = len(_ODD_SYMBOLS.findall(text))
    return (singles + odd) / len(tokens)


_TERMINAL = re.compile(r"[.!?\u061f\u3002\u2026\u00bb\"\u201d)\]:;\u061b=]\s*$")


_SEPARATOR = re.compile(r"^[\s=\-_*#~.]+$")


def strip_signature(text: str) -> str:
    """Drop trailing separator lines and short sign-offs (news agencies end items with
    "=====" and an editor's initials such as "ل.خ"), which are not the document's last
    sentence."""
    lines = text.rstrip().split("\n")
    while lines and (_SEPARATOR.match(lines[-1]) or len(lines[-1].strip()) <= 6):
        lines.pop()
    body = "\n".join(lines).rstrip()
    # a separator and sign-off can also sit at the end of the last line itself
    return re.sub(r"\s*[=\-_*]{3,}\s*\S{0,8}\s*$", "", body).rstrip()


def looks_incomplete(text: str) -> bool:
    """Ends without closing punctuation, or with an explicit truncation mark, once
    separators and sign-offs are set aside. An estimate: a headline-style report can
    legitimately end without a full stop."""
    t = strip_signature(text)
    if not t:
        return False
    if t.endswith(("...", "\u2026", "[...]", "(\u2026)")) and len(t) > 200:
        return True
    return not _TERMINAL.search(t[-3:]) and not t[-1].isdigit()
