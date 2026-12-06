from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.analysis.summarizer import SYSTEM, Summarizer
from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import AnalyzerError
from offline_analyzer.core.models import NEEDS_REVIEW, Chunk, Document, DocumentStatus, FileType
from offline_analyzer.services.summarize_service import SummarizeService
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository
from tests.fakes import SummarizingFakeModel

# 50 pages at the shipped chunk size: enough that the section summaries alone cannot
# fit one prompt, which is the case a single-prompt summarizer gets wrong.
PAGES = 50
CHUNKS_PER_PAGE = 3


def make_chunks(count: int, *, document_id: str = "doc-1") -> list[Chunk]:
    return [
        Chunk(
            document_id=document_id,
            index=index,
            # A marker unique to this chunk, so a test can tell a map call (which sees
            # the chunk itself) from a combine call (which only sees summaries).
            text=f"[chunk-{index}] " + "Body text. " * 60,
            page_start=index // CHUNKS_PER_PAGE + 1,
            page_end=index // CHUNKS_PER_PAGE + 1,
            token_count=800,
        )
        for index in range(count)
    ]


def make_summarizer(model: SummarizingFakeModel, settings: Settings | None = None) -> Summarizer:
    settings = settings or Settings()
    return Summarizer(model, llm=settings.llm, summary=settings.summary)


# --- the ticket's acceptance criteria ---------------------------------------


def test_a_fifty_page_document_is_summarized() -> None:
    model = SummarizingFakeModel()
    chunks = make_chunks(PAGES * CHUNKS_PER_PAGE)

    summary = make_summarizer(model).summarize("doc-1", "Long lease", chunks)

    assert summary.short == "A short summary."
    assert summary.detailed
    assert summary.key_points == ["Rent is 4500 USD", "Twelve months", "Sixty days notice"]
    assert summary.keywords == ["lease", "rent", "tenant"]
    assert summary.model == "fake"


def test_no_prompt_exceeds_the_context() -> None:
    """The reason the whole map-reduce exists. Every prompt is measured the way the
    summarizer measures it -- system text included, and against n_ctx minus the room
    the answer needs, because the reply comes out of the same window."""
    model = SummarizingFakeModel()
    settings = Settings()
    summarizer = make_summarizer(model, settings)

    summarizer.summarize("doc-1", "Long lease", make_chunks(PAGES * CHUNKS_PER_PAGE))

    budget = settings.llm.n_ctx - settings.llm.max_tokens
    assert model.prompts, "nothing was sent to the model at all"
    oversized = [
        model.count_tokens(SYSTEM + prompt)
        for prompt in model.prompts
        if model.count_tokens(SYSTEM + prompt) > budget
    ]
    assert oversized == [], f"{len(oversized)} prompt(s) over {budget} tokens: {oversized[:3]}"


def test_low_confidence_lands_in_needs_review(tmp_path: Path, settings: Settings) -> None:
    """A document filed in the wrong category is found by nobody; one in "Needs
    review" is a queue a person can work through."""
    service, document = _service(settings, tmp_path, confidence=0.2)

    summary = service.summarize(document)

    assert document.category == NEEDS_REVIEW
    assert summary.needs_review is True
    assert summary.confidence == pytest.approx(0.2)


def test_high_confidence_keeps_the_category(tmp_path: Path, settings: Settings) -> None:
    service, document = _service(settings, tmp_path, confidence=0.95, category="Contract")

    summary = service.summarize(document)

    assert document.category == "Contract"
    assert summary.needs_review is False
    assert summary.confidence == pytest.approx(0.95)


def test_the_threshold_is_the_boundary(tmp_path: Path, settings: Settings) -> None:
    """Exactly at min_category_confidence counts as sure enough; just under does not."""
    settings.summary.min_category_confidence = 0.6

    at_threshold, at_document = _service(settings, tmp_path, confidence=0.6, name="at.txt")
    assert at_threshold.summarize(at_document).needs_review is False

    below, below_document = _service(settings, tmp_path, confidence=0.599, name="under.txt")
    assert below.summarize(below_document).needs_review is True


# --- the map-reduce ---------------------------------------------------------


def test_every_chunk_is_summarized_once() -> None:
    """No chunk skipped and none sent twice: a skipped chunk is content missing from
    the summary with nothing to show it was ever there."""
    model = SummarizingFakeModel(section_chars=40)
    chunks = make_chunks(12)

    make_summarizer(model).summarize("doc-1", "Short lease", chunks)

    sent = "\n".join(model.prompts)
    assert [sent.count(f"[chunk-{index}]") for index in range(len(chunks))] == [1] * len(chunks)


def test_a_long_document_is_combined_in_rounds() -> None:
    """Short enough to fit and it goes straight to the document prompt; long enough and
    the section summaries are themselves summarised first."""
    long_model = SummarizingFakeModel()
    make_summarizer(long_model).summarize("doc-1", "Long", make_chunks(PAGES * CHUNKS_PER_PAGE))

    short_model = SummarizingFakeModel(section_chars=40)
    make_summarizer(short_model).summarize("doc-2", "Short", make_chunks(4))

    long_combines = long_model.free_text_calls - PAGES * CHUNKS_PER_PAGE
    short_combines = short_model.free_text_calls - 4
    assert long_combines > 0, "a 50-page document went straight to one combine prompt"
    assert short_combines == 0, "a four-chunk document was reduced when it already fit"


def test_the_document_summary_is_asked_for_as_json() -> None:
    model = SummarizingFakeModel(section_chars=40)

    make_summarizer(model).summarize("doc-1", "Short", make_chunks(2))

    schemas = [schema for schema in model.schemas if schema is not None]
    assert len(schemas) == 1
    assert set(schemas[0]["required"]) == {"short", "detailed", "key_points", "keywords"}  # type: ignore[arg-type]


def test_a_document_that_will_not_reduce_still_returns_a_summary() -> None:
    """Out of rounds, the summary covers what fit rather than the run failing. A short
    summary beats no summary; the log says which happened."""
    model = SummarizingFakeModel(section_chars=4000)
    settings = Settings()
    settings.summary.max_rounds = 1
    settings.summary.combine_batch = 2

    summary = make_summarizer(model, settings).summarize(
        "doc-1", "Stubborn", make_chunks(PAGES * CHUNKS_PER_PAGE)
    )

    assert summary.short
    budget = settings.llm.n_ctx - settings.llm.max_tokens
    assert all(model.count_tokens(SYSTEM + p) <= budget for p in model.prompts)


# --- bad input --------------------------------------------------------------


def test_a_document_with_no_chunks_is_refused() -> None:
    with pytest.raises(AnalyzerError, match="Nothing to summarize"):
        make_summarizer(SummarizingFakeModel()).summarize("doc-1", "Empty", [])


def test_a_reply_that_is_not_json_is_reported() -> None:
    model = SummarizingFakeModel(reply="I'm afraid I can't do that")

    with pytest.raises(AnalyzerError, match="did not return JSON"):
        make_summarizer(model).summarize("doc-1", "Short", make_chunks(2))


def test_a_summary_cut_off_at_its_token_limit_is_asked_for_again_with_more_room() -> None:
    """A dense deck's key points ran past max_tokens and the reply stopped mid-string;
    the import failed the whole document over it."""

    class _CutOnce(SummarizingFakeModel):
        def __init__(self) -> None:
            super().__init__()
            self.limits: list[int | None] = []

        def complete(self, prompt: str, **options: object) -> str:
            schema = options.get("json_schema")
            if schema is not None and "short" in str(schema):
                self.limits.append(options.get("max_tokens"))  # type: ignore[arg-type]
                if len(self.limits) == 1:
                    return '{"short": "GymBuddy trains front-desk staff at 34 gyms'
            return super().complete(prompt, **options)  # type: ignore[arg-type]

    model = _CutOnce()
    settings = Settings()
    summary = make_summarizer(model, settings).summarize("doc-1", "Short", make_chunks(2))

    assert summary.short
    assert model.limits == [settings.llm.max_tokens, settings.llm.max_tokens * 2]


def test_a_reply_of_the_wrong_json_shape_is_reported() -> None:
    model = SummarizingFakeModel(reply="[1, 2, 3]")

    with pytest.raises(AnalyzerError, match="Expected a JSON object"):
        make_summarizer(model).summarize("doc-1", "Short", make_chunks(2))


def test_missing_lists_do_not_take_the_summary_down() -> None:
    """The grammar asks for arrays; a model that sends something else costs the key
    points, not the whole summary."""
    model = SummarizingFakeModel(reply='{"short": "s", "detailed": "d", "key_points": "oops"}')

    summary = make_summarizer(model).summarize("doc-1", "Short", make_chunks(2))

    assert summary.short == "s"
    assert summary.key_points == []
    assert summary.keywords == []


# --- storage ----------------------------------------------------------------


def test_the_summary_and_category_are_stored(tmp_path: Path, settings: Settings) -> None:
    service, document = _service(settings, tmp_path, confidence=0.9)
    documents = SqliteDocumentRepository(build_container(settings).database)

    service.summarize(document)

    stored = documents.get_summary(document.id)
    assert stored is not None
    assert stored.key_points == ["Rent is 4500 USD", "Twelve months", "Sixty days notice"]
    assert stored.confidence == pytest.approx(0.9)
    assert stored.needs_review is False
    reloaded = documents.get(document.id)
    assert reloaded is not None and reloaded.category == "Contract"


def test_needs_review_survives_a_round_trip(tmp_path: Path, settings: Settings) -> None:
    """The Documents screen filters on it, so it has to come back off disk."""
    service, document = _service(settings, tmp_path, confidence=0.1)
    documents = SqliteDocumentRepository(build_container(settings).database)

    service.summarize(document)

    stored = documents.get_summary(document.id)
    assert stored is not None and stored.needs_review is True


# --- helpers ----------------------------------------------------------------


def _document(path: Path) -> Document:
    return Document(
        id=path.stem,
        path=path,
        sha256=path.stem,
        file_type=FileType.TEXT,
        size_bytes=1,
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
        title=path.stem,
        status=DocumentStatus.CHUNKED,
    )


def _service(
    settings: Settings,
    tmp_path: Path,
    *,
    confidence: float,
    category: str = "Contract",
    name: str = "lease.txt",
) -> tuple[SummarizeService, Document]:
    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    document = _document(tmp_path / name)
    documents.upsert(document)
    documents.save_chunks(document.id, make_chunks(4, document_id=document.id))
    model = SummarizingFakeModel(section_chars=40, confidence=confidence, category=category)
    return SummarizeService(settings=settings, documents=documents, model=model), document


def test_a_poorly_read_page_puts_the_document_in_needs_review(
    tmp_path: Path, settings: Settings
) -> None:
    """Sure of the category, but the scan it was read from is poor: the document
    needs a person all the same, as the Import table already said."""
    from offline_analyzer.core.models import ExtractedPage
    from offline_analyzer.interfaces.gui.screens.common import LOW_OCR

    assert settings.ocr.review_below == LOW_OCR  # the Import table and Documents agree

    for confidence, needs_review in ((0.65, True), (0.75, False)):
        service, document = _service(
            settings, tmp_path, confidence=0.95, name=f"scan-{confidence}.txt"
        )
        page = ExtractedPage(number=1, text="read", ocr_used=True, ocr_confidence=confidence)
        service._documents.save_pages(document.id, [page])

        summary = service.summarize(document)

        assert summary.needs_review is needs_review, confidence
        assert document.category == "Contract"  # the category stands; the text is the doubt


FRENCH = "Le contrat est conclu entre la société et le client pour une durée de deux ans. "


def _french_chunks(count: int) -> list[Chunk]:
    return [
        chunk.model_copy(update={"text": f"[chunk-{chunk.index}] " + FRENCH * 20})
        for chunk in make_chunks(count)
    ]


def test_a_french_document_set_to_english_is_written_in_english_at_every_step() -> None:
    """Not a table of rules for the model to apply: told "French: write in English"
    beside a French excerpt, qwen3:8b wrote French, and every step after kept it."""
    settings = Settings()
    settings.summary.output_languages = {"English": "same", "French": "English", "other": "same"}
    model = SummarizingFakeModel(section_chars=40)
    make_summarizer(model, settings).summarize("doc-1", "Contrat", _french_chunks(3))

    reading = [p for p in model.prompts if "[chunk-" in p]
    combining = [p for p in model.prompts if "[chunk-" not in p]
    assert reading and combining
    for prompt in model.prompts:  # the final JSON step too
        assert "Write in English. The text is in French: translate" in prompt
        assert "language of the excerpt" not in prompt and "$language" not in prompt


def test_a_language_kept_as_it_is_is_named() -> None:
    settings = Settings()
    settings.summary.output_languages = {"English": "same", "French": "same", "other": "English"}
    model = SummarizingFakeModel(section_chars=40)
    make_summarizer(model, settings).summarize("doc-1", "Contrat", _french_chunks(3))
    assert all("Write in French, the language of the text." in p for p in model.prompts)


@pytest.mark.parametrize(
    ("text", "language"),
    [
        (FRENCH * 3, "French"),
        ("The tenant shall pay the rent at the end of each month. " * 3, "English"),
        ("يدفع المستأجر الإيجار في نهاية كل شهر.", "Arabic"),
        ("Арендатор платит в конце месяца.", "other"),
        ("OK", None),
    ],
)
def test_written_in_tells_french_from_english(text: str, language: str | None) -> None:
    from offline_analyzer.analysis.summarizer import written_in

    assert written_in(text) == language


def test_too_little_text_to_tell_takes_the_rule_for_the_rest() -> None:
    from offline_analyzer.analysis.summarizer import language_instruction

    rules = {"English": "same", "other": "English"}
    assert language_instruction(rules, None).startswith("Write in English")
    assert language_instruction({"other": "same"}, None) == "Answer in the text's own language."


def test_check_stops_the_summary_between_model_calls() -> None:
    """Cancel, for Summarize again: no model call after it is pressed."""

    class Stop(Exception):
        pass

    model = SummarizingFakeModel(section_chars=40)
    calls = []

    def check() -> None:
        calls.append(len(model.prompts))
        if len(model.prompts) >= 2:
            raise Stop

    with pytest.raises(Stop):
        make_summarizer(model).summarize("doc-1", "Lease", make_chunks(5), check=check)
    assert len(model.prompts) == 2  # stopped before the third
