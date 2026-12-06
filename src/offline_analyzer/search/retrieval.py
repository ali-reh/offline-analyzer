"""The passages a chat answer is built from: whole, numbered, fitted to a budget.

The Search screen ranks chunks and shows a snippet of each. A model answering a
question needs the chunks themselves, and only as many as its context has room for,
so this ranks the same way search does (keyword and meaning, fused by rank) and then
reads each chunk in full until the token budget is spent.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import date

from offline_analyzer.core.models import ContextChunk, SearchFilters, SearchHit
from offline_analyzer.core.ports import DocumentRepository
from offline_analyzer.search.hybrid import reciprocal_rank_fusion
from offline_analyzer.search.keyword import KeywordSearch
from offline_analyzer.search.mentions import MentionIndex
from offline_analyzer.search.semantic import SemanticSearch

logger = logging.getLogger(__name__)


def _meaning_keeps_its_place(
    fused: list[SearchHit],
    semantic: list[SearchHit],
    *,
    places: int,
    text_of: Callable[[str], str] | None = None,
) -> list[SearchHit]:
    """Give the best `places` meaning matches the head of the list, then the fusion.

    RRF reads rank and not score, so a chunk both searches put in the middle outscores
    one only the meaning search found, however well it matched. That is right for the
    Search screen, which shows every result and lets the reader judge. Chat sends a
    handful of passages and nothing else, so a chunk pushed past `max_chunks` is a
    chunk the model is told does not exist.

    It bit hardest across scripts, because `search_any` matches any word of the
    question and an Arabic document can match none of an English one. Asked "how much
    rent does the lease with Sara Khalil charge?", the keyword leg returned a dozen
    English documents on "rent" and "lease" alone -- the staff handbook among them --
    and the Arabic lease that answers the question, the top meaning match at 0.596,
    fused to position 10 and was cut at 8. The answer was "there is no mention of Sara
    Khalil in the provided documents". The same question in Arabic answered correctly,
    which is what showed the document was indexed and the ranking was at fault.

    Half the places, so an exact term the meaning search misses still has room.

    The places go to different texts. One short Arabic lease, imported three times
    (two documents, one of them holding it twice), took three of the four places with
    the same words; retrieval drops the copies afterwards, so the places went to
    nothing, and the lease with Sara Khalil, the next meaning match, was cut again:
    "how many people pay rent?" was answered with one person. `text_of` gives a
    chunk's whole text by its id -- the snippet is cut short, and two contracts can
    open with the same paragraph and name different tenants after it.
    """
    if not semantic or places <= 0:
        return fused
    # The fused copy where there is one: it carries the keyword hit's match offsets.
    richer = {hit.chunk_id: hit for hit in fused}
    head: list[SearchHit] = []
    texts: set[str] = set()
    for hit in semantic:
        if len(head) >= places:
            break
        text = " ".join(text_of(hit.chunk_id).split()) if text_of else hit.chunk_id
        if text in texts:
            continue
        texts.add(text)
        head.append(richer.get(hit.chunk_id, hit))
    taken = {hit.chunk_id for hit in head}
    return [*head, *(hit for hit in fused if hit.chunk_id not in taken)]


def _taking_turns(first: list[str], second: list[str]) -> list[str]:
    """Two rankings as one: a passage of `first`, one of `second`, and so on, each once."""
    turns: list[str] = []
    for n in range(max(len(first), len(second))):
        turns += first[n : n + 1] + second[n : n + 1]
    return list(dict.fromkeys(turns))


def _about_first(ranked: list[str], mentioning: list[str]) -> list[str]:
    """The ranking with the passages that mention the question's subject put forward.

    Those the search also ranked come first, in its order: they mention the subject
    and match the question. Then the rest of the ranking, and only then the passages
    that mention the subject but matched nothing -- the ones that call it by another
    name -- in what room is left. They used to take turns with the ranking, and when
    the subject is the organisation every document is about, half the passages were
    ones that only named it: the right page reached the model for 80.6% of the
    analysis benchmark's questions, against 84.1% read this way (2026-11-10).
    """
    named = set(mentioning)
    both = [chunk_id for chunk_id in ranked if chunk_id in named]
    only_ranked = [chunk_id for chunk_id in ranked if chunk_id not in named]
    in_ranking = set(ranked)
    only_named = [chunk_id for chunk_id in mentioning if chunk_id not in in_ranking]
    return both + only_ranked + only_named


#: How many of the best passages are looked at for one document leading them, and how
#: many of those it must hold.
_LEADING_AMONG = 8
_LEADING_HOLDS = 5


def _leading_document_first(ranked: list[SearchHit]) -> list[SearchHit]:
    """The ranking with one document's passages put first, when that document holds
    most of the best passages: a question about a long book is answered from that book.

    In the history benchmark (2026-11-11) one book held 5 of the best 8 passages for 91
    of 112 questions, and it was the book that answers for 87 of them; the passages of
    the other books sent beside it were where the model took a wrong name or number
    from. A short document cannot hold 5 of 8, so questions across documents keep
    their ranking.
    """
    counts: dict[str, int] = {}
    for hit in ranked[:_LEADING_AMONG]:
        counts[hit.document_id] = counts.get(hit.document_id, 0) + 1
    leading = max(counts, key=lambda d: counts[d], default=None)
    if leading is None or counts[leading] < _LEADING_HOLDS:
        return ranked
    return [h for h in ranked if h.document_id == leading] + [
        h for h in ranked if h.document_id != leading
    ]


class ChatRetriever:
    def __init__(
        self,
        *,
        documents: DocumentRepository,
        keyword: KeywordSearch,
        semantic: SemanticSearch | None,
        count_tokens: Callable[[str], int],
        candidates: int = 20,
        rrf_k: int = 60,
        max_chunks: int = 6,
        min_similarity: float = 0.30,
        mentions: MentionIndex | None = None,
    ) -> None:
        """`count_tokens` is the chat model's own tokenizer (`LanguageModel.count_tokens`),
        so the budget is measured in what the model will actually be fed. `candidates`
        is how many ranked chunks are considered before the budget decides.

        `max_chunks` and `min_similarity` keep weak matches out even when the budget
        has room for them. A 7B model handed thirteen passages for a question two of
        them answer reads the other eleven too: it cited an invoice for a rent, and
        answered questions it should have been able to answer with "not found".
        Measured on the Qwen3 embedding: passages that answer a question score about
        0.45-0.65, passages from unrelated documents 0.25-0.40, and a question the
        library cannot answer at all tops out near 0.20. The floor applies to the
        meaning search only; bm25 scores have no fixed scale to set one on.
        """
        self._documents = documents
        self._keyword = keyword
        self._semantic = semantic
        self._count_tokens = count_tokens
        self._candidates = candidates
        self._rrf_k = rrf_k
        self._max_chunks = max_chunks
        self._min_similarity = min_similarity
        self._mentions = mentions

    def retrieve(
        self,
        question: str,
        filters: SearchFilters | None = None,
        *,
        budget_tokens: int,
        about: Sequence[str] = (),
        dated: tuple[date, date] | None = None,
    ) -> list[ContextChunk]:
        """The best chunks for `question`, best first, numbered from 1: at most
        `max_chunks` of them, whose texts together cost at most `budget_tokens`.

        Stops at the first chunk that does not fit rather than skipping past it to a
        smaller, lower-ranked one: the passages stay in rank order, and the model is
        not handed a weak match in place of a strong one.

        `about` names the entities the question is about. The passages that mention
        them are put forward -- including the ones a search misses, which call them by
        another name -- taking turns with the rest of the ranking, so "what did Ali
        do?" reads what the library says about Ali, and "what is the rent in Ali's
        lease?" still reads the rent clause, which does not name him.

        `dated` is the period the question asks about. The passages of the documents
        dated in it take turns with the rest of the ranking: asked «لماذا اعتصم السائقون
        سنة 2011؟» over four thousand reports that say much the same of every year, the
        search did not tell 2011's from the others and the answer was "not found"
        (the archive test, 2026-11-11). Taking turns, not instead: a report about 2011
        written in 2012 is still read.
        """
        filters = filters or SearchFilters()
        context: list[ContextChunk] = []
        titles: dict[str, str | None] = {}
        categories: dict[str, str | None] = {}
        languages: dict[str, str | None] = {}
        seen: dict[str, ContextChunk] = {}
        spent = 0
        full = False
        ranked, similarity = self._ranked(question, filters)
        order = [hit.chunk_id for hit in _leading_document_first(ranked)]
        if dated is not None:
            within, scores = self._ranked(
                question, filters.model_copy(update={"dated_from": dated[0], "dated_to": dated[1]})
            )
            similarity = {**scores, **similarity}
            order = _taking_turns([hit.chunk_id for hit in within], order)
        if about and self._mentions is not None:
            order = _about_first(order, self._mentions.chunk_ids(about, filters))
        for chunk_id in order:
            # Full, the rest of the ranking is read for copies only: a copy of a
            # passage sent is still a document that says it.
            full = full or len(context) >= self._max_chunks
            if full and not seen:
                break
            chunk = self._documents.get_chunk(chunk_id)
            if chunk is None:
                logger.debug("Skipping hit on unknown chunk %s", chunk_id)
                continue
            if chunk.document_id not in titles:
                document = self._documents.get(chunk.document_id)
                titles[chunk.document_id] = (
                    (document.title or document.path.stem) if document else None
                )
                categories[chunk.document_id] = document.category if document else None
                languages[chunk.document_id] = document.language if document else None
            title = titles[chunk.document_id]
            if title is None:
                continue  # deleted between indexing and asking
            # The same passage twice -- one file imported under two names, or a
            # repeated clause -- would spend the budget on nothing new.
            text_key = " ".join(chunk.text.split())
            if text_key in seen:
                sent = seen[text_key]
                if chunk.document_id != sent.document_id and title not in sent.also_in:
                    sent.also_in.append(title)
                continue
            if full:
                continue
            tokens = self._count_tokens(chunk.text)
            if spent + tokens > budget_tokens:
                full = True
                continue
            spent += tokens
            context.append(
                ContextChunk(
                    n=len(context) + 1,
                    chunk_id=chunk_id,
                    document_id=chunk.document_id,
                    title=title,
                    category=categories[chunk.document_id],
                    language=languages[chunk.document_id],
                    similarity=similarity.get(chunk_id),
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    text=chunk.text,
                    tokens=tokens,
                )
            )
            seen[text_key] = context[-1]
        return context

    def _text_of(self, chunk_id: str) -> str:
        chunk = self._documents.get_chunk(chunk_id)
        return chunk.text if chunk is not None else chunk_id

    def _ranked(
        self, question: str, filters: SearchFilters
    ) -> tuple[list[SearchHit], dict[str, float]]:
        """Keyword and meaning, fused by rank as the Search screen's hybrid mode does,
        with the strongest meaning matches kept a place; keyword alone on a build
        without sqlite-vec or the embedding model.

        Returns the ranking and each chunk's cosine score. The scores are carried
        separately because fusion overwrites `score` with an RRF total, which is a
        number on no scale: only the meaning search's own score says how well a
        passage matched, and the screen needs that to tell a question about the
        documents from a greeting.
        """
        keyword = self._keyword.search_any(question, top_k=self._candidates, filters=filters)
        if self._semantic is None:
            return keyword, {}
        semantic = [
            hit
            for hit in self._semantic.search_text(question, top_k=self._candidates, filters=filters)
            if hit.score >= self._min_similarity
        ]
        fused = reciprocal_rank_fusion([keyword, semantic], k=self._rrf_k, top_k=self._candidates)
        ranked = _meaning_keeps_its_place(
            fused, semantic, places=self._max_chunks // 2, text_of=self._text_of
        )
        return ranked, {hit.chunk_id: hit.score for hit in semantic}
