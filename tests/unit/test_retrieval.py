from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import build_container, build_extractor_registry
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import SearchFilters, SearchHit, SearchMode, TextSpan
from offline_analyzer.llm.factory import estimate_tokens
from offline_analyzer.search.keyword import KeywordSearch
from offline_analyzer.search.retrieval import ChatRetriever, _meaning_keeps_its_place
from offline_analyzer.search.semantic import SemanticSearch
from offline_analyzer.services.ingest_service import IngestService
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteJobRepository,
)
from tests.fakes import BagOfWordsEmbedder, FakeOcr

# Paragraphs, so the small chunk size below cuts each document into several chunks:
# a budget can only be tested where there is more than fits.
LEASE = (
    "LEASE AGREEMENT 2024-118\n\n"
    "This lease is made between ACME Holding Ltd, the landlord, and Sara Haddad.\n\n"
    "The monthly rent is 4500 USD, payable on the first day of each month.\n\n"
    "The lease runs for twelve months starting on 1 March 2024.\n\n"
    "Either party may end the lease with sixty days written notice.\n"
)
INVOICE = (
    "INVOICE 2024-902 from Nordic Parts AB.\n\n"
    "Parts, freight and assembly labour for the March order.\n\n"
    "Total due: 780 EUR, payable within thirty days.\n"
)
RECIPE = (
    "Sponge cake for eight people.\n\n"
    "Mix flour, butter, eggs and sugar until smooth.\n\n"
    "Bake forty minutes at 180 degrees.\n"
)

RENT = "What is the monthly rent?"


def _library(
    tmp_path: Path, *, vectors: bool, extra: dict[str, str] | None = None, **options: Any
) -> tuple[ChatRetriever, dict[str, str], Settings]:
    """Three imported documents, and a retriever over them built with `options`. Ids
    are keyed by file name."""
    folder = tmp_path / "documents"
    folder.mkdir(parents=True)
    files = {"lease.txt": LEASE, "invoice.txt": INVOICE, "recipe.txt": RECIPE, **(extra or {})}
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")

    settings = Settings(
        app={"data_dir": tmp_path / "data"},
        graph={"enabled": False},
        processing={"chunk_size_tokens": 60, "chunk_overlap_tokens": 10},
    )
    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    semantic = SemanticSearch(container.database, BagOfWordsEmbedder()) if vectors else None
    IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
        vectors=semantic,
    ).ingest(folder)

    retriever = ChatRetriever(
        documents=documents,
        keyword=KeywordSearch(container.database, documents),
        semantic=semantic,
        count_tokens=estimate_tokens,
        **options,
    )
    ids = {document.path.name: document.id for document in documents.list_all()}
    return retriever, ids, settings


@pytest.fixture
def hybrid(tmp_path: Path) -> tuple[ChatRetriever, dict[str, str]]:
    pytest.importorskip("sqlite_vec", reason="semantic retrieval needs the 'search' extra")
    retriever, ids, _ = _library(tmp_path, vectors=True)
    return retriever, ids


def test_the_chunk_that_answers_comes_first(hybrid) -> None:
    retriever, ids = hybrid

    context = retriever.retrieve(RENT, budget_tokens=4500)

    assert context[0].document_id == ids["lease.txt"]
    assert "4500 USD" in context[0].text
    assert context[0].title == "lease"
    assert context[0].page_start == context[0].page_end == 1


def test_chunks_are_whole_numbered_and_unique(hybrid) -> None:
    retriever, _ = hybrid

    context = retriever.retrieve(RENT, budget_tokens=4500)

    assert [chunk.n for chunk in context] == list(range(1, len(context) + 1))
    assert len({chunk.text for chunk in context}) == len(context)
    # The full chunk, not a search snippet: it ends where the paragraph does.
    assert context[0].text.rstrip().endswith("first day of each month.")


def test_document_ids_keep_other_documents_out(hybrid) -> None:
    retriever, ids = hybrid
    allowed = {ids["lease.txt"], ids["recipe.txt"]}

    context = retriever.retrieve(
        "What is the total due on the invoice?",
        SearchFilters(document_ids=sorted(allowed)),
        budget_tokens=4500,
    )

    assert context
    assert {chunk.document_id for chunk in context} <= allowed


@pytest.mark.parametrize("budget", [0, 20, 45, 90, 4500])
def test_the_budget_is_never_exceeded(hybrid, budget: int) -> None:
    retriever, _ = hybrid

    context = retriever.retrieve(RENT, budget_tokens=budget)

    assert sum(chunk.tokens for chunk in context) <= budget
    assert all(chunk.tokens == estimate_tokens(chunk.text) for chunk in context)


def test_a_bigger_budget_only_adds_chunks_after_the_ones_already_there(hybrid) -> None:
    retriever, _ = hybrid

    small = retriever.retrieve(RENT, budget_tokens=45)
    large = retriever.retrieve(RENT, budget_tokens=4500)

    assert 0 < len(small) < len(large)
    assert [chunk.text for chunk in large[: len(small)]] == [chunk.text for chunk in small]


def test_no_more_than_max_chunks_however_large_the_budget(tmp_path: Path) -> None:
    pytest.importorskip("sqlite_vec", reason="semantic retrieval needs the 'search' extra")
    capped, _, _ = _library(tmp_path / "capped", vectors=True, max_chunks=2)
    uncapped, _, _ = _library(tmp_path / "uncapped", vectors=True, max_chunks=100)

    few = capped.retrieve(RENT, budget_tokens=4500)
    many = uncapped.retrieve(RENT, budget_tokens=4500)

    assert len(few) == 2 < len(many)
    assert [chunk.text for chunk in few] == [chunk.text for chunk in many[:2]]


def test_meaning_matches_below_the_floor_are_left_out(tmp_path: Path) -> None:
    """ "is it?" has no word long enough for the keyword index, so whatever comes back
    came from the meaning search -- and the floor decides whether anything does."""
    pytest.importorskip("sqlite_vec", reason="semantic retrieval needs the 'search' extra")
    open_door, _, _ = _library(tmp_path / "open", vectors=True, min_similarity=0.0)
    closed, _, _ = _library(tmp_path / "closed", vectors=True, min_similarity=1.01)

    assert open_door.retrieve("is it?", budget_tokens=4500)
    assert closed.retrieve("is it?", budget_tokens=4500) == []


def test_keyword_only_works_without_sqlite_vec(tmp_path: Path, monkeypatch) -> None:
    # As on a build without the 'search' extra: the import fails, so the vector
    # migration is skipped and the extension is never loaded.
    monkeypatch.setitem(sys.modules, "sqlite_vec", None)
    retriever, ids, settings = _library(tmp_path, vectors=False)
    assert not build_container(settings).database.has_vectors

    context = retriever.retrieve(RENT, budget_tokens=4500)

    assert context[0].document_id == ids["lease.txt"]
    assert "4500 USD" in context[0].text


def test_keyword_retrieval_takes_a_sentence_not_a_search(tmp_path: Path, monkeypatch) -> None:
    """Find wants every word on the chunk, and no chunk says "what": a question must
    still find the passage by the words that name its subject."""
    monkeypatch.setitem(sys.modules, "sqlite_vec", None)
    retriever, ids, _ = _library(tmp_path, vectors=False)

    context = retriever.retrieve("How much is the TOTAL due, please?", budget_tokens=4500)

    assert context[0].document_id == ids["invoice.txt"]
    assert "780 EUR" in context[0].text


# --- the best meaning match keeps its place ---------------------------------


def _hit(name: str, score: float, mode: SearchMode) -> SearchHit:
    return SearchHit(document_id=name, chunk_id=name, score=score, snippet=name, mode=mode)


def test_the_top_meaning_match_survives_a_flood_of_keyword_matches() -> None:
    """The bug this fixes: `search_any` matches any word of the question, so "how much
    rent does the lease with Sara Khalil charge?" pulled in every document mentioning
    "rent" or "lease". RRF reads rank, not score, so those outscored the one document
    that answered it -- in Arabic, which the keyword leg cannot match from an English
    question -- and it fell past `max_chunks`. The model was told it did not exist.
    """
    answers_it = _hit("lease_ar", 0.596, SearchMode.SEMANTIC)
    semantic = [
        answers_it,
        *(_hit(f"weak-{i}", 0.4 - i / 100, SearchMode.SEMANTIC) for i in range(5)),
    ]
    # What fusion made of it: everything both searches found, then the lone match.
    fused = [*(_hit(f"noise-{i}", 0.02, SearchMode.HYBRID) for i in range(9)), answers_it]

    ranked = _meaning_keeps_its_place(fused, semantic, places=4)

    assert ranked[0].chunk_id == "lease_ar"
    assert [hit.chunk_id for hit in ranked[:8]].count("lease_ar") == 1


def test_the_rest_of_the_order_is_the_fusion_unchanged() -> None:
    """Only the head is reserved. Keyword matches still fill what is left, so an exact
    term the meaning search misses is not shut out."""
    semantic = [_hit("meaning", 0.6, SearchMode.SEMANTIC)]
    fused = [_hit(name, 0.02, SearchMode.HYBRID) for name in ("a", "b", "c")]

    ranked = _meaning_keeps_its_place(fused, semantic, places=4)

    assert [hit.chunk_id for hit in ranked] == ["meaning", "a", "b", "c"]


def test_a_chunk_is_never_listed_twice() -> None:
    shared = _hit("shared", 0.6, SearchMode.SEMANTIC)
    ranked = _meaning_keeps_its_place(
        [shared, _hit("other", 0.02, SearchMode.HYBRID)], [shared], places=4
    )

    assert [hit.chunk_id for hit in ranked] == ["shared", "other"]


def test_the_fused_copy_is_the_one_kept() -> None:
    """The fused hit carries the keyword leg's match offsets; the raw meaning hit has
    none, and the reader needs them to step through hits on the page."""
    plain = _hit("same", 0.6, SearchMode.SEMANTIC)
    with_offsets = plain.model_copy(update={"matches": [TextSpan(start=0, end=4)]})

    ranked = _meaning_keeps_its_place([with_offsets], [plain], places=4)

    assert ranked[0].matches == [TextSpan(start=0, end=4)]


def test_without_a_meaning_search_the_fusion_stands() -> None:
    fused = [_hit("a", 0.02, SearchMode.KEYWORD)]

    assert _meaning_keeps_its_place(fused, [], places=4) == fused
    assert _meaning_keeps_its_place(fused, [_hit("b", 0.6, SearchMode.SEMANTIC)], places=0) == fused


def test_copies_of_one_text_take_one_meaning_place() -> None:
    """One short Arabic lease imported three times took three of the four places, and
    the lease with Sara Khalil -- the next meaning match -- was cut. "How many people
    pay rent?" was answered with one person."""
    texts = {"scan-1": "same lease", "scan-2": "same lease", "copy": "same lease"}
    semantic = [
        _hit(name, score, SearchMode.SEMANTIC)
        for name, score in (
            ("contract-77", 0.47),
            ("scan-1", 0.39),
            ("copy", 0.39),
            ("scan-2", 0.39),
            ("lease_ar", 0.38),
        )
    ]
    fused = [_hit(f"noise-{i}", 0.02, SearchMode.HYBRID) for i in range(9)]

    ranked = _meaning_keeps_its_place(
        fused, semantic, places=4, text_of=lambda chunk_id: texts.get(chunk_id, chunk_id)
    )

    assert [hit.chunk_id for hit in ranked[:3]] == ["contract-77", "scan-1", "lease_ar"]


def test_a_passage_another_document_shares_names_it(tmp_path: Path) -> None:
    """Sent once, but said: lease_ar, a copy of lease_copy, was dropped without a word,
    and the answer named one document where there were two (Task 41)."""
    from offline_analyzer.services.chat_service import _passage

    retriever, _, _ = _library(
        tmp_path, vectors=False, extra={"lease_copy.txt": LEASE + "\nSigned copy.\n"}
    )
    context = retriever.retrieve(RENT, budget_tokens=4500)

    rent = [chunk for chunk in context if "4500 USD" in chunk.text]
    assert len(rent) == 1  # one passage for the one text
    (other,) = {"lease", "lease_copy"} - {rent[0].title}
    assert rent[0].also_in == [other]
    assert f'also_in="{other}"' in _passage(rent[0], [])
