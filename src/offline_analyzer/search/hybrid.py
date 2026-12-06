"""Hybrid retrieval: combine keyword and semantic rankings with Reciprocal Rank Fusion."""

from __future__ import annotations

from collections.abc import Sequence

from offline_analyzer.core.models import SearchHit, SearchMode


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[SearchHit]], *, k: int = 60, top_k: int = 20
) -> list[SearchHit]:
    """Fuse ranked lists by position rather than by score.

    BM25 and cosine similarity are numbers on unrelated scales; adding or averaging
    them would let whichever happens to be larger decide every result. RRF only reads
    the order, so a chunk both searches place near the top beats one that either
    ranks first on its own -- which is the whole reason for running both.

    `k` (search.rrf_k, 60 by convention) flattens the curve: without it a first place
    would be worth many times a second, and one method could dominate the other.
    """
    scores: dict[str, float] = {}
    best: dict[str, SearchHit] = {}
    found_by: dict[str, list[SearchMode]] = {}

    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (k + rank)
            modes = found_by.setdefault(hit.chunk_id, [])
            if hit.mode not in modes:
                modes.append(hit.mode)
            best[hit.chunk_id] = _richer(best.get(hit.chunk_id), hit)

    ordered = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))[:top_k]
    return [
        best[chunk_id].model_copy(
            update={
                "score": scores[chunk_id],
                # What the screen's tag says: "both" only when both agreed, otherwise
                # the one method that found it.
                "mode": _match_type(found_by[chunk_id]),
                "found_by": found_by[chunk_id],
            }
        )
        for chunk_id in ordered
    ]


def _match_type(modes: Sequence[SearchMode]) -> SearchMode:
    return SearchMode.HYBRID if len(modes) > 1 else modes[0]


def _richer(kept: SearchHit | None, candidate: SearchHit) -> SearchHit:
    """Keep the more useful copy of a chunk both searches returned.

    Only the keyword hit carries match offsets, and they are what lets the UI step
    through hits on the page. Chosen by what the hit holds rather than by the order
    the rankings were passed in, so a caller cannot lose them by reordering.
    """
    if kept is None:
        return candidate
    if candidate.matches and not kept.matches:
        return candidate
    return kept
