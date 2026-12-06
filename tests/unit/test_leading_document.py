"""One document's passages read first when it holds most of the best passages
(search/retrieval.py; the history benchmark, 2026-11-11: 53.7% -> 60.3% correct)."""

from __future__ import annotations

from offline_analyzer.core.models import SearchHit, SearchMode
from offline_analyzer.search.retrieval import _leading_document_first


def _hits(*documents: str) -> list[SearchHit]:
    return [
        SearchHit(document_id=d, chunk_id=f"{d}-{n}", score=1.0, snippet="", mode=SearchMode.HYBRID)
        for n, d in enumerate(documents)
    ]


def _order(hits: list[SearchHit]) -> list[str]:
    return [h.chunk_id for h in _leading_document_first(hits)]


def test_the_book_holding_most_of_the_best_passages_goes_first_in_its_own_order() -> None:
    hits = _hits("book", "other", "book", "book", "third", "book", "book", "other", "book")

    assert _order(hits) == [
        "book-0", "book-2", "book-3", "book-5", "book-6", "book-8",
        "other-1", "third-4", "other-7",
    ]  # fmt: skip


def test_a_ranking_spread_over_documents_is_left_as_it_is() -> None:
    hits = _hits("a", "b", "a", "c", "a", "b", "a", "d", "a", "a")

    assert _order(hits) == [h.chunk_id for h in hits], "4 of the best 8 is not most of them"


def test_only_the_best_eight_decide() -> None:
    hits = _hits("a", "b", "c", "d", "e", "f", "g", "h", "z", "z", "z", "z", "z", "z")

    assert _order(hits) == [h.chunk_id for h in hits]


def test_nothing_found() -> None:
    assert _leading_document_first([]) == []
