"""The user's profile (TF29): user_profile (0029_user_profile.sql)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from offline_analyzer.core.models import ProfileEntry
from offline_analyzer.storage.sqlite.database import Database


class SqliteProfileRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    def entries(self) -> list[ProfileEntry]:
        rows = self._database.connection.execute(
            "SELECT * FROM user_profile ORDER BY label COLLATE NOCASE"
        ).fetchall()
        return [
            ProfileEntry(
                key=row["key"],
                label=row["label"],
                value=json.loads(row["value"]),
                updated_at=datetime.fromisoformat(row["updated_at"]),
            )
            for row in rows
        ]

    def save(self, entry: ProfileEntry) -> ProfileEntry:
        stamp = entry.updated_at.astimezone(UTC).isoformat()
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO user_profile (key, label, value, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET label = excluded.label, "
                "value = excluded.value, updated_at = excluded.updated_at",
                (entry.key, entry.label, json.dumps(entry.value, ensure_ascii=False), stamp),
            )
        return entry

    def delete(self, key: str) -> bool:
        with self._database.connection as connection:
            done = connection.execute("DELETE FROM user_profile WHERE key = ?", (key,))
        return done.rowcount > 0

    def clear(self) -> int:
        with self._database.connection as connection:
            done = connection.execute("DELETE FROM user_profile")
        return done.rowcount
