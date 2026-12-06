"""Smart suggestions (TF32): project_suggestions (0031_project_suggestions.sql)."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime

from offline_analyzer.core.models import ProjectSuggestion
from offline_analyzer.storage.sqlite.database import Database


class SqliteSuggestionRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    def suggestions(self, project_id: str) -> list[ProjectSuggestion]:
        rows = self._database.connection.execute(
            "SELECT * FROM project_suggestions WHERE project_id = ? ORDER BY created_at, rowid",
            (project_id,),
        ).fetchall()
        return [_from_row(row) for row in rows]

    def get(self, suggestion_id: str) -> ProjectSuggestion | None:
        row = self._database.connection.execute(
            "SELECT * FROM project_suggestions WHERE id = ?", (suggestion_id,)
        ).fetchone()
        return _from_row(row) if row else None

    def replace_pending(self, project_id: str, made: Sequence[ProjectSuggestion]) -> None:
        with self._database.connection as connection:
            connection.execute(
                "DELETE FROM project_suggestions WHERE project_id = ? AND status = 'pending'",
                (project_id,),
            )
            connection.executemany(
                "INSERT INTO project_suggestions (id, project_id, kind, key, note, proposed, "
                "status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        s.id,
                        s.project_id,
                        s.kind,
                        s.key,
                        s.note,
                        s.proposed,
                        s.status,
                        s.created_at.astimezone(UTC).isoformat(),
                    )
                    for s in made
                ],
            )

    def set_status(self, suggestion_id: str, status: str) -> ProjectSuggestion:
        with self._database.connection as connection:
            connection.execute(
                "UPDATE project_suggestions SET status = ? WHERE id = ?", (status, suggestion_id)
            )
        found = self.get(suggestion_id)
        assert found is not None
        return found


def _from_row(row: sqlite3.Row) -> ProjectSuggestion:
    return ProjectSuggestion(
        id=row["id"],
        project_id=row["project_id"],
        kind=row["kind"],
        key=row["key"],
        note=row["note"],
        proposed=row["proposed"],
        status=row["status"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )
