"""SQLite repositories for persisted documents and derived content."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from offline_analyzer.core.models import (
    Chunk,
    Document,
    DocumentRewrite,
    DocumentStatus,
    ExtractedPage,
    FileMove,
    FileType,
    ImportRun,
    JobRecord,
    JobStatus,
    MoveStatus,
    OcrWord,
    OrganizeStrategy,
    RewriteLevel,
    SavedSearch,
    SearchFilters,
    SearchMode,
    Summary,
    TextMatch,
)
from offline_analyzer.storage.sqlite.database import Database


def _timestamp(value: datetime) -> str:
    """ISO-8601 in UTC. A naive value is read as UTC, never as local time, because
    astimezone() would otherwise shift it by the machine's offset without saying so."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _saved_search_from_row(row: sqlite3.Row) -> SavedSearch:
    return SavedSearch(
        id=row["id"],
        name=row["name"],
        query=row["query"],
        mode=SearchMode(row["mode"]),
        filters=SearchFilters.model_validate_json(row["filters"] or "{}"),
        match=TextMatch.model_validate_json(row["match"] or "{}"),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def _chunk_from_row(row: sqlite3.Row) -> Chunk:
    return Chunk(
        id=row["id"],
        document_id=row["document_id"],
        index=row["idx"],
        text=row["text"],
        page_start=row["page_start"],
        page_end=row["page_end"],
        token_count=row["token_count"],
    )


def _page_from_row(row: sqlite3.Row) -> ExtractedPage:
    return ExtractedPage(
        number=row["number"],
        text=row["text"],
        ocr_used=bool(row["ocr_used"]),
        ocr_confidence=row["ocr_confidence"],
        ocr_words=[OcrWord(**word) for word in json.loads(row["ocr_words"] or "[]")],
        original_text=row["original_text"],
        corrected_by=row["corrected_by"],
        corrected_at=(datetime.fromisoformat(row["corrected_at"]) if row["corrected_at"] else None),
        saved_by=row["saved_by"],
        saved_at=datetime.fromisoformat(row["saved_at"]) if row["saved_at"] else None,
    )


def _document_from_row(row: sqlite3.Row) -> Document:
    return Document(
        id=row["id"],
        path=Path(row["path"]),
        sha256=row["sha256"],
        file_type=FileType(row["file_type"]),
        size_bytes=row["size_bytes"],
        modified_at=datetime.fromisoformat(row["modified_at"]),
        title=row["title"],
        language=row["language"],
        category=row["category"],
        status=DocumentStatus(row["status"]),
        error=row["error"],
        created_at=datetime.fromisoformat(row["created_at"]),
        changed_at=datetime.fromisoformat(row["changed_at"]) if row["changed_at"] else None,
    )


def _move_from_row(row: sqlite3.Row) -> FileMove:
    return FileMove(
        run_id=row["run_id"],
        document_id=row["document_id"],
        source=Path(row["source"]),
        destination=Path(row["destination"]),
        strategy=OrganizeStrategy(row["strategy"]),
        sha256=row["sha256"],
        status=MoveStatus(row["status"]),
        applied_at=datetime.fromisoformat(row["applied_at"]),
        undone_at=datetime.fromisoformat(row["undone_at"]) if row["undone_at"] else None,
    )


class SqliteFileMoveRepository:
    """The file_moves table: the organizer's undo log.

    Rows are only ever inserted and stamped, never deleted, because each one describes
    a file the app put on a real disk. Order is the integer id, which AUTOINCREMENT
    never reuses, so "applied order" and "newest run" survive deletes and VACUUM.
    """

    def __init__(self, database: Database) -> None:
        self._database = database

    def record(self, move: FileMove) -> None:
        with self._database.connection:
            self._database.connection.execute(
                """
                INSERT INTO file_moves (run_id, document_id, source, destination, strategy,
                                        sha256, status, applied_at, undone_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    move.run_id,
                    move.document_id,
                    str(move.source),
                    str(move.destination),
                    move.strategy.value,
                    move.sha256,
                    move.status.value,
                    _timestamp(move.applied_at),
                    _timestamp(move.undone_at) if move.undone_at else None,
                ),
            )

    def mark_done(self, run_id: str, document_id: str) -> None:
        with self._database.connection:
            self._database.connection.execute(
                "UPDATE file_moves SET status = ? WHERE run_id = ? AND document_id = ?",
                (MoveStatus.DONE.value, run_id, document_id),
            )

    def mark_undone(self, run_id: str, document_id: str, when: datetime) -> None:
        with self._database.connection:
            self._database.connection.execute(
                "UPDATE file_moves SET undone_at = ? WHERE run_id = ? AND document_id = ?",
                (_timestamp(when), run_id, document_id),
            )

    def finalize(self, when: datetime) -> int:
        """Make every applied run final: none of it can be undone any more."""
        with self._database.connection as connection:
            cursor = connection.execute(
                "UPDATE file_moves SET finalized_at = ? "
                "WHERE undone_at IS NULL AND finalized_at IS NULL",
                (_timestamp(when),),
            )
            return cursor.rowcount

    def moves_in_run(self, run_id: str) -> list[FileMove]:
        rows = self._database.connection.execute(
            "SELECT * FROM file_moves WHERE run_id = ? ORDER BY id", (run_id,)
        ).fetchall()
        return [_move_from_row(row) for row in rows]

    def last_applied_run(self) -> str | None:
        # A run counts as applied while any of its rows is not undone: after a partial
        # undo, some of its files are still where the run put them.
        row = self._database.connection.execute(
            """
            SELECT run_id FROM file_moves
            WHERE undone_at IS NULL AND finalized_at IS NULL AND run_id IS NOT NULL
            GROUP BY run_id
            ORDER BY MAX(id) DESC
            LIMIT 1
            """
        ).fetchone()
        return row["run_id"] if row else None

    def placed_destinations(self) -> dict[str, Path]:
        # Oldest first, so if a document was placed by two runs still applied, the
        # newer destination wins.
        rows = self._database.connection.execute(
            """
            SELECT document_id, destination FROM file_moves
            WHERE status = ? AND undone_at IS NULL
            ORDER BY id
            """,
            (MoveStatus.DONE.value,),
        ).fetchall()
        return {row["document_id"]: Path(row["destination"]) for row in rows}


class SqliteDocumentRepository:
    """Reads and writes documents and everything derived from them.

    The public write methods each own a transaction; the `_write_*` helpers below
    do not, so `save_document` can compose them into a single one.

    Holds the `Database` rather than a connection, so a repository built once on the
    main thread still works when the job runner's workers call it: each of them
    resolves to its own connection.
    """

    def __init__(self, database: Database) -> None:
        self._database = database

    # --- writes -------------------------------------------------------------

    def save_document(
        self,
        document: Document,
        *,
        pages: Sequence[ExtractedPage] | None = None,
        chunks: Sequence[Chunk] | None = None,
        summary: Summary | None = None,
    ) -> Document:
        """Write a document and its derived content in one transaction.

        Either all of it lands or none of it does, so a crash cannot leave a
        document holding pages but no chunks. Omitted parts are left untouched.
        """
        with self._database.connection:
            self._write_document(document)
            if pages is not None:
                self._write_pages(document.id, pages)
            if chunks is not None:
                self._write_chunks(document.id, chunks)
            if summary is not None:
                self._write_summary(summary)
        return document

    def upsert(self, document: Document) -> Document:
        with self._database.connection:
            self._write_document(document)
        return document

    def delete(self, document_id: str) -> bool:
        """Take a document out of the library: its pages, chunks, summary, jobs,
        mentions and states go with it by cascade, and so does the keyword index,
        through the chunks' triggers. The file on disk is not touched. Returns whether
        there was such a document.

        Two things do not cascade. Organize's undo log (file_moves) holds the document
        without ON DELETE, so its moves go first. And an entity that only this document
        named would stay behind with no mention -- a name in Entities nothing points to
        -- so it goes too, unless it is a record others were merged into, whose loss
        would set those back loose. The meaning index is not a table here: whoever
        holds SemanticSearch removes its vectors (SemanticSearch.remove_document).
        """
        connection = self._database.connection
        with connection:
            named = [
                row["entity_id"]
                for row in connection.execute(
                    "SELECT DISTINCT entity_id FROM mentions WHERE document_id = ?",
                    (document_id,),
                )
            ]
            connection.execute("DELETE FROM file_moves WHERE document_id = ?", (document_id,))
            removed = connection.execute(
                "DELETE FROM documents WHERE id = ?", (document_id,)
            ).rowcount
            if named:
                marks = ",".join("?" * len(named))
                connection.execute(
                    f"""
                    DELETE FROM entities
                    WHERE id IN ({marks})
                      AND id NOT IN (SELECT entity_id FROM mentions)
                      AND id NOT IN (SELECT merged_into FROM entities
                                     WHERE merged_into IS NOT NULL)
                    """,
                    named,
                )
        return removed == 1

    def save_pages(self, document_id: str, pages: Sequence[ExtractedPage]) -> None:
        with self._database.connection:
            self._write_pages(document_id, pages)

    def save_chunks(self, document_id: str, chunks: Sequence[Chunk]) -> None:
        with self._database.connection:
            self._write_chunks(document_id, chunks)

    def save_summary(self, summary: Summary) -> None:
        with self._database.connection:
            self._write_summary(summary)

    # --- reads --------------------------------------------------------------

    def get(self, document_id: str) -> Document | None:
        row = self._database.connection.execute(
            "SELECT * FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        return _document_from_row(row) if row else None

    def get_by_hash(self, sha256: str) -> Document | None:
        row = self._database.connection.execute(
            "SELECT * FROM documents WHERE sha256 = ?", (sha256,)
        ).fetchone()
        return _document_from_row(row) if row else None

    def list_documents(self, *, status: str | None = None, limit: int = 100) -> list[Document]:
        if status is None:
            rows = self._database.connection.execute(
                "SELECT * FROM documents ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = self._database.connection.execute(
                "SELECT * FROM documents WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        return [_document_from_row(row) for row in rows]

    def list_all(self) -> list[Document]:
        """Every document, ordered by path. Deliberately unlimited, unlike
        `list_documents`: the organizer plans the whole library or none of it."""
        rows = self._database.connection.execute("SELECT * FROM documents ORDER BY path").fetchall()
        return [_document_from_row(row) for row in rows]

    def get_pages(self, document_id: str) -> list[ExtractedPage]:
        rows = self._database.connection.execute(
            "SELECT * FROM pages WHERE document_id = ? ORDER BY number", (document_id,)
        ).fetchall()
        return [_page_from_row(row) for row in rows]

    def count_pages(self, document_id: str) -> int:
        """Counted in SQL, not by loading the rows: the Search screen asks this for
        every result to show "page 3 of 40", and the page text is the one thing it
        does not need."""
        row = self._database.connection.execute(
            "SELECT COUNT(*) FROM pages WHERE document_id = ?", (document_id,)
        ).fetchone()
        return int(row[0])

    def page_confidence(self, document_id: str, number: int) -> float | None:
        """How well OCR read the page a hit is on. None when the page was read off a
        text layer, which is not the same as a confidence of zero."""
        row = self._database.connection.execute(
            "SELECT ocr_confidence FROM pages WHERE document_id = ? AND number = ?",
            (document_id, number),
        ).fetchone()
        return None if row is None else row["ocr_confidence"]

    def get_chunk(self, chunk_id: str) -> Chunk | None:
        """One chunk by id, for a caller holding a reference to it rather than a
        document -- an entity's recorded fact cites the chunk that evidenced it."""
        row = self._database.connection.execute(
            "SELECT * FROM chunks WHERE id = ?", (chunk_id,)
        ).fetchone()
        return _chunk_from_row(row) if row else None

    def get_chunks(self, document_id: str) -> list[Chunk]:
        rows = self._database.connection.execute(
            "SELECT * FROM chunks WHERE document_id = ? ORDER BY idx", (document_id,)
        ).fetchall()
        return [_chunk_from_row(row) for row in rows]

    def get_summary(self, document_id: str) -> Summary | None:
        row = self._database.connection.execute(
            "SELECT * FROM summaries WHERE document_id = ?", (document_id,)
        ).fetchone()
        if row is None:
            return None
        return Summary(
            document_id=row["document_id"],
            short=row["short"],
            detailed=row["detailed"],
            key_points=json.loads(row["key_points"] or "[]"),
            keywords=json.loads(row["keywords"]),
            model=row["model"],
            confidence=row["confidence"],
            needs_review=bool(row["needs_review"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    # --- OCR corrections (OA-28) --------------------------------------------

    def get_page(self, document_id: str, number: int) -> ExtractedPage | None:
        row = self._database.connection.execute(
            "SELECT * FROM pages WHERE document_id = ? AND number = ?",
            (document_id, number),
        ).fetchone()
        return _page_from_row(row) if row else None

    def correct_page(
        self,
        document_id: str,
        number: int,
        text: str,
        *,
        corrected_by: str,
        ocr_words: Sequence[OcrWord] | None = None,
    ) -> ExtractedPage:
        """Replace a page's text, keeping what the reader produced.

        `original_text` (and `original_ocr_words`) are written on the first change
        only. Correcting a page twice has to still recover the machine's reading
        rather than the first correction, or "the original is recoverable" stops being
        true exactly when someone has been working on a difficult page.

        `ocr_words` replaces the page's per-word confidences: a person fixing one word
        leaves the doubts about the others standing. Without it they are cleared, since
        they described text that is no longer there.
        """
        with self._database.connection as connection:
            row = connection.execute(
                "SELECT 1 FROM pages WHERE document_id = ? AND number = ?",
                (document_id, number),
            ).fetchone()
            if row is None:
                raise KeyError(f"No page {number} in document {document_id!r}.")
            # Right-hand sides read the row as it was before this UPDATE, so the
            # CASE and COALESCE see whether this is the page's first change.
            connection.execute(
                """
                UPDATE pages
                SET original_ocr_words = CASE WHEN original_text IS NULL
                                              THEN ocr_words ELSE original_ocr_words END,
                    original_text = COALESCE(original_text, text),
                    text = ?, ocr_words = ?, corrected_by = ?, corrected_at = ?
                WHERE document_id = ? AND number = ?
                """,
                (
                    text,
                    json.dumps([word.model_dump() for word in ocr_words]) if ocr_words else None,
                    corrected_by,
                    _timestamp(datetime.now(UTC)),
                    document_id,
                    number,
                ),
            )
        page = self.get_page(document_id, number)
        assert page is not None  # the row was there a statement ago
        return page

    def restore_page(self, document_id: str, number: int) -> ExtractedPage | None:
        """Undo the changes since the last save, putting the saved page back -- or
        the reader's, if the page was never saved.

        None when there are no such changes: there is nothing to undo, which is not
        an error, and the caller can tell it apart from a page that had some.
        """
        with self._database.connection as connection:
            row = connection.execute(
                "SELECT original_text FROM pages WHERE document_id = ? AND number = ?",
                (document_id, number),
            ).fetchone()
            if row is None or row["original_text"] is None:
                return None
            connection.execute(
                """
                UPDATE pages
                SET text = original_text, ocr_words = original_ocr_words,
                    original_text = NULL, original_ocr_words = NULL,
                    -- The saved page was a person's work; a never-saved one was not.
                    corrected_by = saved_by, corrected_at = saved_at
                WHERE document_id = ? AND number = ?
                """,
                (document_id, number),
            )
        return self.get_page(document_id, number)

    def save_changes(self, document_id: str, *, saved_by: str) -> int:
        """Make the changes to a document's pages permanent. Clearing what came
        before them is the point: after a save, Undo has nothing earlier to go to."""
        with self._database.connection as connection:
            cursor = connection.execute(
                """
                UPDATE pages
                SET original_text = NULL, original_ocr_words = NULL,
                    saved_by = ?, saved_at = ?
                WHERE document_id = ? AND original_text IS NOT NULL
                """,
                (saved_by, _timestamp(datetime.now(UTC)), document_id),
            )
            if cursor.rowcount:
                self._touch(document_id)
            return cursor.rowcount

    def mark_reviewed(self, document_id: str) -> None:
        """A person has checked this document: it no longer needs review."""
        with self._database.connection as connection:
            connection.execute(
                "UPDATE summaries SET needs_review = 0 WHERE document_id = ?", (document_id,)
            )
            self._touch(document_id)

    def touch(self, document_id: str) -> None:
        with self._database.connection:
            self._touch(document_id)

    def _touch(self, document_id: str) -> None:
        self._database.connection.execute(
            "UPDATE documents SET changed_at = ? WHERE id = ?",
            (_timestamp(datetime.now(UTC)), document_id),
        )

    def corrected_pages(self, document_id: str) -> list[ExtractedPage]:
        """The pages somebody has edited, for the badge on a document."""
        rows = self._database.connection.execute(
            """
            SELECT * FROM pages
            WHERE document_id = ? AND corrected_at IS NOT NULL
            ORDER BY number
            """,
            (document_id,),
        ).fetchall()
        return [_page_from_row(row) for row in rows]

    # --- statements, without a transaction of their own ---------------------

    def _write_document(self, document: Document) -> None:
        self._database.connection.execute(
            """
            INSERT INTO documents (
                id, path, sha256, file_type, size_bytes, modified_at, title,
                language, category, status, error, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                path = excluded.path,
                sha256 = excluded.sha256,
                file_type = excluded.file_type,
                size_bytes = excluded.size_bytes,
                modified_at = excluded.modified_at,
                title = excluded.title,
                language = excluded.language,
                category = excluded.category,
                status = excluded.status,
                error = excluded.error
            """,
            (
                document.id,
                str(document.path),
                document.sha256,
                document.file_type.value,
                document.size_bytes,
                _timestamp(document.modified_at),
                document.title,
                document.language,
                document.category,
                document.status.value,
                document.error,
                _timestamp(document.created_at),
            ),
        )

    def _write_pages(self, document_id: str, pages: Sequence[ExtractedPage]) -> None:
        self._database.connection.execute("DELETE FROM pages WHERE document_id = ?", (document_id,))
        self._database.connection.executemany(
            """
            INSERT INTO pages (document_id, number, text, ocr_used, ocr_confidence, ocr_words)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    document_id,
                    page.number,
                    page.text,
                    int(page.ocr_used),
                    page.ocr_confidence,
                    # NULL, not "[]", when nothing read this page: absent and empty differ.
                    json.dumps([word.model_dump() for word in page.ocr_words])
                    if page.ocr_words
                    else None,
                )
                for page in pages
            ],
        )

    def _write_chunks(self, document_id: str, chunks: Sequence[Chunk]) -> None:
        """Make `chunks` the document's chunks.

        A chunk whose id is already stored is updated in place rather than deleted
        and re-inserted. Its row -- and so its seq, its vector and the entity
        mentions that cite it -- survives. Re-chunking after an OCR correction relies
        on that (ingest_service._chunk): deleting every row cascaded away all of the
        document's mentions for a one-word fix.
        """
        connection = self._database.connection
        stored = {
            row["id"]
            for row in connection.execute(
                "SELECT id FROM chunks WHERE document_id = ?", (document_id,)
            ).fetchall()
        }
        wanted = {chunk.id for chunk in chunks}
        connection.executemany(
            "DELETE FROM chunks WHERE id = ?", [(chunk_id,) for chunk_id in stored - wanted]
        )
        kept = [chunk for chunk in chunks if chunk.id in stored]
        # (document_id, idx) is UNIQUE and a kept chunk may move to an index another
        # kept one still holds, so every kept row steps out of the way first.
        connection.executemany(
            "UPDATE chunks SET idx = ? WHERE id = ?",
            [(-1 - chunk.index, chunk.id) for chunk in kept],
        )
        connection.executemany(
            "UPDATE chunks SET idx = ?, page_start = ?, page_end = ?, token_count = ? WHERE id = ?",
            [
                (chunk.index, chunk.page_start, chunk.page_end, chunk.token_count, chunk.id)
                for chunk in kept
            ],
        )
        chunks = [chunk for chunk in chunks if chunk.id not in stored]
        self._database.connection.executemany(
            """
            INSERT INTO chunks (id, document_id, idx, text, page_start, page_end, token_count)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    chunk.id,
                    document_id,
                    chunk.index,
                    chunk.text,
                    chunk.page_start,
                    chunk.page_end,
                    chunk.token_count,
                )
                for chunk in chunks
            ],
        )

    def _write_summary(self, summary: Summary) -> None:
        self._database.connection.execute(
            """
            INSERT INTO summaries (
                document_id, short, detailed, key_points, keywords, model,
                confidence, needs_review, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(document_id) DO UPDATE SET
                short = excluded.short,
                detailed = excluded.detailed,
                key_points = excluded.key_points,
                keywords = excluded.keywords,
                model = excluded.model,
                confidence = excluded.confidence,
                needs_review = excluded.needs_review,
                created_at = excluded.created_at
            """,
            (
                summary.document_id,
                summary.short,
                summary.detailed,
                json.dumps(summary.key_points),
                json.dumps(summary.keywords),
                summary.model,
                summary.confidence,
                int(summary.needs_review),
                _timestamp(summary.created_at),
            ),
        )
        self._write_keywords(summary.document_id, summary.keywords)

    def _write_keywords(self, document_id: str, keywords: Sequence[str]) -> None:
        """Mirror the JSON column into the join table, so "which other documents use
        this keyword" is an index hit rather than a scan of every summary."""
        self._database.connection.execute(
            "DELETE FROM document_keywords WHERE document_id = ?", (document_id,)
        )
        cleaned = [keyword.strip() for keyword in keywords if keyword.strip()]
        if not cleaned:
            return
        self._database.connection.executemany(
            "INSERT OR IGNORE INTO keywords (keyword) VALUES (?)",
            [(keyword,) for keyword in cleaned],
        )
        # keywords.keyword is UNIQUE COLLATE NOCASE, so this reuses the existing row
        # for a keyword that differs only in case.
        self._database.connection.executemany(
            """
            INSERT OR IGNORE INTO document_keywords (document_id, keyword_id)
            SELECT ?, id FROM keywords WHERE keyword = ?
            """,
            [(document_id, keyword) for keyword in cleaned],
        )


class SqliteJobRepository:
    """The jobs table: one row per (document, stage).

    This is the only record that outlives the process, so the runner writes to it
    around every stage rather than at the end of a document. Calls arrive from the
    runner's worker pool, each on that worker's own connection.
    """

    def __init__(self, database: Database) -> None:
        self._database = database

    def mark(
        self,
        document_id: str,
        stage: str,
        status: JobStatus,
        *,
        attempts: int = 0,
        error: str | None = None,
    ) -> None:
        with self._database.connection:
            self._database.connection.execute(
                """
                INSERT INTO jobs (document_id, stage, status, attempts, error, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(document_id, stage) DO UPDATE SET
                    status = excluded.status,
                    attempts = excluded.attempts,
                    error = excluded.error,
                    updated_at = excluded.updated_at
                """,
                (
                    document_id,
                    str(stage),
                    status.value,
                    attempts,
                    error,
                    _timestamp(datetime.now(UTC)),
                ),
            )

    def completed_stages(self, document_id: str) -> set[str]:
        rows = self._database.connection.execute(
            "SELECT stage FROM jobs WHERE document_id = ? AND status = ?",
            (document_id, JobStatus.DONE.value),
        ).fetchall()
        return {row["stage"] for row in rows}

    def reset_running(self) -> int:
        """Nothing is running in a process that has only just started, so a row that
        says otherwise was left by a run that was killed. Those go back to pending
        instead of being treated as finished and silently skipped."""
        with self._database.connection:
            cursor = self._database.connection.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE status = ?",
                (
                    JobStatus.PENDING.value,
                    _timestamp(datetime.now(UTC)),
                    JobStatus.RUNNING.value,
                ),
            )
        return cursor.rowcount

    def list_jobs(self, document_id: str) -> list[JobRecord]:
        rows = self._database.connection.execute(
            "SELECT * FROM jobs WHERE document_id = ? ORDER BY stage", (document_id,)
        ).fetchall()
        return [
            JobRecord(
                document_id=row["document_id"],
                stage=row["stage"],
                status=JobStatus(row["status"]),
                attempts=row["attempts"],
                error=row["error"],
                updated_at=datetime.fromisoformat(row["updated_at"]),
            )
            for row in rows
        ]


class SqliteSavedSearchRepository:
    """The saved_searches table (OA-27).

    Filters travel as JSON and come back as a `SearchFilters`, not a dict: the
    service hands them straight to `search()`, and a dict would fail there rather
    than here, a long way from the row that caused it.
    """

    def __init__(self, database: Database) -> None:
        self._database = database

    def save(self, search: SavedSearch) -> SavedSearch:
        """Store a search, or update the one already under that name.

        Re-saving under a name you have used means "update that one". The original
        id and created date survive, so anything already pointing at the saved
        search keeps working and "when did I first save this" stays true.
        """
        with self._database.connection as connection:
            connection.execute(
                """
                INSERT INTO saved_searches (id, name, query, mode, filters, match, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (name) DO UPDATE SET
                    query = excluded.query,
                    mode = excluded.mode,
                    filters = excluded.filters,
                    match = excluded.match
                """,
                (
                    search.id,
                    search.name,
                    search.query,
                    search.mode.value,
                    search.filters.model_dump_json(),
                    search.match.model_dump_json(),
                    _timestamp(search.created_at),
                ),
            )
            row = connection.execute(
                "SELECT * FROM saved_searches WHERE name = ?", (search.name,)
            ).fetchone()
        return _saved_search_from_row(row)

    def get(self, name: str) -> SavedSearch | None:
        row = self._database.connection.execute(
            "SELECT * FROM saved_searches WHERE name = ?", (name,)
        ).fetchone()
        return _saved_search_from_row(row) if row else None

    def list_all(self) -> list[SavedSearch]:
        """Newest first, the way the Search screen lists them."""
        rows = self._database.connection.execute(
            "SELECT * FROM saved_searches ORDER BY created_at DESC, name"
        ).fetchall()
        return [_saved_search_from_row(row) for row in rows]

    def delete(self, name: str) -> bool:
        """Remove one and say whether there was anything to remove."""
        with self._database.connection as connection:
            cursor = connection.execute("DELETE FROM saved_searches WHERE name = ?", (name,))
        return cursor.rowcount > 0


def _rewrite_from_row(row: sqlite3.Row) -> DocumentRewrite:
    return DocumentRewrite(
        id=row["id"],
        document_id=row["document_id"],
        structured_text=row["structured_text"],
        level=RewriteLevel(row["level"]),
        language=row["language"],
        model=row["model"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )


class SqliteRewriteRepository:
    """The document_rewrites table: a document's own writing, restructured.

    Rows accumulate rather than replace. A document can be rewritten again by a
    different model or at a different level, and keeping the earlier attempt is what
    lets someone compare them -- and what keeps the original untouched by definition,
    since nothing here writes to `documents` or `pages` at all.
    """

    def __init__(self, database: Database) -> None:
        self._database = database

    def save(self, rewrite: DocumentRewrite) -> DocumentRewrite:
        with self._database.connection as connection:
            connection.execute(
                """
                INSERT INTO document_rewrites
                    (id, document_id, structured_text, level, language, model, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rewrite.id,
                    rewrite.document_id,
                    rewrite.structured_text,
                    rewrite.level.value,
                    rewrite.language,
                    rewrite.model,
                    _timestamp(rewrite.created_at),
                ),
            )
        return rewrite

    def list_for(self, document_id: str) -> list[DocumentRewrite]:
        rows = self._database.connection.execute(
            """
            SELECT * FROM document_rewrites
            WHERE document_id = ? ORDER BY created_at DESC, id
            """,
            (document_id,),
        ).fetchall()
        return [_rewrite_from_row(row) for row in rows]

    def get(self, rewrite_id: str) -> DocumentRewrite | None:
        row = self._database.connection.execute(
            "SELECT * FROM document_rewrites WHERE id = ?", (rewrite_id,)
        ).fetchone()
        return _rewrite_from_row(row) if row else None


class SqliteImportRunRepository:
    """Implements ImportRunRepository."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def record(self, run: ImportRun) -> None:
        with self._database.connection as connection:
            connection.execute(
                """
                INSERT INTO import_runs (
                    source, finished_at, files, imported, skipped, needs_password,
                    failed, cancelled
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.source,
                    _timestamp(run.finished_at),
                    run.files,
                    run.imported,
                    run.skipped,
                    run.needs_password,
                    run.failed,
                    int(run.cancelled),
                ),
            )

    def last(self) -> ImportRun | None:
        row = self._database.connection.execute(
            "SELECT * FROM import_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return ImportRun(
            source=row["source"],
            finished_at=datetime.fromisoformat(row["finished_at"]),
            files=row["files"],
            imported=row["imported"],
            skipped=row["skipped"],
            needs_password=row["needs_password"],
            failed=row["failed"],
            cancelled=bool(row["cancelled"]),
        )
