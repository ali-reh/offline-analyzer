from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container, build_extractor_registry
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import DocumentStatus, FileOutcome, IngestStatus
from offline_analyzer.ingestion.extractors.pdf import PdfExtractor
from offline_analyzer.llm.factory import estimate_tokens
from offline_analyzer.services.ingest_service import IngestService
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteJobRepository,
)
from tests.fakes import FakeOcr

PROTECTED_PASSWORD = "letmein"
#: protected2.pdf's own password: the run's password above does not open it.
SECOND_PASSWORD = "letmein1"


def write_pdf(path: Path, text: str) -> Path:
    """A real, readable PDF with content of its own, so it is not a hash duplicate of
    a fixture that is already imported."""
    import pymupdf

    document = pymupdf.open()
    document.new_page().insert_text((72, 72), text)
    document.save(path)
    document.close()
    return path


@pytest.fixture
def folder(tmp_path: Path, fixtures_dir: Path) -> Path:
    """A copy of the fixtures, so a test that imports them cannot disturb the
    originals other tests read."""
    destination = tmp_path / "documents"
    shutil.copytree(fixtures_dir, destination)
    return destination


@pytest.fixture
def service(settings: Settings, folder: Path) -> IngestService:
    """The real service with a fake OCR engine: extraction, cleaning, chunking and
    persistence are all genuine, only the vision model is stood in for."""
    container = build_container(settings)
    ocr = FakeOcr("text read from the image", confidence=0.83)
    registry = build_extractor_registry(settings, ocr)
    return IngestService(
        settings=settings,
        registry=registry,
        documents=SqliteDocumentRepository(container.database),
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
        unlocked_extractor=lambda password: PdfExtractor(ocr_engine=ocr, password=password),
    )


@pytest.fixture
def documents(settings: Settings) -> SqliteDocumentRepository:
    return SqliteDocumentRepository(build_container(settings).database)


# --- the ticket's acceptance criterion --------------------------------------


def test_importing_twice_processes_everything_then_nothing(
    service: IngestService, folder: Path
) -> None:
    """The headline: every file the first time, none the second."""
    first = service.ingest(folder, password=PROTECTED_PASSWORD)
    assert first.processed, "nothing was imported at all"
    assert not first.skipped
    assert not first.failed, [o.reason for o in first.failed]

    second = service.ingest(folder, password=PROTECTED_PASSWORD)

    assert not second.processed, [o.path.name for o in second.processed]
    assert len(second.skipped) == len(first.processed)
    assert {o.path for o in second.skipped} == {o.path for o in first.processed}


def test_a_protected_pdf_is_reported_not_fatal(service: IngestService, folder: Path) -> None:
    """Without a password the locked file is one row in the report; every other file
    in the folder still lands."""
    report = service.ingest(folder)

    locked = [o for o in report.outcomes if o.path.name == "protected.pdf"]
    assert len(locked) == 1
    assert locked[0].status is IngestStatus.NEEDS_PASSWORD
    assert "password" in (locked[0].reason or "")
    assert report.processed, "the locked file took the rest of the folder down with it"


def test_a_password_unlocks_the_file_on_retry(service: IngestService, folder: Path) -> None:
    report = service.ingest(folder)
    assert report.needs_password

    outcome = service.retry_with_password(folder / "protected.pdf", PROTECTED_PASSWORD)

    assert outcome.status is IngestStatus.PROCESSED
    assert outcome.pages == 1
    assert outcome.chunks >= 1


def test_the_wrong_password_is_still_reported_as_locked(
    service: IngestService, folder: Path
) -> None:
    outcome = service.retry_with_password(folder / "protected.pdf", "not-the-password")

    assert outcome.status is IngestStatus.NEEDS_PASSWORD


def test_a_locked_file_is_not_stored_as_an_empty_document(
    service: IngestService, folder: Path, documents: SqliteDocumentRepository
) -> None:
    """The failure this guards: PyMuPDF opens an encrypted PDF happily and returns
    blank pages, so without the check it imports as a real document with no text."""
    service.ingest(folder)

    stored = [d for d in documents.list_documents(limit=100) if d.path.name == "protected.pdf"]
    assert len(stored) == 1
    assert stored[0].status is DocumentStatus.FAILED
    assert documents.get_pages(stored[0].id) == []


# --- what lands in the database ---------------------------------------------


def test_pages_and_chunks_are_persisted(
    service: IngestService, folder: Path, documents: SqliteDocumentRepository
) -> None:
    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    text_file = next(o for o in report.processed if o.path.suffix == ".pdf")
    assert text_file.document_id is not None
    assert documents.get_pages(text_file.document_id)
    assert documents.get_chunks(text_file.document_id)


def test_extracted_text_is_cleaned_before_it_is_stored(
    service: IngestService, folder: Path, documents: SqliteDocumentRepository
) -> None:
    """Cleaning has to happen on the way in, or every later stage works on text with
    soft hyphens and zero-width marks in it."""
    (folder / "messy.txt").write_text(
        "inter-\nnational  ​ agree­ment\n\n\n\nsecond paragraph",
        encoding="utf-8",
    )

    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    outcome = next(o for o in report.processed if o.path.name == "messy.txt")
    assert outcome.document_id is not None
    text = documents.get_pages(outcome.document_id)[0].text
    assert "international" in text
    assert "agreement" in text
    assert "​" not in text


def test_the_document_language_is_detected_and_stored(
    service: IngestService, folder: Path, documents: SqliteDocumentRepository
) -> None:
    (folder / "arabic.txt").write_text(
        "عقد إيجار بين الطرفين، شركة أكمي القابضة والمستأجر، بمبلغ أربعة آلاف دولار",
        encoding="utf-8",
    )

    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    outcome = next(o for o in report.processed if o.path.name == "arabic.txt")
    assert outcome.language == "ar"
    assert outcome.document_id is not None
    stored = documents.get(outcome.document_id)
    assert stored is not None and stored.language == "ar"


def test_documents_end_the_run_marked_chunked(
    service: IngestService, folder: Path, documents: SqliteDocumentRepository
) -> None:
    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    outcome = report.processed[0]
    assert outcome.document_id is not None
    stored = documents.get(outcome.document_id)
    assert stored is not None
    assert stored.status is DocumentStatus.CHUNKED


# --- the per-file report the UI needs ---------------------------------------


def test_every_scanned_file_gets_exactly_one_outcome(
    service: IngestService, folder: Path, settings: Settings
) -> None:
    """An import that silently omits a file is the thing users file bugs about."""
    report = service.ingest(folder, password=PROTECTED_PASSWORD)
    included = set(settings.ingestion.include_extensions)
    on_disk = {
        path.resolve()
        for path in folder.rglob("*")
        if path.is_file() and path.suffix.lower() in included
    }

    assert {o.path for o in report.outcomes} == on_disk
    assert len(report.outcomes) == len(on_disk)


def test_outcomes_report_pages_and_chunks(service: IngestService, folder: Path) -> None:
    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    sample = next(o for o in report.processed if o.path.name == "sample.pdf")
    assert sample.pages == 2
    assert sample.chunks >= 1


def test_ocr_pages_and_confidence_are_reported(service: IngestService, folder: Path) -> None:
    """The UI shows a warning badge below ocr.min_confidence, so both numbers have to
    survive from the engine all the way into the outcome."""
    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    image = next(o for o in report.processed if o.path.name == "english.png")
    assert image.ocr_pages == 1
    assert image.ocr_confidence == pytest.approx(0.83)

    scanned = next(o for o in report.processed if o.path.name == "sample.pdf")
    assert scanned.ocr_pages == 1, "the scanned page of the mixed PDF was not flagged"


def test_a_skip_says_why(service: IngestService, folder: Path) -> None:
    service.ingest(folder, password=PROTECTED_PASSWORD)

    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    assert all(o.reason == "already imported" for o in report.skipped)


def test_a_renamed_copy_is_skipped_and_named(service: IngestService, folder: Path) -> None:
    """Deduplication is by content hash, so the same bytes under a new name are
    recognised -- and the reason has to say so, or the user thinks it was missed."""
    service.ingest(folder, password=PROTECTED_PASSWORD)
    shutil.copy(folder / "sample.pdf", folder / "sample-copy.pdf")

    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    copied = next(o for o in report.outcomes if o.path.name == "sample-copy.pdf")
    assert copied.status is IngestStatus.SKIPPED
    assert copied.reason == "already imported as sample.pdf"


def test_a_failure_is_reported_per_file_and_the_rest_still_import(
    service: IngestService, folder: Path
) -> None:
    (folder / "broken.pdf").write_bytes(b"this is not a PDF at all")

    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    broken = next(o for o in report.outcomes if o.path.name == "broken.pdf")
    assert broken.status is IngestStatus.FAILED
    assert broken.reason
    assert report.processed


def test_a_file_that_failed_is_retried_on_the_next_run(
    service: IngestService, folder: Path
) -> None:
    """The usual reason a file failed is something the user has since fixed. Leaving
    it permanently skipped would give them no way back."""
    broken = folder / "broken.pdf"
    broken.write_bytes(b"this is not a PDF at all")
    first = service.ingest(folder, password=PROTECTED_PASSWORD)
    assert first.failed

    write_pdf(broken, "This file is readable now.")
    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    repaired = next(o for o in report.outcomes if o.path.name == "broken.pdf")
    assert repaired.status is IngestStatus.PROCESSED


# --- a single file ----------------------------------------------------------


def test_one_file_can_be_imported_on_its_own(service: IngestService, folder: Path) -> None:
    report = service.ingest_files([folder / "sample.pdf"])

    assert len(report.outcomes) == 1
    assert report.outcomes[0].status is IngestStatus.PROCESSED


def test_a_file_too_large_for_the_limit_is_skipped_and_says_so(
    settings: Settings, folder: Path
) -> None:
    settings.ingestion.max_file_size_mb = 0
    container = build_container(settings)
    service = IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=SqliteDocumentRepository(container.database),
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
    )

    report = service.ingest(folder)
    assert report.outcomes and not report.processed
    assert {o.status for o in report.outcomes} == {IngestStatus.SKIPPED}
    assert {o.reason for o in report.outcomes} == {"larger than the 0 MB limit"}


# --- the Import screen (OA-36): the run file by file ------------------------------


def test_every_file_is_reported_as_the_run_goes(service: IngestService, folder: Path) -> None:
    seen: list[FileOutcome] = []
    report = service.ingest(folder, password=PROTECTED_PASSWORD, on_file=seen.append)

    # First the whole folder, in its order, before any file is read.
    first = seen[: len(report.outcomes)]
    assert [o.path for o in first] == [o.path for o in report.outcomes]
    assert {o.status for o in first} == {IngestStatus.QUEUED}
    # Then each file as it starts and as it ends; the last word on each is the report's.
    for outcome in report.processed:
        statuses = [o.status for o in seen if o.path == outcome.path]
        assert statuses == [IngestStatus.QUEUED, IngestStatus.IMPORTING, IngestStatus.PROCESSED]
    last = {o.path: o for o in seen}
    assert [last[o.path] for o in report.outcomes] == report.outcomes


def test_files_passed_over_say_why(
    service: IngestService, settings: Settings, folder: Path
) -> None:
    extensions = settings.ingestion.include_extensions
    settings.ingestion.include_extensions = [e for e in extensions if e != ".tif"]
    (folder / "vendor-list.accdb").write_bytes(b"not a document")
    (folder / "~$lease.docx").write_bytes(b"owner file")
    (folder / "README").write_text("no extension")
    (folder / "scan.tif").write_bytes(b"tif is a known type, turned off by default")
    # Not documents anyone put there: not listed at all.
    (folder / "Thumbs.db").write_bytes(b"")
    (folder / ".hidden.pdf").write_bytes(b"")
    (folder / ".git").mkdir()
    (folder / ".git" / "config").write_text("[core]")

    report = service.ingest(folder, password=PROTECTED_PASSWORD)
    reasons = {o.path.name: o.reason for o in report.skipped}

    assert reasons == {
        "vendor-list.accdb": "unsupported file type (.accdb)",
        "~$lease.docx": "a temporary Office file, not a document",
        "README": "unsupported file type (no extension)",
        "scan.tif": ".tif files are turned off in settings",
    }
    names = {o.path.name for o in report.outcomes}
    assert not names & {"Thumbs.db", ".hidden.pdf", "config"}


def test_one_unreadable_file_does_not_stop_the_scan(
    service: IngestService, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from offline_analyzer.ingestion import scanner

    real = scanner.sha256_of

    def locked(path: Path, block_size: int = 1 << 20) -> str:
        if path.name == "lease.txt":
            raise PermissionError(13, "The file is in use by another program")
        return real(path, block_size)

    monkeypatch.setattr(scanner, "sha256_of", locked)
    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    [failed] = report.failed
    assert failed.path.name == "lease.txt"
    assert failed.reason == "could not be read: The file is in use by another program"
    # Everything else was read, but protected2.pdf, which has a password of its own.
    assert [o.path.name for o in report.needs_password] == ["protected2.pdf", "protected3.pdf"]
    assert len(report.processed) == len(report.outcomes) - 3


def test_this_folder_only_leaves_subfolders_out(service: IngestService, folder: Path) -> None:
    (folder / "older").mkdir()
    write_pdf(folder / "older" / "archived.pdf", "An archived letter.")

    everything = {o.path.name for o in service.ingest(folder, password=PROTECTED_PASSWORD).outcomes}
    assert "archived.pdf" in everything

    top = service.ingest(folder, subfolders=False)
    assert "archived.pdf" not in {o.path.name for o in top.outcomes}


def test_cancel_while_the_folder_is_being_looked_through(
    service: IngestService, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from offline_analyzer.ingestion import scanner

    real = scanner.sha256_of
    hashed: list[str] = []

    def slow(path: Path, block_size: int = 1 << 20) -> str:
        hashed.append(path.name)
        if len(hashed) == 2:
            service.cancel()  # pressed while the second file is being fingerprinted
        return real(path, block_size)

    monkeypatch.setattr(scanner, "sha256_of", slow)
    report = service.ingest(folder)

    assert report.cancelled
    assert len(report.outcomes) == 2  # it stopped looking
    assert {o.status for o in report.outcomes} == {IngestStatus.CANCELLED}


def test_a_listener_that_fails_does_not_stop_the_import(
    service: IngestService, folder: Path
) -> None:
    def broken(outcome: FileOutcome) -> None:
        raise RuntimeError("the table fell over")

    report = service.ingest(folder, password=PROTECTED_PASSWORD, on_file=broken)
    assert report.processed and not report.failed


def test_quick_files_are_read_first_and_reported_in_folder_order(
    service: IngestService, folder: Path
) -> None:
    from offline_analyzer.core.models import FileType
    from offline_analyzer.services.ingest_service import _quick_first

    found = service._scan(folder)
    documents = [item for item in found if hasattr(item, "file_type")]
    order = [document.file_type for document in _quick_first(documents)]  # type: ignore[arg-type]
    images = order.index(FileType.IMAGE)
    # Everything that is never OCR'd, then PDFs (OCR'd only when scanned), then images.
    assert FileType.IMAGE not in order[:images]
    assert all(kind is FileType.IMAGE for kind in order[images:])
    assert order.index(FileType.PDF) > max(
        i for i, kind in enumerate(order) if kind in (FileType.TEXT, FileType.DOCX, FileType.PPTX)
    )

    report = service.ingest(folder, password=PROTECTED_PASSWORD)
    assert [o.path for o in report.outcomes] == [item.path for item in found]


def test_a_file_the_runs_password_does_not_open_asks_for_its_own(
    service: IngestService, folder: Path
) -> None:
    report = service.ingest(folder, password=PROTECTED_PASSWORD)
    by_name = {o.path.name: o for o in report.outcomes}

    assert by_name["protected.pdf"].status is IngestStatus.PROCESSED
    assert by_name["protected2.pdf"].status is IngestStatus.NEEDS_PASSWORD

    wrong = service.retry(folder / "protected2.pdf", password=PROTECTED_PASSWORD)
    assert wrong.status is IngestStatus.NEEDS_PASSWORD
    opened = service.retry(folder / "protected2.pdf", password=SECOND_PASSWORD)
    assert opened.status is IngestStatus.PROCESSED
    assert opened.pages == 1


def test_each_import_is_recorded_for_the_overview_but_a_retry_is_not(
    settings: Settings, folder: Path
) -> None:
    from offline_analyzer.storage.sqlite.repositories import SqliteImportRunRepository

    container = build_container(settings)
    ocr = FakeOcr("text read from the image", confidence=0.83)
    runs = SqliteImportRunRepository(container.database)
    service = IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, ocr),
        documents=SqliteDocumentRepository(container.database),
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
        unlocked_extractor=lambda password: PdfExtractor(ocr_engine=ocr, password=password),
        runs=runs,
    )
    assert runs.last() is None

    report = service.ingest(folder, password=PROTECTED_PASSWORD)
    last = runs.last()
    assert last is not None and last.source == str(folder)
    assert (last.files, last.imported, last.needs_password) == (
        len(report.outcomes),
        len(report.processed),
        len(report.needs_password),
    )

    service.retry(folder / "protected2.pdf", password=SECOND_PASSWORD)
    assert runs.last() == last  # trying one file again is not an import of its own


# --- what an import is still working on (answers.md #3) -----------------------------------------


def test_documents_are_importing_until_they_are_done(service: IngestService, folder: Path) -> None:
    from offline_analyzer.pipeline.events import EventKind, ProgressEvent

    started: list[bool] = []
    completed: list[str] = []
    leaked: list[str] = []

    def watch(event: ProgressEvent) -> None:
        if event.document_id is None:
            return
        busy = service.importing()
        if event.kind is EventKind.STAGE_STARTED:
            started.append(event.document_id in busy)
        # Checked on later events: this listener runs before the importer's own.
        leaked.extend(done for done in completed if done in busy)
        if event.kind is EventKind.DOCUMENT_COMPLETED:
            completed.append(event.document_id)

    service._runner.events.subscribe(watch)
    service.ingest(folder)

    assert started and all(started)  # mid-import: hidden from Export
    assert len(completed) > 1 and not leaked  # done: available straight away
    assert service.importing() == set()  # and nothing is left once the run ends


def test_two_copies_in_one_import_import_once_and_the_rest_still_import(
    service: IngestService, folder: Path
) -> None:
    """Both copies were new to the database, so both went through, and the second
    one's row broke documents.sha256 and took the whole import down mid-way."""
    shutil.copy(folder / "sample.pdf", folder / "sample-copy.pdf")

    report = service.ingest(folder, password=PROTECTED_PASSWORD)

    by_name = {o.path.name: o for o in report.outcomes}
    copies = [by_name["sample.pdf"], by_name["sample-copy.pdf"]]
    skipped = [o for o in copies if o.status is IngestStatus.SKIPPED]
    assert len(skipped) == 1  # one copy imported, the other recognised as it
    assert skipped[0].reason.startswith("same file as sample")
    assert not report.failed, [o.reason for o in report.failed]
