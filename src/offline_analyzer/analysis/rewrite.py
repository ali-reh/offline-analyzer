"""Restructure a document's own writing: paragraphs, headings, numbered clauses.

The other meaning of "reorganise". OA-22 moves files between folders; this fixes a
scan that came out as one unbroken block, minutes with no headings, a contract whose
clauses run together.

Pure: text in, text out, no storage and no document. `RewriteService` decides what to
do with the result, which keeps the rule that matters most testable on its own --
**nothing may be invented**. A language model asked to tidy a contract will, given the
chance, smooth over a gap by filling it, and a contract with an invented clause is
worse than a badly formatted one. `unsupported_sentences` below is the check, and the
service drops what it names.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence

from offline_analyzer.config.settings import LlmSection
from offline_analyzer.core.models import Chunk, RewriteLevel
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.processing.cleaning import fold_for_search, normalize_arabic

logger = logging.getLogger(__name__)

SYSTEM = (
    "You restructure documents. You never add, remove or reorder what they say. "
    "You answer with the restructured text and nothing else."
)

#: What each level lets the model do, dropped into the prompt.
INSTRUCTION: dict[RewriteLevel, str] = {
    RewriteLevel.TIDY: (
        "Break it into paragraphs and give each part a short heading. "
        "Do not number anything and do not move any text."
    ),
    RewriteLevel.SECTIONS: (
        "Give each part a titled section and number the clauses within it. "
        "Sections and clauses must stay in the order they appear."
    ),
}

#: Words a restructuring may introduce without having invented anything: the
#: scaffolding of a document rather than its content. Everything else in the output
#: has to come from the input.
STRUCTURAL_WORDS: frozenset[str] = frozenset(
    {
        "section", "sections", "clause", "clauses", "article", "articles",
        "part", "parts", "paragraph", "paragraphs", "appendix", "schedule",
        "heading", "introduction", "summary", "and", "or", "the", "a", "an",
        "of", "to", "in", "for", "on", "by", "with", "at", "as", "is", "are",
        "this", "that", "these", "those", "it", "its",
        # Arabic scaffolding, folded the way `_words` folds
        "القسم", "البند", "المادة", "الفقرة", "الجزء", "الملحق", "المقدمة",
        "و", "او", "في", "من", "الى", "على", "هذا", "هذه", "ذلك",
    }
)  # fmt: skip

#: A line that is part of a table rather than prose. Tables survive a rewrite
#: untouched: a model asked to tidy one will reflow it into sentences, and a rate
#: card turned into a paragraph has lost the thing that made it useful.
_TABLE_LINE = re.compile(r"(\|.*\|)|(\S+\t+\S+)")
_SENTENCE_END = re.compile(r"(?<=[.!?؟۔])\s+|\n+")  # noqa: RUF001
_WORD = re.compile(r"\w+", re.UNICODE)
#: A clause number at the head of a sentence: "1.", "2.3.", "(4)", "5)". The trailing
#: "." or ")" is required, so "10 percent" and "1.5 million" are still amounts.
_CLAUSE_NUMBER = re.compile(r"^\s*\(?\d+(?:\.\d+)*[.)](?=\s|$)")


def looks_like_table(block: str) -> bool:
    """Whether a block is tabular. Two lines or more, most of them table-shaped:
    one pipe in a sentence is punctuation, a column of them is a table."""
    lines = [line for line in block.splitlines() if line.strip()]
    if len(lines) < 2:
        return False
    return sum(1 for line in lines if _TABLE_LINE.search(line)) >= len(lines) / 2


def sentences(text: str) -> list[str]:
    """Split on sentence ends and line breaks, keeping headings -- which have no full
    stop -- as units of their own, because a heading is exactly where invention hides."""
    return [part.strip() for part in _SENTENCE_END.split(text) if part.strip()]


def unsupported_sentences(source: str, rewritten: str) -> list[str]:
    """Sentences in `rewritten` that the source does not support.

    A sentence counts as supported when every one of its words appears in the source,
    ignoring the structural vocabulary a restructuring is allowed to introduce.

    Stricter than "the sentence appears verbatim", which no real rewrite would pass,
    and much stricter than "some of it overlaps", which would let a model bolt an
    invented clause onto a quoted one. Words are folded the way the search index folds
    them, so an Arabic word respelled by the model still counts as the same word.

    The strictness costs something, knowingly: a heading reading "Maintenance" over a
    clause that says "maintain" is treated as unsupported and dropped. That is the
    right way round for a contract -- a lost heading is visible in
    `RewriteReport.invented` and costs formatting, where a clause nobody wrote costs
    rather more. A stemmed comparison would admit the heading and "contractor" for
    "contract" with it.
    """
    available = _words(source) | STRUCTURAL_WORDS
    unsupported = []
    for sentence in sentences(rewritten):
        invented = _content_words(sentence) - available
        if invented:
            logger.debug("Unsupported sentence %r (new words: %s)", sentence[:80], invented)
            unsupported.append(sentence)
    return unsupported


def _words(text: str) -> set[str]:
    """Comparable words: folded as the search index folds, so Arabic letter forms a
    model may respell still count as the same word."""
    return set(_tokens(text))


def _tokens(text: str) -> list[str]:
    return [fold_for_search(normalize_arabic(word.casefold())) for word in _WORD.findall(text)]


def _content_words(sentence: str) -> set[str]:
    """The words of an output sentence that have to come from the source.

    Section and clause numbers do not: a rewrite that could not write "Section 1."
    could not restructure anything, and the 1 is scaffolding rather than a fact. Only
    a number directly after a structural word is let through, so an invented amount
    in "a penalty of 10 percent" is still caught -- there is no structural word in
    front of the 10.

    A clause number heading a line ("1. The tenant pays...") is scaffolding too. The
    SECTIONS level asks for exactly that numbering, and `sentences` splits "1." off as
    a sentence of its own, so without this every numbered clause was reported as
    invented and removed.
    """
    tokens = _tokens(_CLAUSE_NUMBER.sub("", sentence, count=1))
    return {
        token
        for index, token in enumerate(tokens)
        if not (token.isdigit() and index and tokens[index - 1] in STRUCTURAL_WORDS)
    }


class Rewriter:
    """One chunk in, one restructured chunk out.

    Chunk by chunk like the summarizer, so a 300-page contract is as rewritable as a
    one-page letter: every prompt is one chunk, and the prompt size never depends on
    the document's. Unlike the summarizer there is no combine step -- the parts are
    joined in the order they came, because keeping the order of meaning is a rule.
    """

    def __init__(self, model: LanguageModel, *, llm: LlmSection) -> None:
        self._model = model
        self._llm = llm

    @property
    def model_name(self) -> str:
        return self._model.name

    def rewrite_chunk(self, title: str, chunk: Chunk, level: RewriteLevel) -> str:
        """Restructure one chunk, or return it unchanged when it must not be touched.

        A table is returned as it came: a model asked to tidy one reflows it into
        prose, and a rate card turned into a paragraph has lost what made it useful.
        """
        if looks_like_table(chunk.text):
            return chunk.text
        prompt = render(
            "rewrite_chunk",
            title=title,
            text=chunk.text,
            instruction=INSTRUCTION[level],
        )
        reply = self._model.complete(
            prompt,
            system=SYSTEM,
            max_tokens=self._llm.max_tokens,
            temperature=self._llm.temperature,
        ).strip()
        if not reply:
            # A model that answered with nothing has not tidied the chunk; keeping
            # the original loses the formatting and nothing else.
            logger.warning("Empty rewrite for chunk %s; keeping the original", chunk.id)
            return chunk.text
        return reply

    def rewrite(
        self, title: str, chunks: Sequence[Chunk], level: RewriteLevel
    ) -> tuple[str, list[str], int]:
        """The whole document: (restructured text, invented sentences, tables kept).

        Each chunk is checked against its own source rather than the whole document.
        That is deliberate: a sentence borrowed from page 200 and dropped into page 2
        is still in the wrong place, and checking against the whole text would let it
        through.

        Chunks overlap (processing.chunk_overlap_tokens): each one repeats the tail of
        the one before. The repeat is cut off before rewriting, or the joined result
        says every boundary twice.
        """
        parts: list[str] = []
        invented: list[str] = []
        tables = 0
        previous: Chunk | None = None
        for original in chunks:
            chunk = original
            if previous is not None:
                fresh = _after_overlap(previous.text, original.text)
                if fresh != original.text:
                    chunk = original.model_copy(update={"text": fresh})
            previous = original
            if not chunk.text.strip():
                continue
            if looks_like_table(chunk.text):
                parts.append(chunk.text)
                tables += 1
                continue
            rewritten = self.rewrite_chunk(title, chunk, level)
            unsupported = unsupported_sentences(chunk.text, rewritten)
            if unsupported:
                rewritten = _without(rewritten, unsupported)
                invented.extend(unsupported)
            if rewritten.strip():
                parts.append(rewritten.strip())
        return "\n\n".join(parts), invented, tables


def _without(text: str, unsupported: Sequence[str]) -> str:
    """The text with the named sentences removed.

    Removed rather than flagged in place: the output is meant to be read beside the
    original, and a rewrite carrying a sentence nobody wrote is the one outcome this
    whole module exists to prevent. `RewriteReport.invented` keeps what went.

    Sentence by sentence, by exact match. This used to drop every *line* containing
    a named sentence as a substring, so one flagged "2." took out any line with "2."
    anywhere in it -- "12.5%" included -- along with the real sentences beside it.
    """
    drop = {sentence.strip() for sentence in unsupported}
    kept_lines: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            kept_lines.append(line)
            continue
        parts = sentences(line)
        kept = [part for part in parts if part not in drop]
        if len(kept) == len(parts):
            kept_lines.append(line)
            continue
        remaining = " ".join(kept)
        # A clause number whose clause was dropped is not worth a line of its own.
        if remaining and _CLAUSE_NUMBER.sub("", remaining, count=1).strip():
            kept_lines.append(remaining)
    return "\n".join(kept_lines).strip()


def _after_overlap(previous: str, current: str) -> str:
    """`current` without the text it repeats from the end of `previous`.

    The chunker carries the tail of one chunk to the head of the next, so the repeat
    is the longest head of `current` that is also the tail of `previous`. It must
    start on a word boundary in `previous` and end on one in `current`, so two chunks
    that merely happen to share a letter at the join are left alone.
    """
    for size in range(min(len(previous), len(current)), 0, -1):
        head = current[:size]
        if not previous.endswith(head):
            continue
        starts_on_word = size == len(previous) or previous[-size - 1].isspace()
        ends_on_word = size == len(current) or current[size].isspace()
        if starts_on_word and ends_on_word:
            return current[size:].lstrip()
    return current
