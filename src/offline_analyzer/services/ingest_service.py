"""scan -> dedupe by hash -> extract (+OCR) -> clean -> chunk -> persist -> index.

The stages run through `JobRunner`, so an import over a large folder is resumable,
cancellable and survives a file it cannot read. What this service adds on top is the
part a person sees: which files were skipped and why, how many pages came back, what
language they were in, and which ones are sitting behind a password.

Each file's outcome can also be followed as the run goes (`on_file`): every file as
soon as the folder has been looked through -- queued, or skipped with its reason --
then again when it starts, and when it ends. The Import screen fills its table from
that; the `IngestReport` at the end is the same outcomes, in folder order.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import fmean

from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import ProtectedDocumentError
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DocumentStatus,
    ExtractedPage,
    FileOutcome,
    FileType,
    ImportRun,
    IngestReport,
    IngestStatus,
)
from offline_analyzer.core.ports import (
    ChunkEntities,
    DocumentRepository,
    ImportRunRepository,
    JobRepository,
    TextExtractor,
)
from offline_analyzer.ingestion.registry import ExtractorRegistry
from offline_analyzer.ingestion.scanner import PassedOver, survey
from offline_analyzer.pipeline.events import EventKind, ProgressEvent, ProgressPublisher
from offline_analyzer.pipeline.runner import JobRunner, RunResult
from offline_analyzer.pipeline.stages import StageFunction, build_pipeline
from offline_analyzer.processing.chunking import TokenCounter, chunk_pages
from offline_analyzer.processing.cleaning import clean_text
from offline_analyzer.processing.language import detect
from offline_analyzer.search.semantic import SemanticSearch

logger = logging.getLogger(__name__)

#: Builds a PDF extractor that knows one password. Adapter construction belongs in
#: the composition root, so the service is handed this rather than importing
#: PdfExtractor to retry a locked file.
UnlockedExtractor = Callable[[str], TextExtractor]

#: Told each file's outcome as it changes during a run. Called from worker threads:
#: a UI hands it on to its own thread.
OnFile = Callable[[FileOutcome], None]


@dataclass
class _Progress:
    """What the stages learned about one document, for the report at the end.

    Written from worker threads, one document per thread, so each instance has a
    single writer; only the map holding them needs a lock.
    """

    pages: int = 0
    ocr_pages: int = 0
    ocr_confidence: float | None = None
    language: str | None = None
    chunks: int = 0
    needs_password: bool = False


@dataclass
class _Run:
    """State for one import. Rebuilt per call so nothing leaks between runs."""

    password: str | None = None
    progress: dict[str, _Progress] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def for_document(self, document_id: str) -> _Progress:
        with self.lock:
            return self.progress.setdefault(document_id, _Progress())


class IngestService:
    def __init__(
        self,
        *,
        settings: Settings,
        registry: ExtractorRegistry,
        documents: DocumentRepository,
        jobs: JobRepository,
        count_tokens: TokenCounter,
        unlocked_extractor: UnlockedExtractor | None = None,
        publisher: ProgressPublisher | None = None,
        vectors: SemanticSearch | None = None,
        embed_batch: int = 16,
        summarize: StageFunction | None = None,
        entities: StageFunction | None = None,
        runs: ImportRunRepository | None = None,
        chunk_entities: ChunkEntities | None = None,
    ) -> None:
        self._settings = settings
        self._runs = runs
        # None when there is no entity stage (ner.enabled off, or no model). A
        # correction then leaves entities to `entities backfill`.
        self._chunk_entities = chunk_entities
        self._registry = registry
        self._documents = documents
        self._count_tokens = count_tokens
        self._unlocked_extractor = unlocked_extractor
        self._vectors = vectors
        self._embed_batch = max(1, embed_batch)
        self._run_state = _Run()
        # Cancel before the runner has started -- while the folder is still being
        # looked through -- has to land too; the runner clears its own flag on start.
        self._stopping = threading.Event()
        # Documents the running import has not finished with. Other screens leave
        # them alone (Export, for one): half an import is not a document yet.
        self._busy: set[str] = set()
        self._busy_lock = threading.Lock()
        self._runner = JobRunner(
            stages=build_pipeline(
                extract=self._extract,
                chunk=self._chunk,
                # Nothing to do without a vector index: keyword search is kept in step
                # by triggers, so the stage would have no work of its own.
                index=self._index if vectors is not None else None,
                summarize=summarize,
                # None when ner.enabled is off or there is no model: build_pipeline
                # then leaves the stage out rather than failing every document.
                entities=entities,
            ),
            jobs=jobs,
            documents=documents,
            publisher=publisher,
            workers=settings.app.workers,
        )

    @property
    def events(self) -> ProgressPublisher:
        """Progress for a bar or an activity panel. Per-file results come back in the
        `IngestReport`; this stream is about how far along the run is."""
        return self._runner.events

    def cancel(self) -> None:
        """Stop after the files in progress: nothing new starts, and a file being
        read stops at the end of the step it is on, resumable next time."""
        self._stopping.set()
        self._runner.cancel()

    # --- entry points -------------------------------------------------------

    def ingest(
        self,
        folder: Path,
        *,
        password: str | None = None,
        subfolders: bool = True,
        on_file: OnFile | None = None,
    ) -> IngestReport:
        """Import a folder. `password` is tried on every protected PDF in it;
        `subfolders` False looks in the folder itself only."""
        self._stopping.clear()
        found = self._scan(folder, subfolders=subfolders)
        report = self._ingest(found, password=password, on_file=on_file)
        self._record(str(folder), report)
        return report

    def ingest_files(
        self,
        paths: Iterable[Path],
        *,
        password: str | None = None,
        on_file: OnFile | None = None,
    ) -> IngestReport:
        """The same import, for a hand-picked list rather than a folder walk."""
        paths = list(paths)
        report = self._ingest_paths(paths, password=password, on_file=on_file)
        source = str(paths[0]) if len(paths) == 1 else f"{len(paths)} files picked"
        self._record(source, report)
        return report

    def retry(self, path: Path, *, password: str | None = None) -> FileOutcome:
        """Import one file again: one that failed, was cancelled, or is behind a
        password (with `password`). Not an import of its own: the last import stays
        the one it was.

        The document is stored under its hash from the first attempt, so this reuses
        that row and resumes its jobs rather than creating a second document for the
        same file.
        """
        report = self._ingest_paths([path], password=password)
        return report.outcomes[0]

    def _ingest_paths(
        self, paths: Iterable[Path], *, password: str | None, on_file: OnFile | None = None
    ) -> IngestReport:
        self._stopping.clear()
        found = [item for path in paths for item in self._scan(path)]
        return self._ingest(found, password=password, on_file=on_file)

    def _record(self, source: str, report: IngestReport) -> None:
        if self._runs is not None:
            self._runs.record(ImportRun.of(source, report))

    def retry_with_password(self, path: Path, password: str) -> FileOutcome:
        """Re-import one file that came back `needs_password`."""
        return self.retry(path, password=password)

    # --- the run ------------------------------------------------------------

    def _ingest(
        self,
        found: Sequence[Document | PassedOver],
        *,
        password: str | None,
        on_file: OnFile | None = None,
    ) -> IngestReport:
        tell = _safely(on_file)
        documents = [item for item in found if isinstance(item, Document)]
        fresh, skipped = self._split_already_stored(documents)
        self._run_state = _Run(password=password)

        known: dict[Path, FileOutcome] = {outcome.path: outcome for outcome in skipped}
        for item in found:
            if isinstance(item, PassedOver):
                known[item.path] = _passed_over(item)
        # Every file, in folder order, before the first is read: the whole run is on
        # the table from the start.
        for item in found:
            settled = known.get(item.path)
            if settled is not None:
                tell(settled)
            elif isinstance(item, Document):
                tell(FileOutcome(path=item.path, status=IngestStatus.QUEUED, document_id=item.id))

        if self._stopping.is_set():
            # Cancelled while the folder was being looked through: nothing starts.
            result = RunResult(total=len(fresh), cancelled=True)
        else:
            with self._busy_lock:
                self._busy = {document.id for document in fresh}
            unsubscribe = self._runner.events.subscribe(self._follow(fresh, tell))
            try:
                result = self._runner.run(_quick_first(fresh))
            finally:
                unsubscribe()
                with self._busy_lock:
                    self._busy = set()

        for document in fresh:
            outcome = self._outcome(document, result)
            known[document.path] = outcome
            if outcome.status is IngestStatus.CANCELLED:
                tell(outcome)  # the rest were told as they ended
        # Report in the order the folder was walked, so the listing matches what a
        # person sees in their file manager.
        return IngestReport(
            outcomes=[known[item.path] for item in found],
            cancelled=result.cancelled,
        )

    def importing(self) -> set[str]:
        """Ids of the documents the running import is still working on; empty when
        no import is running. A document leaves this set as soon as it is done."""
        with self._busy_lock:
            return set(self._busy)

    def _done_with(self, document_id: str) -> None:
        with self._busy_lock:
            self._busy.discard(document_id)

    def _follow(self, fresh: Sequence[Document], tell: OnFile) -> Callable[[ProgressEvent], None]:
        """Turn the runner's events into outcomes, file by file, as they happen."""
        by_id = {document.id: document for document in fresh}
        # Touched from several worker threads, but each document only ever from the
        # one working on it, and set.add is atomic: no lock.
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
            elif event.kind is EventKind.DOCUMENT_COMPLETED:
                self._done_with(document.id)
                tell(self._file_outcome(document, error=None, finished=True))
            elif event.kind is EventKind.DOCUMENT_FAILED:
                self._done_with(document.id)
                tell(self._file_outcome(document, error=event.error, finished=False))

        return on_event

    def _scan(self, source: Path, *, subfolders: bool = True) -> list[Document | PassedOver]:
        ingestion = self._settings.ingestion
        include = set(ingestion.include_extensions)
        limit = ingestion.max_file_size_mb * 1024 * 1024
        if source.is_file():
            # `survey` walks folders; a single file is handled by walking its parent
            # and keeping the one entry, so both paths share the hashing and the
            # size limit rather than growing a second copy of them.
            wanted = source.resolve()
            return [
                item
                for item in survey(source.parent, include, limit, subfolders=False)
                if item.path == wanted
            ]
        if not source.is_dir():
            raise FileNotFoundError(f"{source} was not found")
        found: list[Document | PassedOver] = []
        for item in survey(source, include, limit, subfolders=subfolders):
            found.append(item)
            if self._stopping.is_set():
                break  # hashing a large folder takes a while; Cancel should not wait
        return found

    def _split_already_stored(
        self, found: Sequence[Document]
    ) -> tuple[list[Document], list[FileOutcome]]:
        """Files already in the database are skipped by content hash, which is what
        makes a second import over the same folder do nothing.

        A file that failed last time is not skipped: the usual reason is something
        the user has since fixed -- Ollama was not running, a password was not to
        hand -- and leaving it permanently skipped would give them no way back.
        """
        fresh: list[Document] = []
        skipped: list[FileOutcome] = []
        #: The files of this import by content, so a second copy in the same folder is
        #: skipped like one imported before. The database alone could not see it:
        #: both copies were new to it, both were processed, and the second one's row
        #: broke documents.sha256's uniqueness and took the whole import down with it.
        first_of: dict[str, Document] = {}
        for document in found:
            twin = first_of.setdefault(document.sha256, document)
            if twin is not document:
                skipped.append(
                    FileOutcome(
                        path=document.path,
                        status=IngestStatus.SKIPPED,
                        reason=f"same file as {twin.path.name}",
                    )
                )
                continue
            stored = self._documents.get_by_hash(document.sha256)
            if stored is None:
                fresh.append(document)
                continue
            if stored.status is DocumentStatus.FAILED:
                # Same id, so the jobs already finished for it are not redone.
                document.id = stored.id
                fresh.append(document)
                continue
            skipped.append(
                FileOutcome(
                    path=document.path,
                    status=IngestStatus.SKIPPED,
                    document_id=stored.id,
                    language=stored.language,
                    reason=self._skip_reason(document, stored),
                )
            )
        return fresh, skipped

    @staticmethod
    def _skip_reason(document: Document, stored: Document) -> str:
        if stored.path != document.path:
            # Same bytes under a different name: worth saying, because the user is
            # looking at a file they believe was never imported.
            return f"already imported as {stored.path.name}"
        return "already imported"

    # --- stages -------------------------------------------------------------

    # --- OCR corrections (OA-28) --------------------------------------------

    def correct_page(
        self, document: Document, number: int, text: str, *, corrected_by: str
    ) -> ExtractedPage:
        """Fix what the reader got wrong on one page, and make search agree.

        Three things have to happen together or the correction is a lie: the page
        changes, the chunks cut from it change, and the indexes over those chunks
        change. A correction that only rewrote the page would leave search finding
        the misreading and not the fix -- which is the same as not saving it.
        """
        page = self._documents.correct_page(document.id, number, text, corrected_by=corrected_by)
        self.reindex(document)
        logger.info("Page %d of %s corrected by %s", number, document.id, corrected_by)
        return page

    def restore_page(self, document: Document, number: int) -> ExtractedPage | None:
        """Undo the changes since the last save and put search back with them.

        None when there are none -- nothing to undo, which is not an error, so
        nothing is re-chunked either.
        """
        page = self._documents.restore_page(document.id, number)
        if page is None:
            return None
        self.reindex(document)
        logger.info("Correction to page %d of %s undone", number, document.id)
        return page

    def reindex(self, document: Document) -> None:
        """Re-cut this document's chunks from its pages and rebuild its indexes.

        Goes through the same `_chunk` and `_index` the pipeline uses, so a corrected
        document is chunked exactly as an imported one is; a second chunking path
        here would drift from the first at the next settings change.

        Only what the correction changed is redone. A chunk whose text came out the
        same keeps its row (`_rechunk`), so its vector, its keyword index entries and
        the entity mentions citing it all stay. This used to delete every chunk: the
        cascade took all of the document's mentions with it -- the document dropped
        off the Entities screen until someone ran `entities backfill` -- and every
        chunk was re-embedded for a one-word fix.

        The changed chunks are embedded, and sent through entity extraction if the
        document had been through it before. One that had not is left for
        `entities backfill`, which does the whole document: extracting just the
        changed chunks and calling it done would skip the rest.
        """
        extracted = self._chunk_entities is not None and self._chunk_entities.is_extracted(
            document.id
        )
        fresh, removed = self._rechunk(document)
        if self._vectors is not None and fresh:
            self._embed(fresh)
        if self._chunk_entities is not None and extracted and (fresh or removed):
            self._chunk_entities.extract_chunks(document, fresh)

    def _extract(self, document: Document) -> None:
        extractor = self._extractor_for(document)
        try:
            result = extractor.extract(document.path)
        except ProtectedDocumentError:
            # Flagged rather than parsed back out of the error text later, so the
            # report can tell "locked" from "broken" without matching strings.
            self._run_state.for_document(document.id).needs_password = True
            raise

        pages = [self._clean(page) for page in result.pages]
        guess = detect("\n\n".join(page.text for page in pages))
        document.language = guess.language

        self._documents.save_pages(document.id, pages)

        confidences = [p.ocr_confidence for p in pages if p.ocr_confidence is not None]
        progress = self._run_state.for_document(document.id)
        progress.pages = len(pages)
        progress.ocr_pages = sum(1 for page in pages if page.ocr_used)
        progress.ocr_confidence = fmean(confidences) if confidences else None
        progress.language = guess.language

    def _chunk(self, document: Document) -> None:
        self._rechunk(document)

    def _rechunk(self, document: Document) -> tuple[list[Chunk], list[Chunk]]:
        """Cut the document's chunks and store them: (new chunks, deleted chunks).

        A chunk whose text is unchanged takes over the stored chunk's id, and the
        repository keeps that row as it is. On a first import nothing is stored yet
        and every chunk is new.
        """
        # Read back rather than carried over from `_extract`: a resumed run may be
        # chunking a document whose extraction happened in a previous process.
        pages = self._documents.get_pages(document.id)
        processing = self._settings.processing
        cut = chunk_pages(
            pages,
            document_id=document.id,
            count_tokens=self._count_tokens,
            chunk_size_tokens=processing.chunk_size_tokens,
            chunk_overlap_tokens=processing.chunk_overlap_tokens,
        )

        # Keyed by text, not position: a correction that changes how many chunks
        # page 3 needs shifts the index of every chunk after it.
        stored: dict[str, list[Chunk]] = {}
        for old in self._documents.get_chunks(document.id):
            stored.setdefault(old.text, []).append(old)
        chunks: list[Chunk] = []
        fresh: list[Chunk] = []
        for chunk in cut:
            same = stored.get(chunk.text)
            if same:
                chunk = chunk.model_copy(update={"id": same.pop(0).id})
            else:
                fresh.append(chunk)
            chunks.append(chunk)
        removed = [old for left in stored.values() for old in left]

        if self._vectors is not None and removed:
            # Before the rows go: the vectors key on their seq, and an orphaned
            # vector would keep answering searches with text that no longer exists.
            self._vectors.remove_chunks([chunk.id for chunk in removed])
        self._documents.save_chunks(document.id, chunks)
        self._run_state.for_document(document.id).chunks = len(chunks)
        return fresh, removed

    def _index(self, document: Document) -> None:
        """Embed the chunks and store the vectors.

        In batches, because the embedder loads one model and every call across it
        costs a fixed setup; a 400-page document is hundreds of chunks, and feeding
        them one at a time is the difference between minutes and hours.
        """
        self._embed(self._documents.get_chunks(document.id))

    def _embed(self, chunks: Sequence[Chunk]) -> None:
        assert self._vectors is not None  # the stage is only built when it is not
        for start in range(0, len(chunks), self._embed_batch):
            batch = chunks[start : start + self._embed_batch]
            vectors = self._vectors.embed_documents([chunk.text for chunk in batch])
            self._vectors.add(batch, vectors)

    def _extractor_for(self, document: Document) -> TextExtractor:
        """The registry's extractor, unless this run carries a password and the file
        is the one kind that can be locked."""
        password = self._run_state.password
        if (
            password is not None
            and self._unlocked_extractor is not None
            and document.file_type is FileType.PDF
        ):
            return self._unlocked_extractor(password)
        return self._registry.for_type(document.file_type)

    @staticmethod
    def _clean(page: ExtractedPage) -> ExtractedPage:
        return page.model_copy(update={"text": clean_text(page.text)})

    # --- reporting ----------------------------------------------------------

    def _outcome(self, document: Document, result: RunResult) -> FileOutcome:
        finished = document.id in result.completed or document.id in result.skipped
        return self._file_outcome(document, error=result.failed.get(document.id), finished=finished)

    def _file_outcome(
        self, document: Document, *, error: str | None, finished: bool
    ) -> FileOutcome:
        """How one file ended: behind a password, failed, never finished, or read."""
        progress = self._run_state.for_document(document.id)

        if progress.needs_password:
            return FileOutcome(
                path=document.path,
                status=IngestStatus.NEEDS_PASSWORD,
                document_id=document.id,
                reason="password required; re-run with --password",
            )
        if error is not None:
            return FileOutcome(
                path=document.path,
                status=IngestStatus.FAILED,
                document_id=document.id,
                pages=progress.pages,
                reason=error,
            )
        if not finished:
            return FileOutcome(
                path=document.path,
                status=IngestStatus.CANCELLED,
                document_id=document.id,
                reason="cancelled before this file was reached",
            )
        return FileOutcome(
            path=document.path,
            status=IngestStatus.PROCESSED,
            document_id=document.id,
            pages=progress.pages,
            ocr_pages=progress.ocr_pages,
            ocr_confidence=progress.ocr_confidence,
            language=progress.language,
            chunks=progress.chunks,
        )


#: How long a file of each type is likely to take, for the order a run reads them
#: in: images always go through the vision model, a PDF only when it is scanned.
_LIKELY_SLOW = {FileType.IMAGE: 2, FileType.PDF: 1}


def _quick_first(documents: Sequence[Document]) -> list[Document]:
    """The run's order: text, Word and slides, then PDFs, then images. Reading an
    image can take minutes; the quick files should not wait behind it, and the
    table fills sooner. (Stable: within a kind, folder order.) The report keeps
    folder order whatever the reading order was."""
    return sorted(documents, key=lambda document: _LIKELY_SLOW.get(document.file_type, 0))


def _passed_over(item: PassedOver) -> FileOutcome:
    status = IngestStatus.FAILED if item.unreadable else IngestStatus.SKIPPED
    return FileOutcome(path=item.path, status=status, reason=item.reason)


def _safely(on_file: OnFile | None) -> OnFile:
    """`on_file`, kept from breaking the run: a table that throws must not take a
    four-hour import with it."""

    def tell(outcome: FileOutcome) -> None:
        if on_file is None:
            return
        try:
            on_file(outcome)
        except Exception:
            logger.exception("Import listener failed on %s", outcome.path)

    return tell
