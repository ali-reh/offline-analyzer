"""One .txt per document: header (source, category, summary) followed by the full text."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from offline_analyzer.analysis.organizer import safe_folder_name
from offline_analyzer.core.models import ExportFormat, ExportRow

#: Separates one document's file from the next in a preview. The only thing a
#: preview adds: each block below a banner is byte-for-byte that document's file.
_BANNER = "=" * 70


class TxtExporter:
    """The one format that writes a file per document rather than a file per run."""

    format = ExportFormat.TXT

    def export(self, rows: Sequence[ExportRow], out_dir: Path) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        for row, name in zip(rows, _file_names(rows), strict=True):
            path = out_dir / name
            # newline="" writes the rendered text byte for byte. Without it Windows
            # turns every \n into \r\n, and the file no longer matches the preview
            # the screen showed -- which is the one promise this format makes.
            path.write_text(render(row), encoding="utf-8", newline="")
            written.append(path)
        return written

    def preview(self, rows: Sequence[ExportRow], limit: int) -> str:
        shown = list(rows)[:limit]
        names = _file_names(rows)[:limit]
        return "\n".join(
            f"{_BANNER}\n{name}\n{_BANNER}\n{render(row)}"
            for row, name in zip(shown, names, strict=True)
        )


def render(row: ExportRow) -> str:
    """Exactly one document's file. `export` writes this; `preview` shows it."""
    document = row.document
    header = [
        f"Title: {document.title or document.path.name}",
        f"Source: {document.path}",
        f"Category: {document.category or ''}",
        f"Language: {document.language or ''}",
        f"Modified: {document.modified_at.isoformat()}",
        f"Summary: {row.summary.short if row.summary else ''}",
    ]
    return "\n".join(header) + "\n\n" + row.text


def _file_names(rows: Sequence[ExportRow]) -> list[str]:
    """A .txt name per row, in row order, unique within the run.

    Two documents can share a file name (report.pdf in two folders), and on Windows
    they collide case-insensitively, so the second one gets " (2)" rather than
    silently overwriting the first.
    """
    names: list[str] = []
    taken: set[str] = set()
    for row in rows:
        stem = safe_folder_name(row.document.path.stem) or "document"
        candidate, n = f"{stem}.txt", 2
        while candidate.casefold() in taken:
            candidate = f"{stem} ({n}).txt"
            n += 1
        taken.add(candidate.casefold())
        names.append(candidate)
    return names
