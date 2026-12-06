"""Split pages into overlapping, token-bounded chunks that keep page ranges
(processing.chunk_size_tokens / chunk_overlap_tokens)."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from offline_analyzer.core.models import Chunk, ExtractedPage

TokenCounter = Callable[[str], int]

_PARAGRAPH = re.compile(r"\n\s*\n")
# Arabic question mark and full stop end a sentence just as "?" and "." do.
_SENTENCE_END = re.compile(r"(?<=[.!?؟۔…])\s+")  # noqa: RUF001
_WORD = re.compile(r"\S+")


@dataclass(frozen=True, slots=True)
class _Unit:
    """The smallest piece that is never split further; always within the limit."""

    text: str
    page: int
    tokens: int
    sep: str


def chunk_pages(
    pages: Sequence[ExtractedPage],
    *,
    document_id: str,
    count_tokens: TokenCounter,
    chunk_size_tokens: int,
    chunk_overlap_tokens: int,
) -> list[Chunk]:
    """Pack pages into chunks of at most `chunk_size_tokens`, overlapping by about
    `chunk_overlap_tokens`, with each chunk carrying the page range it came from.

    Splitting prefers paragraph boundaries, then sentences, then words, and only
    cuts inside a word when that word alone exceeds the limit.
    """
    if chunk_size_tokens <= 0:
        raise ValueError("chunk_size_tokens must be positive")
    if not 0 <= chunk_overlap_tokens < chunk_size_tokens:
        raise ValueError("chunk_overlap_tokens must be >= 0 and smaller than chunk_size_tokens")

    # Text too large to keep whole is broken down to the stride, not the full limit,
    # so a carried overlap and a fresh unit always fit together in one chunk.
    stride = chunk_size_tokens - chunk_overlap_tokens
    units = [unit for page in pages for unit in _page_units(page, count_tokens, stride)]

    chunks: list[Chunk] = []
    carry: list[_Unit] = []
    index = 0
    while index < len(units):
        taken: list[_Unit] = []
        tokens = sum(unit.tokens for unit in carry)
        while index < len(units) and tokens + units[index].tokens <= chunk_size_tokens:
            tokens += units[index].tokens
            taken.append(units[index])
            index += 1
        if not taken:
            # The next unit does not fit even beside the overlap. Drop the overlap
            # rather than emit a chunk with nothing new in it -- or nothing at all.
            carry = []
            taken.append(units[index])
            index += 1

        # Unit counts are summed while packing; the joined text can tokenise slightly
        # differently, so confirm against the real text and give pieces back if needed.
        text = _join(carry + taken)
        total = count_tokens(text)
        while total > chunk_size_tokens and (len(taken) > 1 or carry):
            if len(taken) > 1:
                taken.pop()
                index -= 1
            else:
                carry.pop(0)
            text = _join(carry + taken)
            total = count_tokens(text)

        covered = carry + taken
        chunks.append(
            Chunk(
                document_id=document_id,
                index=len(chunks),
                text=text,
                page_start=min(unit.page for unit in covered),
                page_end=max(unit.page for unit in covered),
                token_count=total,
            )
        )

        # Only text already emitted is carried forward, so the read position never
        # moves back and no unit can be skipped or repeated into oblivion.
        carry = (
            _carry(
                covered,
                chunk_overlap_tokens,
                units[index].tokens,
                chunk_size_tokens,
                count_tokens,
            )
            if index < len(units)
            else []
        )

    return chunks


def _page_units(page: ExtractedPage, count_tokens: TokenCounter, limit: int) -> list[_Unit]:
    units: list[_Unit] = []
    for paragraph in _PARAGRAPH.split(page.text):
        stripped = paragraph.strip()
        if not stripped:
            continue
        for offset, (sep, piece) in enumerate(_fit(stripped, count_tokens, limit)):
            units.append(
                _Unit(
                    text=piece,
                    page=page.number,
                    tokens=count_tokens(piece),
                    sep="\n\n" if offset == 0 else sep,
                )
            )
    return units


def _fit(text: str, count_tokens: TokenCounter, limit: int) -> list[tuple[str, str]]:
    """Break `text` down until every piece fits, as (separator, piece) pairs."""
    if count_tokens(text) <= limit:
        return [("", text)]

    pieces: list[tuple[str, str]] = []
    for sentence in _SENTENCE_END.split(text):
        stripped = sentence.strip()
        if not stripped:
            continue
        if count_tokens(stripped) <= limit:
            pieces.append((" ", stripped))
        else:
            pieces.extend(_fit_words(stripped, count_tokens, limit))
    return pieces


def _fit_words(text: str, count_tokens: TokenCounter, limit: int) -> list[tuple[str, str]]:
    pieces: list[tuple[str, str]] = []
    current: list[str] = []

    def flush() -> None:
        nonlocal current
        pieces.extend((" ", piece) for piece in _within(current, count_tokens, limit))
        current = []

    for word in text.split():
        if count_tokens(word) > limit:
            flush()
            # Joined with "" so a split URL or identifier keeps its exact characters.
            for offset, part in enumerate(_fit_characters(word, count_tokens, limit)):
                pieces.append((" " if offset == 0 else "", part))
            continue
        current.append(word)
    flush()
    return pieces


def _within(words: list[str], count_tokens: TokenCounter, limit: int) -> list[str]:
    """`words` joined by spaces, in as few parts as fit: each the longest run that does.

    Measured as joined text, never as a sum of words counted one at a time: a
    tokenizer reads " word" differently from "word", so the sum runs low. A 20,000-line
    log with no blank lines or full stops is cut this way end to end, and summed
    pieces came out at up to 874 tokens against a 680 budget.
    """
    parts: list[str] = []
    rest = words
    while rest:
        # Every word is at least one token, so no more than `limit` of them can fit:
        # the search never measures more text than one part could hold.
        window = rest[:limit]
        cut = len(window)
        if count_tokens(" ".join(window)) > limit:
            # The longest prefix that fits; one word always does, so this ends.
            low, high, cut = 2, len(window) - 1, 1
            while low <= high:
                middle = (low + high) // 2
                if count_tokens(" ".join(window[:middle])) <= limit:
                    cut, low = middle, middle + 1
                else:
                    high = middle - 1
        parts.append(" ".join(rest[:cut]))
        rest = rest[cut:]
    return parts


def _fit_characters(word: str, count_tokens: TokenCounter, limit: int) -> list[str]:
    parts: list[str] = []
    rest = word
    while rest:
        if count_tokens(rest) <= limit:
            parts.append(rest)
            break
        low, high, cut = 1, len(rest) - 1, 1
        while low <= high:
            middle = (low + high) // 2
            if count_tokens(rest[:middle]) <= limit:
                cut = middle
                low = middle + 1
            else:
                high = middle - 1
        parts.append(rest[:cut])
        rest = rest[cut:]
    return parts


def _join(units: Sequence[_Unit]) -> str:
    if not units:
        return ""
    parts = [units[0].text]
    parts.extend(unit.sep + unit.text for unit in units[1:])
    return "".join(parts)


def _carry(
    covered: Sequence[_Unit],
    overlap_tokens: int,
    next_tokens: int,
    limit: int,
    count_tokens: TokenCounter,
) -> list[_Unit]:
    """Take the tail of the emitted chunk to repeat at the head of the next one.

    A whole paragraph is often larger than the overlap budget, so the paragraph the
    chunk ended on is cut finer and only its tail is carried. The budget always leaves
    room for the next unread unit, so the next chunk cannot be filled by overlap alone.
    """
    budget = min(overlap_tokens, limit - next_tokens)
    if budget <= 0:
        return []

    carried: list[_Unit] = []
    total = 0
    for unit in reversed(covered):
        if total + unit.tokens <= budget:
            carried.insert(0, unit)
            total += unit.tokens
            continue
        tail = _tail(unit, budget - total, count_tokens)
        if tail is not None:
            carried.insert(0, tail)
        break
    return carried


def _tail(unit: _Unit, budget: int, count_tokens: TokenCounter) -> _Unit | None:
    """The last `budget` tokens of a unit, cut on a word boundary where one exists."""
    if budget <= 0:
        return None
    total = 0
    cut: int | None = None
    for match in reversed(list(_WORD.finditer(unit.text))):
        tokens = count_tokens(match.group())
        if total + tokens > budget:
            break
        total += tokens
        cut = match.start()
    if cut is None:
        cut = _character_cut(unit.text, budget, count_tokens)
    if cut is None or cut >= len(unit.text):
        return None
    text = unit.text[cut:]
    return _Unit(text=text, page=unit.page, tokens=count_tokens(text), sep=unit.sep)


def _character_cut(text: str, budget: int, count_tokens: TokenCounter) -> int | None:
    """Smallest offset whose suffix still fits, for a single token bigger than the budget."""
    low, high = 0, len(text) - 1
    cut: int | None = None
    while low <= high:
        middle = (low + high) // 2
        if count_tokens(text[middle:]) <= budget:
            cut = middle
            high = middle - 1
        else:
            low = middle + 1
    return cut
