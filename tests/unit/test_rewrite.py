"""Rewriting a document into a clean structure (OA-52).

The ticket's "Done when" is three things:

* `test_a_messy_document_comes_back_with_headings_and_sections`
* `test_the_original_is_untouched`
* `test_no_sentence_survives_that_the_source_does_not_support` -- the no-invention
  test, with a fake model that invents on purpose.

The last one is the reason this module exists. A model asked to tidy a contract will,
given the chance, smooth over a gap by filling it, and a contract with an invented
clause is worse than a badly formatted one.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.analysis.rewrite import (
    STRUCTURAL_WORDS,
    Rewriter,
    looks_like_table,
    sentences,
    unsupported_sentences,
)
from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import LlmSection, Settings
from offline_analyzer.core.errors import AnalyzerError
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DocumentStatus,
    ExtractedPage,
    FileType,
    OcrWord,
    RewriteLevel,
)
from offline_analyzer.services.rewrite_service import RewriteService
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteRewriteRepository,
)

MESSY = (
    "the parties agree as follows the tenant shall pay rent of 4500 monthly "
    "the landlord shall maintain the premises notice of termination is sixty days"
)
TIDIED = (
    "Section 1. Parties\n"
    "The parties agree as follows.\n\n"
    "Section 2. Rent\n"
    "The tenant shall pay rent of 4500 monthly.\n\n"
    # "Premises", not "Maintenance": the check is strict about derived forms on
    # purpose, and a realistic fixture should use a heading the source supports.
    "Section 3. Premises\n"
    "The landlord shall maintain the premises.\n\n"
    "Section 4. Termination\n"
    "Notice of termination is sixty days."
)
ARABIC = "اتفق الطرفان على ما يلي يدفع المستأجر اجرة قدرها 4500 شهريا"
TABLE = "| Item | Amount |\n| Rent | 4500 |\n| Deposit | 9000 |"


class RewritingModel:
    """A model that returns a scripted rewrite, optionally with something invented.

    `SummarizingFakeModel` answers by inspecting a schema and cannot express "return
    this exact restructured text, plus one clause that was never in the source" --
    which is the single case this ticket is built around.
    """

    name = "fake-rewriter"

    def __init__(self, replies: Sequence[str] | str) -> None:
        self.replies = [replies] if isinstance(replies, str) else list(replies)
        self.prompts: list[str] = []
        self.systems: list[str | None] = []

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        self.prompts.append(prompt)
        self.systems.append(system)
        index = min(len(self.prompts) - 1, len(self.replies) - 1)
        return self.replies[index] if self.replies else ""

    def count_tokens(self, text: str) -> int:
        return len(text) // 2


@pytest.fixture
def container(settings: Settings):  # type: ignore[no-untyped-def]
    return build_container(settings)


@pytest.fixture
def documents(container) -> SqliteDocumentRepository:  # type: ignore[no-untyped-def]
    return SqliteDocumentRepository(container.database)


def service(container, documents, model: RewritingModel) -> RewriteService:  # type: ignore[no-untyped-def]
    return RewriteService(
        settings=container.settings,
        documents=documents,
        rewrites=SqliteRewriteRepository(container.database),
        model=model,  # type: ignore[arg-type]
    )


def add(
    documents: SqliteDocumentRepository,
    texts: Sequence[str],
    *,
    name: str = "lease",
    ocr_words: Sequence[OcrWord] = (),
) -> Document:
    document = Document(
        id=name,
        path=Path(f"/in/{name}.pdf"),
        sha256=f"sha-{name}",
        file_type=FileType.PDF,
        size_bytes=1000,
        modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        title=name,
        language="en",
        status=DocumentStatus.CHUNKED,
    )
    documents.save_document(
        document,
        pages=[
            ExtractedPage(
                number=1,
                text="\n\n".join(texts),
                ocr_used=bool(ocr_words),
                ocr_confidence=0.7 if ocr_words else None,
                ocr_words=list(ocr_words),
            )
        ],
        chunks=[
            Chunk(
                id=f"{name}-chunk-{n}",
                document_id=document.id,
                index=n,
                text=text,
                page_start=1,
                page_end=1,
                token_count=len(text.split()),
            )
            for n, text in enumerate(texts)
        ],
    )
    return document


# --- the ticket's "Done when" ---------------------------------------------------


def test_a_messy_document_comes_back_with_headings_and_sections(
    container, documents: SqliteDocumentRepository
) -> None:  # type: ignore[no-untyped-def]
    document = add(documents, [MESSY])

    report = service(container, documents, RewritingModel(TIDIED)).rewrite(
        document, RewriteLevel.SECTIONS
    )

    assert report.rewrite is not None
    text = report.rewrite.structured_text
    assert "Section 1. Parties" in text
    assert "Section 4. Termination" in text
    assert report.invented == []
    assert report.chunks == 1


def test_the_original_is_untouched(container, documents: SqliteDocumentRepository) -> None:  # type: ignore[no-untyped-def]
    document = add(documents, [MESSY])
    before_pages = [p.text for p in documents.get_pages(document.id)]
    before_chunks = [c.text for c in documents.get_chunks(document.id)]

    service(container, documents, RewritingModel(TIDIED)).rewrite(document)

    assert [p.text for p in documents.get_pages(document.id)] == before_pages
    assert [c.text for c in documents.get_chunks(document.id)] == before_chunks
    stored = documents.get(document.id)
    assert stored is not None and stored.status is DocumentStatus.CHUNKED


def test_no_sentence_survives_that_the_source_does_not_support(
    container, documents: SqliteDocumentRepository
) -> None:  # type: ignore[no-untyped-def]
    """The no-invention test. The model adds a clause about penalties, a word the
    source never uses; it must not reach the stored rewrite."""
    invented = TIDIED + "\n\nSection 5. Penalties\nLate payment incurs a penalty of 10 percent."
    document = add(documents, [MESSY])

    report = service(container, documents, RewritingModel(invented)).rewrite(document)

    assert report.rewrite is not None
    assert "penalty" not in report.rewrite.structured_text.lower()
    assert "10 percent" not in report.rewrite.structured_text
    # Dropped *and named*: invention nobody hears about is invention still in use.
    assert report.invented_anything
    assert any("penalty" in sentence.lower() for sentence in report.invented)


def test_every_sentence_of_the_output_traces_back_to_the_input(
    container, documents: SqliteDocumentRepository
) -> None:  # type: ignore[no-untyped-def]
    """The general form of the same rule, asserted over the whole result."""
    document = add(documents, [MESSY])

    report = service(container, documents, RewritingModel(TIDIED)).rewrite(document)

    assert report.rewrite is not None
    assert unsupported_sentences(MESSY, report.rewrite.structured_text) == []


# --- the no-invention check itself -----------------------------------------------


def test_a_sentence_built_only_from_source_words_is_supported() -> None:
    assert unsupported_sentences("the tenant shall pay rent", "The tenant shall pay rent.") == []


def test_a_sentence_with_one_new_word_is_not_supported() -> None:
    [flagged] = unsupported_sentences(
        "the tenant shall pay rent", "The tenant shall pay rent late."
    )

    assert "late" in flagged


def test_structural_words_may_be_introduced() -> None:
    """A rewrite that could not write "Section 1." could not restructure anything."""
    assert unsupported_sentences("rent is 4500", "Section 1. Rent is 4500") == []


def test_an_invented_clause_bolted_onto_a_quoted_one_is_caught() -> None:
    """The failure a looser "some words overlap" check would let through."""
    flagged = unsupported_sentences(
        "the tenant shall pay rent of 4500",
        "The tenant shall pay rent of 4500 and forfeits the deposit on default.",
    )

    assert flagged != []


def test_a_derived_heading_is_dropped_and_that_is_deliberate() -> None:
    """The cost of being strict, stated where a reviewer will see it.

    "Maintenance" over a clause that says "maintain" is treated as unsupported. That
    is the right way round for a contract: the heading is lost, visibly, in
    `RewriteReport.invented`, where a stemmed comparison that admitted it would admit
    "contractor" for "contract" too.
    """
    assert unsupported_sentences("the landlord shall maintain it", "Maintenance") == ["Maintenance"]


def test_arabic_respelled_by_the_model_still_counts_as_the_same_word() -> None:
    """Folded the way the search index folds, so a hamza the model typed differently
    is not mistaken for an invention."""
    assert unsupported_sentences("يدفع المستأجر اجرة", "يدفع المستأجر أجرة") == []


def test_a_heading_is_checked_as_its_own_sentence() -> None:
    """Headings have no full stop, and are exactly where invention hides."""
    flagged = unsupported_sentences("rent is 4500", "Penalties\nRent is 4500")

    assert flagged == ["Penalties"]


def test_the_structural_vocabulary_covers_both_scripts() -> None:
    assert "section" in STRUCTURAL_WORDS
    assert "القسم" in STRUCTURAL_WORDS


def test_sentences_splits_on_arabic_punctuation() -> None:
    assert sentences("ما هذا؟ نعم") == ["ما هذا؟", "نعم"]


CLAUSES = "The tenant pays rent monthly. The landlord repairs the roof."


def test_numbered_clauses_are_scaffolding_not_invention() -> None:
    """The SECTIONS level asks for numbered clauses, and "1." splits off as a sentence
    of its own. It was flagged as invented, and every line holding it was dropped --
    the whole rewrite came back empty."""
    numbered = "1. The tenant pays rent monthly.\n2. The landlord repairs the roof."

    assert unsupported_sentences(CLAUSES, numbered) == []


def test_a_number_without_clause_punctuation_is_still_checked() -> None:
    """Only "1." or "1)" at the head of a line is a clause number; a bare figure
    there may be an invented amount."""
    assert unsupported_sentences("The rent is due.", "9000 The rent is due.") != []


def test_an_invented_clause_goes_with_its_number_and_the_real_ones_stay() -> None:
    chunk = Chunk(
        document_id="lease", index=0, text=CLAUSES, page_start=1, page_end=1, token_count=12
    )
    model = RewritingModel(
        "1. The tenant pays rent monthly.\n"
        "2. The landlord pays a penalty of 10 percent.\n"
        "3. The landlord repairs the roof."
    )

    text, invented, _ = Rewriter(model, llm=LlmSection()).rewrite(  # type: ignore[arg-type]
        "lease", [chunk], RewriteLevel.SECTIONS
    )

    assert text == "1. The tenant pays rent monthly.\n3. The landlord repairs the roof."
    assert invented == ["The landlord pays a penalty of 10 percent."]


def test_the_overlap_between_chunks_is_rewritten_once() -> None:
    """Chunks overlap (processing.chunk_overlap_tokens). Rewriting each in full and
    joining them said every boundary twice."""
    first = Chunk(
        document_id="lease", index=0, text=CLAUSES, page_start=1, page_end=1, token_count=12
    )
    second = Chunk(
        document_id="lease",
        index=1,
        text="The landlord repairs the roof. Notice is sixty days.",
        page_start=1,
        page_end=1,
        token_count=10,
    )
    model = RewritingModel([CLAUSES, "Notice is sixty days."])

    text, invented, _ = Rewriter(model, llm=LlmSection()).rewrite(  # type: ignore[arg-type]
        "lease", [first, second], RewriteLevel.TIDY
    )

    assert "The landlord repairs the roof" not in model.prompts[1]
    assert text.count("The landlord repairs the roof.") == 1
    assert invented == []


# --- tables, language, length ----------------------------------------------------


@pytest.mark.parametrize(
    ("block", "tabular"),
    [
        (TABLE, True),
        ("| Item | Amount |", False),  # one line is not a table
        ("Rent is 4500 | monthly", False),  # a pipe in a sentence is punctuation
        ("a\tb\nc\td", True),
    ],
)
def test_a_table_is_recognised(block: str, tabular: bool) -> None:
    assert looks_like_table(block) is tabular


def test_a_table_is_passed_through_untouched(
    container, documents: SqliteDocumentRepository
) -> None:  # type: ignore[no-untyped-def]
    """A model asked to tidy a rate card reflows it into prose, and a rate card that
    is prose has lost what made it useful."""
    model = RewritingModel("Rent costs 4500 and the deposit is 9000.")
    document = add(documents, [TABLE])

    report = service(container, documents, model).rewrite(document)

    assert report.rewrite is not None
    assert report.rewrite.structured_text == TABLE
    assert report.tables_kept == 1
    assert model.prompts == []  # the model was never asked


def test_every_chunk_is_rewritten_in_order(container, documents: SqliteDocumentRepository) -> None:  # type: ignore[no-untyped-def]
    """Chunk by chunk like the summarizer, so length is never a limit -- and the
    parts are joined in the order they came, because the order of meaning is a rule."""
    document = add(documents, ["alpha beta", "gamma delta", "epsilon zeta"])
    model = RewritingModel(["Alpha beta.", "Gamma delta.", "Epsilon zeta."])

    report = service(container, documents, model).rewrite(document)

    assert report.rewrite is not None
    assert report.rewrite.structured_text == "Alpha beta.\n\nGamma delta.\n\nEpsilon zeta."
    assert len(model.prompts) == 3
    assert report.chunks == 3


def test_arabic_stays_arabic(container, documents: SqliteDocumentRepository) -> None:  # type: ignore[no-untyped-def]
    document = add(documents, [ARABIC], name="arabic-lease")
    tidied = (
        "القسم 1\nاتفق الطرفان على ما يلي.\n\n"  # noqa: RUF001
        "القسم 2\nيدفع المستأجر اجرة قدرها 4500 شهريا."
    )

    report = service(container, documents, RewritingModel(tidied)).rewrite(document)

    assert report.rewrite is not None
    assert "المستأجر" in report.rewrite.structured_text
    assert report.rewrite.language == "ar"


def test_the_prompt_forbids_inventing_and_translating(
    container, documents: SqliteDocumentRepository
) -> None:  # type: ignore[no-untyped-def]
    document = add(documents, [MESSY])
    model = RewritingModel(TIDIED)

    service(container, documents, model).rewrite(document, RewriteLevel.SECTIONS)

    [prompt] = model.prompts
    assert "Do not add facts" in prompt
    assert "Do not translate" in prompt
    assert "number the clauses" in prompt  # the level's own instruction
    assert MESSY in prompt


def test_the_level_changes_the_instruction(container, documents: SqliteDocumentRepository) -> None:  # type: ignore[no-untyped-def]
    document = add(documents, [MESSY])
    model = RewritingModel(TIDIED)

    service(container, documents, model).rewrite(document, RewriteLevel.TIDY)

    assert "Do not number anything" in model.prompts[0]


# --- the record ------------------------------------------------------------------


def test_the_rewrite_is_stored_beside_the_document_and_linked(
    container, documents: SqliteDocumentRepository
) -> None:  # type: ignore[no-untyped-def]
    document = add(documents, [MESSY])
    rewriter = service(container, documents, RewritingModel(TIDIED))

    rewriter.rewrite(document, RewriteLevel.SECTIONS)

    [stored] = rewriter.rewrites_of(document.id)
    assert stored.document_id == document.id
    assert stored.level is RewriteLevel.SECTIONS
    assert stored.model == "fake-rewriter"


def test_rewriting_twice_keeps_both(container, documents: SqliteDocumentRepository) -> None:  # type: ignore[no-untyped-def]
    """So a person can compare them, which is the only way anyone signs one off."""
    document = add(documents, [MESSY])
    rewriter = service(container, documents, RewritingModel(TIDIED))

    rewriter.rewrite(document, RewriteLevel.TIDY)
    rewriter.rewrite(document, RewriteLevel.SECTIONS)

    stored = rewriter.rewrites_of(document.id)
    assert len(stored) == 2
    assert {r.level for r in stored} == {RewriteLevel.TIDY, RewriteLevel.SECTIONS}


def test_poorly_read_words_are_carried_through(
    container, documents: SqliteDocumentRepository
) -> None:  # type: ignore[no-untyped-def]
    """A rewrite moves text, so offsets cannot survive it. Which words were doubtful
    can, and is what the UI needs to keep underlining them."""
    document = add(
        documents,
        [MESSY],
        ocr_words=[OcrWord(text="4500", confidence=0.3), OcrWord(text="tenant", confidence=0.99)],
    )

    report = service(container, documents, RewritingModel(TIDIED)).rewrite(document)

    assert report.uncertain_words == ["4500"]


def test_a_document_with_no_chunks_says_to_import_it_first(
    container, documents: SqliteDocumentRepository
) -> None:  # type: ignore[no-untyped-def]
    document = add(documents, [])

    with pytest.raises(AnalyzerError, match="Import it first"):
        service(container, documents, RewritingModel(TIDIED)).rewrite(document)


def test_a_model_that_answers_with_nothing_keeps_the_original_text(
    container, documents: SqliteDocumentRepository
) -> None:  # type: ignore[no-untyped-def]
    """Losing the formatting is a poor outcome; losing the clause is not an option."""
    document = add(documents, [MESSY])

    report = service(container, documents, RewritingModel("")).rewrite(document)

    assert report.rewrite is not None
    assert report.rewrite.structured_text == MESSY
