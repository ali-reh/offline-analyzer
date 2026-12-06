"""SQLite connection factory and forward-only migrations (storage/sqlite/migrations/NNNN_*.sql)."""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Collection
from contextlib import suppress
from pathlib import Path

from offline_analyzer.config.paths import package_root
from offline_analyzer.processing.cleaning import search_index_text

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = package_root() / "storage" / "sqlite" / "migrations"

#: Migrations that need an optional extension, and the import that provides it.
#: Skipped (and left unrecorded, so they run later) on a build without it.
OPTIONAL_MIGRATIONS = {"0004_vectors.sql": "sqlite_vec"}


def connect(db_file: Path) -> sqlite3.Connection:
    db_file.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread is off because `Database` below hands connections out per
    # thread and closes them all from whichever thread shuts the app down.
    conn = sqlite3.connect(db_file, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    # Per connection, not per database: every connection has to set these itself or
    # cascades quietly stop working on it.
    conn.execute("PRAGMA foreign_keys=ON")
    # SQLite allows one writer at a time. Without this a second writer fails outright
    # with "database is locked"; with it, it waits its turn.
    conn.execute("PRAGMA busy_timeout=5000")
    register_functions(conn)
    load_vector_extension(conn)
    return conn


def register_functions(conn: sqlite3.Connection) -> None:
    """SQL functions the schema's triggers call. Per connection, like the pragmas:
    the substring index (0012) is written through oa_search_fold, so any connection
    that writes chunks needs it -- which is every connection this app opens."""
    conn.create_function("oa_search_fold", 1, _search_fold, deterministic=True)


def _search_fold(text: str | None) -> str | None:
    return search_index_text(text) if text is not None else None


def load_vector_extension(conn: sqlite3.Connection) -> bool:
    """Load sqlite-vec, and say whether it is there.

    It is an optional extra, and everything except semantic search works without it,
    so a build that lacks it degrades rather than refusing to start. The extension has
    to be loaded on every connection, not once per database: it is a per-connection
    module registration, and `Database` hands out one connection per thread.
    """
    try:
        import sqlite_vec
    except ImportError:
        return False
    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
    except (AttributeError, sqlite3.OperationalError) as exc:
        # AttributeError: a Python built without extension loading at all.
        logger.warning("sqlite-vec could not be loaded (%s); semantic search is off", exc)
        return False
    else:
        return True
    finally:
        with suppress(AttributeError):
            conn.enable_load_extension(False)


class Database:
    """One connection per thread, all on the same file.

    The job runner processes documents on a worker pool, and a stage writes its own
    pages and chunks from whichever worker picked the document up. Sharing a single
    connection across those threads would let two of them interleave a transaction,
    so each thread gets its own and SQLite's WAL journal does the rest: readers run
    while a writer works, and a second writer waits on busy_timeout.

    This assumes a real file. A ":memory:" database would give every thread its own
    empty copy, which is why nothing here takes one.
    """

    def __init__(self, db_file: Path) -> None:
        self._db_file = db_file
        self._local = threading.local()
        self._opened: list[sqlite3.Connection] = []
        self._lock = threading.Lock()

    @property
    def file(self) -> Path:
        return self._db_file

    @property
    def connection(self) -> sqlite3.Connection:
        """The calling thread's connection, opened on first use."""
        existing: sqlite3.Connection | None = getattr(self._local, "connection", None)
        if existing is not None:
            return existing
        conn = connect(self._db_file)
        self._local.connection = conn
        with self._lock:
            self._opened.append(conn)
        return conn

    def migrate(self) -> list[str]:
        """Run on the calling thread before any worker opens a connection of its own."""
        return migrate(self.connection, skip=unavailable_migrations())

    @property
    def has_vectors(self) -> bool:
        """Whether semantic search can run here: the extension is loaded and the
        table its migration creates exists."""
        row = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chunk_vectors'"
        ).fetchone()
        return row is not None and load_vector_extension(self.connection)

    def switch(self, db_file: Path) -> None:
        """Work on another database file from now on: every repository holding this
        Database follows, because each resolves its connection per call. Only with
        nothing running -- a worker mid-query would lose its connection."""
        self.close()
        self._db_file = db_file

    def close(self) -> None:
        with self._lock:
            opened, self._opened = self._opened, []
        for conn in opened:
            conn.close()
        # Threads that had a connection must open a fresh one rather than reuse a
        # closed handle if this Database is used again.
        self._local = threading.local()


def migrate(conn: sqlite3.Connection, skip: Collection[str] = ()) -> list[str]:
    """Run every migration not yet applied, in filename order.

    A skipped migration is not recorded, so installing the extension it needs and
    re-running picks it up: the schema catches up rather than staying permanently one
    step behind.
    """
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY)")
    applied = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
    ran: list[str] = []
    for script in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if script.name in applied:
            continue
        if script.name in skip:
            logger.info("Skipping %s: it needs an extension this build does not have", script.name)
            continue
        with conn:
            conn.executescript(script.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations (name) VALUES (?)", (script.name,))
        ran.append(script.name)
    return ran


def unavailable_migrations() -> set[str]:
    """Optional migrations this build cannot run, because their extension is missing."""
    missing: set[str] = set()
    for name, module in OPTIONAL_MIGRATIONS.items():
        try:
            __import__(module)
        except ImportError:
            missing.add(name)
    return missing
