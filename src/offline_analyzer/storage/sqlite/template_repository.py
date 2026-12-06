"""The template library: templates, template_versions and template_fields
(0023_templates.sql).

Its own module, like chat_repository.py: a template is not a document of the library
and shares none of its tables.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from offline_analyzer.core.models import (
    FieldLocation,
    FileType,
    Template,
    TemplateField,
    TemplateProfile,
    TemplateVersion,
)
from offline_analyzer.storage.sqlite.database import Database


def _timestamp(value: datetime) -> str:
    """ISO-8601 in UTC, as every repository here writes one."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


class SqliteTemplateRepository:
    """Implements the TemplateRepository port.

    Holds the `Database` rather than a connection, like every other repository here,
    so it keeps working when called from a worker thread.
    """

    def __init__(self, database: Database) -> None:
        self._database = database

    # --- writing ------------------------------------------------------------

    def add(self, template: Template, version: TemplateVersion) -> Template:
        """The template and its first version in one transaction: a template with
        no file is a row nobody can open."""
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO templates (id, name, category, file_type, archived, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    template.id,
                    template.name,
                    template.category,
                    template.file_type.value,
                    int(template.archived),
                    _timestamp(template.created_at),
                    _timestamp(template.updated_at),
                ),
            )
            self._insert_version(connection, version.model_copy(update={"number": 1}))
        return template.model_copy(update={"versions": [self._version(version.id)]})

    def add_version(self, version: TemplateVersion) -> TemplateVersion:
        """Numbered after the template's last version, whatever `version.number`
        says, and the template moves to the top of the list."""
        with self._database.connection as connection:
            last = connection.execute(
                "SELECT COALESCE(MAX(number), 0) FROM template_versions WHERE template_id = ?",
                (version.template_id,),
            ).fetchone()[0]
            numbered = version.model_copy(update={"number": int(last) + 1})
            self._insert_version(connection, numbered)
            connection.execute(
                "UPDATE templates SET updated_at = ? WHERE id = ?",
                (_timestamp(numbered.created_at), version.template_id),
            )
        return self._version(numbered.id)

    def save(self, template: Template) -> Template:
        updated = template.model_copy(update={"updated_at": datetime.now(UTC)})
        with self._database.connection as connection:
            connection.execute(
                "UPDATE templates SET name = ?, category = ?, archived = ?, updated_at = ? "
                "WHERE id = ?",
                (
                    updated.name,
                    updated.category,
                    int(updated.archived),
                    _timestamp(updated.updated_at),
                    updated.id,
                ),
            )
        return updated

    def save_fields(self, version_id: str, fields: Sequence[TemplateField]) -> None:
        """All of a version's fields at once, replacing what was there: what the
        reader found is the whole answer, not an addition to the last one."""
        with self._database.connection as connection:
            connection.execute("DELETE FROM template_fields WHERE version_id = ?", (version_id,))
            connection.executemany(
                "INSERT INTO template_fields (version_id, idx, key, label, kind, required, "
                "leave_blank, columns, locations) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        version_id,
                        index,
                        item.key,
                        item.label,
                        item.kind.value,
                        int(item.required),
                        int(item.leave_blank),
                        json.dumps(item.columns, ensure_ascii=False),
                        json.dumps(
                            [location.model_dump(mode="json") for location in item.locations],
                            ensure_ascii=False,
                        ),
                    )
                    for index, item in enumerate(fields)
                ],
            )

    def delete(self, template_id: str) -> bool:
        """The template and its versions (their fields go by cascade). Projects started
        from it must be deleted first: they are pinned to its versions."""
        with self._database.connection as connection:
            connection.execute(
                "DELETE FROM template_versions WHERE template_id = ?", (template_id,)
            )
            cursor = connection.execute("DELETE FROM templates WHERE id = ?", (template_id,))
        return cursor.rowcount > 0

    def save_profile(self, version_id: str, profile: TemplateProfile | None) -> None:
        with self._database.connection as connection:
            connection.execute(
                "UPDATE template_versions SET profile = ? WHERE id = ?",
                (profile.model_dump_json() if profile else None, version_id),
            )

    def _insert_version(self, connection: sqlite3.Connection, version: TemplateVersion) -> None:
        connection.execute(
            "INSERT INTO template_versions (id, template_id, number, path, sha256, "
            "original_name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                version.id,
                version.template_id,
                version.number,
                version.path.as_posix(),
                version.sha256,
                version.original_name,
                _timestamp(version.created_at),
            ),
        )

    # --- reading ------------------------------------------------------------

    def get(self, template_id: str) -> Template | None:
        connection = self._database.connection
        row = connection.execute("SELECT * FROM templates WHERE id = ?", (template_id,)).fetchone()
        if row is None:
            return None
        ids = connection.execute(
            "SELECT id FROM template_versions WHERE template_id = ? ORDER BY number",
            (template_id,),
        ).fetchall()
        return _template_from_row(row).model_copy(
            update={"versions": [self._version(r["id"]) for r in ids]}
        )

    def version_by_hash(self, sha256: str) -> TemplateVersion | None:
        """The oldest version holding this file, so an upload is matched to the
        template it first came in as rather than to a duplicate made of it later."""
        row = self._database.connection.execute(
            "SELECT id FROM template_versions WHERE sha256 = ? ORDER BY created_at LIMIT 1",
            (sha256,),
        ).fetchone()
        return self._version(row["id"]) if row else None

    def list_templates(
        self, *, category: str | None = None, include_archived: bool = False
    ) -> list[Template]:
        query = "SELECT * FROM templates WHERE (? IS NULL OR category = ?)"
        if not include_archived:
            query += " AND archived = 0"
        rows = self._database.connection.execute(
            query + " ORDER BY updated_at DESC, created_at DESC", (category, category)
        ).fetchall()
        return [_template_from_row(row) for row in rows]

    def _version(self, version_id: str) -> TemplateVersion:
        connection = self._database.connection
        row = connection.execute(
            "SELECT * FROM template_versions WHERE id = ?", (version_id,)
        ).fetchone()
        fields = connection.execute(
            "SELECT * FROM template_fields WHERE version_id = ? ORDER BY idx", (version_id,)
        ).fetchall()
        return TemplateVersion(
            id=row["id"],
            template_id=row["template_id"],
            number=row["number"],
            path=Path(row["path"]),
            sha256=row["sha256"],
            original_name=row["original_name"],
            created_at=datetime.fromisoformat(row["created_at"]),
            fields=[_field_from_row(field) for field in fields],
            profile=TemplateProfile.model_validate_json(row["profile"]) if row["profile"] else None,
        )


def _template_from_row(row: sqlite3.Row) -> Template:
    return Template(
        id=row["id"],
        name=row["name"],
        category=row["category"],
        file_type=FileType(row["file_type"]),
        archived=bool(row["archived"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _field_from_row(row: sqlite3.Row) -> TemplateField:
    return TemplateField(
        key=row["key"],
        label=row["label"],
        kind=row["kind"],
        required=bool(row["required"]),
        leave_blank=bool(row["leave_blank"]),
        columns=json.loads(row["columns"]),
        locations=[FieldLocation(**location) for location in json.loads(row["locations"])],
    )
