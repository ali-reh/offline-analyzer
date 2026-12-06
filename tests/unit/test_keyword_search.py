from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from offline_analyzer.bootstrap import build_container, build_extractor_registry
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import SearchMode, TextMatch
from offline_analyzer.core.ports import DocumentRepository
from offline_analyzer.interfaces.cli.main import app
from offline_analyzer.llm.factory import estimate_tokens
from offline_analyzer.processing.cleaning import SEARCH_FOLD, fold_for_search
from offline_analyzer.search.keyword import KeywordSearch, parse
from offline_analyzer.services.ingest_service import IngestService
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteJobRepository,
)
from tests.fakes import FakeOcr

LEASE = (
    "LEASE AGREEMENT 2024-118\n\n"
    "This Lease is made between ACME Holding Ltd and the tenant.\n"
    "The lease runs for twelve months and the rent is 4500 USD per month.\n"
    "Either party may end this lease with sixty days of written notice.\n"
)
WHOLE_WORDS = TextMatch(whole_word=True)
ARABIC_LEASE = "عقد إيجار\nشركة أكمي القابضة\nالمبلغ: 4500 دولار\n"  # noqa: RUF001
CONTRACT = "The contract was enacted after a protracted negotiation.\n"


@pytest.fixture
def indexed(tmp_path: Path, settings: Settings) -> tuple[KeywordSearch, DocumentRepository]:
    """A real index: the documents go through the actual ingest pipeline, so the FTS
    rows are the ones an import would have produced rather than hand-written."""
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "lease.txt").write_text(LEASE, encoding="utf-8")
    (folder / "arabic.txt").write_text(ARABIC_LEASE, encoding="utf-8")
    (folder / "contract.txt").write_text(CONTRACT, encoding="utf-8")

    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
    ).ingest(folder)
    return KeywordSearch(container.database, documents), documents


def page_text(documents: DocumentRepository, document_id: str, number: int) -> str:
    return next(p.text for p in documents.get_pages(document_id) if p.number == number)


# --- the ticket's acceptance criteria ---------------------------------------


def test_an_english_word_is_found(indexed: tuple[KeywordSearch, DocumentRepository]) -> None:
    search, documents = indexed

    (hit,) = search.search("lease")

    stored = documents.get(hit.document_id)
    assert stored is not None and stored.path.name == "lease.txt"
    assert hit.mode is SearchMode.KEYWORD


def test_an_arabic_word_is_found(indexed: tuple[KeywordSearch, DocumentRepository]) -> None:
    search, documents = indexed

    (hit,) = search.search("إيجار")

    stored = documents.get(hit.document_id)
    assert stored is not None and stored.path.name == "arabic.txt"


def test_hit_offsets_match_the_page_text(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    """The offsets are the whole point of the ticket: slicing the page at each span
    has to give back the matched word, or the UI highlights the wrong characters."""
    search, documents = indexed

    (hit,) = search.search("lease")

    assert hit.page is not None
    text = page_text(documents, hit.document_id, hit.page)
    assert [text[span.start : span.end].lower() for span in hit.matches] == ["lease"] * 4


def test_offsets_are_in_reading_order(indexed: tuple[KeywordSearch, DocumentRepository]) -> None:
    """ "Hit 2 of 4" means the second one down the page, so they cannot come back in
    whatever order the terms happened to be searched in."""
    search, _ = indexed

    (hit,) = search.search("lease")

    starts = [span.start for span in hit.matches]
    assert starts == sorted(starts)
    assert len(set(starts)) == len(starts), "the same position was reported twice"


def test_a_query_with_quotes_does_not_error(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, _ = indexed

    assert search.search('he said "lease"') == []
    assert search.search('"""') == []
    assert search.search('"') == []


def test_arabic_offsets_match_the_page_text(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, documents = indexed

    (hit,) = search.search("إيجار")

    assert hit.page is not None
    text = page_text(documents, hit.document_id, hit.page)
    assert [text[s.start : s.end] for s in hit.matches] == ["إيجار"]


# --- escaping ---------------------------------------------------------------


@pytest.mark.parametrize("query", ["AND", "OR", "NOT", "NEAR", "*", "^lease", "lease:", "(lease"])
def test_fts5_operators_are_searched_for_not_executed(
    indexed: tuple[KeywordSearch, DocumentRepository], query: str
) -> None:
    """A bare OR is a syntax error to FTS5 and `*` is a prefix operator; a person
    typing either means the characters, not the grammar."""
    search, _ = indexed

    search.search(query)  # must not raise


def test_a_bare_operator_word_matches_the_text_instead(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    """Quoting is not just crash-avoidance: "and" is a real word on the page."""
    search, documents = indexed

    (hit,) = search.search("AND", match=WHOLE_WORDS)

    text = page_text(documents, hit.document_id, hit.page or 1)
    found = [text[s.start : s.end].lower() for s in hit.matches]
    assert found == ["and", "and"], "the lease text says 'and' twice"


# --- prefix search ----------------------------------------------------------


def test_a_trailing_star_truncates_the_word(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, documents = indexed

    (hit,) = search.search("leas*")

    text = page_text(documents, hit.document_id, hit.page or 1)
    assert [text[s.start : s.end].lower() for s in hit.matches] == ["lease"] * 4


def test_with_whole_words_a_partial_word_finds_nothing(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    """Match whole word: "leas" on its own is not a word in the document."""
    search, _ = indexed

    assert search.search("leas", match=WHOLE_WORDS) == []


def test_by_default_a_partial_word_finds_the_words_it_is_in(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    """As an editor's Find does: "leas" finds LEASE, Lease and lease, no `*` needed,
    and the highlight covers exactly the letters typed."""
    search, documents = indexed

    (hit,) = search.search("leas")

    text = page_text(documents, hit.document_id, hit.page or 1)
    assert [text[s.start : s.end].lower() for s in hit.matches] == ["leas"] * 4


def test_a_prefix_can_match_several_words(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, documents = indexed

    (hit,) = search.search("agree*")

    text = page_text(documents, hit.document_id, hit.page or 1)
    assert [text[s.start : s.end] for s in hit.matches] == ["AGREEMENT"]


# --- Arabic letter forms ----------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "in_the_document"),
    [
        ("ايجار", "إيجار"),  # plain alef for alef-with-hamza
        ("إيجار", "إيجار"),  # exactly as written
        ("شركه", "شركة"),  # heh for teh marbuta
        ("شركة", "شركة"),
        ("ألمبلغ", "المبلغ"),  # hamza where the document has none
    ],
)
def test_arabic_letter_forms_are_interchangeable(
    indexed: tuple[KeywordSearch, DocumentRepository], typed: str, in_the_document: str
) -> None:
    """People type these forms interchangeably and unicode61 treats them as different
    words, so searching one has to find the other."""
    search, documents = indexed

    (hit,) = search.search(typed)

    text = page_text(documents, hit.document_id, hit.page or 1)
    assert [text[s.start : s.end] for s in hit.matches] == [in_the_document]


def test_the_offsets_point_at_the_documents_own_spelling(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    """Folding is for matching only. The stored text keeps its hamza, and the
    highlight has to land on the letters actually on the page."""
    search, documents = indexed

    (hit,) = search.search("ايجار")

    text = page_text(documents, hit.document_id, hit.page or 1)
    span = hit.matches[0]
    assert text[span.start : span.end] == "إيجار"


def test_folding_never_changes_the_length() -> None:
    """Offsets in the folded text are used as offsets in the original, which only
    holds while every substitution is one character for one."""
    for original, folded in SEARCH_FOLD.items():
        assert len(original) == len(folded) == 1
    sample = "عقد إيجار شركة أكمي ٱلقابضة مؤسسة على"
    assert len(fold_for_search(sample)) == len(sample)


def test_an_empty_query_does_not_reach_the_database(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, _ = indexed

    assert search.search("") == []
    assert search.search("!!!") == []


# --- matching behaviour -----------------------------------------------------


def test_with_whole_words_a_match_is_a_whole_word(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    """Match whole word: "act" must not light up "contract" and "protracted"."""
    search, _ = indexed

    assert search.search("act", match=WHOLE_WORDS) == []


def test_by_default_a_match_can_be_inside_a_word(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, documents = indexed

    (hit,) = search.search("act")

    text = page_text(documents, hit.document_id, hit.page or 1)
    # The word each match sits in, and the letters highlighted within it.
    words = [w.group() for w in re.finditer(r"\w+", text)]
    inside = [next(w for w in words if "act" in w) for _ in hit.matches]
    assert [text[s.start : s.end] for s in hit.matches] == ["act"] * 3
    assert {w.group() for w in re.finditer(r"\w*act\w*", text)} == {
        "contract",
        "enacted",
        "protracted",
    }
    assert inside


def test_match_case_finds_only_that_case(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, documents = indexed

    (hit,) = search.search("Lease", match=TextMatch(case_sensitive=True))

    text = page_text(documents, hit.document_id, hit.page or 1)
    assert [text[s.start : s.end] for s in hit.matches] == ["Lease"]
    assert search.search("LEASE AGREEMENT", match=TextMatch(case_sensitive=True))
    assert search.search("lease agreement", match=TextMatch(case_sensitive=True)) == []


def test_a_quoted_phrase_matches_as_written(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, documents = indexed

    (hit,) = search.search('"written notice"')

    text = page_text(documents, hit.document_id, hit.page or 1)
    assert [text[s.start : s.end] for s in hit.matches] == ["written notice"]
    assert search.search('"notice written"') == []


def test_a_two_letter_query_is_searched_too(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    """Too short for the trigram index, so it is a scan -- still found, still marked."""
    search, documents = indexed

    hits = search.search("45")

    assert len(hits) == 2
    text = page_text(documents, hits[0].document_id, hits[0].page or 1)
    assert all(text[s.start : s.end] == "45" for s in hits[0].matches)


def test_arabic_vowel_marks_do_not_stop_a_match(tmp_path: Path, settings: Settings) -> None:
    """A shadda on the page (المورّدين) must not hide it from a search typed without
    one, and the highlight covers the word as written, mark included. (Written
    directly: import's cleaning would take the mark off first.)"""
    from datetime import UTC, datetime

    from offline_analyzer.core.models import Chunk, Document, ExtractedPage, FileType

    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    text = "عقود المورّدين الجديدة"
    document = Document(
        path=tmp_path / "suppliers.pdf",
        sha256="suppliers",
        file_type=FileType.PDF,
        size_bytes=1,
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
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
                token_count=3,
            )
        ],
    )

    (hit,) = KeywordSearch(container.database, documents).search("الموردين")

    assert [text[s.start : s.end] for s in hit.matches] == ["المورّدين"]


def test_a_new_chunk_is_searchable_by_substring_at_once(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    """The trigram index follows `chunks` through triggers, like chunks_fts."""
    search, _ = indexed

    assert search.search("ACM")  # ACME Holding, in the lease


def test_by_default_matching_ignores_case(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, documents = indexed

    (hit,) = search.search("LeAsE")

    text = page_text(documents, hit.document_id, hit.page or 1)
    found = [text[s.start : s.end] for s in hit.matches]
    assert "LEASE" in found and "Lease" in found and "lease" in found


def test_all_terms_must_be_present(indexed: tuple[KeywordSearch, DocumentRepository]) -> None:
    """Two words are an AND, so a query mixing documents finds neither."""
    search, _ = indexed

    assert search.search("lease tenant")
    assert search.search("lease protracted") == []


def test_the_snippet_marks_the_match(indexed: tuple[KeywordSearch, DocumentRepository]) -> None:
    search, _ = indexed

    (hit,) = search.search("lease")

    assert "[LEASE]" in hit.snippet or "[Lease]" in hit.snippet
    assert "\x02" not in hit.snippet, "the internal offset markers leaked into the snippet"


def test_top_k_limits_the_results(indexed: tuple[KeywordSearch, DocumentRepository]) -> None:
    search, _ = indexed

    assert len(search.search("4500", top_k=1)) == 1
    assert len(search.search("4500", top_k=10)) == 2


def test_a_better_match_scores_higher(indexed: tuple[KeywordSearch, DocumentRepository]) -> None:
    """bm25() counts up from most-negative; the score is flipped so callers can sort
    descending like every other score in the app."""
    search, _ = indexed

    hits = search.search("4500")

    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


def test_a_word_in_no_document_finds_nothing(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    search, _ = indexed

    assert search.search("mortgage") == []


def test_the_cli_shows_where_each_hit_falls(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The offsets are returned either way; --offsets is what makes them visible to
    a person checking the feature from a terminal."""
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "lease.txt").write_text(LEASE, encoding="utf-8")
    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: settings)

    container = build_container(settings)
    container.ingest.ingest(folder)

    result = CliRunner().invoke(app, ["search", "query", "lease", "--mode", "keyword", "--offsets"])

    assert result.exit_code == 0, result.output
    assert "hit 1 of 4" in result.output
    assert "hit 4 of 4" in result.output
    assert "chars 0-5" in result.output


def test_the_cli_does_not_print_offsets_unless_asked(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "lease.txt").write_text(LEASE, encoding="utf-8")
    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: settings)
    build_container(settings).ingest.ingest(folder)

    result = CliRunner().invoke(app, ["search", "query", "lease", "--mode", "keyword"])

    assert result.exit_code == 0, result.output
    assert "hit 1 of" not in result.output
    # The Document column shows the title, which for this file is its stem.
    assert "lease" in result.output


def test_index_is_a_no_op_because_triggers_keep_fts_in_step(
    indexed: tuple[KeywordSearch, DocumentRepository],
) -> None:
    """Pinned so that removing the triggers cannot pass unnoticed: the chunks were
    searchable without anyone calling index()."""
    search, _ = indexed

    search.index([])

    assert search.search("lease")


def test_a_match_on_a_chunks_second_page_is_reported_on_that_page(
    tmp_path: Path, settings: Settings
) -> None:
    """A chunk can run across pages. Reporting the page it starts on sent "open this
    result" to a page without the match, and nothing to highlight."""
    from datetime import UTC, datetime

    from offline_analyzer.core.models import Chunk, Document, ExtractedPage, FileType

    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    document = Document(
        path=tmp_path / "two-pages.pdf",
        sha256="two-pages",
        file_type=FileType.PDF,
        size_bytes=1,
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    first, second = "Recitals and definitions.", "The warehouse deposit is refundable."
    documents.save_document(
        document,
        pages=[ExtractedPage(number=1, text=first), ExtractedPage(number=2, text=second)],
        chunks=[
            Chunk(
                document_id=document.id,
                index=0,
                text=f"{first}\n{second}",
                page_start=1,
                page_end=2,
                token_count=10,
            )
        ],
    )

    (hit,) = KeywordSearch(container.database, documents).search("deposit")

    assert hit.page == 2
    assert [second[m.start : m.end] for m in hit.matches] == ["deposit"]


@pytest.mark.parametrize(
    ("query", "terms"),
    [
        ("lease", ["lease"]),
        ("  lease  agreement ", ["lease", "agreement"]),
        ('say "written notice"', ["written notice", "say"]),
        ("leas*", ["leas*"]),
        ("", []),
        ("*", []),
        ('"""', []),
        ("-- ;", []),
    ],
)
def test_a_query_splits_into_terms(query: str, terms: list[str]) -> None:
    assert [t.text + ("*" if t.prefix else "") for t in parse(query)] == terms


def test_the_cli_takes_the_find_options(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "lease.txt").write_text(LEASE, encoding="utf-8")
    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: settings)
    build_container(settings).ingest.ingest(folder)

    def run(*extra: str) -> str:
        result = CliRunner().invoke(
            app, ["search", "query", "leas", "--mode", "keyword", "--offsets", *extra]
        )
        assert result.exit_code == 0, result.output
        return result.output

    assert "hit 4 of 4" in run()
    assert "No matches" in run("--whole-word")
    cased = run("--match-case")  # the two lower-case ones: "The lease", "this lease"
    assert "hit 2 of 2" in cased
    assert "this lease with" in cased  # the match stays joined to the rest of its word


# --- review fixes ------------------------------------------------------------------


def index_folder(
    tmp_path: Path, settings: Settings, files: dict[str, str]
) -> tuple[KeywordSearch, DocumentRepository]:
    folder = tmp_path / "folder"
    folder.mkdir()
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
    ).ingest(folder)
    return KeywordSearch(container.database, documents), documents


def test_an_accent_is_looked_through(tmp_path: Path, settings: Settings) -> None:
    """Stored text is NFKC, so "é" is one precomposed character. Only separate marks
    were dropped, and "cafe" stopped finding "Café" -- which the word index always
    could."""
    search, documents = index_folder(
        tmp_path, settings, {"menu.txt": "Lunch at the Café Zürich, then a résumé review.\n"}
    )

    [hit] = search.search("cafe")
    text = page_text(documents, hit.document_id, hit.page or 1)

    assert [text[s.start : s.end] for s in hit.matches] == ["Café"]
    assert search.search("zurich resume", match=WHOLE_WORDS)


def test_whole_words_are_found_past_a_crowd_of_partial_matches(
    tmp_path: Path, settings: Settings
) -> None:
    """The index ranks every "contract" and "exact" above a lone "act", and the whole-
    word rule is applied after it. One fixed batch of candidates held only those, so
    the real match was never fetched and the search came back empty."""
    files = {
        f"decoy-{n}.txt": f"Decoy {n}: contract action enacted exact tract. " * 3 for n in range(8)
    }
    files["real.txt"] = "Under the act, " + "the parties met and agreed on terms. " * 10
    search, documents = index_folder(tmp_path, settings, files)

    hits = search.search("act", top_k=1, match=WHOLE_WORDS)

    assert [documents.get(h.document_id).path.name for h in hits] == ["real.txt"]  # type: ignore[union-attr]
