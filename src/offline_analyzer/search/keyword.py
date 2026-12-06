"""Words search: what an editor's Find does, over the whole library.

Each word typed matches anywhere inside a word, in any case -- "vend" finds Vendor --
and every word must be on the chunk. A "quoted phrase" matches as written, spaces
and all. `TextMatch` narrows that the way Find's two buttons do: match case, and
match whole words only. A trailing `*` still means "starts with", for whole-word
searches that want it.

Two steps, because an index cannot know everything a person means:

1. SQLite finds candidate chunks through the trigram index (0012), which holds every
   chunk's text folded for Arabic letter forms and without vowel marks, and ranks
   them with bm25. Terms under three characters are too short for trigrams; a query
   made only of those is a plain scan, still filtered and limited.
2. Python confirms each candidate with the exact rules -- case, whole words -- on the
   same normalized text (`processing.cleaning.matchable`), and turns every match into
   character offsets in the *page* text: what the reader highlights and steps through.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from offline_analyzer.core.models import (
    Chunk,
    SearchFilters,
    SearchHit,
    SearchMode,
    TextMatch,
    TextSpan,
)
from offline_analyzer.core.ports import DocumentRepository
from offline_analyzer.processing.cleaning import ignored_in_matching, matchable
from offline_analyzer.search.filters import where_clause
from offline_analyzer.storage.sqlite.database import Database

#: Trigrams need three characters; a shorter term cannot use the index.
_TRIGRAM = 3
#: Candidates fetched per result wanted: case and whole-word rules are applied after
#: the index, and may turn some away.
_OVERFETCH = 5

_INDEXED = """
SELECT c.id AS chunk_id, c.document_id AS document_id, c.page_start AS page_start,
       c.page_end AS page_end, c.text AS text, bm25(chunks_trigram) AS rank
FROM chunks_trigram
JOIN chunks c ON c.seq = chunks_trigram.rowid
JOIN documents d ON d.id = c.document_id
WHERE chunks_trigram MATCH ?{filters}
ORDER BY rank, c.seq
LIMIT ? OFFSET ?
"""

_SCANNED = """
SELECT c.id AS chunk_id, c.document_id AS document_id, c.page_start AS page_start,
       c.page_end AS page_end, c.text AS text, 0.0 AS rank
FROM chunks c
JOIN documents d ON d.id = c.document_id
WHERE {likes}{filters}
ORDER BY c.seq
LIMIT ? OFFSET ?
"""

_QUOTED = re.compile(r'"([^"]*)"')
_WORD = re.compile(r"\w")
#: A word of a question: punctuation dropped, so "rent?" looks up "rent".
_ANY_WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class Term:
    """One thing the query asks for: a word, a prefix (`leas*`) or a quoted phrase."""

    text: str
    prefix: bool = False


def parse(query: str) -> list[Term]:
    """Split a query into terms. Quotes make a phrase; a trailing `*` a prefix; a
    token with no letter or digit in it (a stray quote, a bare `-`) is dropped."""
    terms: list[Term] = []
    for phrase in _QUOTED.findall(query):
        if _WORD.search(phrase):
            terms.append(Term(phrase.strip()))
    for token in _QUOTED.sub(" ", query).split():
        prefix = token.endswith("*")
        body = token.rstrip("*").strip('"')
        if _WORD.search(body):
            terms.append(Term(body, prefix=prefix))
    return terms


class Matcher:
    """The exact rules, applied to text normalized the way the index was built."""

    def __init__(self, terms: list[Term], match: TextMatch) -> None:
        self._match = match
        self._patterns = []
        for term in terms:
            needle, _ = matchable(term.text, case_sensitive=match.case_sensitive)
            before = r"(?<!\w)" if match.whole_word or term.prefix else ""
            # "Starts with" asks for words: the highlight covers the whole word.
            ending = r"(?!\w)" if match.whole_word else ""
            after = r"\w*" if term.prefix else ending
            self._patterns.append(re.compile(before + re.escape(needle) + after))

    def spans(self, text: str) -> list[TextSpan]:
        """Every match in `text`, as offsets into `text` itself, in reading order."""
        normalized, origin = matchable(text, case_sensitive=self._match.case_sensitive)
        found: dict[tuple[int, int], TextSpan] = {}
        for pattern in self._patterns:
            for hit in pattern.finditer(normalized):
                if hit.end() == hit.start():
                    continue
                start = origin[hit.start()]
                end = origin[hit.end() - 1] + 1
                # Take the marks that follow the last letter along: a highlight that
                # stops before a vowel mark cuts the word short on screen.
                while end < len(text) and ignored_in_matching(text[end]):
                    end += 1
                found[(start, end)] = TextSpan(start=start, end=end)
        return [found[key] for key in sorted(found)]

    def matches_all(self, text: str) -> bool:
        normalized, _ = matchable(text, case_sensitive=self._match.case_sensitive)
        return all(pattern.search(normalized) for pattern in self._patterns)


def _literal(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


class KeywordSearch:
    """Words search over chunks. Implements the KeywordIndex port."""

    def __init__(
        self,
        database: Database,
        documents: DocumentRepository,
        *,
        highlight_start: str = "[",
        highlight_end: str = "]",
        ellipsis: str = "…",
        snippet_tokens: int = 12,
    ) -> None:
        self._database = database
        self._documents = documents
        self._highlight = (highlight_start, highlight_end)
        self._ellipsis = ellipsis
        self._snippet_tokens = snippet_tokens

    def index(self, chunks: Iterable[Chunk]) -> None:
        """Nothing to do: the indexes follow `chunks` through triggers (0001, 0012),
        so a chunk is searchable the moment it is written. Present because the port
        has it, and because a future backend may need a real call here."""
        return None

    def search(
        self,
        query: str,
        top_k: int = 20,
        filters: SearchFilters | None = None,
        match: TextMatch | None = None,
    ) -> list[SearchHit]:
        match = match or TextMatch()
        terms = parse(query)
        if not terms:
            return []
        matcher = Matcher(terms, match)

        # Filtered in SQL, before the LIMIT: narrowing afterwards would return fewer
        # results than exist whenever the excluded documents happen to rank highest.
        predicate, filter_params = where_clause(filters or SearchFilters())
        extra = f" AND {predicate}" if predicate else ""
        wanted = top_k * _OVERFETCH
        indexable = [
            matchable(term.text, case_sensitive=True)[0]
            for term in terms
            if len(matchable(term.text)[0]) >= _TRIGRAM
        ]
        if indexable:
            sql = _INDEXED.format(filters=extra)
            params: list[object] = [
                " AND ".join(_literal(text) for text in indexable),
                *filter_params,
            ]
        else:
            # Every term is under three characters: nothing to look up, so read.
            short = [matchable(term.text, case_sensitive=True)[0] for term in terms]
            likes = " AND ".join("oa_search_fold(c.text) LIKE ? ESCAPE '\\'" for _ in short)
            sql = _SCANNED.format(likes=likes, filters=extra)
            params = [*(f"%{_escape_like(text)}%" for text in short), *filter_params]

        pages: dict[tuple[str, int], str] = {}
        hits: list[SearchHit] = []
        # Page through the candidates until enough pass the exact rules. One fixed
        # batch was not enough: with "whole word" on, "act" ranks every "contract"
        # and "action" first, all of them are turned away below, and real matches
        # ranked past the batch were never fetched -- few or no results although
        # matches existed. Stops as soon as top_k are confirmed, so an ordinary
        # search still costs one query.
        offset = 0
        while len(hits) < top_k:
            rows = self._database.connection.execute(sql, (*params, wanted, offset)).fetchall()
            for row in rows:
                if not matcher.matches_all(row["text"]):
                    continue  # the index is looser than the rules: case, whole words
                hits.append(self._hit(row, matcher, pages))
            if len(rows) < wanted:
                break
            offset += wanted
        hits.sort(key=lambda hit: hit.score, reverse=True)
        return hits[:top_k]

    def search_any(
        self, query: str, top_k: int = 20, filters: SearchFilters | None = None
    ) -> list[SearchHit]:
        """Chunks holding any word of `query`, best bm25 first: retrieval for a
        question written as a sentence.

        `search` wants every word on the chunk, which is right for Find and returns
        nothing for "what is the monthly rent?" -- no chunk says "what". bm25 weighs
        each word by how rare it is, so words every chunk has count for little and
        the ones naming the subject decide. No exact-rule pass and no offsets: this
        ranking feeds a model, not a highlight.
        """
        words = dict.fromkeys(_ANY_WORD.findall(matchable(query)[0]))
        indexable = [word for word in words if len(word) >= _TRIGRAM]
        if not indexable:
            return []
        predicate, filter_params = where_clause(filters or SearchFilters())
        rows = self._database.connection.execute(
            _INDEXED.format(filters=f" AND {predicate}" if predicate else ""),
            (" OR ".join(_literal(word) for word in indexable), *filter_params, top_k, 0),
        ).fetchall()
        return [
            SearchHit(
                document_id=row["document_id"],
                chunk_id=row["chunk_id"],
                score=-row["rank"],
                snippet=self._trim(row["text"]),
                page=row["page_start"],
                mode=SearchMode.KEYWORD,
                found_by=[SearchMode.KEYWORD],
            )
            for row in rows
        ]

    def _hit(
        self, row: sqlite3.Row, matcher: Matcher, pages: dict[tuple[str, int], str]
    ) -> SearchHit:
        page, spans = self._located(row, matcher, pages)
        return SearchHit(
            document_id=row["document_id"],
            chunk_id=row["chunk_id"],
            # bm25() is negative and better the lower it goes; flipped so callers can
            # sort descending like every other score in the app. A scanned row has no
            # bm25; it ranks by how often it matched.
            score=-row["rank"] if row["rank"] else float(len(spans)),
            snippet=self._snippet(row["text"], matcher.spans(row["text"])),
            page=page,
            mode=SearchMode.KEYWORD,
            found_by=[SearchMode.KEYWORD],
            matches=spans,
        )

    # --- where on the page ------------------------------------------------------

    def _located(
        self, row: sqlite3.Row, matcher: Matcher, cache: dict[tuple[str, int], str]
    ) -> tuple[int, list[TextSpan]]:
        """The page the match is on, and every match on it.

        A chunk can run across pages, and the matched words need not be on the one it
        starts on. The first page of the chunk that holds a match is the page of the
        hit; its offsets index that page's text, which is what the reader shows.
        """
        first, last = row["page_start"], row["page_end"] or row["page_start"]
        for number in range(first, last + 1):
            spans = matcher.spans(self._page_text(row["document_id"], number, cache))
            if spans:
                return number, spans
        return first, []

    def _page_text(
        self, document_id: str, page_number: int, cache: dict[tuple[str, int], str]
    ) -> str:
        """Cached across one search: several chunks of the same document commonly
        come back together, and they would otherwise each re-read every page."""
        key = (document_id, page_number)
        if key not in cache:
            cache.update(
                {
                    (document_id, page.number): page.text
                    for page in self._documents.get_pages(document_id)
                }
            )
        return cache.get(key, "")

    # --- the snippet ------------------------------------------------------------

    def _snippet(self, text: str, spans: list[TextSpan]) -> str:
        """A few words either side of the first match, every match in it marked."""
        if not spans:
            return self._trim(text)
        first = spans[0]
        words = self._snippet_tokens
        start = _words_back(text, first.start, words // 3)
        end = _words_on(text, first.end, words)
        opening, closing = self._highlight
        parts, cursor = [], start
        for span in spans:
            if span.start < cursor or span.end > end:
                continue
            parts.append(text[cursor : span.start])
            parts.append(opening + text[span.start : span.end] + closing)
            cursor = span.end
        parts.append(text[cursor:end])
        body = " ".join("".join(parts).split())
        return (
            (self._ellipsis if start > 0 else "")
            + body
            + (self._ellipsis if end < len(text) else "")
        )

    def _trim(self, text: str) -> str:
        cut = _words_on(text, 0, self._snippet_tokens)
        return " ".join(text[:cut].split()) + (self._ellipsis if cut < len(text) else "")


def _words_back(text: str, index: int, words: int) -> int:
    """The start of the word `words` words before `index`."""
    position = index
    for _ in range(words):
        position = text.rfind(" ", 0, max(position - 1, 0))
        if position < 0:
            return 0
    return position + 1


def _words_on(text: str, index: int, words: int) -> int:
    """The end of the word `words` words after `index`."""
    position = index
    for _ in range(words):
        position = text.find(" ", position + 1)
        if position < 0:
            return len(text)
    return position


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
