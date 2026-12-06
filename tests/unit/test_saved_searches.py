"""Saved searches (OA-27).

The ticket's "Done when" is `test_a_saved_search_run_later_returns_the_same_results`:
a search kept today, run again, finds the same thing.

Kept deliberately is what it stores -- the question, not the answer. The last section
pins that down: a saved search run after the library grows finds the new document,
which is the behaviour a bookmark of result ids would get wrong.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import SavedSearchesUnavailable
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DocumentStatus,
    ExtractedPage,
    FileType,
    SearchFilters,
    SearchMode,
)
from offline_analyzer.services.search_service import SearchService
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteSavedSearchRepository,
)

ARABIC = "عقد إيجار بين الطرفين"


@pytest.fixture
def container(settings: Settings):  # type: ignore[no-untyped-def]
    return build_container(settings)


@pytest.fixture
def documents(container) -> SqliteDocumentRepository:  # type: ignore[no-untyped-def]
    return SqliteDocumentRepository(container.database)


@pytest.fixture
def store(container) -> SqliteSavedSearchRepository:  # type: ignore[no-untyped-def]
    return SqliteSavedSearchRepository(container.database)


@pytest.fixture
def search(container) -> SearchService:  # type: ignore[no-untyped-def]
    return container.search


def add(
    documents: SqliteDocumentRepository,
    name: str,
    text: str,
    *,
    category: str = "Contract",
    file_type: FileType = FileType.TEXT,
) -> Document:
    document = Document(
        path=Path(f"/in/{name}.txt"),
        sha256=f"sha-{name}",
        file_type=file_type,
        size_bytes=len(text.encode()),
        modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        title=name,
        language="en",
        category=category,
        status=DocumentStatus.INDEXED,
    )
    documents.save_document(
        document,
        pages=[ExtractedPage(number=1, text=text)],
        chunks=[
            Chunk(
                document_id=document.id,
                index=0,
                text=text,
                page_start=1,
                page_end=1,
                token_count=len(text.split()),
            )
        ],
    )
    return document


@pytest.fixture
def library(documents: SqliteDocumentRepository) -> dict[str, Document]:
    return {
        "lease": add(documents, "lease", "The tenant shall pay rent monthly."),
        "invoice": add(documents, "invoice", "Rent invoice, amount due.", category="Invoice"),
        "arabic": add(documents, "arabic", ARABIC, category="عقود"),
    }


# --- the ticket's "Done when" ---------------------------------------------------


def test_a_saved_search_run_later_returns_the_same_results(
    search: SearchService, library: dict[str, Document]
) -> None:
    now = search.search("rent", mode=SearchMode.KEYWORD)
    assert now, "the fixture should match something, or this proves nothing"

    search.save_search("Rent", "rent", mode=SearchMode.KEYWORD)
    later = search.run_saved("Rent")

    assert [r.document_id for r in later] == [r.document_id for r in now]


def test_a_saved_search_keeps_its_filters(
    search: SearchService, library: dict[str, Document]
) -> None:
    filters = SearchFilters(categories=["Invoice"])
    direct = search.search("rent", mode=SearchMode.KEYWORD, filters=filters)

    search.save_search("Invoices only", "rent", mode=SearchMode.KEYWORD, filters=filters)
    later = search.run_saved("Invoices only")

    assert [r.document_id for r in later] == [r.document_id for r in direct]
    assert {r.category for r in later} == {"Invoice"}


def test_filters_round_trip_through_storage_as_filters_not_a_dict(
    search: SearchService, library: dict[str, Document]
) -> None:
    """They are handed straight to `search()`, so a dict would fail there rather
    than here, a long way from the row that caused it."""
    filters = SearchFilters(
        categories=["Invoice"],
        file_types=[FileType.TEXT],
        statuses=[DocumentStatus.INDEXED],
        modified_from=datetime(2024, 1, 1, tzinfo=UTC),
    )

    search.save_search("Everything set", "rent", filters=filters)
    saved = search.saved_search("Everything set")

    assert saved is not None
    assert isinstance(saved.filters, SearchFilters)
    assert saved.filters == filters


def test_the_mode_survives(search: SearchService, library: dict[str, Document]) -> None:
    search.save_search("Words only", "rent", mode=SearchMode.KEYWORD)

    saved = search.saved_search("Words only")

    assert saved is not None and saved.mode is SearchMode.KEYWORD


def test_an_arabic_query_and_name_survive(
    search: SearchService, library: dict[str, Document]
) -> None:
    search.save_search("عقود الإيجار", "إيجار", mode=SearchMode.KEYWORD)

    saved = search.saved_search("عقود الإيجار")

    assert saved is not None
    assert saved.query == "إيجار"
    assert search.run_saved("عقود الإيجار") is not None


# --- the question, not the answer -----------------------------------------------


def test_a_saved_search_finds_documents_imported_after_it_was_saved(
    search: SearchService, documents: SqliteDocumentRepository, library: dict[str, Document]
) -> None:
    """The reason it stores a query rather than result ids. A bookmark of ids would
    quietly stop matching the library it was meant to describe."""
    search.save_search("Rent", "rent", mode=SearchMode.KEYWORD)
    before = len(search.run_saved("Rent"))

    add(documents, "renewal", "Rent increases on renewal.")

    assert len(search.run_saved("Rent")) == before + 1


# --- managing them --------------------------------------------------------------


def test_saved_searches_come_back_newest_first(search: SearchService) -> None:
    search.save_search("First", "a")
    search.save_search("Second", "b")

    names = [s.name for s in search.saved_searches()]

    assert names[0] == "Second"
    assert set(names) == {"First", "Second"}


def test_saving_under_a_name_you_used_updates_that_one(search: SearchService) -> None:
    first = search.save_search("Rent", "rent", mode=SearchMode.KEYWORD)

    updated = search.save_search("Rent", "rent OR lease", mode=SearchMode.HYBRID)

    assert len(search.saved_searches()) == 1
    assert updated.query == "rent OR lease"
    assert updated.mode is SearchMode.HYBRID
    # The id and the date it was first kept survive, so anything pointing at it
    # keeps working and "saved on" stays true.
    assert updated.id == first.id
    assert updated.created_at == first.created_at


def test_two_names_differing_only_in_case_are_one_saved_search(search: SearchService) -> None:
    search.save_search("Rent", "rent")
    search.save_search("rent", "rent OR lease")

    assert len(search.saved_searches()) == 1


def test_a_saved_search_can_be_deleted(search: SearchService) -> None:
    search.save_search("Rent", "rent")

    assert search.delete_saved("Rent") is True
    assert search.saved_searches() == []


def test_deleting_one_that_is_not_there_says_so(search: SearchService) -> None:
    assert search.delete_saved("Never existed") is False


def test_running_one_that_is_not_there_says_which(search: SearchService) -> None:
    with pytest.raises(KeyError, match="Never existed"):
        search.run_saved("Never existed")


def test_a_name_that_is_only_whitespace_is_refused(search: SearchService) -> None:
    """Otherwise the Search screen grows an entry nobody can pick out of a list."""
    with pytest.raises(ValueError, match="needs a name"):
        search.save_search("   ", "rent")


def test_a_name_is_stored_trimmed(search: SearchService) -> None:
    saved = search.save_search("  Rent  ", "rent")

    assert saved.name == "Rent"


# --- storage level --------------------------------------------------------------


def test_the_repository_round_trips_everything(store: SqliteSavedSearchRepository) -> None:
    from offline_analyzer.core.models import SavedSearch

    original = SavedSearch(
        name="Contracts",
        query="lease",
        mode=SearchMode.SEMANTIC,
        filters=SearchFilters(categories=["Contract"]),
    )

    store.save(original)
    [stored] = store.list_all()

    assert stored.id == original.id
    assert stored.query == "lease"
    assert stored.mode is SearchMode.SEMANTIC
    assert stored.filters.categories == ["Contract"]


def test_an_unknown_name_reads_back_as_none(store: SqliteSavedSearchRepository) -> None:
    assert store.get("Nothing") is None


def test_a_build_without_storage_still_searches(
    container,
    library: dict[str, Document],  # type: ignore[no-untyped-def]
) -> None:
    """Saved searches are a convenience on top of search, so their absence must cost
    only themselves."""
    bare = SearchService(
        documents=SqliteDocumentRepository(container.database),
        keyword=container.keyword_search,
    )

    assert bare.search("rent", mode=SearchMode.KEYWORD) is not None
    with pytest.raises(SavedSearchesUnavailable):
        bare.save_search("Rent", "rent")


def test_match_case_and_whole_word_survive(search: SearchService) -> None:
    from offline_analyzer.core.models import TextMatch

    search.save_search("Exact", "Lease", match=TextMatch(case_sensitive=True, whole_word=True))

    saved = search.saved_search("Exact")
    assert saved is not None
    assert saved.match == TextMatch(case_sensitive=True, whole_word=True)
