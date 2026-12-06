"""Projects and artifacts of the chat (0034_chat_projects.sql).

A project is a set of chats with documents and instructions of its own; an artifact is
something a chat made. Both are the chat's, like its sessions, so they live beside the
chat repository rather than with the documents.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import Artifact, ChatProject
from offline_analyzer.storage.sqlite.database import Database


def _now() -> str:
    return datetime.now(UTC).isoformat()


class SqliteChatProjects:
    def __init__(self, database: Database) -> None:
        self._database = database

    # --- projects ---------------------------------------------------------------------

    def create(self, name: str, instructions: str = "") -> ChatProject:
        project = ChatProject(name=" ".join(name.split()) or "Untitled project")
        project.instructions = instructions.strip()
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO chat_projects (id, name, instructions, pinned, created_at, "
                "updated_at) VALUES (?, ?, ?, 0, ?, ?)",
                (
                    project.id,
                    project.name,
                    project.instructions,
                    project.created_at.isoformat(),
                    project.updated_at.isoformat(),
                ),
            )
        return project

    def get(self, project_id: str) -> ChatProject | None:
        row = self._database.connection.execute(
            "SELECT * FROM chat_projects WHERE id = ?", (project_id,)
        ).fetchone()
        return self._project(row) if row is not None else None

    def listed(self) -> list[ChatProject]:
        """Pinned first, then the most recently changed."""
        rows = self._database.connection.execute(
            "SELECT * FROM chat_projects ORDER BY pinned DESC, updated_at DESC"
        ).fetchall()
        return [self._project(row) for row in rows]

    def rename(self, project_id: str, name: str) -> None:
        self._update(project_id, "name = ?", " ".join(name.split()) or "Untitled project")

    def set_instructions(self, project_id: str, instructions: str) -> None:
        self._update(project_id, "instructions = ?", instructions.strip())

    def set_pinned(self, project_id: str, pinned: bool) -> None:
        self._update(project_id, "pinned = ?", int(pinned))

    def add_documents(self, project_id: str, document_ids: Sequence[str]) -> None:
        with self._database.connection as connection:
            connection.executemany(
                "INSERT OR IGNORE INTO chat_project_documents (project_id, document_id, "
                "added_at) VALUES (?, ?, ?)",
                [(project_id, document_id, _now()) for document_id in document_ids],
            )
        self._touch(project_id)

    def remove_document(self, project_id: str, document_id: str) -> None:
        with self._database.connection as connection:
            connection.execute(
                "DELETE FROM chat_project_documents WHERE project_id = ? AND document_id = ?",
                (project_id, document_id),
            )
        self._touch(project_id)

    def delete(self, project_id: str) -> None:
        """The project goes; its chats stay (back in the recents), and its documents
        stay in the library."""
        with self._database.connection as connection:
            connection.execute(
                "UPDATE chat_sessions SET project_id = NULL WHERE project_id = ?", (project_id,)
            )
            connection.execute(
                "DELETE FROM chat_project_documents WHERE project_id = ?", (project_id,)
            )
            connection.execute("DELETE FROM chat_projects WHERE id = ?", (project_id,))

    def _update(self, project_id: str, assignment: str, value: object) -> None:
        with self._database.connection as connection:
            connection.execute(
                f"UPDATE chat_projects SET {assignment}, updated_at = ? WHERE id = ?",
                (value, _now(), project_id),
            )

    def _touch(self, project_id: str) -> None:
        with self._database.connection as connection:
            connection.execute(
                "UPDATE chat_projects SET updated_at = ? WHERE id = ?", (_now(), project_id)
            )

    def _project(self, row: object) -> ChatProject:
        documents = self._database.connection.execute(
            "SELECT document_id FROM chat_project_documents WHERE project_id = ? "
            "ORDER BY added_at, document_id",
            (row["id"],),  # type: ignore[index]
        ).fetchall()
        return ChatProject(
            id=row["id"],  # type: ignore[index]
            name=row["name"],  # type: ignore[index]
            instructions=row["instructions"],  # type: ignore[index]
            pinned=bool(row["pinned"]),  # type: ignore[index]
            document_ids=[d["document_id"] for d in documents],
            created_at=datetime.fromisoformat(row["created_at"]),  # type: ignore[index]
            updated_at=datetime.fromisoformat(row["updated_at"]),  # type: ignore[index]
        )

    # --- artifacts --------------------------------------------------------------------

    def add_artifact(self, artifact: Artifact) -> Artifact:
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO chat_artifacts (id, kind, title, path, template_id, session_id, "
                "message_seq, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    artifact.id,
                    artifact.kind,
                    artifact.title,
                    str(artifact.path) if artifact.path is not None else None,
                    artifact.template_id,
                    artifact.session_id,
                    artifact.message_seq,
                    artifact.created_at.isoformat(),
                ),
            )
        return artifact

    def artifacts(self, limit: int = 200) -> list[Artifact]:
        """The newest first."""
        rows = self._database.connection.execute(
            "SELECT * FROM chat_artifacts ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [_artifact(row) for row in rows]

    def turn_files(self, session_id: str) -> dict[int, list[Artifact]]:
        """The files each answer of a chat made, by the answer's row, oldest first."""
        rows = self._database.connection.execute(
            "SELECT * FROM chat_artifacts WHERE session_id = ? AND message_seq IS NOT NULL "
            "AND path IS NOT NULL ORDER BY created_at",
            (session_id,),
        ).fetchall()
        files: dict[int, list[Artifact]] = {}
        for row in rows:
            files.setdefault(int(row["message_seq"]), []).append(_artifact(row))
        return files

    def rename_artifact(self, artifact_id: str, title: str, path: Path | None = None) -> None:
        """An artifact's new name, and its file's new place when the file was renamed
        with it."""
        with self._database.connection as connection:
            if path is None:
                connection.execute(
                    "UPDATE chat_artifacts SET title = ? WHERE id = ?", (title, artifact_id)
                )
            else:
                connection.execute(
                    "UPDATE chat_artifacts SET title = ?, path = ? WHERE id = ?",
                    (title, str(path), artifact_id),
                )

    def supersede(self, path: Path) -> None:
        """A file the chat made has a newer version: the gallery shows that one; this
        one stays under the answer that made it."""
        with self._database.connection as connection:
            connection.execute(
                "UPDATE chat_artifacts SET kind = 'superseded' "
                "WHERE path = ? AND kind != 'template'",
                (str(path),),
            )

    def repath(self, old: Path, new: Path) -> None:
        """The same document moved to a new file (another format): every row that names
        the old file names the new one."""
        with self._database.connection as connection:
            connection.execute(
                "UPDATE chat_artifacts SET path = ? WHERE path = ?", (str(new), str(old))
            )

    def delete_artifact(self, artifact_id: str) -> None:
        """Only the entry goes: the file or template it names stays."""
        with self._database.connection as connection:
            connection.execute("DELETE FROM chat_artifacts WHERE id = ?", (artifact_id,))


def _artifact(row: Any) -> Artifact:
    return Artifact(
        id=row["id"],
        kind=row["kind"],
        title=row["title"],
        path=Path(row["path"]) if row["path"] else None,
        template_id=row["template_id"],
        session_id=row["session_id"],
        message_seq=row["message_seq"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )
