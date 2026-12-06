"""Checking what OCR read, one doubtful word at a time (the Documents review)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Chunk,
    Document,
    ExtractedPage,
    FileType,
    OcrWord,
    SearchMode,
    Summary,
)
from offline_analyzer.services.review_service import ReviewService, locate_words

# "notlce" twice, read at 40%; "Tenant" read at 45%; everything else sure.
TEXT = "The Tenant shall give notlce in writing. A late notlce is void."
WORDS = [
    ("The", 0.95),
    ("Tenant", 0.45),
    ("shall", 0.97),
    ("give", 0.96),
    ("notlce", 0.40),
    ("in", 0.99),
    ("writing.", 0.93),
    ("A", 0.99),
    ("late", 0.94),
    ("notlce", 0.40),
    ("is", 0.99),
    ("void.", 0.92),
]


@pytest.fixture
def library(settings: Settings, tmp_path: Path) -> tuple[Container, Document]:
    container = build_container(settings)
    document = Document(
        path=tmp_path / "scan.pdf",
        sha256="scan",
        file_type=FileType.PDF,
        size_bytes=1,
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
        title="scan.pdf",
    )
    container.documents.save_document(
        document,
        pages=[
            ExtractedPage(
                number=1,
                text=TEXT,
                ocr_used=True,
                ocr_confidence=0.8,
                ocr_words=[OcrWord(text=t, confidence=c) for t, c in WORDS],
            )
        ],
        chunks=[
            Chunk(
                document_id=document.id,
                index=0,
                text=TEXT,
                page_start=1,
                page_end=1,
                token_count=13,
            )
        ],
        summary=Summary(
            document_id=document.id,
            short="A notice clause.",
            detailed="A notice clause.",
            model="test",
            needs_review=True,
        ),
    )
    return container, document


def _doubts(review: ReviewService, document: Document) -> list[str]:
    return [d.text for d in review.doubts(document)]


def test_the_doubts_are_the_words_under_the_threshold(
    library: tuple[Container, Document],
) -> None:
    container, document = library
    doubts = container.review.doubts(document)

    assert [d.text for d in doubts] == ["Tenant", "notlce", "notlce"]
    # The same word twice is two places, not one place twice.
    assert [TEXT[d.start : d.end] for d in doubts] == ["Tenant", "notlce", "notlce"]
    assert doubts[1].start != doubts[2].start
    assert [d.confidence for d in doubts] == [0.45, 0.40, 0.40]
    assert container.review.threshold == 0.6


def test_punctuation_is_not_part_of_a_word() -> None:
    page = ExtractedPage(
        number=1, text="Signed, sealed.", ocr_words=[OcrWord(text="Signed,", confidence=0.3)]
    )
    [(index, start, end)] = locate_words(page)
    assert (index, page.text[start:end]) == (0, "Signed")


def test_keeping_a_word_clears_that_doubt_only(library: tuple[Container, Document]) -> None:
    container, document = library
    review = container.review
    tenant = review.doubts(document)[0]

    page = review.keep_word(document, 1, tenant.start, tenant.end, by="Reviewer")

    assert page.text == TEXT  # nothing changed on the page
    assert page.corrected_by == "Reviewer"
    assert _doubts(review, document) == ["notlce", "notlce"]


def test_keeping_a_word_does_not_reindex(
    library: tuple[Container, Document], monkeypatch: pytest.MonkeyPatch
) -> None:
    container, document = library
    calls: list[str] = []
    review = ReviewService(container.documents, reindex=lambda d: calls.append(d.id), threshold=0.6)
    tenant = review.doubts(document)[0]
    review.keep_word(document, 1, tenant.start, tenant.end, by="Reviewer")
    assert calls == []


def test_correcting_one_word_keeps_the_other_doubts_and_is_searchable(
    library: tuple[Container, Document],
) -> None:
    container, document = library
    review = container.review
    first = review.doubts(document)[1]  # the first "notlce"

    page = review.correct_word(document, 1, first.start, first.end, "notice", by="Reviewer")

    assert page.text == "The Tenant shall give notice in writing. A late notlce is void."
    # Tenant and the second notlce are still in doubt, at their new places.
    doubts = review.doubts(document)
    assert [(d.text, page.text[d.start : d.end]) for d in doubts] == [
        ("Tenant", "Tenant"),
        ("notlce", "notlce"),
    ]
    [hit] = container.search.search("notice", mode=SearchMode.KEYWORD)
    assert hit.document_id == document.id


def test_a_correction_needs_a_word(library: tuple[Container, Document]) -> None:
    container, document = library
    doubt = container.review.doubts(document)[0]
    with pytest.raises(ValueError, match="needs the word"):
        container.review.correct_word(document, 1, doubt.start, doubt.end, "  ", by="R")


def test_undo_brings_back_the_text_and_the_doubts(library: tuple[Container, Document]) -> None:
    container, document = library
    review = container.review
    tenant, first, _ = review.doubts(document)
    review.keep_word(document, 1, tenant.start, tenant.end, by="Reviewer")
    first = review.doubts(document)[0]
    review.correct_word(document, 1, first.start, first.end, "notice", by="Reviewer")

    restored = review.undo_page(document, 1)

    assert restored is not None and restored.text == TEXT
    assert not restored.corrected
    assert _doubts(review, document) == ["Tenant", "notlce", "notlce"]
    assert not container.search.search("notice", mode=SearchMode.KEYWORD)


def test_undo_on_an_untouched_page_does_nothing(library: tuple[Container, Document]) -> None:
    container, document = library
    assert container.review.undo_page(document, 1) is None


def test_finishing_takes_the_document_out_of_needs_review(
    library: tuple[Container, Document],
) -> None:
    container, document = library
    container.review.finish(document)

    summary = container.documents.get_summary(document.id)
    assert summary is not None and not summary.needs_review


# --- the save checkpoint ------------------------------------------------------------------


def test_saving_makes_the_changes_permanent(library: tuple[Container, Document]) -> None:
    container, document = library
    review = container.review
    first = review.doubts(document)[1]
    review.correct_word(document, 1, first.start, first.end, "notice", by="Reviewer")
    assert [p.number for p in review.changes(document)] == [1]

    assert review.save(document, by="Saver") == 1

    assert review.changes(document) == []
    assert review.undo_changes(document) == []  # nothing before the save to go to
    page = container.documents.get_page(document.id, 1)
    assert page is not None and "give notice" in page.text
    assert page.saved_by == "Saver" and page.corrected and not page.unsaved


def test_undo_goes_back_to_the_last_save_and_no_further(
    library: tuple[Container, Document],
) -> None:
    container, document = library
    review = container.review
    first = review.doubts(document)[1]
    review.correct_word(document, 1, first.start, first.end, "notice", by="Reviewer")
    review.save(document, by="Reviewer")
    tenant = review.doubts(document)[0]
    review.correct_word(document, 1, tenant.start, tenant.end, "Landlord", by="Reviewer")

    assert review.undo_changes(document) == [1]

    page = container.documents.get_page(document.id, 1)
    assert page is not None
    assert page.text == "The Tenant shall give notice in writing. A late notlce is void."
    # The saved page's doubts, and the saved page's author, come back with it.
    assert _doubts(review, document) == ["Tenant", "notlce"]
    assert page.corrected_by == "Reviewer" and not page.unsaved
    assert container.search.search("notice", mode=SearchMode.KEYWORD)
    assert not container.search.search("Landlord", mode=SearchMode.KEYWORD)


def test_undo_takes_back_every_changed_page(settings: Settings, tmp_path: Path) -> None:
    container = build_container(settings)
    document = Document(
        path=tmp_path / "two.pdf",
        sha256="two",
        file_type=FileType.PDF,
        size_bytes=1,
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
        title="two.pdf",
    )
    pages = [
        ExtractedPage(
            number=number,
            text=TEXT,
            ocr_used=True,
            ocr_words=[OcrWord(text=t, confidence=c) for t, c in WORDS],
        )
        for number in (1, 2)
    ]
    container.documents.save_document(document, pages=pages, chunks=[], summary=None)
    review = container.review
    for doubt in [d for d in review.doubts(document) if d.text == "Tenant"]:
        review.keep_word(document, doubt.page, doubt.start, doubt.end, by="Reviewer")
    assert [p.number for p in review.changes(document)] == [1, 2]

    assert review.undo_changes(document) == [1, 2]
    assert [d.text for d in review.doubts(document)].count("Tenant") == 2


def test_undoing_changes_reindexes_only_when_a_text_moved(
    library: tuple[Container, Document],
) -> None:
    container, document = library
    calls: list[str] = []
    review = ReviewService(container.documents, reindex=lambda d: calls.append(d.id), threshold=0.6)
    tenant = review.doubts(document)[0]
    review.keep_word(document, 1, tenant.start, tenant.end, by="Reviewer")
    review.undo_changes(document)
    assert calls == []  # a kept word moved nothing

    review.correct_word(document, 1, tenant.start, tenant.end, "Landlord", by="Reviewer")
    review.undo_changes(document)
    assert calls == [document.id, document.id]  # the change, then the undo
