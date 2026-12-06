"""The documents' tables as rows, and the day each document is dated
(0036_records.sql): what services/records.py reads its answers from."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from offline_analyzer.storage.sqlite.database import Database

#: SQLite's limit on the values of one statement is far above this; the lists here are
#: the words of one question.
_MANY = 500


@dataclass(frozen=True, slots=True)
class TableOf:
    """One table of a document, as it was read from a page."""

    page: int
    position: int
    header: list[str]
    kind: str
    #: Each row: its own date (or None) and its cells.
    rows: list[tuple[date | None, list[str]]]
    #: The cells worth finding by what they say: (row, column, folded value).
    named: list[tuple[int, int, str]]


@dataclass(frozen=True, slots=True)
class RecordRow:
    document_id: str
    table_id: int
    kind: str
    header: list[str]
    row: int
    day: date | None
    cells: list[str]


@dataclass(frozen=True, slots=True)
class DatedDocument:
    document_id: str
    day: date
    head: str


class SqliteRecordStore:
    def __init__(self, database: Database) -> None:
        self._database = database

    # --- writing ----------------------------------------------------------------

    def unread(self, reading: int = 1) -> list[str]:
        """The documents with pages whose tables are not kept yet, were kept before a
        person last changed the document, or were kept by an earlier `reading` of the
        documents than this one (0038: what is read of a document grew)."""
        rows = self._database.connection.execute(
            """
            SELECT d.id FROM documents d
            LEFT JOIN record_documents r ON r.document_id = d.id
            WHERE EXISTS (SELECT 1 FROM pages p WHERE p.document_id = d.id)
              AND (r.document_id IS NULL
                   OR r.reading < ?
                   OR (d.changed_at IS NOT NULL AND d.changed_at > r.indexed_at))
            ORDER BY d.id
            """,
            (reading,),
        ).fetchall()
        return [row[0] for row in rows]

    def write(
        self,
        document_id: str,
        day: date | None,
        head: str,
        tables: Sequence[TableOf],
        reading: int = 1,
    ) -> None:
        """Keep one document's date and tables, in place of what was kept of it."""
        self.write_many([(document_id, day, head, tables)], reading)

    def write_many(
        self,
        documents: Iterable[tuple[str, date | None, str, Sequence[TableOf]]],
        reading: int = 1,
    ) -> None:
        """Keep several documents' dates and tables in one transaction: a commit a
        document made reading a library of four thousand take over a minute."""
        with self._database.connection as connection:
            for document_id, day, head, tables in documents:
                connection.execute(
                    "DELETE FROM record_tables WHERE document_id = ?", (document_id,)
                )
                connection.execute(
                    "INSERT OR REPLACE INTO record_documents "
                    "(document_id, day, head, indexed_at, reading) VALUES (?, ?, ?, ?, ?)",
                    (document_id, _iso(day), head, datetime.now(UTC).isoformat(), reading),
                )
                for table in tables:
                    table_id = connection.execute(
                        "INSERT INTO record_tables (document_id, page, position, header, kind) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            document_id,
                            table.page,
                            table.position,
                            json.dumps(table.header, ensure_ascii=False),
                            table.kind,
                        ),
                    ).lastrowid
                    connection.executemany(
                        "INSERT INTO record_rows (table_id, row, day, cells) VALUES (?, ?, ?, ?)",
                        [
                            (
                                table_id,
                                n,
                                _iso(row_day or day),
                                json.dumps(cells, ensure_ascii=False),
                            )
                            for n, (row_day, cells) in enumerate(table.rows, 1)
                        ],
                    )
                    connection.executemany(
                        "INSERT OR IGNORE INTO record_cells (value, table_id, row, col) "
                        "VALUES (?, ?, ?, ?)",
                        [(value, table_id, row, col) for row, col, value in table.named],
                    )

    # --- reading ----------------------------------------------------------------

    def counts(self) -> tuple[int, int, int]:
        """Documents read, tables and rows kept."""
        connection = self._database.connection
        return (
            int(connection.execute("SELECT COUNT(*) FROM record_documents").fetchone()[0]),
            int(connection.execute("SELECT COUNT(*) FROM record_tables").fetchone()[0]),
            int(connection.execute("SELECT COUNT(*) FROM record_rows").fetchone()[0]),
        )

    def any_between(self, start: date, end: date) -> bool:
        """Whether any row or document is dated in the period: the cheap question asked
        before anything else is done for a question that names dates."""
        connection = self._database.connection
        days = (_iso(start), _iso(end))
        return (
            connection.execute(
                "SELECT 1 FROM record_rows WHERE day BETWEEN ? AND ? LIMIT 1", days
            ).fetchone()
            is not None
            or connection.execute(
                "SELECT 1 FROM record_documents WHERE day BETWEEN ? AND ? LIMIT 1", days
            ).fetchone()
            is not None
        )

    def rows_between(self, start: date, end: date) -> Iterator[RecordRow]:
        """Every row dated in the period, oldest first."""
        cursor = self._database.connection.execute(
            """
            SELECT t.document_id, t.id, t.kind, t.header, r.row, r.day, r.cells
            FROM record_rows r JOIN record_tables t ON t.id = r.table_id
            WHERE r.day BETWEEN ? AND ?
            ORDER BY r.day, t.document_id, t.id, r.row
            """,
            (_iso(start), _iso(end)),
        )
        return _rows(cursor)

    def all_rows(self) -> Iterator[RecordRow]:
        """Every row there is, dated or not, oldest first: a question that names no
        period asks about all of them."""
        cursor = self._database.connection.execute(
            """
            SELECT t.document_id, t.id, t.kind, t.header, r.row, r.day, r.cells
            FROM record_rows r JOIN record_tables t ON t.id = r.table_id
            ORDER BY r.day, t.document_id, t.id, r.row
            """
        )
        return _rows(cursor)

    def headers(self) -> list[list[str]]:
        """Every different header there is: the columns of the tables, the headings of
        the forms."""
        rows = self._database.connection.execute("SELECT DISTINCT header FROM record_tables")
        return [json.loads(row[0]) for row in rows]

    def repeated(self, documents: int) -> bool:
        """Whether some kind of table is written in at least `documents` documents: a
        library of records -- the same list, the same report, time after time -- and
        not one of documents that each have a table of their own."""
        return (
            self._database.connection.execute(
                "SELECT 1 FROM record_tables GROUP BY kind "
                "HAVING COUNT(DISTINCT document_id) >= ? LIMIT 1",
                (documents,),
            ).fetchone()
            is not None
        )

    def rows_holding(self, value: str) -> Iterator[RecordRow]:
        """Every row with a cell that is `value` (folded), oldest first."""
        cursor = self._database.connection.execute(
            """
            SELECT DISTINCT t.document_id, t.id, t.kind, t.header, r.row, r.day, r.cells
            FROM record_cells c
            JOIN record_rows r ON r.table_id = c.table_id AND r.row = c.row
            JOIN record_tables t ON t.id = c.table_id
            WHERE c.value = ?
            ORDER BY r.day, t.document_id, t.id, r.row
            """,
            (value,),
        )
        return _rows(cursor)

    def known(self, values: Collection[str]) -> set[str]:
        """Which of `values` (folded) are a cell of some table."""
        found: set[str] = set()
        wanted = list(values)
        for at in range(0, len(wanted), _MANY):
            part = wanted[at : at + _MANY]
            marks = ",".join("?" * len(part))
            found.update(
                row[0]
                for row in self._database.connection.execute(
                    f"SELECT DISTINCT value FROM record_cells WHERE value IN ({marks})", part
                )
            )
        return found

    def documents_between(self, start: date, end: date) -> list[DatedDocument]:
        """The documents dated in the period, oldest first."""
        rows = self._database.connection.execute(
            "SELECT document_id, day, head FROM record_documents "
            "WHERE day BETWEEN ? AND ? ORDER BY day, document_id",
            (_iso(start), _iso(end)),
        ).fetchall()
        return [DatedDocument(row[0], date.fromisoformat(row[1]), row[2]) for row in rows]

    def head_holds(
        self, forms: Sequence[str], *, kind: str | None = None, whole: bool = False
    ) -> bool:
        """Whether any document's title or opening lines say one of `forms` (folded) --
        any document with a table of `kind`, when one is given; as a `whole` word, with
        or without the article, when asked."""
        connection = self._database.connection
        said = "instr(' ' || d.head || ' ', ?) > 0" if whole else "instr(d.head, ?) > 0"
        wanted = [f" {a}{form} " for form in forms for a in ("", "ال")] if whole else list(forms)
        if kind is None:
            sql = f"SELECT 1 FROM record_documents d WHERE {said} LIMIT 1"
            return any(connection.execute(sql, (form,)).fetchone() is not None for form in wanted)
        sql = (
            "SELECT 1 FROM record_documents d "
            "JOIN record_tables t ON t.document_id = d.document_id "
            f"WHERE t.kind = ? AND {said} LIMIT 1"
        )
        return any(connection.execute(sql, (kind, form)).fetchone() is not None for form in wanted)

    def days(self, document_ids: Collection[str]) -> dict[str, date]:
        """The day each of the documents is dated, for those that give one."""
        found: dict[str, date] = {}
        wanted = list(document_ids)
        for at in range(0, len(wanted), _MANY):
            part = wanted[at : at + _MANY]
            marks = ",".join("?" * len(part))
            found.update(
                (row[0], date.fromisoformat(row[1]))
                for row in self._database.connection.execute(
                    "SELECT document_id, day FROM record_documents "
                    f"WHERE day IS NOT NULL AND document_id IN ({marks})",
                    part,
                )
            )
        return found

    def heads(self, document_ids: Collection[str]) -> dict[str, str]:
        """Each document's title and opening lines, folded."""
        found: dict[str, str] = {}
        wanted = list(document_ids)
        for at in range(0, len(wanted), _MANY):
            part = wanted[at : at + _MANY]
            marks = ",".join("?" * len(part))
            found.update(
                (row[0], row[1])
                for row in self._database.connection.execute(
                    "SELECT document_id, head FROM record_documents "
                    f"WHERE document_id IN ({marks})",
                    part,
                )
            )
        return found


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def _rows(cursor: Iterator[tuple[str, int, str, str, int, str | None, str]]) -> Iterator[RecordRow]:
    headers: dict[int, list[str]] = {}
    for document_id, table_id, kind, header, row, day, cells in cursor:
        if table_id not in headers:
            headers[table_id] = json.loads(header)
        yield RecordRow(
            document_id=document_id,
            table_id=table_id,
            kind=kind,
            header=headers[table_id],
            row=row,
            day=date.fromisoformat(day) if day else None,
            cells=json.loads(cells),
        )
