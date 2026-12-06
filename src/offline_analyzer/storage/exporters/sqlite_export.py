"""Standalone .sqlite snapshot of selected documents, for sharing results.

Its own file and its own small schema, not a copy of the app's database: what leaves
the app is the finished result, without jobs, vectors, FTS shadow tables or migration
state. A colleague opens it in any SQLite browser and sees three plain tables.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path

from offline_analyzer.core.models import ExportFormat, ExportRow

FILE_NAME = "export.sqlite"

SCHEMA = """
CREATE TABLE documents (
    id          TEXT PRIMARY KEY,
    path        TEXT NOT NULL,
    title       TEXT,
    file_type   TEXT NOT NULL,
    language    TEXT,
    category    TEXT,
    modified_at TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    text        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE summaries (
    document_id  TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    short        TEXT NOT NULL,
    detailed     TEXT NOT NULL,
    key_points   TEXT NOT NULL DEFAULT '[]',
    keywords     TEXT NOT NULL DEFAULT '[]',
    model        TEXT NOT NULL,
    confidence   REAL,
    needs_review INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE chunks (
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    idx         INTEGER NOT NULL,
    text        TEXT NOT NULL,
    page_start  INTEGER NOT NULL,
    page_end    INTEGER NOT NULL,
    token_count INTEGER NOT NULL,
    PRIMARY KEY (document_id, idx)
);
"""


class SqliteExporter:
    format = ExportFormat.SQLITE

    def export(self, rows: Sequence[ExportRow], out_dir: Path) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / FILE_NAME
        # A snapshot is the whole file or none of it: a half-written export left by a
        # crash must not look like a complete one, and re-exporting must not append
        # this run's rows to the last run's.
        path.unlink(missing_ok=True)
        connection = sqlite3.connect(path)
        try:
            _build(connection, rows)
        finally:
            connection.close()
        return [path]

    def preview(self, rows: Sequence[ExportRow], limit: int) -> str:
        """The file as SQL. Built by the same `_build` as the real export, in memory,
        so the dump below is the dump of the file that `export` would write."""
        connection = sqlite3.connect(":memory:")
        try:
            _build(connection, list(rows)[:limit])
            return "\n".join(connection.iterdump()) + "\n"
        finally:
            connection.close()


def _build(connection: sqlite3.Connection, rows: Sequence[ExportRow]) -> None:
    with connection:
        connection.executescript(SCHEMA)
        for row in rows:
            document, summary = row.document, row.summary
            connection.execute(
                "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    document.id,
                    str(document.path),
                    document.title,
                    document.file_type.value,
                    document.language,
                    document.category,
                    document.modified_at.isoformat(),
                    document.sha256,
                    row.text,
                ),
            )
            if summary is not None:
                connection.execute(
                    "INSERT INTO summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        document.id,
                        summary.short,
                        summary.detailed,
                        json.dumps(summary.key_points, ensure_ascii=False),
                        json.dumps(summary.keywords, ensure_ascii=False),
                        summary.model,
                        summary.confidence,
                        int(summary.needs_review),
                    ),
                )
            connection.executemany(
                "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        document.id,
                        chunk.index,
                        chunk.text,
                        chunk.page_start,
                        chunk.page_end,
                        chunk.token_count,
                    )
                    for chunk in row.chunks
                ],
            )


def dump(path: Path) -> str:
    """An exported file as SQL, in the form `preview` returns. Used by the tests to
    hold the preview and the written file to each other."""
    connection = sqlite3.connect(path)
    try:
        return "\n".join(connection.iterdump()) + "\n"
    finally:
        connection.close()
