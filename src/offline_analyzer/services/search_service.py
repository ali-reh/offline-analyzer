"""Run keyword / semantic / hybrid search and hydrate hits with document metadata.

The Search screen shows one list, whichever way a result was found, with a tag saying
how. That is this service's job: run the searches the mode asks for, fuse them by
rank, and resolve each surviving hit into the row the screen draws -- title, path,
page of total, date, score, match type, OCR confidence, snippet.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from offline_analyzer.core.errors import SavedSearchesUnavailable
from offline_analyzer.core.models import (
    Document,
    SavedSearch,
    SearchFilters,
    SearchHit,
    SearchMode,
    SearchResult,
    TextMatch,
)
from offline_analyzer.core.ports import DocumentRepository, SavedSearchRepository
from offline_analyzer.search.hybrid import reciprocal_rank_fusion
from offline_analyzer.search.keyword import KeywordSearch, Matcher, parse
from offline_analyzer.search.semantic import SemanticSearch

logger = logging.getLogger(__name__)

#: Words of the text shown under a document found by its name.
_SNIPPET_WORDS = 30


@dataclass(frozen=True, slots=True)
class _PageFacts:
    """Per-document lookups the screen needs, resolved once per search rather than
    once per result: several hits from the same document is the normal case."""

    document: Document | None
    page_count: int


class SearchService:
    def __init__(
        self,
        *,
        documents: DocumentRepository,
        keyword: KeywordSearch,
        semantic: SemanticSearch | None = None,
        top_k: int = 20,
        rrf_k: int = 60,
        saved: SavedSearchRepository | None = None,
    ) -> None:
        self._documents = documents
        self._keyword = keyword
        self._semantic = semantic
        self._top_k = top_k
        self._rrf_k = rrf_k
        # None on a build without the table. Saved searches are a convenience on
        # top of search, so their absence must not stop searching.
        self._saved = saved

    @property
    def semantic_available(self) -> bool:
        return self._semantic is not None

    def search(
        self,
        query: str,
        *,
        mode: SearchMode = SearchMode.HYBRID,
        filters: SearchFilters | None = None,
        top_k: int | None = None,
        match: TextMatch | None = None,
    ) -> list[SearchResult]:
        """`match` is how Words compares text (case, whole words); Meaning ignores it."""
        limit = top_k or self._top_k
        filters = filters or SearchFilters()
        hits = self._hits(query, mode=mode, filters=filters, limit=limit, match=match)
        if mode is not SearchMode.SEMANTIC:
            # Words compare letters, so they compare file names too: a document is
            # found by its name even when its text never says it. Meaning compares
            # ideas, which a file name does not carry.
            hits = self._name_hits(query, hits, filters, match or TextMatch()) + hits
        results = self._hydrate(hits[:limit])
        if mode is not SearchMode.SEMANTIC and (terms := parse(query)):
            matcher = Matcher(terms, match or TextMatch())
            for result in results:
                result.title_matches = matcher.spans(result.title)
        return results

    def _name_hits(
        self, query: str, found: list[SearchHit], filters: SearchFilters, match: TextMatch
    ) -> list[SearchHit]:
        """A hit for each document whose file name matches every word of the query,
        and that the text search has not already found. Listed first: a person who
        types part of a name is usually looking for that file."""
        terms = parse(query)
        if not terms or filters.entity_id is not None:
            return []  # nothing to match, or a question asked inside one entity's texts
        matcher = Matcher(terms, match)
        already = {hit.document_id for hit in found}
        top = max((hit.score for hit in found), default=1.0)
        hits = []
        for document in self._documents.list_all():
            title = document.title or document.path.stem
            if document.id in already or not _passes(document, filters):
                continue
            if not (matcher.matches_all(title) or matcher.matches_all(document.path.name)):
                continue
            chunks = self._documents.get_chunks(document.id)
            opening = " ".join((chunks[0].text if chunks else "").split()[:_SNIPPET_WORDS])
            hits.append(
                SearchHit(
                    document_id=document.id,
                    chunk_id=chunks[0].id if chunks else "",
                    score=top,
                    # The title carries the match; the snippet is how the text begins.
                    snippet=opening,
                    page=chunks[0].page_start if chunks else 1,
                    mode=SearchMode.KEYWORD,
                    found_by=[SearchMode.KEYWORD],
                )
            )
        return hits

    # --- saved searches (OA-27) ---------------------------------------------

    def save_search(
        self,
        name: str,
        query: str,
        *,
        mode: SearchMode = SearchMode.HYBRID,
        filters: SearchFilters | None = None,
        match: TextMatch | None = None,
    ) -> SavedSearch:
        """Keep a search under a name, or update the one already called that.

        The question is stored, never the results: `run_saved` searches the library
        as it stands then, so a saved search finds documents imported since.
        """
        name = name.strip()
        if not name:
            raise ValueError("A saved search needs a name.")
        return self._store.save(
            SavedSearch(
                name=name,
                query=query,
                mode=mode,
                filters=filters or SearchFilters(),
                match=match or TextMatch(),
            )
        )

    def saved_searches(self) -> list[SavedSearch]:
        """Every saved search, newest first."""
        return self._store.list_all()

    def saved_search(self, name: str) -> SavedSearch | None:
        return self._store.get(name)

    def run_saved(self, name: str, *, top_k: int | None = None) -> list[SearchResult]:
        """Run a saved search now.

        Rebuilds the arguments and calls `search`, so a saved search and the same
        search typed by hand go down one path and cannot drift apart.
        """
        saved = self._store.get(name)
        if saved is None:
            raise KeyError(f"No saved search called {name!r}.")
        return self.search(
            saved.query, mode=saved.mode, filters=saved.filters, top_k=top_k, match=saved.match
        )

    def delete_saved(self, name: str) -> bool:
        """Forget one. False when there was nothing under that name."""
        return self._store.delete(name)

    @property
    def _store(self) -> SavedSearchRepository:
        if self._saved is None:
            raise SavedSearchesUnavailable(
                "This build has no saved-search storage. Searching still works."
            )
        return self._saved

    def results_for_chunks(
        self, described: Sequence[tuple[str, str]], *, score: float = 1.0
    ) -> list[SearchResult]:
        """Rows for chunks somebody else found, each with its own snippet.

        Searching inside an entity (OA-51) matches the entity's recorded facts, which
        are not text in a document. Each resolves to the chunk that evidenced it, and
        comes back through the same hydration as a text hit, so the screen keeps one
        result list and one row type.
        """
        hits = []
        for chunk_id, says in described:
            chunk = self._documents.get_chunk(chunk_id)
            if chunk is None:
                # The chunk was re-cut since the fact was recorded -- a correction
                # does that. Dropped rather than shown as a row pointing nowhere.
                logger.debug("Skipping fact on unknown chunk %s", chunk_id)
                continue
            hits.append(
                SearchHit(
                    document_id=chunk.document_id,
                    chunk_id=chunk.id,
                    score=score,
                    snippet=says,
                    page=chunk.page_start,
                    mode=SearchMode.KEYWORD,
                    found_by=[SearchMode.KEYWORD],
                )
            )
        return self._hydrate(hits)

    # --- retrieval ----------------------------------------------------------

    def _hits(
        self,
        query: str,
        *,
        mode: SearchMode,
        filters: SearchFilters,
        limit: int,
        match: TextMatch | None = None,
    ) -> list[SearchHit]:
        if mode is SearchMode.KEYWORD:
            return self._keyword.search(query, top_k=limit, filters=filters, match=match)
        if mode is SearchMode.SEMANTIC:
            return self._semantic_hits(query, limit, filters)

        keyword = self._keyword.search(query, top_k=limit, filters=filters, match=match)
        semantic = self._semantic_hits(query, limit, filters)
        if not semantic:
            # Nothing to fuse with. Returned as they are, so the tag on each row still
            # reads "keyword" rather than claiming a hybrid that never happened.
            return keyword
        # Each search is asked for `limit` and the fused list is cut back to it, which
        # is the point: a chunk both of them ranked beats one that either ranked alone.
        return reciprocal_rank_fusion([keyword, semantic], k=self._rrf_k, top_k=limit)

    def _semantic_hits(self, query: str, limit: int, filters: SearchFilters) -> list[SearchHit]:
        if self._semantic is None:
            logger.info("Semantic search is unavailable; answering from the keyword index")
            return []
        return self._semantic.search_text(query, top_k=limit, filters=filters)

    # --- the screen's row ---------------------------------------------------

    def _hydrate(self, hits: list[SearchHit]) -> list[SearchResult]:
        facts: dict[str, _PageFacts] = {}
        results: list[SearchResult] = []
        for hit in hits:
            if hit.document_id not in facts:
                document = self._documents.get(hit.document_id)
                facts[hit.document_id] = _PageFacts(
                    document=document,
                    page_count=self._documents.count_pages(hit.document_id) if document else 0,
                )
            known = facts[hit.document_id]
            if known.document is None:
                # The document was deleted between indexing and searching. Dropped
                # rather than shown as a row with no name to click.
                logger.debug("Skipping hit in unknown document %s", hit.document_id)
                continue
            results.append(self._result(hit, known))
        return results

    def _result(self, hit: SearchHit, known: _PageFacts) -> SearchResult:
        document = known.document
        assert document is not None  # filtered by the caller
        return SearchResult(
            document_id=document.id,
            chunk_id=hit.chunk_id,
            title=document.title or document.path.stem,
            path=document.path,
            file_type=document.file_type,
            category=document.category,
            language=document.language,
            status=document.status,
            modified_at=document.modified_at,
            page=hit.page,
            page_count=known.page_count,
            score=hit.score,
            match_type=hit.mode,
            found_by=hit.found_by or [hit.mode],
            ocr_confidence=(
                self._documents.page_confidence(document.id, hit.page)
                if hit.page is not None
                else None
            ),
            snippet=hit.snippet,
            matches=hit.matches,
        )


def _passes(document: Document, filters: SearchFilters) -> bool:
    """The filter bar's rules, for a document found by name rather than by SQL."""
    if filters.document_ids and document.id not in filters.document_ids:
        return False
    if filters.file_types and document.file_type not in filters.file_types:
        return False
    if filters.categories and document.category not in filters.categories:
        return False
    if filters.languages and document.language not in filters.languages:
        return False
    if filters.statuses and document.status not in filters.statuses:
        return False
    # Compared in UTC, as the SQL path does (search.filters._boundary). The CLI hands
    # over naive dates while documents carry aware ones, and comparing the two raised
    # TypeError, so any keyword or hybrid search with a date filter crashed.
    modified = _utc(document.modified_at)
    if filters.modified_from and modified < _utc(filters.modified_from):
        return False
    return not (filters.modified_to and modified > _utc(filters.modified_to))


def _utc(value: datetime) -> datetime:
    """A naive datetime read as UTC, the way the repository writes one."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
