from __future__ import annotations

import itertools
from collections.abc import Sequence

import pytest

from offline_analyzer.core.models import Chunk, ExtractedPage
from offline_analyzer.processing.chunking import chunk_pages

LIMIT = 20
OVERLAP = 6


def words(text: str) -> int:
    """Token counter for tests: no model, and every count is obvious by eye."""
    return len(text.split())


def characters(text: str) -> int:
    return len(text)


def build_pages(page_count: int, paragraphs: int, words_each: int) -> list[ExtractedPage]:
    """Pages of unique words (w0, w1, ...), so loss and page ranges are provable."""
    counter = itertools.count()
    return [
        ExtractedPage(
            number=number,
            text="\n\n".join(
                " ".join(f"w{next(counter)}" for _ in range(words_each)) for _ in range(paragraphs)
            ),
        )
        for number in range(1, page_count + 1)
    ]


def chunk(pages: Sequence[ExtractedPage], **overrides: object) -> list[Chunk]:
    arguments: dict[str, object] = {
        "document_id": "doc-1",
        "count_tokens": words,
        "chunk_size_tokens": LIMIT,
        "chunk_overlap_tokens": OVERLAP,
    }
    arguments.update(overrides)
    return chunk_pages(pages, **arguments)  # type: ignore[arg-type]


def page_of_word(pages: Sequence[ExtractedPage]) -> dict[str, int]:
    return {word: page.number for page in pages for word in page.text.split()}


# --- the three acceptance criteria -----------------------------------------


def test_no_chunk_exceeds_the_token_limit() -> None:
    chunks = chunk(build_pages(page_count=4, paragraphs=3, words_each=7))

    assert chunks
    for piece in chunks:
        assert words(piece.text) <= LIMIT
        assert piece.token_count == words(piece.text)


def test_no_text_is_lost() -> None:
    pages = build_pages(page_count=4, paragraphs=3, words_each=7)
    source = [word for page in pages for word in page.text.split()]

    produced = [word for piece in chunk(pages) for word in piece.text.split()]

    assert set(produced) == set(source), "chunks lost or invented words"
    first_seen = list(dict.fromkeys(produced))
    assert first_seen == source, "chunks reordered the document"


def test_page_ranges_match_the_pages_the_text_came_from() -> None:
    pages = build_pages(page_count=4, paragraphs=3, words_each=7)
    source_page = page_of_word(pages)

    for piece in chunk(pages):
        pages_inside = {source_page[word] for word in piece.text.split()}
        assert piece.page_start == min(pages_inside)
        assert piece.page_end == max(pages_inside)


# --- splitting behaviour ----------------------------------------------------


def test_short_document_becomes_a_single_chunk() -> None:
    pages = [ExtractedPage(number=1, text="one two three")]

    chunks = chunk(pages)

    assert len(chunks) == 1
    assert chunks[0].text == "one two three"
    assert (chunks[0].page_start, chunks[0].page_end) == (1, 1)


def test_paragraph_boundaries_are_preferred() -> None:
    pages = [ExtractedPage(number=1, text="alpha beta\n\ngamma delta")]

    chunks = chunk(pages)

    assert [piece.text for piece in chunks] == ["alpha beta\n\ngamma delta"]


def test_paragraph_over_the_limit_is_split_on_sentences() -> None:
    sentences = [" ".join(f"s{index}w{word}" for word in range(8)) + "." for index in range(3)]
    pages = [ExtractedPage(number=1, text=" ".join(sentences))]

    chunks = chunk(pages, chunk_size_tokens=10, chunk_overlap_tokens=0)

    assert [piece.text for piece in chunks] == sentences


def test_sentence_over_the_limit_is_split_on_words() -> None:
    source = " ".join(f"w{index}" for index in range(25))
    pages = [ExtractedPage(number=1, text=source)]

    chunks = chunk(pages, chunk_size_tokens=10, chunk_overlap_tokens=0)

    assert [piece.text.split() for piece in chunks] == [
        source.split()[0:10],
        source.split()[10:20],
        source.split()[20:25],
    ]


def test_word_over_the_limit_is_split_by_characters() -> None:
    word = "x" * 50
    pages = [ExtractedPage(number=1, text=word)]

    chunks = chunk(pages, count_tokens=characters, chunk_size_tokens=10, chunk_overlap_tokens=0)

    assert all(characters(piece.text) <= 10 for piece in chunks)
    assert "".join(piece.text for piece in chunks) == word


# --- overlap ----------------------------------------------------------------


def test_consecutive_chunks_overlap() -> None:
    chunks = chunk(build_pages(page_count=3, paragraphs=3, words_each=7))

    assert len(chunks) > 1
    for earlier, later in itertools.pairwise(chunks):
        assert set(earlier.text.split()) & set(later.text.split()), "no overlap carried over"


def test_overlap_holds_inside_a_paragraph_longer_than_a_chunk() -> None:
    """A paragraph bigger than the overlap budget must still hand text forward."""
    source = " ".join(f"w{index}" for index in range(60))
    pages = [ExtractedPage(number=1, text=source)]

    chunks = chunk(pages, chunk_size_tokens=20, chunk_overlap_tokens=6)

    assert len(chunks) > 1
    for earlier, later in itertools.pairwise(chunks):
        shared = set(earlier.text.split()) & set(later.text.split())
        assert len(shared) == 6
        assert later.text.split()[:6] == earlier.text.split()[-6:]


def test_zero_overlap_repeats_nothing() -> None:
    pages = build_pages(page_count=3, paragraphs=3, words_each=7)

    chunks = chunk(pages, chunk_overlap_tokens=0)

    produced = [word for piece in chunks for word in piece.text.split()]
    assert len(produced) == len(set(produced))


def test_overlap_still_advances_when_the_next_unit_is_large() -> None:
    """A big unit must not be starved by carried-over overlap, or chunking stalls."""
    pages = [
        ExtractedPage(
            number=1,
            text="a b c\n\n" + " ".join(f"w{index}" for index in range(19)),
        )
    ]

    chunks = chunk(pages, chunk_size_tokens=20, chunk_overlap_tokens=19)

    assert [piece.index for piece in chunks] == list(range(len(chunks)))
    produced = {word for piece in chunks for word in piece.text.split()}
    assert produced == set(pages[0].text.split())


# --- indexing, edges and validation -----------------------------------------


def test_chunks_are_indexed_in_order() -> None:
    chunks = chunk(build_pages(page_count=3, paragraphs=3, words_each=7))

    assert [piece.index for piece in chunks] == list(range(len(chunks)))
    assert {piece.document_id for piece in chunks} == {"doc-1"}


def test_blank_pages_produce_no_chunks() -> None:
    pages = [ExtractedPage(number=1, text="   \n\n  "), ExtractedPage(number=2, text="")]

    assert chunk(pages) == []


@pytest.mark.parametrize(
    ("size", "overlap"),
    [(0, 0), (-1, 0), (10, 10), (10, 11), (10, -1)],
)
def test_rejects_impossible_sizes(size: int, overlap: int) -> None:
    pages = [ExtractedPage(number=1, text="one two three")]

    with pytest.raises(ValueError):
        chunk(pages, chunk_size_tokens=size, chunk_overlap_tokens=overlap)


def test_text_with_no_breaks_counting_higher_joined_still_chunks() -> None:
    # A log: one paragraph, no full stops, so it is packed word by word. Joined text
    # counts higher than its words did one at a time, as a real tokenizer's do.
    def spaces_count_too(text: str) -> int:
        return len(text.split()) + text.count(" ")

    log = " ".join(f"line{i}" for i in range(500))
    chunks = chunk([ExtractedPage(number=1, text=log)], count_tokens=spaces_count_too)

    assert chunks
    assert all(c.token_count <= LIMIT for c in chunks)
    seen = {word for c in chunks for word in c.text.split()}
    assert seen == set(log.split())
