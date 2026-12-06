"""documents.csv index (path, category, title, short summary, keywords).

Written UTF-8 with a BOM. Excel reads a BOM-less UTF-8 .csv as the system codepage,
which turns every Arabic document in the index into mojibake; the BOM is the only
thing that makes it open correctly by double-click, which is how this file is used.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from pathlib import Path

from offline_analyzer.core.models import ExportFormat, ExportRow

FILE_NAME = "documents.csv"

COLUMNS = [
    "id",
    "path",
    "title",
    "file_type",
    "language",
    "category",
    "modified_at",
    "confidence",
    "needs_review",
    "short_summary",
    "key_points",
    "keywords",
    "text",
]


class CsvExporter:
    format = ExportFormat.CSV

    def export(self, rows: Sequence[ExportRow], out_dir: Path) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / FILE_NAME
        # utf-8-sig writes the BOM; newline="" stops Python translating the \r\n the
        # csv module already wrote into \r\r\n on Windows.
        path.write_text(render(rows), encoding="utf-8-sig", newline="")
        return [path]

    def preview(self, rows: Sequence[ExportRow], limit: int) -> str:
        return render(list(rows)[:limit])


def render(rows: Sequence[ExportRow]) -> str:
    """The file's exact text, without the BOM.

    The BOM belongs to the encoding, not the content: reading the written file with
    `utf-8-sig` strips it and gives back exactly this, which is what the tests check.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow(_cells(row))
    return buffer.getvalue()


def _cells(row: ExportRow) -> list[str]:
    document, summary = row.document, row.summary
    return [
        document.id,
        str(document.path),
        document.title or "",
        document.file_type.value,
        document.language or "",
        document.category or "",
        document.modified_at.isoformat(),
        "" if summary is None or summary.confidence is None else f"{summary.confidence:.2f}",
        "" if summary is None else str(int(summary.needs_review)),
        "" if summary is None else summary.short,
        "" if summary is None else "; ".join(summary.key_points),
        "" if summary is None else "; ".join(summary.keywords),
        row.text,
    ]
