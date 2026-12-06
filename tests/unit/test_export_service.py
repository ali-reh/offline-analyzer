"""ExportService (OA-23): scope, include options, and preview against a real database.

The format-level guarantees live in test_exporters.py. What is checked here is the
half the service owns: which documents are in scope, what is read about each one,
and that `preview` and `export` are looking at the same rows.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Chunk,
    Document,
    ExportFormat,
    ExportOptions,
    ExportScope,
    ExtractedPage,
    FileType,
    Summary,
)
from offline_analyzer.services.export_service import ExportService, UnknownExportFormat
from offline_analyzer.storage.exporters import build_exporters
from offline_analyzer.storage.exporters.sqlite_export import dump
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository

ARABIC_TEXT = "هذا عقد إيجار بين الطرفين."


@pytest.fixture
def documents(settings: Settings) -> SqliteDocumentRepository:
    return SqliteDocumentRepository(build_container(settings).database)


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    return tmp_path / "output"


@pytest.fixture
def service(documents: SqliteDocumentRepository, out_dir: Path) -> ExportService:
    return ExportService(documents=documents, exporters=build_exporters(), out_dir=out_dir)


def add(
    documents: SqliteDocumentRepository,
    name: str,
    category: str,
    *,
    text: str = "page one text",
    summary: bool = True,
) -> Document:
    document = Document(
        path=Path(f"/in/{name}.txt"),
        sha256=f"sha-{name}",
        file_type=FileType.TEXT,
        size_bytes=len(text.encode()),
        modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        title=name,
        language="ar" if category == "عقود" else "en",
        category=category,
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
                token_count=4,
            )
        ],
        summary=Summary(
            document_id=document.id,
            short=f"summary of {name}",
            detailed=f"a longer summary of {name}",
            key_points=["a point"],
            keywords=["lease"],
            model="qwen",
            confidence=0.9,
        )
        if summary
        else None,
    )
    return document


@pytest.fixture
def library(documents: SqliteDocumentRepository) -> dict[str, Document]:
    return {
        "lease": add(documents, "lease", "Contract"),
        "invoice": add(documents, "invoice", "Invoice"),
        "عقد": add(documents, "عقد", "عقود", text=ARABIC_TEXT),
    }


# --- scope ----------------------------------------------------------------------


def test_everything_is_in_scope_by_default(
    service: ExportService, library: dict[str, Document]
) -> None:
    assert len(service.rows()) == 3


def test_one_category_narrows_the_scope(
    service: ExportService, library: dict[str, Document]
) -> None:
    rows = service.rows(ExportScope(category="Invoice"))

    assert [row.document.title for row in rows] == ["invoice"]


def test_a_list_of_ids_narrows_the_scope(
    service: ExportService, library: dict[str, Document]
) -> None:
    wanted = {library["lease"].id, library["عقد"].id}

    rows = service.rows(ExportScope(document_ids=sorted(wanted)))

    assert {row.document.id for row in rows} == wanted


def test_a_scope_that_matches_nothing_is_empty_not_an_error(
    service: ExportService, library: dict[str, Document]
) -> None:
    assert service.rows(ExportScope(category="Nothing filed here")) == []


def test_rows_carry_the_summary_and_the_chunks(
    service: ExportService, library: dict[str, Document]
) -> None:
    [row] = service.rows(ExportScope(category="Contract"))

    assert row.summary is not None and row.summary.short == "summary of lease"
    assert [chunk.index for chunk in row.chunks] == [0]


# --- include options ------------------------------------------------------------


def test_the_full_text_is_included_by_default(
    service: ExportService, library: dict[str, Document]
) -> None:
    [row] = service.rows(ExportScope(category="Contract"))

    assert row.text == "page one text"


def test_no_text_leaves_the_rest_of_the_row_intact(
    service: ExportService, library: dict[str, Document]
) -> None:
    """Turning the text off must not turn the export into an empty index: the
    summary and chunks are what make a text-free export worth having."""
    [row] = service.rows(ExportScope(category="Contract"), ExportOptions(include_text=False))

    assert row.text == ""
    assert row.summary is not None
    assert row.chunks != []


def test_no_text_makes_a_smaller_file(
    service: ExportService, library: dict[str, Document], out_dir: Path
) -> None:
    with_text = service.preview(ExportFormat.CSV)
    without = service.preview(ExportFormat.CSV, options=ExportOptions(include_text=False))

    assert len(without) < len(with_text)


# --- preview matches what is written --------------------------------------------


@pytest.mark.parametrize("fmt", list(ExportFormat))
def test_preview_matches_the_written_file(
    service: ExportService, library: dict[str, Document], out_dir: Path, fmt: ExportFormat
) -> None:
    """The ticket's "Done when", through the service rather than the exporter: the
    same scope has to give the preview and the export the same rows."""
    preview = service.preview(fmt, limit=10)
    report = service.export(fmt)

    assert report.documents == 3
    if fmt is ExportFormat.SQLITE:
        assert dump(report.files[0]) == preview
    elif fmt is ExportFormat.TXT:
        banner = "=" * 70
        assert preview == "\n".join(
            f"{banner}\n{p.name}\n{banner}\n{p.read_text(encoding='utf-8')}" for p in report.files
        )
    else:
        with report.files[0].open(
            encoding="utf-8-sig" if fmt is ExportFormat.CSV else "utf-8", newline=""
        ) as handle:
            assert handle.read() == preview


@pytest.mark.parametrize("fmt", list(ExportFormat))
def test_arabic_reaches_the_file_through_the_service(
    service: ExportService, library: dict[str, Document], out_dir: Path, fmt: ExportFormat
) -> None:
    report = service.export(fmt, scope=ExportScope(category="عقود"))

    assert report.documents == 1
    # A .sqlite is binary, so its text is read back the way the preview renders it.
    written = [
        dump(p) if fmt is ExportFormat.SQLITE else p.read_bytes().decode("utf-8-sig")
        for p in report.files
    ]
    assert any("الطرفين" in content for content in written)


def test_preview_writes_nothing(
    service: ExportService, library: dict[str, Document], out_dir: Path
) -> None:
    service.preview(ExportFormat.CSV)
    service.preview(ExportFormat.SQLITE)

    assert not out_dir.exists()


# --- the rest -------------------------------------------------------------------


def test_export_goes_where_it_is_told(
    service: ExportService, library: dict[str, Document], tmp_path: Path
) -> None:
    elsewhere = tmp_path / "somewhere else"

    report = service.export(ExportFormat.JSONL, out_dir=elsewhere)

    [written] = report.files
    assert written.name == "documents.jsonl"
    assert written.parent.parent == elsewhere  # in this export's own folder there


def test_a_document_never_summarized_still_exports(
    service: ExportService, documents: SqliteDocumentRepository
) -> None:
    add(documents, "raw", "Contract", summary=False)

    [row] = service.rows()

    assert row.summary is None
    assert service.export(ExportFormat.CSV).documents == 1


def test_an_unknown_format_says_what_it_can_write(service: ExportService) -> None:
    service_without_csv = ExportService(
        documents=service._documents,
        exporters={ExportFormat.TXT: build_exporters()[ExportFormat.TXT]},
        out_dir=Path("unused"),
    )

    with pytest.raises(UnknownExportFormat, match="writes: txt"):
        service_without_csv.export(ExportFormat.CSV)


# --- one folder per export, nothing overwritten -------------------------------------------------


def _at(when: datetime) -> Callable[[], datetime]:
    return lambda: when


def test_each_export_gets_a_folder_named_for_when_it_was_made(
    documents: SqliteDocumentRepository, library: dict[str, Document], out_dir: Path
) -> None:
    service = ExportService(
        documents=documents,
        exporters=build_exporters(),
        out_dir=out_dir,
        now=_at(datetime(2026, 9, 30, 14, 32)),
    )
    report = service.export(ExportFormat.CSV)
    assert report.files == [out_dir / "export-2026-09-30-1432" / "documents.csv"]


@pytest.mark.parametrize("fmt", list(ExportFormat))
def test_a_second_export_in_the_same_minute_overwrites_nothing(
    documents: SqliteDocumentRepository,
    library: dict[str, Document],
    out_dir: Path,
    fmt: ExportFormat,
) -> None:
    service = ExportService(
        documents=documents,
        exporters=build_exporters(),
        out_dir=out_dir,
        now=_at(datetime(2026, 9, 30, 14, 32)),
    )
    first = service.export(fmt).files
    before = {path: path.read_bytes() for path in first}
    second = service.export(fmt).files

    assert {path.parent.name for path in second} == {"export-2026-09-30-1432 (2)"}
    assert not set(first) & set(second)
    assert {path: path.read_bytes() for path in first} == before  # untouched


def test_documents_still_importing_are_left_out(
    documents: SqliteDocumentRepository, library: dict[str, Document], out_dir: Path
) -> None:
    busy = next(iter(library.values()))
    service = ExportService(
        documents=documents,
        exporters=build_exporters(),
        out_dir=out_dir,
        importing=lambda: {busy.id},
    )
    everything = len(documents.list_all())

    assert service.count() == everything - 1
    assert busy.id not in {row.document.id for row in service.rows()}
    assert service.export(ExportFormat.JSONL).documents == everything - 1
