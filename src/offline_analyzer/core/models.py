"""Domain entities shared by every layer."""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


def _now() -> datetime:
    return datetime.now(UTC)


def _id() -> str:
    return uuid4().hex


class FileType(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    PPTX = "pptx"
    IMAGE = "image"
    TEXT = "text"
    UNKNOWN = "unknown"


class DocumentStatus(StrEnum):
    DISCOVERED = "discovered"
    EXTRACTED = "extracted"
    CHUNKED = "chunked"
    SUMMARIZED = "summarized"
    INDEXED = "indexed"
    ENTITIES_EXTRACTED = "entities_extracted"
    FAILED = "failed"


class SearchMode(StrEnum):
    KEYWORD = "keyword"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


# --- Documents -------------------------------------------------------------


class Document(BaseModel):
    id: str = Field(default_factory=_id)
    path: Path
    sha256: str
    file_type: FileType
    size_bytes: int
    modified_at: datetime
    title: str | None = None
    language: str | None = None
    category: str | None = None
    status: DocumentStatus = DocumentStatus.DISCOVERED
    error: str | None = None
    created_at: datetime = Field(default_factory=_now)
    #: When a person last changed it in the library (DocumentRepository.touch); None
    #: until then. Written by touch only, never by upsert.
    changed_at: datetime | None = None

    @property
    def last_modified(self) -> datetime:
        """The file's date, or the last change made to it here when that is later:
        the date Documents shows as Modified."""
        if self.changed_at is None:
            return self.modified_at
        return max(self.modified_at, self.changed_at)


class OcrWord(BaseModel):
    """One word as the recogniser read it, with how sure it was (0..1).

    The UI underlines words below `ocr.min_confidence`, so this has to survive
    all the way from the engine to the page record.
    """

    text: str
    confidence: float


class OcrResult(BaseModel):
    text: str
    mean_confidence: float | None = None
    words: list[OcrWord] = Field(default_factory=list)


class ExtractedPage(BaseModel):
    number: int
    text: str
    ocr_used: bool = False
    ocr_confidence: float | None = None
    ocr_words: list[OcrWord] = Field(default_factory=list)
    #: The page as it was before the changes since the last save -- what the
    #: reader produced, if it was never saved (OA-28). None while there are no such
    #: changes. Set on the first change after a save only, so changing a page twice
    #: still undoes back to the save rather than to the first change.
    original_text: str | None = None
    corrected_by: str | None = None
    corrected_at: datetime | None = None
    #: Who saved the page as it stands, and when; None while never saved (0014).
    saved_by: str | None = None
    saved_at: datetime | None = None

    @property
    def corrected(self) -> bool:
        return self.corrected_at is not None

    @property
    def unsaved(self) -> bool:
        """Changed since the last save: Undo can still take the changes back."""
        return self.original_text is not None


class DoubtfulWord(BaseModel):
    """A word the OCR was unsure of, where it sits on its page: what a person is
    asked to check. Offsets index the page's text, as search hits do."""

    page: int
    start: int
    end: int
    text: str
    confidence: float


class ExtractionResult(BaseModel):
    pages: list[ExtractedPage]
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def full_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages)


class JobRecord(BaseModel):
    """One (document, stage) row of the jobs table.

    This is the only thing a restarted process has to go on, so it holds why a stage
    failed and how many attempts it has already cost, not just that it is unfinished.
    `stage` stays a plain string: the table outlives any one pipeline's stage names.
    """

    document_id: str
    stage: str
    status: JobStatus
    attempts: int = 0
    error: str | None = None
    updated_at: datetime = Field(default_factory=_now)


# --- Organizer ---------------------------------------------------------------


class OrganizeStrategy(StrEnum):
    """What `organize apply` does with each file. Copy leaves the original where it
    was; move tidies the source folder and changes where colleagues find things."""

    COPY = "copy"
    MOVE = "move"


class MoveStatus(StrEnum):
    """Whether a logged file operation actually reached the disk. A row is written
    pending before the copy or move and marked done after it, so a run killed in
    between still leaves an honest log."""

    PENDING = "pending"
    DONE = "done"


class FileMove(BaseModel):
    """One row of the organizer's undo log: a file the app placed on a real disk.

    Keyed by (run_id, document_id): a document is placed at most once per run, and
    the log's integer id stays in the storage layer like every other.
    """

    run_id: str
    document_id: str
    source: Path
    destination: Path
    strategy: OrganizeStrategy
    # The file's hash when it was placed; undo removes a copy only if it still matches.
    sha256: str | None = None
    status: MoveStatus = MoveStatus.PENDING
    applied_at: datetime = Field(default_factory=_now)
    undone_at: datetime | None = None


class PlanItemStatus(StrEnum):
    """What `organize apply` would do with one document."""

    READY = "ready"  # placed at `destination` as planned
    RENAMED = "renamed"  # placed, under a new name, because the planned one was taken
    SKIPPED = "skipped"  # left exactly where it is; `reason` says why


class PlanItem(BaseModel):
    """One row of the plan a person reviews before anything touches the disk."""

    document_id: str
    source: Path
    destination: Path | None = None  # None when skipped
    category: str | None = None  # as the library knows it, not the folder-safe form
    year: int | None = None
    confidence: float | None = None
    status: PlanItemStatus
    reason: str | None = None


class OrganizePlan(BaseModel):
    """Everything `organize plan` proposes. Building one never writes to disk."""

    base: Path
    items: list[PlanItem] = Field(default_factory=list)

    @property
    def ready(self) -> list[PlanItem]:
        """The rows apply would act on."""
        return [item for item in self.items if item.status is not PlanItemStatus.SKIPPED]


class SkippedFile(BaseModel):
    """A file apply or undo left alone, and why. Never an exception: one locked file
    must not stop the rest of the batch."""

    document_id: str
    reason: str


class ApplyReport(BaseModel):
    run_id: str
    placed: list[FileMove] = Field(default_factory=list)
    skipped: list[SkippedFile] = Field(default_factory=list)


class UndoReport(BaseModel):
    run_id: str | None = None  # None when there was nothing to undo
    restored: list[FileMove] = Field(default_factory=list)
    skipped: list[SkippedFile] = Field(default_factory=list)


# --- Ingest reporting -------------------------------------------------------


class IngestStatus(StrEnum):
    PROCESSED = "processed"
    SKIPPED = "skipped"
    NEEDS_PASSWORD = "needs_password"
    FAILED = "failed"
    CANCELLED = "cancelled"
    # While a run is going only, for whoever watches it file by file; a finished
    # report never holds these.
    QUEUED = "queued"  # found, waiting its turn
    IMPORTING = "importing"  # being read now


class FileOutcome(BaseModel):
    """What happened to one file, in the terms a person reading the import needs.

    Every file scanned gets one of these, including the ones nothing was done to:
    "skipped, already imported" is an answer, and an import that silently omits a
    file is the thing users file bugs about.
    """

    path: Path
    status: IngestStatus
    document_id: str | None = None
    pages: int = 0
    # Pages read by OCR rather than off a text layer, and how sure the reader was.
    # The UI shows a warning badge when confidence is under ocr.min_confidence.
    ocr_pages: int = 0
    ocr_confidence: float | None = None
    language: str | None = None
    chunks: int = 0
    # Why it was skipped or how it failed. None when it simply worked.
    reason: str | None = None


class IngestReport(BaseModel):
    outcomes: list[FileOutcome]
    cancelled: bool = False

    def of_status(self, status: IngestStatus) -> list[FileOutcome]:
        return [outcome for outcome in self.outcomes if outcome.status is status]

    @property
    def processed(self) -> list[FileOutcome]:
        return self.of_status(IngestStatus.PROCESSED)

    @property
    def skipped(self) -> list[FileOutcome]:
        return self.of_status(IngestStatus.SKIPPED)

    @property
    def needs_password(self) -> list[FileOutcome]:
        return self.of_status(IngestStatus.NEEDS_PASSWORD)

    @property
    def failed(self) -> list[FileOutcome]:
        return self.of_status(IngestStatus.FAILED)


class ImportRun(BaseModel):
    """One import as it ended, for the Overview's "last import" card."""

    source: str  # the folder, or the files picked
    finished_at: datetime = Field(default_factory=_now)
    files: int
    imported: int
    skipped: int
    needs_password: int
    failed: int
    cancelled: bool = False

    @classmethod
    def of(cls, source: str, report: IngestReport) -> ImportRun:
        return cls(
            source=source,
            files=len(report.outcomes),
            imported=len(report.processed),
            skipped=len(report.skipped),
            needs_password=len(report.needs_password),
            failed=len(report.failed),
            cancelled=report.cancelled,
        )


class Chunk(BaseModel):
    id: str = Field(default_factory=_id)
    document_id: str
    index: int
    text: str
    page_start: int
    page_end: int
    token_count: int


#: What a document is filed under when the classifier was not sure enough. Not one of
#: `summary.categories`: it is a state, and the UI filters on it to offer the document
#: to a person.
NEEDS_REVIEW = "Needs review"


class Summary(BaseModel):
    document_id: str
    short: str
    detailed: str
    key_points: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    model: str
    # How sure the classifier was of the category, and whether that was low enough to
    # ask a person. The category itself lives on documents.category, which is what the
    # documents list and the organizer both read; only the confidence in it is a
    # property of this summary. None on summaries written before 0002 added them.
    confidence: float | None = None
    needs_review: bool = False
    created_at: datetime = Field(default_factory=_now)


class TextSpan(BaseModel):
    """Half-open character range [start, end) into a page's text."""

    start: int
    end: int


class SearchHit(BaseModel):
    document_id: str
    chunk_id: str
    score: float
    snippet: str
    page: int | None = None
    mode: SearchMode
    # Every match on `page`, in order, so the UI can step through them and say
    # "hit 2 of 4". Offsets index that page's text, not the snippet and not the
    # chunk: the snippet is an excerpt and a chunk can span two pages.
    matches: list[TextSpan] = Field(default_factory=list)
    # Which searches turned this up. One entry after a single-method search; two
    # after a fused one, which is what the screen's "both" tag means.
    found_by: list[SearchMode] = Field(default_factory=list)


class ContextChunk(BaseModel):
    """One whole passage handed to the chat model, numbered so an answer can cite it.

    Not a SearchHit: a hit carries a snippet cut for a results list, and a model asked
    about the rent needs the paragraph that states it, not the first 200 characters.
    """

    n: int  # 1-based, in the order the passages are given to the model
    #: The chunk it was read from, so chat can ask who the passage mentions. None on a
    #: citation saved before this was kept.
    chunk_id: str | None = None
    document_id: str
    title: str
    #: What the app filed the document under. The model has no other way to know it,
    #: and asked "what category is the staff handbook?" it answered "Reference
    #: material" and cited the page -- a filing it invented, with a citation on it.
    category: str | None = None
    #: The document's language, for the same reason: asked which contracts were in
    #: Arabic, the model guessed from the text and named an English one.
    language: str | None = None
    #: How closely the meaning search matched, when it is what found this passage.
    #: Measured on the Qwen3 embedding: a passage that answers the question scores
    #: about 0.45-0.65, one from an unrelated document 0.25-0.40. It is how the screen
    #: tells "answered without citing a page", which is worth a warning, from "this
    #: was never a question about the documents", which is not.
    similarity: float | None = None
    page_start: int
    page_end: int
    text: str
    tokens: int  # what `text` costs of the context budget
    #: Other documents with this same text, by title. Sent once, not once each --
    #: but said: lease_ar, a copy of lease_copy, was dropped without a word, and the
    #: answer named one document where there were two.
    also_in: list[str] = Field(default_factory=list)


class AnswerTable(BaseModel):
    """A list an answer is, kept as rows: read from the documents' tables
    (services/records.py) and shown as a table of its own -- searched, sorted, saved as
    a spreadsheet -- where a page of text would be thousands of lines.

    `count` and `caption` are the answer's first line taken apart: the figure it leads
    with, and what that counts, over which rows and which period.
    """

    count: int
    caption: str
    conditions: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    columns: list[str]
    rows: list[list[str]]
    #: The columns that hold numbers: set on the far side, sorted as numbers.
    numeric: list[int] = Field(default_factory=list)
    #: The table goes under the answer's text instead of standing for it: the text says
    #: why, the table who («لماذا اعتصموا؟ ومن هم المشاركون»).
    beside_text: bool = False


class ChatAnswer(BaseModel):
    """A reply, and the passages it cites.

    `citations` holds only passages the model was given and the text actually cites,
    in the order the text first cites them. Empty when nothing was found -- and when
    the model answered without citing, which a caller may want to flag.
    """

    text: str
    citations: list[ContextChunk] = Field(default_factory=list)
    #: How many passages the model was given to answer from. Zero when none were
    #: retrieved and when the answer came from the library's own rows instead, which
    #: is how a reader can tell "answered without citing a page" -- worth a warning --
    #: from "there was no page to cite", which is not.
    passages_offered: int = 0
    #: The whole of the answer when `text` is only its opening: a list of thousands of
    #: names read from the documents' tables (services/records.py). The page shows
    #: `text`; a screen saves this as a file beside it.
    whole: str | None = None
    #: The same list as rows, for a screen that shows it as a table.
    table: AnswerTable | None = None


class LlmCall(BaseModel):
    """One call to the model inside a single answer, and what it cost.

    `prompt_chars` rather than tokens: counting tokens means another pass over the
    prompt, and the only questions this has to answer -- which call was slow, which
    prompt grew -- are answered as well by characters.
    """

    name: Literal[
        "route",
        "rewrite",
        "answer",
        "library",
        "library_retry",
        "answer_retry",
        "conversation",
        "rework",
        "general",
        "records",
    ]
    model: str
    max_tokens: int | None = None
    temperature: float | None = None
    think: bool | None = None
    prompt_chars: int = 0
    ms: int = 0


class ChatTrace(BaseModel):
    """What one answer did, for whoever wants to know afterwards.

    Two callers want the same facts and neither can get them from `ChatAnswer`: the
    evaluation needs the latency and the passages that were retrieved and then not
    cited, and the app needs those to save them. Filled in place by ChatService, which
    is why every field has a default -- a trace of a question that failed half way is
    still worth reading.

    `prompts` holds each prompt file's digest rather than its text. The text lives in
    git, and recording the digest is what stops an edit to chat_route.md silently
    poisoning a dataset collected under the old wording.
    """

    model: str = ""
    question: str = ""
    #: The standalone form a follow-up was searched with. None when asked outright.
    rewritten: str | None = None
    intent: str | None = None
    route_subject: str | None = None
    answer_path: Literal[
        "document", "library", "router_rows", "conversation", "rework", "attached", "general"
    ] = "document"
    #: Every passage the retriever returned, not only the cited ones: the ones it
    #: scored highly and the answer ignored are the hard negatives.
    retrieved: list[ContextChunk] = Field(default_factory=list)
    cited_ns: list[int] = Field(default_factory=list)
    #: The entities whose records went with the passages, by name.
    entities: list[str] = Field(default_factory=list)
    calls: list[LlmCall] = Field(default_factory=list)
    params: dict[str, object] = Field(default_factory=dict)
    scope: dict[str, object] | None = None
    prompts: dict[str, str] = Field(default_factory=dict)
    latency_ms: int = 0


class ChatTurn(BaseModel):
    """One message of a saved conversation.

    `citations` is kept whole rather than as chunk ids: re-importing a document
    rewrites its chunks, and a saved answer has to keep pointing at the passage it
    actually cited, not at whatever now has that id.
    """

    role: Literal["user", "assistant"]
    content: str
    citations: list[ContextChunk] = Field(default_factory=list)
    #: The list the answer was, when it was one (ChatAnswer.table): a reopened chat
    #: shows the table it showed.
    table: AnswerTable | None = None
    created_at: datetime = Field(default_factory=_now)
    #: Its row once saved, which a rating is given against. None before saving.
    seq: int | None = None
    #: A person's thumbs on an answer (trainplan.md Phase 7): 1 up, -1 down, None not
    #: rated. Only an answer saved with what it did can carry one -- `rateable`.
    rating: int | None = None
    rateable: bool = False


class HouseStyle(BaseModel):
    """The look every document the app makes is given before it reaches the person
    (Ali, 2026-11-03: "styled the way I want ... before sending them to the user"):
    set once in Settings, applied to each Word file made, and so to its PDF."""

    #: Off -- until the person sets their style up -- documents keep their
    #: template's own look; a document never changes look without them choosing it.
    enabled: bool = False
    font: str = "Calibri"
    font_size: int = Field(default=11, ge=8, le=16)
    #: The headings' font; "" for the same as the text's.
    heading_font: str = ""
    heading_color: str = "#1F3864"
    text_color: str = "#000000"
    #: The first row of a table that has a row of headings.
    table_header_color: str = "#D9E2F3"
    page_size: Literal["A4", "Letter"] = "A4"
    margins: Literal["normal", "narrow", "wide"] = "normal"
    header_text: str = ""
    footer_text: str = ""
    page_numbers: bool = True
    #: An image put at the top of every page; None for none.
    logo: Path | None = None
    logo_position: Literal["left", "right"] = "right"


class ChatAttachment(BaseModel):
    """A file attached to one chat: read for that chat only, never imported into the
    library. Its text is kept page by page so the chat can still answer from it after
    the file has moved."""

    id: str = Field(default_factory=_id)
    session_id: str
    name: str
    path: Path
    #: Each page's text, first page first. Empty when the file could not be read.
    pages: list[str] = Field(default_factory=list)
    #: Why it could not be read, in plain words; None when it was.
    error: str | None = None
    #: The user message it was sent with; None while it waits to be sent.
    message_seq: int | None = None
    created_at: datetime = Field(default_factory=_now)


class ChatSession(BaseModel):
    """A saved conversation, as the sidebar lists it.

    `messages` is empty in a listing and filled when one is opened, so showing the
    list does not read every message of every chat.
    """

    id: str = Field(default_factory=_id)
    title: str | None = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
    messages: list[ChatTurn] = Field(default_factory=list)
    #: The project it belongs to, if any (ChatProject).
    project_id: str | None = None
    #: Who named it: "question" (its first question), "model" (the AI) or "user".
    title_source: str = "question"

    @property
    def label(self) -> str:
        """What to show when the chat has no title yet: its first question, or that
        nothing has been asked."""
        return self.title or "New chat"


class ChatProject(BaseModel):
    """A set of chats with knowledge and instructions of its own, as in Claude: a chat
    in it answers from its documents only and follows its instructions."""

    id: str = Field(default_factory=_id)
    name: str
    instructions: str = ""
    pinned: bool = False
    #: The library's documents it holds, in the order they were added.
    document_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class Artifact(BaseModel):
    """Something a chat made: a template designed or changed and saved ("template"), a
    document ("document"), a report reading documents together ("report")."""

    id: str = Field(default_factory=_id)
    kind: str
    title: str
    path: Path | None = None
    template_id: str | None = None
    session_id: str | None = None
    #: The answer in that chat it was made under (0035), to show it there again.
    message_seq: int | None = None
    created_at: datetime = Field(default_factory=_now)


class TextMatch(BaseModel):
    """How Words search compares text, as an editor's Find does.

    By default a word matches anywhere inside a word, in any case: "vend" finds
    Vendor. `case_sensitive` makes "Vend" find Vendor but not vendor; `whole_word`
    makes "vend" find only the word vend. Meaning search compares ideas, not letters,
    and ignores both.
    """

    case_sensitive: bool = False
    whole_word: bool = False


class SearchFilters(BaseModel):
    """What the Search screen's filter bar narrows by.

    Empty lists mean "no restriction" rather than "match nothing", so a default
    instance is the unfiltered search and the UI can send one field at a time.
    """

    file_types: list[FileType] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    statuses: list[DocumentStatus] = Field(default_factory=list)
    # Against documents.modified_at: the date a person recognises, not the import date.
    modified_from: datetime | None = None
    modified_to: datetime | None = None
    #: Narrow to documents that mention one entity (OA-51). Not a filter-bar control:
    #: the Entities screen sets it to ask a question inside one name. It lives here so
    #: keyword, semantic and hybrid all narrow the same way, through the one predicate
    #: builder they already share, rather than through three new arguments.
    #:
    #: Document level, not page level. A company named on page 4 of a forty-page
    #: contract still owns the amount on page 12, and "where is the amount" is exactly
    #: the kind of question this is for.
    entity_id: str | None = None
    #: Only these documents: chat's "ask about these documents only". Like the lists
    #: above, empty means every document, not none.
    document_ids: list[str] = Field(default_factory=list)
    #: Only the documents dated in these days, both ends included (record_documents):
    #: the period a question asks about. Set by chat for its own search, both or
    #: neither; not a filter-bar control.
    dated_from: date | None = None
    dated_to: date | None = None

    @property
    def is_empty(self) -> bool:
        return not any(
            (
                self.file_types,
                self.categories,
                self.languages,
                self.statuses,
                self.modified_from,
                self.modified_to,
                self.entity_id,
                self.document_ids,
                self.dated_from,
                self.dated_to,
            )
        )


class SearchResult(BaseModel):
    """One row of the Search screen, with everything it shows already resolved.

    The screen renders a list; it should not have to go back to the database per row
    to learn a document's title or how many pages it has.
    """

    document_id: str
    chunk_id: str
    title: str
    path: Path
    file_type: FileType
    category: str | None = None
    language: str | None = None
    status: DocumentStatus
    modified_at: datetime
    page: int | None = None
    page_count: int = 0
    score: float
    # How it was found: keyword, semantic, or hybrid when both agreed.
    match_type: SearchMode
    found_by: list[SearchMode] = Field(default_factory=list)
    # Of the page this hit is on, so a hit read off a poor scan can be flagged.
    ocr_confidence: float | None = None
    snippet: str
    matches: list[TextSpan] = Field(default_factory=list)
    #: Where the query matches the title, the file's name: highlighted there too.
    title_matches: list[TextSpan] = Field(default_factory=list)


# --- Entities (NER + temporal graph) ----------------------------------------


class Mention(BaseModel):
    """One occurrence of an entity in the text, as produced by an EntityExtractor."""

    text: str
    entity_type: str
    document_id: str
    chunk_id: str
    page: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    confidence: float = 1.0
    attributes: dict[str, Any] = Field(default_factory=dict)


class Entity(BaseModel):
    id: str = Field(default_factory=_id)
    entity_type: str
    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    #: A name in Arabic script in Latin letters, for answers in English or French.
    latin_name: str | None = None


class EntityState(BaseModel):
    """A version of an entity's attributes (bi-temporal).

    valid_from/valid_to: when the fact was true in the world (from document dates).
    recorded_at: when this system learned it. Superseded states get valid_to set,
    they are never deleted, so the full history stays queryable.
    """

    id: str = Field(default_factory=_id)
    entity_id: str
    attributes: dict[str, Any]
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    recorded_at: datetime = Field(default_factory=_now)
    source_document_id: str
    source_chunk_id: str | None = None


class EntityRelation(BaseModel):
    source_entity_id: str
    target_entity_id: str
    relation_type: str
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    source_document_id: str
    confidence: float = 1.0


# --- Export -----------------------------------------------------------------


class ExportFormat(StrEnum):
    TXT = "txt"
    JSONL = "jsonl"
    CSV = "csv"
    SQLITE = "sqlite"


class ExportScope(BaseModel):
    """Which documents to export. Everything when nothing is narrowed.

    Not a search result set: exporting "the current results" needs the result list
    itself, which lives in the search layer, so the screen passes those ids through
    `document_ids` rather than this holding a query.
    """

    category: str | None = None
    document_ids: list[str] | None = None

    def matches(self, document: Document) -> bool:
        if self.category is not None and document.category != self.category:
            return False
        return self.document_ids is None or document.id in self.document_ids


class ExportOptions(BaseModel):
    """What to put in the file beyond the index fields.

    Only the full text is optional: it is the one field that decides whether an
    export is kilobytes or gigabytes. Summaries, keywords and chunks always travel
    with the formats that have somewhere to put them.
    """

    include_text: bool = True


class ExportRow(BaseModel):
    """One document with everything any format might write about it.

    Assembled once by the service so the four exporters read the same thing, and so
    `preview` and `export` cannot drift apart by reading the database twice.
    """

    document: Document
    summary: Summary | None = None
    chunks: list[Chunk] = Field(default_factory=list)
    #: Empty when `ExportOptions.include_text` is off, not when the document has no
    #: text: an exporter cannot tell those apart and does not need to.
    text: str = ""


class ExportReport(BaseModel):
    format: ExportFormat
    files: list[Path] = Field(default_factory=list)
    documents: int = 0


class DuplicateVerdict(StrEnum):
    """What a person decided about a possible-duplicate pair."""

    PENDING = "pending"
    MERGED = "merged"
    SEPARATE = "separate"


class DuplicateCandidate(BaseModel):
    """Two entities that may be one, waiting for a person to say.

    Produced by the resolver whenever it cannot decide on its own, and kept rather
    than recomputed: "keep separate" is a judgement a catch-up run must not undo by
    offering the same pair again next week.
    """

    id: str = Field(default_factory=_id)
    entity_id: str
    other_id: str
    score: float
    reason: str
    verdict: DuplicateVerdict = DuplicateVerdict.PENDING
    recorded_at: datetime = Field(default_factory=_now)

    @property
    def pair(self) -> tuple[str, str]:
        """The two ids in a stable order, so (a, b) and (b, a) are one pair."""
        first, second = self.entity_id, self.other_id
        return (first, second) if first <= second else (second, first)


# --- The entity picture (OA-25) ---------------------------------------------


class TimelineEntry(BaseModel):
    """One dated state, with the evidence it came from.

    `EntityState` already carries the source document and chunk ids; the page is
    added here because the Entities screen shows "changed to X, contract p.4" and a
    chunk id is not something to put in front of a person.
    """

    state: EntityState
    page: int | None = None
    document_title: str | None = None

    @property
    def open(self) -> bool:
        """Whether this is still what the system believes today."""
        return self.state.valid_to is None


class DocumentEntity(BaseModel):
    """One entity a document mentions: the Documents screen's Entities tab, read from
    the document's side where `DocumentMentions` reads from the entity's."""

    entity: Entity
    mentions: int = 0
    #: Ascending, de-duplicated.
    pages: list[int] = Field(default_factory=list)


class DocumentMentions(BaseModel):
    """One document that mentions an entity, and where in it."""

    document_id: str
    title: str | None = None
    path: str | None = None
    #: Ascending, de-duplicated: a name on page 4 three times is still page 4.
    pages: list[int] = Field(default_factory=list)
    mentions: int = 0


class ConnectedEntity(BaseModel):
    """Another entity this one is connected to, and the nature of the connection."""

    entity_id: str
    entity_type: str
    canonical_name: str
    relation_type: str
    #: "out" when this entity is the source of the relation, "in" when it is the
    #: target. Landlord-of and tenant-of are one edge read from two ends.
    direction: str = "out"
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    confidence: float = 1.0
    source_document_id: str | None = None


class EntityPicture(BaseModel):
    """Everything the Entities screen draws for one name."""

    entity: Entity
    #: Oldest first, so the timeline reads downwards the way it happened.
    timeline: list[TimelineEntry] = Field(default_factory=list)
    documents: list[DocumentMentions] = Field(default_factory=list)
    connections: list[ConnectedEntity] = Field(default_factory=list)

    @property
    def current(self) -> TimelineEntry | None:
        """What the system believes now: the one state left open."""
        return next((entry for entry in self.timeline if entry.open), None)

    @property
    def document_count(self) -> int:
        return len(self.documents)


class MergeReceipt(BaseModel):
    """What one merge moved, and what undoing it would need.

    Kept because the ticket asks for the merge to be reversible: the merged entity's
    node is not deleted, and everything moved is stamped with where it came from, so
    an unmerge is a query rather than a restore from backup.
    """

    kept_id: str
    merged_id: str
    mentions_moved: int = 0
    states_moved: int = 0
    relations_moved: int = 0
    aliases_moved: list[str] = Field(default_factory=list)


# --- Health checks (OA-26) ---------------------------------------------------


class HealthState(StrEnum):
    """How one check came out.

    The middle state earns its place: a missing vision model means scanned pages
    come back empty while everything else still works, which is neither fine nor
    fatal. Collapsing it into either neighbour would either hide a real problem or
    stop people using an app that mostly works.
    """

    WORKING = "working"
    WARNING = "warning"
    FAILED = "failed"


class HealthCheck(BaseModel):
    """One answer to "is this machine set up correctly?".

    `fix` is the reason this type exists. An offline app has no support page, so a
    check that reports a problem without saying how to repair it has moved the
    problem rather than solved it.
    """

    name: str
    state: HealthState
    detail: str
    #: What to do about it, in words someone can act on. Empty when nothing is wrong.
    fix: str = ""

    @property
    def ok(self) -> bool:
        return self.state is HealthState.WORKING


class HealthReport(BaseModel):
    """Every check, for the status bar, the Overview and the Settings screen."""

    checks: list[HealthCheck] = Field(default_factory=list)

    @property
    def problems(self) -> list[HealthCheck]:
        """Every check not working, in report order: what the rail badge counts, the
        Overview lists and Settings marks -- one definition, so they cannot differ."""
        return [c for c in self.checks if c.state is not HealthState.WORKING]

    @property
    def warnings(self) -> list[HealthCheck]:
        return [c for c in self.checks if c.state is HealthState.WARNING]

    @property
    def failures(self) -> list[HealthCheck]:
        return [c for c in self.checks if c.state is HealthState.FAILED]

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    @property
    def badge(self) -> int:
        """What the rail shows next to "Settings & health": everything not working."""
        return len(self.warnings) + len(self.failures)


# --- Saved searches (OA-27) --------------------------------------------------


class SavedSearch(BaseModel):
    """A search someone kept, as the question rather than the answer.

    Running it next month searches the library as it is then, so a saved search
    finds documents imported since it was saved. Storing the results instead would
    make it a bookmark that silently goes out of date.
    """

    id: str = Field(default_factory=_id)
    name: str
    query: str
    mode: SearchMode = SearchMode.HYBRID
    filters: SearchFilters = Field(default_factory=lambda: SearchFilters())
    match: TextMatch = Field(default_factory=lambda: TextMatch())
    created_at: datetime = Field(default_factory=_now)


# --- Rewriting a document (OA-52) --------------------------------------------


class RewriteLevel(StrEnum):
    """How much licence a rewrite is given.

    The two ends the ticket names. Kept an enum rather than a boolean because "how
    far may a rewrite go" is an open business decision, and the answer belongs in
    configuration and in the stored record, not in a branch someone has to read code
    to find.
    """

    #: Fix paragraphs and headings. Nothing is renumbered and nothing moves.
    TIDY = "tidy"
    #: Titled sections with numbered clauses. Still nothing moves past anything
    #: else -- keeping the original order of meaning is a rule, not a preference.
    SECTIONS = "sections"


class DocumentRewrite(BaseModel):
    """A restructured copy of a document, beside the original and linked to it.

    The original is never touched. A document can be rewritten more than once -- by
    a different model, or at a different level -- so these accumulate rather than
    replace, and both can be read side by side.
    """

    id: str = Field(default_factory=_id)
    document_id: str
    structured_text: str
    level: RewriteLevel = RewriteLevel.TIDY
    language: str | None = None
    model: str
    created_at: datetime = Field(default_factory=_now)


class RewriteReport(BaseModel):
    """What one rewrite did, and what it refused to do."""

    rewrite: DocumentRewrite | None = None
    chunks: int = 0
    #: Sentences the model produced that nothing in the source supports. Dropped from
    #: the output and named here: invention that is merely deleted is invention
    #: nobody learns about, and the model that did it is still in use.
    invented: list[str] = Field(default_factory=list)
    #: Words the reader was unsure of, carried through from the source pages. A
    #: rewrite moves text, so character offsets cannot survive it -- which words were
    #: doubtful can, and is what the UI needs to keep underlining them.
    uncertain_words: list[str] = Field(default_factory=list)
    #: Blocks passed through untouched because they are tables.
    tables_kept: int = 0

    @property
    def invented_anything(self) -> bool:
        return bool(self.invented)


# --- Templates and fill projects (template-filler-tasks.md) -------------------


class FieldKind(StrEnum):
    TEXT = "text"
    PARAGRAPH = "paragraph"
    DATE = "date"
    #: Repeated paragraphs -- bullets, attendees. Each item is a string.
    LIST = "list"
    #: A repeated table row -- one job, one budget line. Each item maps the row's
    #: columns to their text.
    TABLE_ROW = "table_row"


class MarkerStyle(StrEnum):
    """How a template marks where a value goes (tests/fixtures/templates/README.md)."""

    PLACEHOLDER = "placeholder"  # {{key}}
    BRACKET = "bracket"  # [Key]
    MERGE_FIELD = "merge_field"  # «Key», a MERGEFIELD
    CONTENT_CONTROL = "content_control"  # a Word content control (w:sdt)
    BLANK_LINE = "blank_line"  # Label: ____, dots, underlined spaces
    EMPTY_CELL = "empty_cell"  # an empty cell beside a label cell
    PLACEHOLDER_ROW = "placeholder_row"  # a row of placeholders, repeated per item
    EMPTY_ROWS = "empty_rows"  # empty rows under a header row, one per item
    REPEAT_PARAGRAPH = "repeat_paragraph"  # a paragraph repeated per item
    FORM_WIDGET = "form_widget"  # a PDF form field (TF33)


class FieldPart(StrEnum):
    BODY = "body"
    TABLE = "table"
    HEADER = "header"
    FOOTER = "footer"


class FieldLocation(BaseModel):
    """One place a field sits in the template file, exact enough to write it back.

    A field can sit in several -- a name in the header and on the title page -- and
    every one of them is filled.
    """

    part: FieldPart
    style: MarkerStyle
    #: What the template shows there: "{{full_name}}", "[City]", a label like
    #: "Full name:", a content control's tag, a PDF field's name.
    marker: str
    #: The XML part it is in, "word/document.xml" or "word/header2.xml"; for a PDF,
    #: the page number.
    xml_part: str = "word/document.xml"
    #: Where in that part, as the field reader addresses it (TF7) and the filler
    #: finds it again (TF12): "p[12]@6:19" (a paragraph and the marker's characters
    #: in it), "tbl[2]/tr[1]/tc[1]" (a cell), "sdt[3]" (a content control).
    path: str = ""
    #: What tells this place apart from another with the same label: the label cell
    #: a row hangs under ("Contact person"), the column it is in ("For the Provider"),
    #: or the heading above the table ("Emergency contact"). Empty when the label
    #: says it all.
    context: str = ""


class TemplateField(BaseModel):
    key: str
    #: What a person is shown: "Full name", "Graduation year".
    label: str
    kind: FieldKind = FieldKind.TEXT
    required: bool = True
    locations: list[FieldLocation] = Field(default_factory=list)
    #: A table row's column keys, in the order of the row's cells.
    columns: list[str] = Field(default_factory=list)
    #: A line signed by hand after printing: found, shown, never filled.
    leave_blank: bool = False


class ProjectSuggestion(BaseModel):
    """Something the model suggests for a document (TF32). Kept apart from the
    values, and never written into one until the user accepts it."""

    id: str = Field(default_factory=_id)
    project_id: str
    #: missing_section, unclear, dates or wording.
    kind: str
    #: The field it is about; "" for the document as a whole.
    key: str = ""
    note: str
    #: The field's new text, for a wording suggestion; None for a note.
    proposed: str | None = None
    status: Literal["pending", "accepted", "dismissed"] = "pending"
    created_at: datetime = Field(default_factory=_now)


class RecordedAnswer(BaseModel):
    """One answer the chat recorded (how it was made, its thumbs): listed in Settings →
    Memory, to forget one by one."""

    message_seq: int
    question: str
    rating: int | None = None
    created_at: str = ""


class ProfileEntry(BaseModel):
    """One fact of the user's own, kept to offer to the next document (TF29)."""

    key: str
    label: str
    value: FieldContent
    updated_at: datetime = Field(default_factory=_now)


class StructureField(BaseModel):
    """One field of a template the model drafts (TF34)."""

    key: str
    label: str
    kind: FieldKind = FieldKind.TEXT
    required: bool = True


class StructureTable(BaseModel):
    """A table with a header row and a row per item: students, a timeline, a budget."""

    key: str
    label: str
    #: The columns' headings; each column's key is its heading made into a key.
    columns: list[str]
    #: Rows drawn for it: one placeholder row, or this many empty rows to fill in.
    rows: int = 1
    required: bool = True


class StructureSection(BaseModel):
    heading: str
    #: A short line under the heading saying what goes in it.
    instruction: str = ""
    fields: list[StructureField] = Field(default_factory=list)
    tables: list[StructureTable] = Field(default_factory=list)


class StructureStyle(BaseModel):
    """How a drafted template looks: what "make the headings dark blue" or "use Arial"
    changes. Colors are #RRGGBB."""

    heading_color: str = "#1F4E79"
    text_color: str = "#000000"
    table_header_color: str = "#D9E2F3"
    font: str = "Calibri"
    #: Body text size in points.
    font_size: int = 11
    #: Page margins: normal (2.54 cm top and bottom, 3.18 at the sides), moderate
    #: (1.91 cm at the sides) or narrow (1.27 cm all round), as Word names them.
    margins: Literal["normal", "moderate", "narrow"] = "normal"
    #: Room between paragraphs and around headings.
    spacing: Literal["roomy", "normal", "compact"] = "normal"
    #: The most pages it may take, when the person set it ("make the CV one page");
    #: the generator fits it by tightening the look, never by leaving content out.
    pages: int | None = None
    #: The share of the last page to keep free for what is written in later
    #: ("consider the space for new content").
    room: float = 0.0


class TemplateStructure(BaseModel):
    """A template described as data, never as DOCX XML (TF34): the model writes this,
    and templates/docx_builder.py turns it into a valid DOCX."""

    title: str
    category: str = ""
    #: "en", "ar", ...; Arabic and other right-to-left languages are laid out so.
    language: str = "en"
    right_to_left: bool = False
    #: Fields above the first section: a title page.
    title_fields: list[StructureField] = Field(default_factory=list)
    sections: list[StructureSection] = Field(default_factory=list)
    #: A field shown in the header on every page (the project title), if any.
    header_field: str | None = None
    page_numbers: bool = True
    style: StructureStyle = Field(default_factory=StructureStyle)

    def declared(self) -> list[str]:
        """Every field key the structure declares, tables included, in order."""
        keys = [f.key for f in self.title_fields]
        for section in self.sections:
            keys += [f.key for f in section.fields] + [t.key for t in section.tables]
        return list(dict.fromkeys(keys))


class FieldProfile(BaseModel):
    """What a template expects in one field, beyond where it is (TF18)."""

    key: str
    #: What goes in it, in a few words: "the job title, as on the offer letter".
    hint: str = ""
    #: The room the template leaves: one line, at most so many words or items.
    one_line: bool = False
    max_words: int | None = None
    max_items: int | None = None


class SectionProfile(BaseModel):
    title: str
    purpose: str = ""
    keys: list[str] = Field(default_factory=list)


class TemplateProfile(BaseModel):
    """A template version, understood once when it comes in (TF18): what kind of
    document it is, its sections and what each is for, and what each field expects.
    Labels and required/optional live on the fields themselves. The user can edit
    all of it; `edited` keeps a later analysis from overwriting their changes."""

    document_type: str = ""
    summary: str = ""
    sections: list[SectionProfile] = Field(default_factory=list)
    fields: dict[str, FieldProfile] = Field(default_factory=dict)
    #: "model" when a language model wrote it, "rules" when it was read without one.
    made_by: Literal["model", "rules"] = "rules"
    edited: bool = False


class TemplateVersion(BaseModel):
    """One file of a template. A new version is added beside the others, never in
    place of one, so a project keeps the version it was started from."""

    id: str = Field(default_factory=_id)
    template_id: str
    number: int = 1
    #: The copy in data/templates/<template id>/. The uploaded original is never
    #: touched, and this copy is never written to either.
    path: Path
    sha256: str
    original_name: str
    fields: list[TemplateField] = Field(default_factory=list)
    #: What the template expects (TF18). None until it has been analysed.
    profile: TemplateProfile | None = None
    created_at: datetime = Field(default_factory=_now)


class Template(BaseModel):
    """A template in the library, as the Templates screen lists it.

    `versions` is empty in a listing and filled when one is opened, as a
    ChatSession's messages are.
    """

    id: str = Field(default_factory=_id)
    name: str
    category: str | None = None
    file_type: FileType
    #: Archived templates are hidden from the list, never deleted.
    archived: bool = False
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
    versions: list[TemplateVersion] = Field(default_factory=list)

    @property
    def fillable(self) -> bool:
        """Whether values can be written into it: a DOCX, or a PDF with form fields
        (TF33). A flat PDF is stored, previewed and read as a reference (D1)."""
        if self.file_type is FileType.DOCX:
            return True
        latest = self.latest
        return latest is not None and any(
            location.style is MarkerStyle.FORM_WIDGET
            for item in latest.fields
            for location in item.locations
        )

    @property
    def latest(self) -> TemplateVersion | None:
        return max(self.versions, key=lambda version: version.number, default=None)


class ProjectStatus(StrEnum):
    """draft -> ready -> approved (TF11). Only an approved project is generated, and
    a change after approval sets it back to ready."""

    DRAFT = "draft"
    READY = "ready"
    APPROVED = "approved"


class SourceKind(StrEnum):
    FILE = "file"
    PASTED = "pasted"


class ProjectSource(BaseModel):
    """Something the user gave a project to fill it from: a file or pasted text.

    Read with the extractors and kept here, not imported into the library (D4), so
    a CV given to one project does not turn up in Documents or Search.
    """

    id: str = Field(default_factory=_id)
    project_id: str
    kind: SourceKind = SourceKind.FILE
    #: The file's name, or what the user called the pasted text.
    name: str
    #: The copy in data/projects/<project id>/sources/. None for pasted text.
    path: Path | None = None
    sha256: str | None = None
    pages: list[ExtractedPage] = Field(default_factory=list)
    #: Why it could not be read -- a password, a type there is no reader for. The
    #: project keeps it, so the user sees which one and why.
    error: str | None = None
    added_at: datetime = Field(default_factory=_now)


class FieldStatus(StrEnum):
    FOUND = "found"
    MISSING = "missing"
    #: The sources disagree; `candidates` holds what each says.
    UNCERTAIN = "uncertain"
    #: Typed or said by the user, in the fields table or in the chat.
    USER_ENTERED = "user_entered"


#: A field's value: text for a text, paragraph or date field, strings for a list,
#: one mapping of column to text per row for a table row.
FieldContent = str | list[str] | list[dict[str, str]]


class FieldValue(BaseModel):
    """What a project holds for one field, and where it came from."""

    key: str
    value: FieldContent | None = None
    status: FieldStatus = FieldStatus.MISSING
    candidates: list[str] = Field(default_factory=list)
    #: The ProjectSource it was found in, the page, and the words it was taken from.
    source_id: str | None = None
    page: int | None = None
    quote: str | None = None
    approved: bool = False
    #: A locked field is sent to the model read-only, and anything it returns for
    #: the field is rejected (TF24).
    locked: bool = False
    updated_at: datetime = Field(default_factory=_now)

    @model_validator(mode="after")
    def _found_has_its_source(self) -> FieldValue:
        """A value nobody can check is not a found one: it is a guess, and the
        filler must never present a guess as a fact (TF9)."""
        if self.status is FieldStatus.FOUND and not (self.source_id and self.quote):
            raise ValueError(f"{self.key}: a found value needs its source and quote")
        return self


class ProjectMessage(BaseModel):
    """One turn of a project's guided conversation (TF10)."""

    role: Literal["user", "assistant"]
    content: str
    #: The fields this turn changed, so a correction made in chat can be traced.
    field_updates: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_now)
    #: Its row once saved. None before saving.
    seq: int | None = None


class FillReport(BaseModel):
    """What filling a template into a new file did (TF12)."""

    #: Fields whose value was written, in every place they sit.
    written: list[str] = Field(default_factory=list)
    #: Fields with no value: their placeholders were cleared, their blank lines and
    #: cells left as they were.
    left_empty: list[str] = Field(default_factory=list)
    #: Lines signed by hand after printing, never filled.
    left_blank: list[str] = Field(default_factory=list)


class ProjectExport(BaseModel):
    """One file written out of a project (TF13): which version, as what, where, when.
    The version inside the project is only read to make it."""

    id: str = Field(default_factory=_id)
    project_id: str
    version_number: int
    format: Literal["docx", "pdf"]
    #: Where the user chose to put it, outside the data folder.
    path: Path
    exported_at: datetime = Field(default_factory=_now)


class ProjectVersion(BaseModel):
    """One generated document: a filled copy of the template, with the values it was
    filled from, so two versions can be compared field by field (TF20, TF26)."""

    id: str = Field(default_factory=_id)
    project_id: str
    number: int
    #: "Draft 1" until the user names it.
    name: str
    #: data/projects/<project id>/versions/v<number>.docx
    path: Path
    sha256: str
    values: dict[str, FieldValue] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_now)
    #: The version this one restored (TF20); None for one generated from the values.
    restored_from: int | None = None
    #: What reading the file back found wrong with it (TF22).
    issues: list[OutputIssue] = Field(default_factory=list)


class ValueTrace(BaseModel):
    """Where one field's value came from (TF23): enough to show the words on their
    page, and to open the file there."""

    key: str
    #: found (a source says so), yours (typed or said by the user), disagree (the
    #: sources say different things), missing.
    origin: Literal["found", "yours", "disagree", "missing"]
    source_name: str | None = None
    page: int | None = None
    quote: str | None = None
    #: The page's text, and where the quote is in it: (start, end), or None when the
    #: quote is not found word for word (then the page is shown without a mark).
    page_text: str = ""
    span: tuple[int, int] | None = None
    #: The project's copy of the source file; None for pasted text.
    file: Path | None = None


class OutputIssue(BaseModel):
    """Something wrong in a generated or exported file, found by reading it back
    (TF22). Shown in the checklist (TF17) as a warning."""

    #: The field it is about; "" for the document as a whole.
    key: str = ""
    #: placeholder_left, required_empty, rows_missing, fonts, page_count, pdf_pages,
    #: pdf_fonts, pdf_value_missing.
    check: str
    message: str


class PreviewPage(BaseModel):
    """One page of a version, drawn as the exported PDF will look (TF21)."""

    number: int
    image: Path
    #: How many places on the page are still empty placeholders, highlighted.
    marked: int = 0


class DocumentPreview(BaseModel):
    project_id: str
    version_number: int
    #: The PDF the pages are drawn from: the same converter as PDF export.
    pdf: Path
    pages: list[PreviewPage]
    #: Fields with no value in this version, whose placeholders are highlighted.
    unfilled: list[str] = Field(default_factory=list)


class FillProject(BaseModel):
    """A document being filled from a template: its sources, values, conversation
    and generated versions.

    Pinned to one template version, so editing the template later cannot change a
    project under the user. `sources` and `values` are empty in a listing and filled
    when one is opened.
    """

    id: str = Field(default_factory=_id)
    name: str
    template_id: str
    template_version: int
    status: ProjectStatus = ProjectStatus.DRAFT
    #: The writing style the user chose: "formal", "neutral", "concise".
    style: str | None = None
    #: What undid the last approval -- field keys, "style", or a removed source --
    #: so the user knows why to approve again (TF11). None while nothing has.
    reopened_by: str | None = None
    #: Projects filled from one set of facts share this (TF31); None on its own.
    workflow_id: str | None = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
    sources: list[ProjectSource] = Field(default_factory=list)
    values: dict[str, FieldValue] = Field(default_factory=dict)
