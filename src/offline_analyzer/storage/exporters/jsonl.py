"""documents.jsonl for downstream tools: one JSON object per document, chunks nested.

Chunks are nested rather than written to a second chunks.jsonl so that one file is
the whole export: a preview of the first N lines is then literally the first N lines
of the file, and a reader never has to join two streams to rebuild a document.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from offline_analyzer.core.models import ExportFormat, ExportRow

FILE_NAME = "documents.jsonl"


class JsonlExporter:
    format = ExportFormat.JSONL

    def export(self, rows: Sequence[ExportRow], out_dir: Path) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / FILE_NAME
        path.write_text(render(rows), encoding="utf-8", newline="")
        return [path]

    def preview(self, rows: Sequence[ExportRow], limit: int) -> str:
        return render(list(rows)[:limit])


def render(rows: Sequence[ExportRow]) -> str:
    """The file's exact text. A trailing newline after the last object, so appending
    another export does not glue two objects onto one line."""
    return "".join(json.dumps(_record(row), ensure_ascii=False) + "\n" for row in rows)


def _record(row: ExportRow) -> dict[str, object]:
    document, summary = row.document, row.summary
    # ensure_ascii=False above keeps Arabic as Arabic rather than ع escapes:
    # the file is read by people as well as tools, and it round-trips either way.
    return {
        "id": document.id,
        "path": str(document.path),
        "title": document.title,
        "file_type": document.file_type.value,
        "language": document.language,
        "category": document.category,
        "modified_at": document.modified_at.isoformat(),
        "sha256": document.sha256,
        "summary": None
        if summary is None
        else {
            "short": summary.short,
            "detailed": summary.detailed,
            "key_points": summary.key_points,
            "keywords": summary.keywords,
            "model": summary.model,
            "confidence": summary.confidence,
            "needs_review": summary.needs_review,
        },
        "chunks": [
            {
                "index": chunk.index,
                "text": chunk.text,
                "page_start": chunk.page_start,
                "page_end": chunk.page_end,
                "token_count": chunk.token_count,
            }
            for chunk in row.chunks
        ],
        "text": row.text,
    }
