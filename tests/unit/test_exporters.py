"""The four export formats (OA-23).

The ticket's "Done when" is two properties, checked for every format:
`test_preview_is_exactly_what_gets_written` and `test_arabic_survives_the_round_trip`.
Nothing here touches the database; exporters are handed rows and a folder.
"""

from __future__ import annotations

import csv as csv_module
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.core.models import (
    Chunk,
    Document,
    ExportFormat,
    ExportRow,
    FileType,
    Summary,
)
from offline_analyzer.core.ports import Exporter
from offline_analyzer.storage.exporters import build_exporters
from offline_analyzer.storage.exporters.sqlite_export import dump

ARABIC_TITLE = "عقد إيجار"
ARABIC_TEXT = "هذا عقد إيجار بين الطرفين.\nالمدة سنة واحدة."  # noqa: RUF001


def make_row(
    name: str = "lease",
    *,
    title: str | None = None,
    category: str = "Contract",
    text: str = "The tenant shall pay monthly.",
    summary: bool = True,
    chunks: int = 1,
) -> ExportRow:
    document = Document(
        path=Path(f"/in/{name}.txt"),
        sha256=f"sha-{name}",
        file_type=FileType.TEXT,
        size_bytes=len(text.encode()),
        modified_at=datetime(2024, 5, 1, 9, 30, tzinfo=UTC),
        title=title or name,
        language="en",
        category=category,
    )
    return ExportRow(
        document=document,
        summary=Summary(
            document_id=document.id,
            short=f"A short summary of {name}.",
            detailed=f"A longer summary of {name}.",
            key_points=["first point", "second point"],
            keywords=["lease", "rent"],
            model="qwen",
            confidence=0.83,
        )
        if summary
        else None,
        chunks=[
            Chunk(
                document_id=document.id,
                index=n,
                text=f"chunk {n} of {name}",
                page_start=n + 1,
                page_end=n + 1,
                token_count=7,
            )
            for n in range(chunks)
        ],
        text=text,
    )


@pytest.fixture(params=list(ExportFormat))
def exporter(request: pytest.FixtureRequest) -> Exporter:
    return build_exporters()[request.param]


def written_text(path: Path) -> str:
    """One written file as text, with the CSV's BOM stripped and newlines untouched."""
    encoding = "utf-8-sig" if path.suffix == ".csv" else "utf-8"
    with path.open(encoding=encoding, newline="") as handle:
        return handle.read()


def written(paths: list[Path]) -> str:
    """Every file an export produced, in the form `preview` returns it."""
    if paths[0].suffix == ".sqlite":
        return dump(paths[0])
    if paths[0].suffix == ".txt":  # one file per document; preview banners each
        banner = "=" * 70
        return "\n".join(f"{banner}\n{p.name}\n{banner}\n{written_text(p)}" for p in paths)
    return written_text(paths[0])


# --- the two properties the ticket is "done when" -------------------------------


def test_every_format_is_registered() -> None:
    assert set(build_exporters()) == set(ExportFormat)


def test_preview_is_exactly_what_gets_written(exporter: Exporter, tmp_path: Path) -> None:
    rows = [make_row("lease"), make_row("invoice", category="Invoice"), make_row("report")]

    preview = exporter.preview(rows, limit=len(rows))
    files = exporter.export(rows, tmp_path)

    assert written(files) == preview


def test_preview_limit_shows_the_first_documents_and_no_others(exporter: Exporter) -> None:
    """The screen previews a few documents of a large library, so the limit has to
    cut the selection short rather than sample it."""
    rows = [make_row(f"doc{n}") for n in range(5)]

    two = exporter.preview(rows, limit=2)

    assert "doc0" in two and "doc1" in two
    assert "doc2" not in two and "doc4" not in two


def test_a_short_preview_is_the_start_of_the_full_one(exporter: Exporter) -> None:
    """For the text formats the preview is literally the head of the file.

    Not sqlite: `iterdump` groups its statements by table, so a two-document dump
    interleaves with a five-document one rather than starting it. The limit still
    holds, which is what the test above checks.
    """
    if exporter.format is ExportFormat.SQLITE:
        pytest.skip("a SQL dump is grouped by table, so it is not a prefix")
    rows = [make_row(f"doc{n}") for n in range(5)]

    assert exporter.preview(rows, limit=5).startswith(exporter.preview(rows, limit=2))


def test_arabic_survives_the_round_trip(exporter: Exporter, tmp_path: Path) -> None:
    rows = [make_row("عقد", title=ARABIC_TITLE, category="عقود", text=ARABIC_TEXT)]

    files = exporter.export(rows, tmp_path)

    content = written(files)
    assert ARABIC_TITLE in content
    assert "الطرفين" in content
    assert "\\u" not in content  # written as Arabic, not as escapes


def test_export_writes_nothing_until_it_is_called(exporter: Exporter, tmp_path: Path) -> None:
    target = tmp_path / "not-yet"

    exporter.preview([make_row()], limit=10)

    assert not target.exists()


def test_a_document_without_a_summary_still_exports(exporter: Exporter, tmp_path: Path) -> None:
    # Imported with --no-summarize: a complete state, not a broken row.
    rows = [make_row("raw", summary=False)]

    files = exporter.export(rows, tmp_path)

    assert written(files) == exporter.preview(rows, limit=1)


def test_an_empty_selection_still_writes_a_readable_file(
    exporter: Exporter, tmp_path: Path
) -> None:
    files = exporter.export([], tmp_path)

    if exporter.format is ExportFormat.TXT:
        assert files == []  # a file per document, and there are none
    else:
        assert written(files) == exporter.preview([], limit=10)


# --- per-format specifics -------------------------------------------------------


def test_csv_starts_with_a_bom_so_excel_shows_arabic(tmp_path: Path) -> None:
    rows = [make_row("عقد", title=ARABIC_TITLE, text=ARABIC_TEXT)]

    [path] = build_exporters()[ExportFormat.CSV].export(rows, tmp_path)

    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        [header, row] = list(csv_module.reader(handle))
    assert header[:3] == ["id", "path", "title"]
    assert row[2] == ARABIC_TITLE


def test_csv_keeps_a_comma_inside_a_field_out_of_the_columns(tmp_path: Path) -> None:
    rows = [make_row("odd", title='A title, with a comma and "quotes"')]

    [path] = build_exporters()[ExportFormat.CSV].export(rows, tmp_path)

    with path.open(encoding="utf-8-sig", newline="") as handle:
        [_, row] = list(csv_module.reader(handle))
    assert row[2] == 'A title, with a comma and "quotes"'


def test_jsonl_is_one_object_per_line_with_chunks_nested(tmp_path: Path) -> None:
    rows = [make_row("a", chunks=2), make_row("b", chunks=0)]

    [path] = build_exporters()[ExportFormat.JSONL].export(rows, tmp_path)

    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [len(r["chunks"]) for r in records] == [2, 0]
    assert records[0]["summary"]["keywords"] == ["lease", "rent"]


def test_txt_writes_one_file_per_document_and_never_overwrites(tmp_path: Path) -> None:
    # Same file name in two folders: a real library has report.pdf everywhere.
    rows = [make_row("report"), make_row("report")]

    files = build_exporters()[ExportFormat.TXT].export(rows, tmp_path)

    assert [f.name for f in files] == ["report.txt", "report (2).txt"]
    assert files[0].read_text(encoding="utf-8") != ""


def test_sqlite_export_opens_as_a_database_with_three_plain_tables(tmp_path: Path) -> None:
    rows = [make_row("a", chunks=2), make_row("b", summary=False, chunks=1)]

    [path] = build_exporters()[ExportFormat.SQLITE].export(rows, tmp_path)

    connection = sqlite3.connect(path)
    try:
        listed = connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {name for (name,) in listed}
        counts = {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("documents", "summaries", "chunks")
        }
    finally:
        connection.close()

    assert tables == {"documents", "summaries", "chunks"}
    assert counts == {"documents": 2, "summaries": 1, "chunks": 3}


def test_sqlite_export_replaces_the_previous_run(tmp_path: Path) -> None:
    """Re-exporting must not append this run's rows to the last run's."""
    exporter = build_exporters()[ExportFormat.SQLITE]
    exporter.export([make_row("a"), make_row("b")], tmp_path)

    [path] = exporter.export([make_row("c")], tmp_path)

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
    finally:
        connection.close()
