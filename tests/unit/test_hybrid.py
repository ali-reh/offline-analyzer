from __future__ import annotations

import pytest

from offline_analyzer.core.models import SearchHit, SearchMode, TextSpan
from offline_analyzer.search.hybrid import reciprocal_rank_fusion


def _hit(chunk_id: str, mode: SearchMode, **extra: object) -> SearchHit:
    return SearchHit(
        document_id="d",
        chunk_id=chunk_id,
        score=0,
        snippet="",
        mode=mode,
        found_by=[mode],
        **extra,  # type: ignore[arg-type]
    )


def test_rrf_prefers_chunks_ranked_by_both() -> None:
    """The ticket's headline: agreement beats a single first place, which is the only
    reason to run two searches rather than the better one."""
    keyword = [_hit("a", SearchMode.KEYWORD), _hit("b", SearchMode.KEYWORD)]
    semantic = [_hit("b", SearchMode.SEMANTIC), _hit("c", SearchMode.SEMANTIC)]

    fused = reciprocal_rank_fusion([keyword, semantic], k=60, top_k=3)

    assert fused[0].chunk_id == "b"
    assert fused[0].mode is SearchMode.HYBRID


def test_a_hit_only_one_search_found_is_not_tagged_hybrid() -> None:
    """This used to tag every fused hit HYBRID. The screen shows the tag to explain
    how a result was found, and "hybrid" on a chunk only the keyword index saw
    explains nothing."""
    keyword = [_hit("a", SearchMode.KEYWORD), _hit("b", SearchMode.KEYWORD)]
    semantic = [_hit("b", SearchMode.SEMANTIC), _hit("c", SearchMode.SEMANTIC)]

    by_id = {hit.chunk_id: hit for hit in reciprocal_rank_fusion([keyword, semantic], top_k=3)}

    assert by_id["a"].mode is SearchMode.KEYWORD
    assert by_id["c"].mode is SearchMode.SEMANTIC
    assert by_id["b"].mode is SearchMode.HYBRID


def test_each_hit_records_which_searches_found_it() -> None:
    keyword = [_hit("a", SearchMode.KEYWORD), _hit("b", SearchMode.KEYWORD)]
    semantic = [_hit("a", SearchMode.SEMANTIC)]

    by_id = {hit.chunk_id: hit for hit in reciprocal_rank_fusion([keyword, semantic])}

    assert by_id["a"].found_by == [SearchMode.KEYWORD, SearchMode.SEMANTIC]
    assert by_id["b"].found_by == [SearchMode.KEYWORD]


def test_fusion_keeps_the_copy_that_has_the_offsets() -> None:
    """Only the keyword hit carries match offsets, and they drive "hit 2 of 4". Chosen
    by what the hit holds, so passing the rankings the other way round cannot lose
    them."""
    spans = [TextSpan(start=0, end=5)]

    fused = reciprocal_rank_fusion(
        [
            [_hit("both", SearchMode.SEMANTIC)],
            [_hit("both", SearchMode.KEYWORD, matches=spans)],
        ]
    )

    assert fused[0].matches == spans


def test_rrf_reads_order_not_score() -> None:
    """BM25 and cosine are numbers on unrelated scales; a fusion that added them would
    let whichever happens to be larger decide every result."""
    keyword = [_hit("low-score", SearchMode.KEYWORD)]
    keyword[0].score = 0.001
    semantic = [_hit("high-score", SearchMode.SEMANTIC)]
    semantic[0].score = 999.0

    fused = reciprocal_rank_fusion([keyword, semantic])

    assert {hit.chunk_id for hit in fused} == {"low-score", "high-score"}
    assert fused[0].score == pytest.approx(fused[1].score), "rank 1 in each list should tie"


def test_k_flattens_the_curve() -> None:
    """A small k makes first place worth many times second, letting one method
    dominate; the conventional 60 keeps them comparable."""
    ranking = [_hit("first", SearchMode.KEYWORD), _hit("second", SearchMode.KEYWORD)]

    sharp = reciprocal_rank_fusion([ranking], k=1)
    flat = reciprocal_rank_fusion([ranking], k=60)

    assert sharp[0].score / sharp[1].score > flat[0].score / flat[1].score


def test_fusion_respects_top_k() -> None:
    ranking = [_hit(f"c{index}", SearchMode.KEYWORD) for index in range(10)]

    assert len(reciprocal_rank_fusion([ranking], top_k=3)) == 3


def test_ties_are_broken_deterministically() -> None:
    """Two chunks at the same rank in the same list score identically; without a
    tiebreak the order would vary between runs and the screen would reshuffle."""
    ranking = [_hit("b", SearchMode.KEYWORD)], [_hit("a", SearchMode.SEMANTIC)]

    first = [hit.chunk_id for hit in reciprocal_rank_fusion(list(ranking))]
    second = [hit.chunk_id for hit in reciprocal_rank_fusion(list(ranking))]

    assert first == second == ["a", "b"]


def test_fusing_one_ranking_changes_nothing_but_the_score() -> None:
    ranking = [_hit("a", SearchMode.KEYWORD), _hit("b", SearchMode.KEYWORD)]

    fused = reciprocal_rank_fusion([ranking])

    assert [hit.chunk_id for hit in fused] == ["a", "b"]
    assert all(hit.mode is SearchMode.KEYWORD for hit in fused)
