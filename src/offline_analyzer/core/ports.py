"""Interfaces (ports) the application layer depends on.

Adapters in ingestion/, llm/, search/, storage/ and nlp/ implement these.
Services receive them through the composition root in `bootstrap.py`, so any
backend can be swapped (or faked in tests) without touching business logic.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol, TypedDict, runtime_checkable

from offline_analyzer.core.models import (
    ChatAttachment,
    ChatSession,
    ChatTrace,
    ChatTurn,
    Chunk,
    ConnectedEntity,
    Document,
    DocumentEntity,
    DocumentRewrite,
    DuplicateCandidate,
    DuplicateVerdict,
    Entity,
    EntityPicture,
    EntityRelation,
    EntityState,
    ExportFormat,
    ExportRow,
    ExtractedPage,
    ExtractionResult,
    FieldContent,
    FieldValue,
    FileMove,
    FileType,
    FillProject,
    FillReport,
    ImportRun,
    JobRecord,
    JobStatus,
    Mention,
    MergeReceipt,
    OcrResult,
    OcrWord,
    OutputIssue,
    PreviewPage,
    ProfileEntry,
    ProjectExport,
    ProjectMessage,
    ProjectSource,
    ProjectSuggestion,
    ProjectVersion,
    RecordedAnswer,
    SavedSearch,
    SearchHit,
    Summary,
    Template,
    TemplateField,
    TemplateProfile,
    TemplateVersion,
)


@runtime_checkable
class TextExtractor(Protocol):
    file_types: frozenset[FileType]

    def extract(self, path: Path) -> ExtractionResult: ...


class OcrEngine(Protocol):
    def image_to_text(self, image: bytes) -> OcrResult:
        """Read the text out of one image, with per-word confidence where the
        engine can report it."""
        ...


class ChatMessage(TypedDict):
    """One turn of a conversation, in the role/content shape both backends take as is."""

    role: Literal["system", "user", "assistant"]
    content: str


class LanguageModel(Protocol):
    name: str

    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
        on_token: Callable[[str], None] | None = None,
        think: bool | None = None,
    ) -> str:
        """Reply to the last message in light of the ones before it.

        With `on_token` the reply is streamed: each piece goes to it as the model
        produces it, and the whole text is still returned at the end. It runs on the
        calling thread, between two pieces of generation, so it should be quick.

        `think` asks a model that can reason to do so before it answers, overriding
        the configured default for this one call. It belongs per call rather than in
        the config because it buys correctness with latency, and only some questions
        need it. A backend with no reasoning mode ignores it.
        """
        ...

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        """One prompt, one whole reply: `chat` with a single user turn."""
        ...

    def count_tokens(self, text: str) -> int: ...


class Embedder(Protocol):
    dimensions: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class DocumentRepository(Protocol):
    def save_document(
        self,
        document: Document,
        *,
        pages: Sequence[ExtractedPage] | None = None,
        chunks: Sequence[Chunk] | None = None,
        summary: Summary | None = None,
    ) -> Document:
        """Write a document and its derived content in one transaction."""
        ...

    def upsert(self, document: Document) -> Document: ...
    def get(self, document_id: str) -> Document | None: ...
    def get_by_hash(self, sha256: str) -> Document | None: ...
    def delete(self, document_id: str) -> bool:
        """Take a document and everything derived from it out of the library, leaving
        the file on disk. Returns whether there was such a document."""
        ...

    def list_documents(self, *, status: str | None = None, limit: int = 100) -> list[Document]: ...
    def list_all(self) -> list[Document]:
        """Every document, ordered by path. No limit: the organizer must see them all."""
        ...

    def save_pages(self, document_id: str, pages: Sequence[ExtractedPage]) -> None: ...
    def get_pages(self, document_id: str) -> list[ExtractedPage]: ...
    def get_page(self, document_id: str, number: int) -> ExtractedPage | None: ...

    def correct_page(
        self,
        document_id: str,
        number: int,
        text: str,
        *,
        corrected_by: str,
        ocr_words: Sequence[OcrWord] | None = None,
    ) -> ExtractedPage:
        """Replace a page's text, keeping the version before it in `original_text`.

        Written on the first change after a save only (or ever, if never saved), so
        changing twice still undoes back to the save rather than to the first change.
        `ocr_words` replaces the per-word confidences; without it they are cleared.
        """
        ...

    def restore_page(self, document_id: str, number: int) -> ExtractedPage | None:
        """Undo the changes since the last save. None when there are none."""
        ...

    def save_changes(self, document_id: str, *, saved_by: str) -> int:
        """Make the changes to a document's pages permanent: a checkpoint Undo goes
        back to and not past. The number of pages that had changes."""
        ...

    def corrected_pages(self, document_id: str) -> list[ExtractedPage]:
        """The pages somebody has edited, for the badge on a document."""
        ...

    def mark_reviewed(self, document_id: str) -> None:
        """A person has checked this document: it no longer needs review."""
        ...

    def touch(self, document_id: str) -> None:
        """A person changed this document just now: its `changed_at`."""
        ...

    def count_pages(self, document_id: str) -> int: ...
    def page_confidence(self, document_id: str, number: int) -> float | None: ...
    def save_chunks(self, document_id: str, chunks: Sequence[Chunk]) -> None: ...
    def get_chunks(self, document_id: str) -> list[Chunk]: ...
    def get_chunk(self, chunk_id: str) -> Chunk | None: ...
    def save_summary(self, summary: Summary) -> None: ...
    def get_summary(self, document_id: str) -> Summary | None: ...


class JobRepository(Protocol):
    """Where the pipeline's progress survives the process that made it."""

    def mark(
        self,
        document_id: str,
        stage: str,
        status: JobStatus,
        *,
        attempts: int = 0,
        error: str | None = None,
    ) -> None: ...

    def completed_stages(self, document_id: str) -> set[str]:
        """Stage names already finished for this document; the runner skips these,
        which is the whole of how a run resumes."""
        ...

    def reset_running(self) -> int:
        """Put rows still marked running back to pending and say how many there were.

        Nothing is running in a process that has just started, so a row claiming
        otherwise is the fingerprint of a run that was killed.
        """
        ...

    def list_jobs(self, document_id: str) -> list[JobRecord]: ...


class FileMoveRepository(Protocol):
    """The organizer's undo log. Rows are never deleted: undoing a move stamps it."""

    def record(self, move: FileMove) -> None:
        """Log a file operation before it happens. Raises if this document is already
        in this run."""
        ...

    def mark_done(self, run_id: str, document_id: str) -> None: ...

    def mark_undone(self, run_id: str, document_id: str, when: datetime) -> None: ...

    def moves_in_run(self, run_id: str) -> list[FileMove]:
        """Every row of one run, in the order they were applied."""
        ...

    def last_applied_run(self) -> str | None:
        """The newest run with at least one row not yet undone or made final, or None."""
        ...

    def finalize(self, when: datetime) -> int:
        """Make every applied run final. The number of files it covers."""
        ...

    def placed_destinations(self) -> dict[str, Path]:
        """Document id -> where a run that is still applied put it."""
        ...


class RewriteRepository(Protocol):
    """Restructured copies of documents, beside the originals (OA-52)."""

    def save(self, rewrite: DocumentRewrite) -> DocumentRewrite: ...

    def list_for(self, document_id: str) -> list[DocumentRewrite]:
        """Every rewrite of one document, newest first. More than one is normal: a
        document can be rewritten again by a different model or at a different level."""
        ...

    def get(self, rewrite_id: str) -> DocumentRewrite | None: ...


class ImportRunRepository(Protocol):
    """Each import as it ended, for "the last import"."""

    def record(self, run: ImportRun) -> None: ...
    def last(self) -> ImportRun | None: ...


class SavedSearchRepository(Protocol):
    """Searches someone kept, by name."""

    def save(self, search: SavedSearch) -> SavedSearch:
        """Store one, or update the one already under that name."""
        ...

    def get(self, name: str) -> SavedSearch | None: ...

    def list_all(self) -> list[SavedSearch]:
        """Newest first, the way the Search screen lists them."""
        ...

    def delete(self, name: str) -> bool:
        """Remove one; False when there was nothing under that name."""
        ...


class ChatRepository(Protocol):
    """Where a conversation lives between runs."""

    def create_session(
        self, title: str | None = None, project_id: str | None = None
    ) -> ChatSession: ...

    def append(self, session_id: str, turn: ChatTurn, trace: ChatTrace | None = None) -> int:
        """Add one message. Moves the session's updated_at, and titles an untitled
        session from its first question, so the list reads like the conversations.

        `trace`, with an answer, is what that answer did -- its route, its passages,
        its calls -- kept beside it for measuring and training (trainplan.md Phase 6).
        Returns the message's row, which a rating is later given against."""
        ...

    def rate(self, message_seq: int, rating: int | None) -> bool:
        """Thumbs up (1), down (-1) or neither (None) on a saved answer. False when
        that answer has no record of what it did to rate."""
        ...

    def signal_counts(self) -> tuple[int, int]:
        """(answers recorded, answers rated), for Settings to say what forgetting
        would forget."""
        ...

    def forget_signals(self) -> int:
        """Forget every answer's trace and rating, keeping the conversations. Returns
        how many answers' were forgotten."""
        ...

    def recorded_answers(self, limit: int = 200) -> list[RecordedAnswer]:
        """The answers recorded, newest first: what Settings → Memory lists."""
        ...

    def forget_signal(self, message_seq: int) -> bool:
        """Forget one answer's trace and rating; whether there was one."""
        ...

    def load(self, session_id: str) -> ChatSession | None:
        """The session with its messages in order, or None when there is no such id."""
        ...

    def list_sessions(self, limit: int = 50, project_id: str | None = None) -> list[ChatSession]:
        """Most recently used first, without their messages."""
        ...

    def rename(self, session_id: str, title: str) -> None: ...
    def delete(self, session_id: str) -> None: ...
    def name_by_model(self, session_id: str, title: str) -> bool: ...
    def set_project(self, session_id: str, project_id: str | None) -> None: ...
    def search_sessions(self, text: str, limit: int = 50) -> list[ChatSession]: ...

    def add_attachment(self, attachment: ChatAttachment) -> ChatAttachment:
        """Keep a file attached to one chat, with its text. Deleted with the chat."""
        ...

    def attachments(self, session_id: str) -> list[ChatAttachment]:
        """A chat's attached files, in the order they were attached."""
        ...

    def attach_to_message(self, attachment_ids: Sequence[str], message_seq: int) -> None:
        """Files waiting over the question box, sent with the message `message_seq`."""
        ...

    def remove_attachment(self, attachment_id: str) -> bool:
        """Take one file off its chat; False when there was no such file."""
        ...


class KeywordIndex(Protocol):
    def index(self, chunks: Iterable[Chunk]) -> None: ...
    def search(self, query: str, top_k: int) -> list[SearchHit]: ...


class VectorIndex(Protocol):
    def add(self, chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]]) -> None: ...
    def search(self, vector: Sequence[float], top_k: int) -> list[SearchHit]: ...


class EntityExtractor(Protocol):
    def extract(self, chunk: Chunk) -> list[Mention]: ...


class ChunkEntities(Protocol):
    """Entity extraction for part of a document: what re-chunking after an OCR
    correction needs, so only the chunks it changed go back through the model."""

    def is_extracted(self, document_id: str) -> bool: ...

    def extract_chunks(self, document: Document, chunks: Sequence[Chunk]) -> object: ...


class EntityRepository(Protocol):
    """Entities in SQLite, which ADR-0002 makes the system of record.

    This is where entities live: the resolver's output, the history, the
    connections and the reversible merge all read and write here.

    The `GraphStore` port below is commented out with the rest of Neo4j. It was the
    derived projection ADR-0002 describes, and nothing depended on it.
    """

    def upsert_entity(self, entity: Entity) -> Entity:
        """Write an entity and its aliases. Matching (entity_type, canonical_name)
        is the same entity, so this is safe to call again for one already stored."""
        ...

    def add_aliases(self, entity_id: str, aliases: Sequence[str]) -> None: ...

    def record_mentions(self, mentions: Sequence[Mention], entity_ids: Sequence[str]) -> None:
        """Write one document's mentions, each against the entity it resolved to."""
        ...

    def clear_document(self, document_id: str) -> None:
        """Forget what a document said, so re-running its stage replaces rather than
        doubles its mentions."""
        ...

    def document_has_mentions(self, document_id: str) -> bool:
        """Whether any of this document's chunks names an entity."""
        ...

    def mark_extracted(self, document_id: str) -> None:
        """Record that the entity stage has run on this document."""
        ...

    def is_extracted(self, document_id: str) -> bool:
        """Whether the entity stage has run on this document since its chunks last
        changed, including when it found nobody."""
        ...

    def set_latin_names(self, names: dict[str, str]) -> None:
        """Keep each record's Latin spelling, by entity id."""
        ...

    def list_entities(self, entity_type: str | None = None) -> list[Entity]:
        """Every entity, with aliases, for the resolver to be seeded from."""
        ...

    def entities_in_document(self, document_id: str) -> list[DocumentEntity]:
        """Who and what one document mentions, most mentioned first."""
        ...

    def entities_in_chunks(self, chunk_ids: Sequence[str]) -> dict[str, list[Entity]]:
        """Who and what each chunk mentions, as the records they belong to now --
        after a merge, the record merged into -- most mentioned first."""
        ...

    def find_entities(self, name: str, entity_type: str | None = None) -> list[Entity]: ...

    def entities_named_in(self, text: str, limit: int = 8) -> list[Entity]:
        """The entities a sentence names, by any of their names, a name said in full
        first. For chat, which has to know who a question is about."""
        ...

    def mention_counts(self, entity_id: str) -> tuple[int, int]:
        """(mentions, distinct documents) for one entity."""
        ...

    def record_duplicates(self, candidates: Sequence[DuplicateCandidate]) -> int:
        """Queue pairs for review, leaving any a person has already answered alone.
        Returns how many were newly queued."""
        ...

    def list_duplicates(
        self, verdict: DuplicateVerdict | None = DuplicateVerdict.PENDING
    ) -> list[DuplicateCandidate]: ...

    def set_duplicate_verdict(self, candidate_id: str, verdict: DuplicateVerdict) -> None: ...

    # --- history, connections and merging (OA-25) ---------------------------

    def record_state(self, state: EntityState) -> None:
        """Append a version, closing the open one and chaining it via supersedes_id."""
        ...

    def record_relation(self, relation: EntityRelation) -> None: ...

    def entity_history(self, entity_id: str) -> list[EntityState]:
        """Every version this entity has had, oldest first."""
        ...

    def entity_picture(self, entity_id: str) -> EntityPicture | None:
        """The dated states with their source document and page, every document that
        mentions it with pages, and who it is connected to and how."""
        ...

    def related_at(self, entity_id: str, when: datetime) -> list[ConnectedEntity]:
        """The connections that held on a given day."""
        ...

    def state_at(self, entity_id: str, when: datetime) -> EntityState | None:
        """What was believed about this entity on a given day."""
        ...

    def merge_entities(self, keep_id: str, merged_id: str) -> MergeReceipt:
        """Fold one entity into another. Reversible; see `unmerge_entities`."""
        ...

    def unmerge_entities(self, merged_id: str) -> MergeReceipt: ...

    def update_entity(
        self, entity_id: str, *, name: str | None = None, entity_type: str | None = None
    ) -> Entity:
        """Rename and/or retype; the old name stays as an alias."""
        ...

    def delete_entity(self, entity_id: str) -> int:
        """Delete, and remember its names as rejected. Returns the mentions removed."""
        ...

    def rejected_names(self) -> set[tuple[str, str]]:
        """(type, folded name) pairs the resolver must not file again."""
        ...

    def current_id(self, entity_id: str) -> str | None:
        """The live entity an id stands for now, following merges; None if unknown."""
        ...


# COMMENTED OUT with the rest of Neo4j (OA-25 runs on SQLite, ADR-0002).
# class GraphStore(Protocol):
#     def ensure_schema(self) -> None: ...
#     def upsert_entity(self, entity: Entity) -> Entity: ...
#     def record_mention(self, entity_id: str, mention: Mention) -> None: ...
#     def record_state(self, state: EntityState) -> None:
#         """Close the current open state (set valid_to) and append the new one."""
#         ...
#
#     def record_relation(self, relation: EntityRelation) -> None: ...
#     def find_entities(self, name: str, entity_type: str | None = None) -> list[Entity]: ...
#     def entity_history(self, entity_id: str) -> list[EntityState]: ...
#
#     def upsert_document(self, document: Document) -> None:
#         """A document node for mentions to point at, so the picture can name it."""
#         ...
#
#     def upsert_chunk(self, chunk: Chunk) -> None:
#         """A chunk node, so `:EVIDENCED_BY` can carry a page to show a person."""
#         ...
#
#     # --- the whole picture (OA-25) ------------------------------------------
#
#     def entity_picture(self, entity_id: str) -> EntityPicture | None:
#         """Everything the Entities screen draws for one name: the dated states
#         oldest first with their source document and page, every document that
#         mentions it with pages, and who it is connected to and how."""
#         ...
#
#     def related_at(self, entity_id: str, when: datetime) -> list[ConnectedEntity]:
#         """The connections that held on a given day, for "how did this stand then"."""
#         ...
#
#     def merge_entities(self, keep_id: str, merged_id: str) -> MergeReceipt:
#         """Fold one entity into another, moving aliases, mentions and states.
#
#         Reversible: the merged node survives, and everything moved is stamped with
#         where it came from, so `unmerge_entities` is a query rather than a restore.
#         """
#         ...
#
#     def unmerge_entities(self, merged_id: str) -> MergeReceipt:
#         """Undo one merge, putting back everything stamped with `merged_id`."""
#         ...


class Exporter(Protocol):
    """One output format. Batch rather than per-document, because three of the four
    formats are a single file covering the whole selection."""

    format: ExportFormat

    def export(self, rows: Sequence[ExportRow], out_dir: Path) -> list[Path]:
        """Write the rows and return the files written, in a stable order."""
        ...

    def preview(self, rows: Sequence[ExportRow], limit: int) -> str:
        """Exactly what `export` would write for the first `limit` rows.

        The screen shows this instead of guessing, so it has to be the real thing:
        both sides render through one function, and the tests read an exported file
        back and compare it to this.
        """
        ...


class TemplateFiller(Protocol):
    """Writes values into a copy of a template (TF12)."""

    def fill(
        self,
        template: Path,
        fields: Sequence[TemplateField],
        values: Mapping[str, FieldContent | None],
        out: Path,
    ) -> FillReport:
        """Write `values` into a new file at `out`. `template` is only ever read."""
        ...


class SuggestionRepository(Protocol):
    """The model's suggestions for each project (TF32)."""

    def suggestions(self, project_id: str) -> list[ProjectSuggestion]: ...

    def get(self, suggestion_id: str) -> ProjectSuggestion | None: ...

    def replace_pending(self, project_id: str, made: Sequence[ProjectSuggestion]) -> None:
        """The project's pending suggestions become `made`; decided ones are kept."""
        ...

    def set_status(self, suggestion_id: str, status: str) -> ProjectSuggestion: ...


class UserProfileRepository(Protocol):
    """The user's saved facts (TF29), one per key."""

    def entries(self) -> list[ProfileEntry]: ...

    def save(self, entry: ProfileEntry) -> ProfileEntry:
        """Add it, or replace the entry with its key."""
        ...

    def delete(self, key: str) -> bool: ...

    def clear(self) -> int:
        """Remove every entry; how many there were."""
        ...


class OutputChecker(Protocol):
    """Reads a generated DOCX or an exported PDF back and says what is wrong (TF22)."""

    def check_docx(
        self,
        template: Path,
        output: Path,
        fields: Sequence[TemplateField],
        values: Mapping[str, FieldContent | None],
        to_pdf: Callable[[Path, Path], None] | None = None,
    ) -> list[OutputIssue]:
        """With `to_pdf` (the export converter), the pages are counted too."""
        ...

    def check_pdf(
        self,
        pdf: Path,
        values: Mapping[str, FieldContent | None],
        labels: Mapping[str, str],
        expected_pages: int | None = None,
    ) -> list[OutputIssue]: ...

    def page_count(self, pdf: Path) -> int: ...

    def text(self, docx: Path) -> str:
        """A DOCX's paragraphs, one per line: what versions are compared by (TF26)."""
        ...


class ChartMaker(Protocol):
    """Draws charts into a generated document from its chart-data tables."""

    def add(
        self,
        document: Path,
        fields: Sequence[TemplateField],
        values: Mapping[str, FieldContent | None],
    ) -> list[str]:
        """Returns the keys of the fields a chart was drawn for."""
        ...


class PageRenderer(Protocol):
    """Draws a PDF's pages as images (TF21), marking where given words are."""

    def render(self, pdf: Path, folder: Path, highlight: Sequence[str]) -> list[PreviewPage]:
        """One PNG per page in `folder`; every place a `highlight` text appears is
        marked on it and counted in the page's `marked`."""
        ...


class DocumentConverter(Protocol):
    """Turns a filled DOCX into a PDF, offline (D3, TF13)."""

    def unavailable(self) -> str | None:
        """Why it cannot convert on this machine, with how to fix it; None when it can."""
        ...

    def to_pdf(self, source: Path, target: Path) -> None:
        """Write `source` as a PDF at `target`. `source` is only read. Raises
        ConversionError, with the reason, when it cannot."""
        ...


class TemplateFieldReader(Protocol):
    """Finds the fields in a template file, by its structure alone (TF7)."""

    def read(self, path: Path) -> list[TemplateField]:
        """Every field, in the order the template shows them, with each place it
        sits. A file it cannot fill returns no fields rather than failing."""
        ...

    def outline(self, path: Path) -> str:
        """The template's words as an outline, for understanding it (TF18)."""
        ...

    def headings(self, path: Path, fields: Sequence[TemplateField]) -> dict[str, str]:
        """The heading each field sits under, by key (TF18)."""
        ...


class TemplateRepository(Protocol):
    """The template library. Files live in data/templates/<id>/; this holds what is
    known about them. There is no delete: a template is archived, never removed, so a
    project started from it can always be reopened."""

    def add(self, template: Template, version: TemplateVersion) -> Template:
        """A new template with its first version."""
        ...

    def add_version(self, version: TemplateVersion) -> TemplateVersion:
        """Another version of an existing template, numbered after the last."""
        ...

    def get(self, template_id: str) -> Template | None:
        """The template with all its versions and their fields, or None."""
        ...

    def version_by_hash(self, sha256: str) -> TemplateVersion | None:
        """The version holding exactly this file, so an upload already in the library
        is recognised instead of stored twice."""
        ...

    def list_templates(
        self, *, category: str | None = None, include_archived: bool = False
    ) -> list[Template]:
        """Most recently changed first, without their versions."""
        ...

    def save(self, template: Template) -> Template:
        """Its name, category and archived flag; moves updated_at."""
        ...

    def save_fields(self, version_id: str, fields: Sequence[TemplateField]) -> None:
        """Replace what is known about a version's fields: found by the reader (TF7),
        or edited in its profile (TF18)."""
        ...

    def save_profile(self, version_id: str, profile: TemplateProfile | None) -> None:
        """A version's profile (TF18), replacing the one it had."""
        ...

    def delete(self, template_id: str) -> bool:
        """The template and its versions. Its projects are deleted first."""
        ...


class ProjectRepository(Protocol):
    """Fill projects and everything they own. Files live in data/projects/<id>/.
    Deleting a project removes its sources, values, messages and versions; the
    template it was started from is never touched."""

    def create(self, project: FillProject) -> FillProject: ...

    def get(self, project_id: str) -> FillProject | None:
        """The project with its sources and values, or None."""
        ...

    def list_projects(
        self, *, template_id: str | None = None, limit: int = 50
    ) -> list[FillProject]:
        """Most recently changed first, without their sources and values."""
        ...

    def save(self, project: FillProject) -> FillProject:
        """Its name, status and style; moves updated_at."""
        ...

    def delete(self, project_id: str) -> bool:
        """False when there is no such project."""
        ...

    def add_source(self, source: ProjectSource) -> ProjectSource: ...

    def remove_source(self, source_id: str) -> bool: ...

    def set_value(self, project_id: str, value: FieldValue) -> None:
        """Write one field's value, replacing what the project held for that key."""
        ...

    def append_message(self, project_id: str, message: ProjectMessage) -> int:
        """Add one turn of the conversation. Returns its row."""
        ...

    def messages(self, project_id: str) -> list[ProjectMessage]:
        """The conversation in order."""
        ...

    def add_version(self, version: ProjectVersion) -> ProjectVersion: ...

    def versions(self, project_id: str) -> list[ProjectVersion]:
        """Oldest first."""
        ...

    def set_issues(self, version_id: str, issues: Sequence[OutputIssue]) -> None:
        """What the output checks found in a version's files (TF22)."""
        ...

    def delete_version(self, version_id: str) -> bool:
        """A generated version's row; its file is the service's to remove."""
        ...

    def rename_version(self, version_id: str, name: str) -> None:
        """A generated version's name, as the user calls it ("Final")."""
        ...

    def add_export(self, export: ProjectExport) -> ProjectExport: ...

    def exports(self, project_id: str) -> list[ProjectExport]:
        """Oldest first."""
        ...
