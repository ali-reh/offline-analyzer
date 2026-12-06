from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container, build_extractor_registry
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    DocumentStatus,
    FileType,
    SearchFilters,
    SearchMode,
)
from offline_analyzer.core.ports import DocumentRepository
from offline_analyzer.llm.factory import estimate_tokens
from offline_analyzer.search.keyword import KeywordSearch
from offline_analyzer.search.semantic import SemanticSearch
from offline_analyzer.services.ingest_service import IngestService
from offline_analyzer.services.search_service import SearchService
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteJobRepository,
)
from tests.fakes import BagOfWordsEmbedder, FakeOcr

pytest.importorskip("sqlite_vec", reason="hybrid search needs the 'search' extra")

LEASE = (
    "LEASE AGREEMENT 2024-118\n\n"
    "This Lease is made between ACME Holding Ltd and the tenant.\n"
    "The lease runs for twelve months and the rent is 4500 USD per month.\n"
)
INVOICE = "INVOICE 2024-902\nParts, freight and assembly labour.\nTotal due: 780 EUR.\n"
RECIPE = "Sponge cake: flour, butter, eggs, sugar. Bake forty minutes.\n"


@pytest.fixture
def service(tmp_path: Path, settings: Settings) -> tuple[SearchService, DocumentRepository]:
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "lease.txt").write_text(LEASE, encoding="utf-8")
    (folder / "invoice.txt").write_text(INVOICE, encoding="utf-8")
    (folder / "recipe.txt").write_text(RECIPE, encoding="utf-8")

    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    semantic = SemanticSearch(container.database, BagOfWordsEmbedder())
    IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
        vectors=semantic,
    ).ingest(folder)
    return (
        SearchService(
            documents=documents,
            keyword=KeywordSearch(container.database, documents),
            semantic=semantic,
        ),
        documents,
    )


# --- the service ------------------------------------------------------------


def test_hybrid_runs_both_searches(service: tuple[SearchService, DocumentRepository]) -> None:
    searcher, _ = service

    results = searcher.search("lease agreement", mode=SearchMode.HYBRID)

    assert results
    assert any(result.match_type is SearchMode.HYBRID for result in results)


def test_keyword_mode_does_not_claim_hybrid(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service

    results = searcher.search("lease", mode=SearchMode.KEYWORD)

    assert results
    assert all(result.match_type is SearchMode.KEYWORD for result in results)


def test_semantic_mode_is_tagged_semantic(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service

    results = searcher.search("lease", mode=SearchMode.SEMANTIC)

    assert results
    assert all(result.match_type is SearchMode.SEMANTIC for result in results)


def test_hybrid_degrades_to_keyword_without_embeddings(tmp_path: Path, settings: Settings) -> None:
    """A machine with no embedding weights still searches; the tag says keyword, so
    nobody is told a fusion happened that did not."""
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "lease.txt").write_text(LEASE, encoding="utf-8")

    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
    ).ingest(folder)
    searcher = SearchService(
        documents=documents, keyword=KeywordSearch(container.database, documents), semantic=None
    )

    results = searcher.search("lease", mode=SearchMode.HYBRID)

    assert searcher.semantic_available is False
    assert results
    assert all(result.match_type is SearchMode.KEYWORD for result in results)


# --- what the screen shows --------------------------------------------------


def test_a_result_carries_everything_the_screen_draws(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, documents = service

    (result,) = [r for r in searcher.search("lease", mode=SearchMode.KEYWORD) if r.title == "lease"]

    stored = documents.get(result.document_id)
    assert stored is not None
    assert result.path == stored.path
    assert result.file_type is FileType.TEXT
    # INDEXED, not CHUNKED: this fixture wires the embedding stage in, so the pipeline
    # runs one stage further.
    assert result.status is DocumentStatus.INDEXED
    assert result.page == 1
    assert result.page_count == 1
    assert result.modified_at == stored.modified_at
    assert result.snippet
    assert result.matches, "the keyword offsets were dropped on the way to the screen"


def test_ocr_confidence_comes_from_the_page_the_hit_is_on(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    """None means the page came off a text layer, which is not a confidence of zero."""
    searcher, _ = service

    results = searcher.search("lease", mode=SearchMode.KEYWORD)

    assert all(result.ocr_confidence is None for result in results)


def test_a_hit_in_a_deleted_document_is_dropped(
    service: tuple[SearchService, DocumentRepository], settings: Settings
) -> None:
    """A row with no name to click is worse than one row fewer."""
    searcher, documents = service
    database = build_container(settings).database
    target = next(d for d in documents.list_documents(limit=100) if d.path.name == "lease.txt")
    with database.connection:
        database.connection.execute("DELETE FROM documents WHERE id = ?", (target.id,))

    results = searcher.search("lease agreement", mode=SearchMode.HYBRID)

    assert all(result.document_id != target.id for result in results)


# --- filters ----------------------------------------------------------------


def test_a_language_filter_narrows_the_results(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service

    everything = searcher.search("lease", mode=SearchMode.KEYWORD)
    filtered = searcher.search(
        "lease", mode=SearchMode.KEYWORD, filters=SearchFilters(languages=["ar"])
    )

    assert everything
    assert filtered == []


def test_a_file_type_filter_narrows_the_results(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service

    text_only = searcher.search(
        "lease", mode=SearchMode.KEYWORD, filters=SearchFilters(file_types=[FileType.TEXT])
    )
    pdf_only = searcher.search(
        "lease", mode=SearchMode.KEYWORD, filters=SearchFilters(file_types=[FileType.PDF])
    )

    assert text_only
    assert pdf_only == []


def test_a_status_filter_narrows_the_results(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service

    indexed = searcher.search(
        "lease", mode=SearchMode.KEYWORD, filters=SearchFilters(statuses=[DocumentStatus.INDEXED])
    )
    failed = searcher.search(
        "lease", mode=SearchMode.KEYWORD, filters=SearchFilters(statuses=[DocumentStatus.FAILED])
    )

    assert indexed
    assert failed == []


def test_a_date_range_narrows_the_results(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, documents = service
    modified = documents.list_documents(limit=1)[0].modified_at

    inside = searcher.search(
        "lease",
        mode=SearchMode.KEYWORD,
        filters=SearchFilters(modified_from=modified - timedelta(days=1)),
    )
    before = searcher.search(
        "lease",
        mode=SearchMode.KEYWORD,
        filters=SearchFilters(modified_to=datetime(2000, 1, 1, tzinfo=UTC)),
    )

    assert inside
    assert before == []


def test_filters_apply_to_semantic_search_too(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    """vec0 applies its k inside the index, before anything can be joined, so this is
    the path that has to over-fetch to filter correctly."""
    searcher, _ = service

    everything = searcher.search("lease agreement", mode=SearchMode.SEMANTIC)
    filtered = searcher.search(
        "lease agreement", mode=SearchMode.SEMANTIC, filters=SearchFilters(languages=["ar"])
    )

    assert everything
    assert filtered == []


def test_filters_apply_to_hybrid_search_too(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service

    filtered = searcher.search(
        "lease agreement",
        mode=SearchMode.HYBRID,
        filters=SearchFilters(file_types=[FileType.TEXT]),
    )

    assert filtered
    assert all(result.file_type is FileType.TEXT for result in filtered)


def test_an_empty_filter_restricts_nothing(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service

    assert SearchFilters().is_empty is True
    assert searcher.search("lease", mode=SearchMode.KEYWORD, filters=SearchFilters())


def test_filters_narrow_before_the_limit_not_after(tmp_path: Path, settings: Settings) -> None:
    """The bug this guards: filtering the top 20 instead of filtering the search would
    return nothing whenever the excluded documents happen to rank highest."""
    folder = tmp_path / "documents"
    folder.mkdir()
    for index in range(8):
        (folder / f"noise{index}.txt").write_text(f"lease {index}\n", encoding="utf-8")
    (folder / "wanted.md").write_text("lease agreement, the one we want\n", encoding="utf-8")

    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
    ).ingest(folder)
    searcher = SearchService(
        documents=documents, keyword=KeywordSearch(container.database, documents), semantic=None
    )
    # Mark the one we want, so a filter can single it out.
    wanted = next(d for d in documents.list_documents(limit=100) if d.path.name == "wanted.md")
    wanted.category = "contracts"
    documents.upsert(wanted)

    results = searcher.search(
        "lease", mode=SearchMode.KEYWORD, filters=SearchFilters(categories=["contracts"]), top_k=1
    )

    assert [result.title for result in results] == ["wanted"]


# --- file names ------------------------------------------------------------------


def test_a_file_is_found_by_its_name(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service
    # ".txt" is in every file name and in none of the texts.
    results = searcher.search("txt", mode=SearchMode.KEYWORD)
    assert sorted(r.path.name for r in results) == ["invoice.txt", "lease.txt", "recipe.txt"]
    # Found by name alone: the snippet is how the text begins, not a label.
    assert all(r.snippet and not r.snippet.startswith("File name") for r in results)


def test_the_title_and_the_text_are_both_highlighted(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service
    [lease] = [r for r in searcher.search("lease", mode=SearchMode.KEYWORD) if r.title == "lease"]
    assert [(s.start, s.end) for s in lease.title_matches] == [(0, 5)]  # the name
    assert lease.matches  # and the text inside it


def test_names_follow_match_case_and_the_filters(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    from offline_analyzer.core.models import FileType, TextMatch

    searcher, _ = service
    assert not searcher.search("TXT", mode=SearchMode.KEYWORD, match=TextMatch(case_sensitive=True))
    only_pdf = SearchFilters(file_types=[FileType.PDF])
    assert not searcher.search("txt", mode=SearchMode.KEYWORD, filters=only_pdf)


def test_a_document_found_by_its_text_is_not_listed_twice(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    searcher, _ = service
    results = searcher.search("lease", mode=SearchMode.KEYWORD)
    assert [r.path.name for r in results].count("lease.txt") == 1


def test_a_date_filter_without_a_timezone_does_not_crash(
    service: tuple[SearchService, DocumentRepository],
) -> None:
    """The CLI's --from hands over a naive date. The file-name pass compared it with
    the documents' timezone-aware dates and raised TypeError, so every keyword and
    hybrid search with a date filter crashed. Read as UTC, as the SQL path reads it."""
    searcher, _ = service

    since = SearchFilters(modified_from=datetime(2000, 1, 1))
    until = SearchFilters(modified_to=datetime(2000, 1, 1))

    assert searcher.search("lease", mode=SearchMode.KEYWORD, filters=since)
    assert searcher.search("txt", mode=SearchMode.HYBRID, filters=since)
    assert searcher.search("txt", mode=SearchMode.KEYWORD, filters=until) == []
