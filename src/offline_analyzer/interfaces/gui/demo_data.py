"""`gui --demo`: the real services over an in-memory library of the design's content.

No models, no OCR, no database on disk, and nothing from this machine's own library.
Screens get the same classes as the real app -- SearchService, OrganizeService,
ExportService, the SQLite repositories -- running on an in-memory SQLite database
seeded from `demo_content.py`. That is the strongest form of "a screen must not be
able to tell": there is no second implementation for it to notice.

Three things stand in for what needs a model or real files:

* a bag-of-words embedder, so Meaning search runs (it matches shared words, not
  meaning; the real embedder is a 600MB download);
* the health report, which describes the machine the design shows;
* the import, which runs the real JobRunner through stages that take time instead
  of reading files, and reports the design's import run, password-protected file
  included (its password is "demo").
"""

from __future__ import annotations

import atexit
import hashlib
import json
import math
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import unicodedata
import zlib
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from offline_analyzer.config.preferences import MemoryPreferences
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import (
    ExtractionError,
    ProtectedDocumentError,
    UnsupportedFileTypeError,
)
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DocumentStatus,
    DuplicateCandidate,
    Entity,
    EntityRelation,
    EntityState,
    ExtractedPage,
    ExtractionResult,
    FileOutcome,
    FileType,
    HealthCheck,
    HealthReport,
    HealthState,
    ImportRun,
    IngestReport,
    IngestStatus,
    JobStatus,
    Mention,
    OcrWord,
    Summary,
)
from offline_analyzer.core.ports import (
    ChatMessage,
    DocumentRepository,
    ImportRunRepository,
    JobRepository,
)
from offline_analyzer.ingestion.registry import ExtractorRegistry
from offline_analyzer.interfaces.gui import demo_content as content
from offline_analyzer.interfaces.gui.services import AppServices, count_library, remove_from
from offline_analyzer.llm.factory import estimate_tokens
from offline_analyzer.pipeline.events import EventKind, ProgressEvent, ProgressPublisher
from offline_analyzer.pipeline.runner import JobRunner, RunResult
from offline_analyzer.pipeline.stages import build_pipeline
from offline_analyzer.search.keyword import KeywordSearch
from offline_analyzer.search.mentions import MentionIndex
from offline_analyzer.search.retrieval import ChatRetriever
from offline_analyzer.search.semantic import SemanticSearch
from offline_analyzer.services import health_service as names
from offline_analyzer.services.assistant import Assistant
from offline_analyzer.services.chat_attachments import ChatAttachments
from offline_analyzer.services.chat_service import ChatService
from offline_analyzer.services.export_service import ExportService
from offline_analyzer.services.file_delivery import FileDelivery
from offline_analyzer.services.fill_guide import FillGuide
from offline_analyzer.services.house_style import HouseStyles
from offline_analyzer.services.ingest_service import IngestService
from offline_analyzer.services.organize_service import OrganizeService
from offline_analyzer.services.project_service import ProjectService
from offline_analyzer.services.review_service import ReviewService
from offline_analyzer.services.search_service import SearchService
from offline_analyzer.services.template_service import TemplateService
from offline_analyzer.services.user_profile import UserProfileService
from offline_analyzer.services.workflow_service import WorkflowService
from offline_analyzer.storage.exporters import build_exporters
from offline_analyzer.storage.sqlite.chat_project_repository import SqliteChatProjects
from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository
from offline_analyzer.storage.sqlite.database import (
    Database,
    load_vector_extension,
    register_functions,
)
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.profile_repository import SqliteProfileRepository
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteFileMoveRepository,
    SqliteImportRunRepository,
    SqliteJobRepository,
    SqliteSavedSearchRepository,
)
from offline_analyzer.storage.sqlite.template_repository import SqliteTemplateRepository
from offline_analyzer.templates.docx_fields import DocxFieldReader
from offline_analyzer.templates.docx_filler import DocxFiller
from offline_analyzer.templates.pdf_form import ByFileType

DEMO_FOLDER = Path("D:/Shared/Legal/2026 intake")
DEMO_PASSWORD = "demo"
#: Confidence the demo gives a word the OCR read cleanly, and one it doubted.
_SURE, _UNSURE = 0.93, 0.41


# --- storage ----------------------------------------------------------------


class _Fetched:
    """A statement's result, read in full while the connection was held.

    Rows are fetched under the lock, not after it: another thread's commit or
    rollback on the shared connection resets a statement still being stepped, and a
    half-read cursor then answers None."""

    def __init__(self, cursor: sqlite3.Cursor) -> None:
        self.description = cursor.description
        self.rowcount = cursor.rowcount
        self.lastrowid = cursor.lastrowid
        self._rows = cursor.fetchall() if cursor.description else []

    def fetchone(self) -> object:
        return self._rows.pop(0) if self._rows else None

    def fetchall(self) -> list[object]:
        rows, self._rows = self._rows, []
        return rows

    def __iter__(self) -> Iterator[object]:
        return iter(self.fetchall())


class _Serialized:
    """A connection shared by threads, one transaction at a time.

    `with connection:` commits on success and rolls back on an exception -- on the
    connection, not the thread. Shared naively, one thread's failed read would roll
    back another thread's correction mid-write. Holding a re-entrant lock for each
    transaction (and each lone statement, read to the end) keeps every thread's work
    its own.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._lock = threading.RLock()

    def __enter__(self) -> _Serialized:
        self._lock.acquire()
        self._connection.__enter__()
        return self

    def __exit__(self, *exc: object) -> bool:
        try:
            return bool(self._connection.__exit__(*exc))  # type: ignore[arg-type]
        finally:
            self._lock.release()

    def execute(self, *args: object) -> _Fetched:
        with self._lock:
            return _Fetched(self._connection.execute(*args))  # type: ignore[arg-type]

    def executemany(self, *args: object) -> _Fetched:
        with self._lock:
            return _Fetched(self._connection.executemany(*args))  # type: ignore[arg-type]

    def executescript(self, script: str) -> sqlite3.Cursor:
        with self._lock:
            return self._connection.executescript(script)

    def __getattr__(self, name: str) -> object:
        return getattr(self._connection, name)


class MemoryDatabase(Database):
    """One in-memory SQLite database for every thread.

    `Database` gives each thread its own connection to a file; an in-memory database
    would then be a different empty database per thread. So there is one connection,
    serialized per transaction (see `_Serialized`). Python's sqlite3 is built
    serialized (threadsafety 3), so sharing it is safe at the C level too.
    """

    def __init__(self) -> None:
        super().__init__(Path(":memory:"))
        shared = sqlite3.connect(":memory:", check_same_thread=False)
        shared.row_factory = sqlite3.Row
        shared.execute("PRAGMA foreign_keys=ON")
        register_functions(shared)
        load_vector_extension(shared)
        self._raw = shared
        self._shared = _Serialized(shared)

    @property
    def connection(self) -> sqlite3.Connection:
        return cast(sqlite3.Connection, self._shared)

    def close(self) -> None:
        self._raw.close()


class WordEmbedder:
    """Stands in for the embedding model: texts sharing words are close. Enough for
    Meaning search to return results in the demo; it does not understand meaning."""

    def __init__(self, dimensions: int = 1024) -> None:
        self.dimensions = dimensions

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in re.findall(r"\w+", text.lower()):
            vector[zlib.crc32(word.encode("utf-8")) % self.dimensions] += 1.0
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            vector[0] = 1.0
            return vector
        return [value / norm for value in vector]


# --- seeding ----------------------------------------------------------------


def _clean(text: str) -> str:
    """Drop the design's highlight and doubt markers."""
    return re.sub(r"[«»\[\]]", "", text)


def _doubted(text: str) -> set[str]:
    return set(re.findall(r"\[([^\]]+)\]", text))


def _id(key: str) -> str:
    return f"demo-{key}"


def _chunk_id(key: str) -> str:
    return f"demo-{key}-chunk"


def _placed(path: str, sandbox: Path, title: str) -> Path:
    """The document's file, made real inside the demo's sandbox: the same folders
    under it, and a few bytes of its own, so Organize copies and moves real files --
    and never anything outside the sandbox."""
    placed = sandbox.joinpath(*Path(path).parts[1:])
    placed.parent.mkdir(parents=True, exist_ok=True)
    placed.write_text(title, encoding="utf-8")
    return placed


def _document(
    key: str,
    title: str,
    path: Path,
    file_type: FileType,
    *,
    modified: datetime,
    language: str,
    category: str,
) -> Document:
    return Document(
        id=_id(key),
        path=path,
        sha256=hashlib.sha256(key.encode("utf-8")).hexdigest(),
        file_type=file_type,
        size_bytes=len(title) * 1024,
        modified_at=modified,
        title=title,
        language=language,
        category=category,
        status=DocumentStatus.ENTITIES_EXTRACTED,
    )


def _bare(word: str) -> str:
    """A token without the punctuation the reader leaves on it: `[word].` is `word`."""
    return "".join(char for char in word if unicodedata.category(char)[0] != "P")


def _page(number: int, text: str, ocr: float | None, doubted: set[str]) -> ExtractedPage:
    if ocr is None:
        return ExtractedPage(number=number, text=text)
    words = [
        OcrWord(text=word, confidence=_UNSURE if _bare(word) in doubted else _SURE)
        for word in text.split()
    ]
    return ExtractedPage(
        number=number, text=text, ocr_used=True, ocr_confidence=ocr, ocr_words=words
    )


def _seed_documents(
    documents: SqliteDocumentRepository, semantic: SemanticSearch | None, sandbox: Path
) -> None:
    chunks: list[Chunk] = []
    for item in content.DOCUMENTS:
        raw = "\n\n".join(item.blocks)
        text = _clean(raw)
        pages = [
            _page(
                number,
                text if number == item.page else f"{item.title} — {number}",
                item.ocr,
                _doubted(raw) if number == item.page else set(),
            )
            for number in range(1, item.pages + 1)
        ]
        chunk = Chunk(
            id=_chunk_id(item.key),
            document_id=_id(item.key),
            index=0,
            text=text,
            page_start=item.page,
            page_end=item.page,
            token_count=len(text.split()),
        )
        documents.save_document(
            _document(
                item.key,
                item.title,
                _placed(item.path, sandbox, item.title),
                item.file_type,
                modified=item.modified,
                language=item.language,
                category=item.category,
            ),
            pages=pages,
            chunks=[chunk],
            summary=Summary(
                document_id=_id(item.key),
                short=item.short,
                detailed=item.short + " " + " ".join(f"{p}." for p in item.key_points),
                key_points=list(item.key_points),
                keywords=list(item.keywords),
                model="demo",
                confidence=item.confidence,
                needs_review=item.needs_review,
            ),
        )
        chunks.append(chunk)

    # A source's chunk sits on the page its timeline entries cite.
    cited = {
        event.source: event.page
        for entity in (*content.ENTITIES, content.DUPLICATE)
        for event in entity.events
    }
    for source in content.SOURCES:
        page = cited.get(source.key, 1)
        chunk = Chunk(
            id=_chunk_id(source.key),
            document_id=_id(source.key),
            index=0,
            text=source.text,
            page_start=page,
            page_end=page,
            token_count=len(source.text.split()),
        )
        documents.save_document(
            _document(
                source.key,
                source.title,
                _placed(source.path, sandbox, source.title),
                source.file_type,
                modified=source.modified,
                language=source.language,
                category=source.category,
            ),
            pages=[
                ExtractedPage(number=n, text=source.text if n == page else source.title)
                for n in range(1, page + 1)
            ],
            chunks=[chunk],
        )
        chunks.append(chunk)

    if semantic is not None:
        semantic.add(chunks, semantic.embed_documents([chunk.text for chunk in chunks]))


def _page_of(key: str) -> int:
    return next((item.page for item in content.DOCUMENTS if item.key == key), 1)


def _seed_entities(store: SqliteEntityRepository) -> None:
    ids: dict[str, str] = {}
    everyone = (*content.ENTITIES, content.DUPLICATE)
    for entity in everyone:
        stored = store.upsert_entity(
            Entity(
                entity_type=entity.kind,
                canonical_name=entity.name,
                aliases=list(entity.aliases),
            )
        )
        ids[entity.key] = stored.id

    for entity in everyone:
        cited = [event.source for event in entity.events]
        where = list(dict.fromkeys([*entity.mentioned_in, *cited]))
        store.record_mentions(
            [
                Mention(
                    text=entity.name,
                    entity_type=entity.kind,
                    document_id=_id(key),
                    chunk_id=_chunk_id(key),
                    page=_page_of(key),
                )
                for key in where
            ],
            [ids[entity.key]] * len(where),
        )
        for event in entity.events:
            store.record_state(
                EntityState(
                    entity_id=ids[entity.key],
                    attributes={"summary": event.what},
                    valid_from=event.date,
                    source_document_id=_id(event.source),
                    source_chunk_id=_chunk_id(event.source),
                )
            )
        for other, how in entity.related:
            store.record_relation(
                EntityRelation(
                    source_entity_id=ids[entity.key],
                    target_entity_id=ids[other],
                    relation_type=how,
                    source_document_id=_id(where[0]),
                )
            )

    store.record_duplicates(
        [
            DuplicateCandidate(
                entity_id=ids[content.DUPLICATE_OF],
                other_id=ids[content.DUPLICATE.key],
                score=0.86,
                reason=content.DUPLICATE_REASON,
            )
        ]
    )


# --- the import -------------------------------------------------------------

#: The design's import run: (file name, what happens to it, pages, OCR confidence).
IMPORT_RUN: list[tuple[str, str, int, float | None]] = [
    ("Master Services Agreement — Redline v4.pdf", "ok", 61, None),
    ("عقد إيجار المستودع الرئيسي — المراجعة الثانية.pdf", "ok", 14, None),
    ("تقرير التدقيق الداخلي ٢٠٢٥ (نسخة ممسوحة).pdf", "ok", 96, 0.84),
    ("Board pack — restricted.pdf", "protected", 12, None),
    ("Procurement Policy Update — Q3 briefing.pptx", "ok", 19, None),
    ("خطاب تفويض بالتوقيع (صورة ممسوحة).jpg", "ok", 1, 0.61),
    ("Insurance Renewal Schedule 2026.pdf", "ok", 23, None),
    ("Insurance Renewal Schedule 2026 (copy).pdf", "duplicate", 0, None),
    ("vendor-list.accdb", "unsupported", 0, None),
    ("scan_0041.pdf", "damaged", 0, None),
]
# In the real service's words (IngestService, scanner.survey).
_SKIPPED = {
    "duplicate": "already imported as Insurance Renewal Schedule 2026.pdf",
    "unsupported": "unsupported file type (.accdb)",
}
_TYPES = {
    ".pdf": FileType.PDF,
    ".docx": FileType.DOCX,
    ".pptx": FileType.PPTX,
    ".jpg": FileType.IMAGE,
}


class _MemoryJobs:
    """The jobs table for the demo import: only what the runner calls."""

    def __init__(self) -> None:
        self._done: dict[str, set[str]] = {}
        self._lock = threading.Lock()

    def mark(self, document_id: str, stage: str, status: JobStatus, **_: object) -> None:
        if status is JobStatus.DONE:
            with self._lock:
                self._done.setdefault(document_id, set()).add(stage)

    def completed_stages(self, document_id: str) -> set[str]:
        with self._lock:
            return set(self._done.get(document_id, set()))

    def reset_running(self) -> int:
        return 0

    def clear(self) -> None:
        with self._lock:
            self._done.clear()


class _Discard:
    """Where the demo import's documents go: nowhere, so the library stays as seeded."""

    def upsert(self, document: Document) -> Document:
        return document


def _fate(path: Path) -> tuple[str, str, int, float | None]:
    return next(row for row in IMPORT_RUN if row[0] == path.name)


class DemoImporter:
    """The design's import run through the real JobRunner. Files take a moment each,
    across two workers, so there is time to open Activity and press Cancel."""

    def __init__(
        self, seconds_per_stage: float = 0.6, runs: ImportRunRepository | None = None
    ) -> None:
        self._pause = seconds_per_stage
        self._runs = runs
        self._password: str | None = None
        self._jobs = _MemoryJobs()
        self._runner = JobRunner(
            stages=build_pipeline(extract=self._extract, chunk=self._wait, index=self._wait),
            # Only upsert, mark, completed_stages and reset_running are ever called.
            jobs=cast(JobRepository, self._jobs),
            documents=cast(DocumentRepository, _Discard()),
            publisher=ProgressPublisher(),
            workers=2,
            max_attempts=1,
        )

    @property
    def events(self) -> ProgressPublisher:
        return self._runner.events

    def cancel(self) -> None:
        self._runner.cancel()

    def ingest(
        self,
        folder: Path,
        *,
        password: str | None = None,
        subfolders: bool = True,
        on_file: Callable[[FileOutcome], None] | None = None,
    ) -> IngestReport:
        names = [name for name, _, _, _ in IMPORT_RUN]
        report = self._run(folder, names, password=password, on_file=on_file)
        if self._runs is not None:
            self._runs.record(ImportRun.of(str(folder), report))
        return report

    def ingest_files(
        self,
        paths: Iterable[Path],
        *,
        password: str | None = None,
        on_file: Callable[[FileOutcome], None] | None = None,
    ) -> IngestReport:
        chosen = {path.name for path in paths}
        names = [name for name, _, _, _ in IMPORT_RUN if name in chosen]
        report = self._run(DEMO_FOLDER, names, password=password, on_file=on_file)
        if self._runs is not None:
            self._runs.record(ImportRun.of(f"{len(names)} files picked", report))
        return report

    def _run(
        self,
        folder: Path,
        names: list[str],
        *,
        password: str | None,
        on_file: Callable[[FileOutcome], None] | None,
    ) -> IngestReport:
        tell = on_file or (lambda _: None)
        # Every demo run starts fresh; a real one resumes what it had done.
        self._jobs.clear()
        self._password = password
        # As the real scanner does, duplicates and unreadable types never reach the run.
        outcomes = {
            name: FileOutcome(
                path=folder / name, status=IngestStatus.SKIPPED, reason=_SKIPPED[fate]
            )
            for name, fate, _, _ in IMPORT_RUN
            if fate in _SKIPPED and name in names
        }
        queued = [
            _incoming(folder / name)
            for name, fate, _, _ in IMPORT_RUN
            if fate not in _SKIPPED and name in names
        ]
        # As the real service does: the whole folder first, then each file as it goes.
        by_name = {document.path.name: document for document in queued}
        for name in names:
            if name in outcomes:
                tell(outcomes[name])
            else:
                document = by_name[name]
                tell(
                    FileOutcome(
                        path=document.path, status=IngestStatus.QUEUED, document_id=document.id
                    )
                )
        unsubscribe = self._runner.events.subscribe(self._follow(queued, tell))
        try:
            result = self._runner.run(queued)
        finally:
            unsubscribe()
        for document in queued:
            outcome = _outcome(document, result, unlocked=password == DEMO_PASSWORD)
            outcomes[document.path.name] = outcome
            if outcome.status is IngestStatus.CANCELLED:
                tell(outcome)
        return IngestReport(outcomes=[outcomes[name] for name in names], cancelled=result.cancelled)

    def retry(self, path: Path, *, password: str | None = None) -> FileOutcome:
        time.sleep(self._pause)
        _, fate, pages, ocr = _fate(path)
        if fate == "damaged":
            return FileOutcome(
                path=path,
                status=IngestStatus.FAILED,
                reason="ExtractionError: The file is damaged and cannot be opened",
            )
        if fate == "protected" and password != DEMO_PASSWORD:
            return FileOutcome(
                path=path,
                status=IngestStatus.NEEDS_PASSWORD,
                reason="That password did not open it. The demo's password is “demo”."
                if password
                else "password required",
            )
        return FileOutcome(
            path=path,
            status=IngestStatus.PROCESSED,
            pages=pages,
            ocr_pages=pages if ocr is not None else 0,
            ocr_confidence=ocr,
            language="en",
            chunks=max(1, pages // 2),
        )

    def _follow(
        self, queued: list[Document], tell: Callable[[FileOutcome], None]
    ) -> Callable[[ProgressEvent], None]:
        by_id = {document.id: document for document in queued}
        started: set[str] = set()

        def on_event(event: ProgressEvent) -> None:
            document = by_id.get(event.document_id or "")
            if document is None:
                return
            if event.kind is EventKind.STAGE_STARTED and document.id not in started:
                started.add(document.id)
                tell(
                    FileOutcome(
                        path=document.path,
                        status=IngestStatus.IMPORTING,
                        document_id=document.id,
                    )
                )
            elif event.kind in (EventKind.DOCUMENT_COMPLETED, EventKind.DOCUMENT_FAILED):
                failed = event.kind is EventKind.DOCUMENT_FAILED
                unlocked = self._password == DEMO_PASSWORD
                tell(_settled(document, failed=failed, unlocked=unlocked))

        return on_event

    def _extract(self, document: Document) -> None:
        self._wait(document)
        _, fate, _, _ = _fate(document.path)
        if fate == "protected" and self._password != DEMO_PASSWORD:
            raise ProtectedDocumentError(f"{document.path.name} is protected by a password")
        if fate == "damaged":
            raise ExtractionError("The file is damaged and cannot be opened")

    def _wait(self, document: Document) -> None:
        time.sleep(self._pause)


def _outcome(document: Document, result: RunResult, *, unlocked: bool) -> FileOutcome:
    if document.id in result.failed:
        return _settled(document, failed=True, unlocked=unlocked)
    if document.id not in result.completed:
        return FileOutcome(
            path=document.path,
            status=IngestStatus.CANCELLED,
            reason="cancelled before this file was reached",
        )
    return _settled(document, failed=False, unlocked=unlocked)


def _settled(document: Document, *, failed: bool, unlocked: bool) -> FileOutcome:
    """How a file the run reached ended, in the real service's terms."""
    _, fate, pages, ocr = _fate(document.path)
    if failed:
        if fate == "protected" and not unlocked:
            return FileOutcome(
                path=document.path,
                status=IngestStatus.NEEDS_PASSWORD,
                reason="password required",
            )
        return FileOutcome(
            path=document.path,
            status=IngestStatus.FAILED,
            reason="ExtractionError: The file is damaged and cannot be opened",
        )
    return FileOutcome(
        path=document.path,
        status=IngestStatus.PROCESSED,
        document_id=document.id,
        pages=pages,
        ocr_pages=pages if ocr is not None else 0,
        ocr_confidence=ocr,
        language="ar" if re.search(r"[\u0600-\u06ff]", document.path.name) else "en",
        chunks=max(1, pages // 2),
    )


def _incoming(path: Path) -> Document:
    return Document(
        path=path,
        sha256=hashlib.sha256(str(path).encode("utf-8")).hexdigest(),
        file_type=_TYPES.get(path.suffix.lower(), FileType.UNKNOWN),
        size_bytes=1,
        modified_at=datetime(2026, 9, 1, tzinfo=UTC),
    )


# --- health -----------------------------------------------------------------

_CHECKS = [
    HealthCheck(
        name=names.SUMMARY_MODEL,
        state=HealthState.WORKING,
        detail="C:\\OfflineAnalyzer\\models\\qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf",
    ),
    HealthCheck(
        name=names.EMBEDDING_MODEL,
        state=HealthState.WORKING,
        detail="C:\\OfflineAnalyzer\\models\\qwen3-embedding-0.6b-q8_0.gguf",
    ),
    # What the real check reports when the model that reads scans is missing: the
    # design's Arabic-scan warning in this app's actual terms. OCR here is one
    # multilingual Ollama model, not a per-language pack, so there is no pack to copy.
    HealthCheck(
        name=names.OCR_MODEL,
        state=HealthState.WARNING,
        detail="qwen2.5vl:7b is not installed in Ollama at http://127.0.0.1:11434; "
        "scanned pages will import as empty text",
        fix="Run `ollama pull qwen2.5vl:7b`, then select Check again.",
    ),
    # Working, deliberately: the demo tells one story, that OCR is the single thing
    # needing attention. A second warning here would make the screen, the rail badge
    # and the Overview all say two, for a problem the demo is not about.
    HealthCheck(
        name=names.CHAT,
        state=HealthState.WORKING,
        detail="qwen2.5:7b-instruct via http://127.0.0.1:11434, answering by meaning",
    ),
    HealthCheck(
        name=names.GRAPH, state=HealthState.WORKING, detail="reachable at bolt://localhost:7687"
    ),
    HealthCheck(
        name=names.DATA_FOLDER,
        state=HealthState.WORKING,
        detail="C:\\OfflineAnalyzer\\data (212.4 GB free)",
    ),
    HealthCheck(
        name=names.NETWORK,
        state=HealthState.WORKING,
        detail="no network used; every endpoint is on this machine",
    ),
]


class DemoHealth:
    def check_all(self) -> HealthReport:
        return HealthReport(checks=list(_CHECKS))

    def check(self, name: str) -> HealthCheck:
        # A little wait, so Check again visibly does something.
        time.sleep(0.3)
        return next(check for check in _CHECKS if check.name == name)


# --- assembly -----------------------------------------------------------------


#: The demo's templates: (file name, category, archived, paragraphs). Placeholders as
#: people write them, so the Templates screen has real fields to show.
CV = ["{{full_name}}", "{{email}} | {{phone}} | {{city}}", "Profile", "{{profile_summary}}"]
COVER_LETTER = ["{{sender_name}}", "Dear {{recipient_name}},", "{{letter_body}}"]
ARABIC_CV = ["الاسم الكامل: [الاسم الكامل]", "المدينة: [المدينة]", "البريد الإلكتروني: {{email}}"]
PROPOSAL = ["Proposal for {{client_name}}", "Timeline: ____________"]
INTERNSHIP = ["Student: {{student_name}}", "Company: {{company_name}}", "[Introduce the company.]"]
DEMO_TEMPLATES = (
    ("CV", "CV", False, CV),
    ("Cover letter", "Cover letter", False, COVER_LETTER),
    ("السيرة الذاتية", "CV", False, ARABIC_CV),
    ("Business proposal (2025)", "Proposal", True, PROPOSAL),
)


def _template_file(folder: Path, name: str, paragraphs: list[str]) -> Path:
    """A small DOCX with these paragraphs, made with python-docx."""
    from docx import Document

    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    path = folder / "Templates to add" / f"{name}.docx"
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))
    return path


def _seed_templates(templates: TemplateService, projects: ProjectService, sandbox: Path) -> None:
    """A few templates, one archived and one in Arabic, and a document started from the
    CV so "Last used" has a date. Without python-docx the library starts empty."""
    try:
        files = [(_template_file(sandbox, n, p), n, c, a) for n, c, a, p in DEMO_TEMPLATES]
    except ImportError:
        return
    for path, name, category, archived in files:
        template = templates.add(path, name=name, category=category).template
        if archived:
            templates.archive(template.id)
        if name == "CV":
            projects.start(template.id, name="My CV")


def _read_text(path: Path) -> ExtractionResult:
    """The demo's reader for a chat's attached files: plain text only."""
    if path.suffix.lower() not in (".txt", ".md"):
        raise UnsupportedFileTypeError(path.suffix)
    return ExtractionResult(pages=[ExtractedPage(number=1, text=path.read_text(encoding="utf-8"))])


def _no_sources(path: Path) -> ExtractionResult:
    """The demo reads no project sources: it has no extractors to read them with."""
    raise UnsupportedFileTypeError(f"The demo does not read {path.name}")


def _sandbox() -> Path:
    """A folder of the demo's own for its files, removed when the app exits."""
    folder = Path(tempfile.mkdtemp(prefix="offline-analyzer-demo-"))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    return folder


class DemoChatModel:
    """The Ask screen's model in the demo: no weights, but a real stream.

    Answers with the first line of the best passage it was given, cited, a word at a
    time; with the not-found sentence when it was given nothing. The follow-up
    rewrite gets the message back as it was asked. Everything around it -- retrieval,
    citations, the screen -- is the real thing.
    """

    name = "demo"

    def __init__(self, *, seconds_per_word: float) -> None:
        self._pause = seconds_per_word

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
        turn = messages[-1]["content"]
        if json_schema is not None:
            asked = re.search(r"^Latest message: (.*)$", turn, re.MULTILINE)
            return json.dumps({"question": asked.group(1).strip() if asked else ""})
        library = re.search(r"<library>\n(.*?)\n</library>", turn, re.DOTALL)
        # The tag has more attributes since (category, language, who): the title ends
        # at its own closing quote.
        passage = re.search(r'^<passage n="(\d+)" doc="([^"]+)"[^>]*>\n(.+)$', turn, re.MULTILINE)
        refusal = re.search(r"nothing else: (.+)$", turn, re.MULTILINE)
        if library is not None:
            # A question about the library itself. The demo has no model to decide
            # what was asked, so it names the documents, which is the commonest of
            # them; the real model answers the question it was given.
            rows = library.group(1).splitlines()
            titles = [row.removeprefix("- ").split("|")[0].strip() for row in rows[1:]]
            reply = f"{rows[0]} {', '.join(titles)}."
        elif passage is not None:
            number, title, line = passage.groups()
            reply = f"{title} says: {line.strip()} [{number}]"
        else:
            reply = refusal.group(1).strip() if refusal else "No passage was given."
        for piece in re.findall(r"\s*\S+", reply):
            if on_token is not None:
                time.sleep(self._pause)
                on_token(piece)
        return reply

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        return self.chat([{"role": "user", "content": prompt}], json_schema=json_schema)

    def count_tokens(self, text: str) -> int:
        return estimate_tokens(text)


def demo_services(*, seconds_per_stage: float = 0.6) -> AppServices:
    database = MemoryDatabase()
    database.migrate()
    documents = SqliteDocumentRepository(database)
    semantic = SemanticSearch(database, WordEmbedder()) if database.has_vectors else None
    sandbox = _sandbox()
    _seed_documents(documents, semantic, sandbox)
    entities = SqliteEntityRepository(database)
    import_runs = SqliteImportRunRepository(database)
    # The design's import run, as the Overview's "last import" card shows it.
    import_runs.record(
        ImportRun(
            source=str(DEMO_FOLDER),
            finished_at=datetime(2026, 9, 14, 9, 30, tzinfo=UTC),
            files=10,
            imported=6,
            skipped=2,
            needs_password=1,
            failed=1,
        )
    )
    _seed_entities(entities)
    settings = Settings()
    # The house style works in the demo as in the app, kept in the sandbox.
    house_style = HouseStyles(lambda: sandbox)
    templates = TemplateService(
        SqliteTemplateRepository(database),
        lambda: sandbox,
        ByFileType(DocxFieldReader(), DocxFiller()),  # fills too: Extract as a template
        styler=house_style.apply,
    )
    projects = ProjectService(
        SqliteProjectRepository(database),
        templates,
        _no_sources,
        lambda: sandbox,
        filler=DocxFiller(),
        styler=house_style.apply,
    )
    _seed_templates(templates, projects, sandbox)
    # The real corrector: a fix re-chunks and re-indexes the in-memory library, so
    # search finds the corrected word, as it would on a real one.
    corrector = IngestService(
        settings=settings,
        registry=ExtractorRegistry(),
        documents=documents,
        jobs=SqliteJobRepository(database),
        count_tokens=estimate_tokens,
        vectors=semantic,
    )

    profile = UserProfileService(SqliteProfileRepository(database), projects)
    return AppServices(
        chat_files=sandbox / "chat_files",
        health=DemoHealth(),
        importer=DemoImporter(seconds_per_stage=seconds_per_stage, runs=import_runs),
        documents=documents,
        search=SearchService(
            documents=documents,
            keyword=KeywordSearch(database, documents),
            semantic=semantic,
            saved=SqliteSavedSearchRepository(database),
        ),
        organize=OrganizeService(
            documents=documents,
            moves=SqliteFileMoveRepository(database),
            # Inside the sandbox, beside the documents: Apply and Undo move real
            # files, and none of them are the person's own.
            base=sandbox / "Organized",
        ),
        export=ExportService(
            documents=documents,
            exporters=build_exporters(),
            out_dir=sandbox / "Exports",
        ),
        entities=entities,
        import_runs=import_runs,
        review=ReviewService(
            documents, reindex=corrector.reindex, threshold=settings.ocr.min_confidence
        ),
        count_library=count_library(documents),
        choose_folder=lambda _parent: DEMO_FOLDER,
        # Exports stay in the sandbox too.
        choose_destination=lambda _parent: sandbox / "Exports",
        # Three of the run's files, picked by hand: two that import, one behind a password.
        choose_files=lambda _parent: [
            DEMO_FOLDER / "Master Services Agreement — Redline v4.pdf",
            DEMO_FOLDER / "Board pack — restricted.pdf",
            DEMO_FOLDER / "خطاب تفويض بالتوقيع (صورة ممسوحة).jpg",
        ],
        workspace="Demo workspace",
        user="Demo reviewer",
        demo=True,
        preferences=MemoryPreferences(),
        remove_document=remove_from(documents, semantic),
        chat=ChatService(
            retriever=ChatRetriever(
                documents=documents,
                keyword=KeywordSearch(database, documents),
                semantic=semantic,
                count_tokens=estimate_tokens,
                max_chunks=settings.chat.top_k,
                # The demo's word-hashing embedder scores on its own scale; the floor
                # is set for the Qwen3 embedding and would turn every passage away.
                min_similarity=0.0,
                mentions=MentionIndex(database),
            ),
            model=DemoChatModel(seconds_per_word=seconds_per_stage / 20),
            budget_tokens=settings.chat.context_tokens,
        ),
        # The real repository on the in-memory database: saving and reopening a chat
        # works in the demo exactly as it does in the app, and is forgotten with it.
        chats=SqliteChatRepository(database),
        chat_projects=SqliteChatProjects(database),
        # Attaching works in the demo too, for plain text files.
        chat_attachments=ChatAttachments(_read_text, SqliteChatRepository(database)),
        # The chat does things in the demo too: commands are read by rule, no model.
        assistant=Assistant(
            None,
            templates=lambda: [
                (t.id, t.name, t.category)
                for t in templates.list_templates()
                if t.fillable and not t.archived
            ],
            documents=lambda: [(d.id, d.title or d.path.name) for d in documents.list_all()],
            categories=lambda: sorted({d.category for d in documents.list_all() if d.category}),
            projects=lambda: [(p.id, p.name) for p in projects.list_projects()],
        ),
        templates=templates,
        projects=projects,
        user_profile=profile,
        house_style=house_style,
        delivery=FileDelivery(documents, projects, None, house_styler=house_style.put_on),
        fill_guide=FillGuide(projects, SqliteProjectRepository(database), profile),
        workflows=WorkflowService(projects, SqliteProjectRepository(database)),
        # A new CV template, made in the sandbox: adding it works as in the app.
        choose_templates=lambda _parent: [_template_file(sandbox, "Internship report", INTERNSHIP)],
    )
