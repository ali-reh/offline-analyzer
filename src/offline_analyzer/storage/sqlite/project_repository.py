"""Fill projects: fill_projects and the tables it owns, project_sources,
project_fields, project_messages and project_versions (0023_templates.sql).

Deleting a project takes everything it owns by cascade; the template it was started
from is never touched (template_repository.py).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from offline_analyzer.core.models import (
    ExtractedPage,
    FieldStatus,
    FieldValue,
    FillProject,
    OutputIssue,
    ProjectExport,
    ProjectMessage,
    ProjectSource,
    ProjectStatus,
    ProjectVersion,
    SourceKind,
)
from offline_analyzer.storage.sqlite.database import Database


def _timestamp(value: datetime) -> str:
    """ISO-8601 in UTC, as every repository here writes one."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _now() -> str:
    return _timestamp(datetime.now(UTC))


class SqliteProjectRepository:
    """Implements the ProjectRepository port.

    Holds the `Database` rather than a connection, like every other repository here,
    so it keeps working when called from a worker thread. Every write moves the
    project's updated_at, so the project last worked on is first in the list.
    """

    def __init__(self, database: Database) -> None:
        self._database = database

    # --- the project --------------------------------------------------------

    def create(self, project: FillProject) -> FillProject:
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO fill_projects (id, name, template_id, template_version, status, "
                "style, reopened_by, created_at, updated_at, workflow_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project.id,
                    project.name,
                    project.template_id,
                    project.template_version,
                    project.status.value,
                    project.style,
                    project.reopened_by,
                    _timestamp(project.created_at),
                    _timestamp(project.updated_at),
                    project.workflow_id,
                ),
            )
        return project.model_copy(update={"sources": [], "values": {}})

    def save(self, project: FillProject) -> FillProject:
        updated = project.model_copy(update={"updated_at": datetime.now(UTC)})
        with self._database.connection as connection:
            connection.execute(
                "UPDATE fill_projects SET name = ?, status = ?, style = ?, reopened_by = ?, "
                "workflow_id = ?, updated_at = ? WHERE id = ?",
                (
                    updated.name,
                    updated.status.value,
                    updated.style,
                    updated.reopened_by,
                    updated.workflow_id,
                    _timestamp(updated.updated_at),
                    updated.id,
                ),
            )
        return updated

    def delete(self, project_id: str) -> bool:
        """Its sources, values, messages and versions go by ON DELETE CASCADE."""
        with self._database.connection as connection:
            cursor = connection.execute("DELETE FROM fill_projects WHERE id = ?", (project_id,))
        return cursor.rowcount > 0

    def get(self, project_id: str) -> FillProject | None:
        connection = self._database.connection
        row = connection.execute(
            "SELECT * FROM fill_projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None:
            return None
        sources = connection.execute(
            "SELECT * FROM project_sources WHERE project_id = ? ORDER BY added_at, rowid",
            (project_id,),
        ).fetchall()
        values = connection.execute(
            "SELECT * FROM project_fields WHERE project_id = ? ORDER BY rowid", (project_id,)
        ).fetchall()
        return _project_from_row(row).model_copy(
            update={
                "sources": [_source_from_row(source) for source in sources],
                "values": {value["key"]: _value_from_row(value) for value in values},
            }
        )

    def list_projects(
        self, *, template_id: str | None = None, limit: int = 50
    ) -> list[FillProject]:
        rows = self._database.connection.execute(
            "SELECT * FROM fill_projects WHERE (? IS NULL OR template_id = ?) "
            "ORDER BY updated_at DESC, created_at DESC LIMIT ?",
            (template_id, template_id, limit),
        ).fetchall()
        return [_project_from_row(row) for row in rows]

    def _touch(self, connection: sqlite3.Connection, project_id: str) -> None:
        connection.execute(
            "UPDATE fill_projects SET updated_at = ? WHERE id = ?", (_now(), project_id)
        )

    # --- sources ------------------------------------------------------------

    def add_source(self, source: ProjectSource) -> ProjectSource:
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO project_sources (id, project_id, kind, name, path, sha256, pages, "
                "error, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source.id,
                    source.project_id,
                    source.kind.value,
                    source.name,
                    source.path.as_posix() if source.path else None,
                    source.sha256,
                    json.dumps(
                        [page.model_dump(mode="json") for page in source.pages],
                        ensure_ascii=False,
                    ),
                    source.error,
                    _timestamp(source.added_at),
                ),
            )
            self._touch(connection, source.project_id)
        return source

    def remove_source(self, source_id: str) -> bool:
        """Values found in it go back to missing in the same transaction: a found
        value whose source is gone is one nobody can check, which FieldValue does
        not allow. Anything else that pointed at it keeps its value and loses the
        link."""
        with self._database.connection as connection:
            row = connection.execute(
                "SELECT project_id FROM project_sources WHERE id = ?", (source_id,)
            ).fetchone()
            if row is None:
                return False
            connection.execute(
                "UPDATE project_fields SET status = ?, value = NULL, candidates = '[]', "
                "page = NULL, quote = NULL, approved = 0, updated_at = ? "
                "WHERE source_id = ? AND status = ?",
                (FieldStatus.MISSING.value, _now(), source_id, FieldStatus.FOUND.value),
            )
            connection.execute("DELETE FROM project_sources WHERE id = ?", (source_id,))
            self._touch(connection, row["project_id"])
        return True

    # --- values -------------------------------------------------------------

    def set_value(self, project_id: str, value: FieldValue) -> None:
        with self._database.connection as connection:
            connection.execute(
                "INSERT OR REPLACE INTO project_fields (project_id, key, value, status, "
                "candidates, source_id, page, quote, approved, locked, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project_id,
                    value.key,
                    json.dumps(value.value, ensure_ascii=False)
                    if value.value is not None
                    else None,
                    value.status.value,
                    json.dumps(value.candidates, ensure_ascii=False),
                    value.source_id,
                    value.page,
                    value.quote,
                    int(value.approved),
                    int(value.locked),
                    _timestamp(value.updated_at),
                ),
            )
            self._touch(connection, project_id)

    # --- the conversation ---------------------------------------------------

    def append_message(self, project_id: str, message: ProjectMessage) -> int:
        with self._database.connection as connection:
            cursor = connection.execute(
                "INSERT INTO project_messages (project_id, role, content, field_updates, "
                "created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    project_id,
                    message.role,
                    message.content,
                    json.dumps(message.field_updates),
                    _timestamp(message.created_at),
                ),
            )
            self._touch(connection, project_id)
        return int(cursor.lastrowid or 0)

    def messages(self, project_id: str) -> list[ProjectMessage]:
        rows = self._database.connection.execute(
            "SELECT * FROM project_messages WHERE project_id = ? ORDER BY seq", (project_id,)
        ).fetchall()
        return [
            ProjectMessage(
                role=row["role"],
                content=row["content"],
                field_updates=json.loads(row["field_updates"]),
                created_at=datetime.fromisoformat(row["created_at"]),
                seq=row["seq"],
            )
            for row in rows
        ]

    # --- generated versions -------------------------------------------------

    def add_version(self, version: ProjectVersion) -> ProjectVersion:
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO project_versions (id, project_id, number, name, path, sha256, "
                "field_values, created_at, restored_from, issues) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    version.id,
                    version.project_id,
                    version.number,
                    version.name,
                    version.path.as_posix(),
                    version.sha256,
                    json.dumps(
                        {k: v.model_dump(mode="json") for k, v in version.values.items()},
                        ensure_ascii=False,
                    ),
                    _timestamp(version.created_at),
                    version.restored_from,
                    json.dumps([i.model_dump() for i in version.issues], ensure_ascii=False),
                ),
            )
            self._touch(connection, version.project_id)
        return version

    def set_issues(self, version_id: str, issues: Sequence[OutputIssue]) -> None:
        with self._database.connection as connection:
            connection.execute(
                "UPDATE project_versions SET issues = ? WHERE id = ?",
                (json.dumps([i.model_dump() for i in issues], ensure_ascii=False), version_id),
            )

    def delete_version(self, version_id: str) -> bool:
        with self._database.connection as connection:
            cursor = connection.execute("DELETE FROM project_versions WHERE id = ?", (version_id,))
        return cursor.rowcount > 0

    def rename_version(self, version_id: str, name: str) -> None:
        with self._database.connection as connection:
            connection.execute(
                "UPDATE project_versions SET name = ? WHERE id = ?", (name, version_id)
            )

    def add_export(self, export: ProjectExport) -> ProjectExport:
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO project_exports (id, project_id, version_number, format, path, "
                "exported_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    export.id,
                    export.project_id,
                    export.version_number,
                    export.format,
                    str(export.path),
                    _timestamp(export.exported_at),
                ),
            )
            self._touch(connection, export.project_id)
        return export

    def exports(self, project_id: str) -> list[ProjectExport]:
        rows = self._database.connection.execute(
            "SELECT * FROM project_exports WHERE project_id = ? ORDER BY exported_at, rowid",
            (project_id,),
        ).fetchall()
        return [_export_from_row(row) for row in rows]

    def versions(self, project_id: str) -> list[ProjectVersion]:
        rows = self._database.connection.execute(
            "SELECT * FROM project_versions WHERE project_id = ? ORDER BY number", (project_id,)
        ).fetchall()
        return [
            ProjectVersion(
                id=row["id"],
                project_id=row["project_id"],
                number=row["number"],
                name=row["name"],
                path=Path(row["path"]),
                sha256=row["sha256"],
                values={
                    key: FieldValue(**value)
                    for key, value in json.loads(row["field_values"]).items()
                },
                created_at=datetime.fromisoformat(row["created_at"]),
                restored_from=row["restored_from"],
                issues=[OutputIssue(**i) for i in json.loads(row["issues"])],
            )
            for row in rows
        ]


def _export_from_row(row: sqlite3.Row) -> ProjectExport:
    return ProjectExport(
        id=row["id"],
        project_id=row["project_id"],
        version_number=row["version_number"],
        format=row["format"],
        path=Path(row["path"]),
        exported_at=datetime.fromisoformat(row["exported_at"]),
    )


def _project_from_row(row: sqlite3.Row) -> FillProject:
    return FillProject(
        id=row["id"],
        name=row["name"],
        template_id=row["template_id"],
        template_version=row["template_version"],
        status=ProjectStatus(row["status"]),
        style=row["style"],
        reopened_by=row["reopened_by"],
        workflow_id=row["workflow_id"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _source_from_row(row: sqlite3.Row) -> ProjectSource:
    return ProjectSource(
        id=row["id"],
        project_id=row["project_id"],
        kind=SourceKind(row["kind"]),
        name=row["name"],
        path=Path(row["path"]) if row["path"] else None,
        sha256=row["sha256"],
        pages=[ExtractedPage(**page) for page in json.loads(row["pages"])],
        error=row["error"],
        added_at=datetime.fromisoformat(row["added_at"]),
    )


def _value_from_row(row: sqlite3.Row) -> FieldValue:
    return FieldValue(
        key=row["key"],
        value=json.loads(row["value"]) if row["value"] is not None else None,
        status=FieldStatus(row["status"]),
        candidates=json.loads(row["candidates"]),
        source_id=row["source_id"],
        page=row["page"],
        quote=row["quote"],
        approved=bool(row["approved"]),
        locked=bool(row["locked"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )
