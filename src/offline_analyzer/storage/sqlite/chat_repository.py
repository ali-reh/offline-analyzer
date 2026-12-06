"""Saved conversations: the chat_sessions and chat_messages tables (0019_chat.sql),
and what each answer did, chat_signals and chat_signal_passages (0020_chat_signal.sql).

Its own module rather than another class in repositories.py, which is already long and
is about documents and what is derived from them. A conversation is neither.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from offline_analyzer.core.models import (
    AnswerTable,
    ChatAttachment,
    ChatSession,
    ChatTrace,
    ChatTurn,
    ContextChunk,
    RecordedAnswer,
)
from offline_analyzer.storage.sqlite.database import Database

logger = logging.getLogger(__name__)

#: How much of the first question becomes the session's title. Long enough to tell
#: two conversations apart in a sidebar, short enough not to wrap.
TITLE_CHARS = 60


def _timestamp(value: datetime) -> str:
    """ISO-8601 in UTC, the same way the document repository writes one: a naive value
    is read as UTC rather than shifted by the machine's offset."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def title_from(question: str) -> str:
    """A session's name, taken from the first thing asked in it."""
    collapsed = " ".join(question.split())
    if len(collapsed) <= TITLE_CHARS:
        return collapsed
    return collapsed[:TITLE_CHARS].rstrip() + "…"


class SqliteChatRepository:
    """Implements the ChatRepository port.

    Holds the `Database` rather than a connection, like every other repository here,
    so it keeps working when called from a worker thread.
    """

    def __init__(self, database: Database) -> None:
        self._database = database

    # --- writing ------------------------------------------------------------

    def create_session(
        self, title: str | None = None, project_id: str | None = None
    ) -> ChatSession:
        session = ChatSession(title=title, project_id=project_id)
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO chat_sessions (id, title, created_at, updated_at, project_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    session.id,
                    session.title,
                    _timestamp(session.created_at),
                    _timestamp(session.updated_at),
                    project_id,
                ),
            )
        return session

    def append(self, session_id: str, turn: ChatTurn, trace: ChatTrace | None = None) -> int:
        """Add one message, in one transaction with the session's own bookkeeping.

        Both or neither: a message whose session still claims it was last used an hour
        ago sorts to the bottom of a list it should be at the top of, and an untitled
        session that has been asked something is a blank row in the sidebar.

        An answer's `trace` goes in the same transaction, against the message's row:
        a signal with no answer, or an answer that lost what it did, is no use to
        anyone. Ignored on a question, which has nothing of its own to record.
        """
        connection = self._database.connection
        with connection:
            cursor = connection.execute(
                "INSERT INTO chat_messages "
                "(session_id, role, content, citations, answer_table, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    turn.role,
                    turn.content,
                    # NULL, not "[]", when an answer cited nothing: absent and empty
                    # are the same here, and NULL is the cheaper of the two.
                    json.dumps([c.model_dump() for c in turn.citations])
                    if turn.citations
                    else None,
                    turn.table.model_dump_json() if turn.table is not None else None,
                    _timestamp(turn.created_at),
                ),
            )
            connection.execute(
                "UPDATE chat_sessions SET updated_at = ?, "
                # Only the first question names the session; later ones leave it.
                "title = COALESCE(title, ?) WHERE id = ?",
                (
                    _timestamp(turn.created_at),
                    title_from(turn.content) if turn.role == "user" else None,
                    session_id,
                ),
            )
            seq = int(cursor.lastrowid or 0)
            if trace is not None and turn.role == "assistant":
                self._record_signal(seq, turn, trace)
        return seq

    def _record_signal(self, message_seq: int | None, turn: ChatTurn, trace: ChatTrace) -> None:
        """One answer's trace, and every passage it was given, cited or not."""
        connection = self._database.connection
        connection.execute(
            """
            INSERT INTO chat_signals (
                message_seq, question, rewritten, intent, route_subject, answer_path,
                model, entities, calls, params, scope, prompts, cited_ns, latency_ms,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message_seq,
                trace.question,
                trace.rewritten,
                trace.intent,
                trace.route_subject,
                trace.answer_path,
                trace.model,
                json.dumps(trace.entities, ensure_ascii=False),
                json.dumps([call.model_dump() for call in trace.calls]),
                json.dumps(trace.params, default=str),
                json.dumps(trace.scope, default=str) if trace.scope is not None else None,
                json.dumps(trace.prompts),
                json.dumps(trace.cited_ns),
                trace.latency_ms,
                _timestamp(turn.created_at),
            ),
        )
        cited = set(trace.cited_ns)
        connection.executemany(
            """
            INSERT INTO chat_signal_passages (
                message_seq, n, chunk_id, document_id, title, page_start, page_end,
                similarity, cited, text
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    message_seq,
                    chunk.n,
                    chunk.chunk_id,
                    chunk.document_id,
                    chunk.title,
                    chunk.page_start,
                    chunk.page_end,
                    chunk.similarity,
                    int(chunk.n in cited),
                    chunk.text,
                )
                for chunk in trace.retrieved
            ],
        )

    def rate(self, message_seq: int, rating: int | None) -> bool:
        """A person's thumbs on one answer, or None to take them back. Against its
        signal: an answer saved before there were signals has nothing to rate."""
        if rating not in (1, -1, None):
            raise ValueError(f"A rating is 1, -1 or None, not {rating!r}")
        connection = self._database.connection
        with connection:
            updated = connection.execute(
                "UPDATE chat_signals SET rating = ?, rated_at = ? WHERE message_seq = ?",
                (
                    rating,
                    _timestamp(datetime.now(UTC)) if rating is not None else None,
                    message_seq,
                ),
            ).rowcount
        return updated == 1

    def signal_counts(self) -> tuple[int, int]:
        row = self._database.connection.execute(
            "SELECT COUNT(*) AS answers, COUNT(rating) AS rated FROM chat_signals"
        ).fetchone()
        return int(row["answers"]), int(row["rated"])

    def forget_signals(self) -> int:
        """Forget what every answer did and how it was rated -- the training data --
        and keep every conversation as it is. The passages go with their signals."""
        connection = self._database.connection
        with connection:
            return connection.execute("DELETE FROM chat_signals").rowcount

    def recorded_answers(self, limit: int = 200) -> list[RecordedAnswer]:
        rows = self._database.connection.execute(
            "SELECT message_seq, question, rating, created_at FROM chat_signals "
            "ORDER BY created_at DESC, message_seq DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            RecordedAnswer(
                message_seq=int(row["message_seq"]),
                question=str(row["question"]),
                rating=row["rating"],
                created_at=str(row["created_at"] or ""),
            )
            for row in rows
        ]

    def forget_signal(self, message_seq: int) -> bool:
        connection = self._database.connection
        with connection:
            return (
                connection.execute(
                    "DELETE FROM chat_signals WHERE message_seq = ?", (message_seq,)
                ).rowcount
                == 1
            )

    def rename(self, session_id: str, title: str) -> None:
        """A name the person gave: the AI never names this chat again."""
        with self._database.connection as connection:
            connection.execute(
                "UPDATE chat_sessions SET title = ?, title_source = 'user' WHERE id = ?",
                (title.strip(), session_id),
            )

    def name_by_model(self, session_id: str, title: str) -> bool:
        """The AI's name for a chat, unless the person named it already; whether it
        was taken."""
        with self._database.connection as connection:
            changed = connection.execute(
                "UPDATE chat_sessions SET title = ?, title_source = 'model' "
                "WHERE id = ? AND title_source != 'user'",
                (title.strip(), session_id),
            ).rowcount
        return bool(changed)

    def set_project(self, session_id: str, project_id: str | None) -> None:
        """Move a chat into a project, or out of one (None)."""
        with self._database.connection as connection:
            connection.execute(
                "UPDATE chat_sessions SET project_id = ? WHERE id = ?", (project_id, session_id)
            )

    def search_sessions(self, text: str, limit: int = 50) -> list[ChatSession]:
        """The chats whose name or any message holds `text` (case aside), most recent
        first: the sidebar's Search."""
        words = text.strip()
        if not words:
            return self.list_sessions(limit)
        escaped = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        rows = self._database.connection.execute(
            r"""
            SELECT s.* FROM chat_sessions s
            WHERE s.title LIKE ? ESCAPE '\'
               OR EXISTS (SELECT 1 FROM chat_messages m
                          WHERE m.session_id = s.id AND m.content LIKE ? ESCAPE '\')
            ORDER BY s.updated_at DESC, s.created_at DESC LIMIT ?
            """,
            (like, like, limit),
        ).fetchall()
        return [_session_from_row(row) for row in rows]

    def delete(self, session_id: str) -> None:
        """Removes the messages too, by the foreign key's ON DELETE CASCADE."""
        with self._database.connection as connection:
            connection.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))

    # --- files attached to a chat (0032_chat_attachments.sql) ----------------

    def add_attachment(self, attachment: ChatAttachment) -> ChatAttachment:
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO chat_attachments (id, session_id, name, path, pages, error, "
                "message_seq, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    attachment.id,
                    attachment.session_id,
                    attachment.name,
                    str(attachment.path),
                    json.dumps(attachment.pages, ensure_ascii=False),
                    attachment.error,
                    attachment.message_seq,
                    _timestamp(attachment.created_at),
                ),
            )
        return attachment

    def attachments(self, session_id: str) -> list[ChatAttachment]:
        rows = self._database.connection.execute(
            "SELECT * FROM chat_attachments WHERE session_id = ? ORDER BY created_at, rowid",
            (session_id,),
        ).fetchall()
        return [
            ChatAttachment(
                id=row["id"],
                session_id=row["session_id"],
                name=row["name"],
                path=Path(row["path"]),
                pages=json.loads(row["pages"] or "[]"),
                error=row["error"],
                message_seq=row["message_seq"],
                created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in rows
        ]

    def attach_to_message(self, attachment_ids: Sequence[str], message_seq: int) -> None:
        with self._database.connection as connection:
            connection.executemany(
                "UPDATE chat_attachments SET message_seq = ? WHERE id = ?",
                [(message_seq, attachment_id) for attachment_id in attachment_ids],
            )

    def remove_attachment(self, attachment_id: str) -> bool:
        with self._database.connection as connection:
            cursor = connection.execute(
                "DELETE FROM chat_attachments WHERE id = ?", (attachment_id,)
            )
        return cursor.rowcount > 0

    # --- reading ------------------------------------------------------------

    def load(self, session_id: str) -> ChatSession | None:
        row = self._database.connection.execute(
            "SELECT * FROM chat_sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if row is None:
            return None
        session = _session_from_row(row)
        session.messages = self._messages(session_id)
        return session

    def list_sessions(self, limit: int = 50, project_id: str | None = None) -> list[ChatSession]:
        """Most recently used first, and without their messages: a sidebar showing
        twenty chats should not read every turn of all twenty. With `project_id`, that
        project's chats only."""
        where, args = ("WHERE project_id = ?", (project_id,)) if project_id else ("", ())
        rows = self._database.connection.execute(
            f"SELECT * FROM chat_sessions {where} "
            "ORDER BY updated_at DESC, created_at DESC LIMIT ?",
            (*args, limit),
        ).fetchall()
        return [_session_from_row(row) for row in rows]

    def _messages(self, session_id: str) -> list[ChatTurn]:
        # With each answer's rating, and whether it has a signal to rate at all.
        rows = self._database.connection.execute(
            """
            SELECT m.*, s.rating AS rating, s.message_seq IS NOT NULL AS rateable
            FROM chat_messages m
            LEFT JOIN chat_signals s ON s.message_seq = m.seq
            WHERE m.session_id = ? ORDER BY m.seq
            """,
            (session_id,),
        ).fetchall()
        return [
            ChatTurn(
                role=row["role"],
                content=row["content"],
                citations=[ContextChunk(**c) for c in json.loads(row["citations"] or "[]")],
                table=(
                    AnswerTable.model_validate_json(row["answer_table"])
                    if row["answer_table"]
                    else None
                ),
                created_at=datetime.fromisoformat(row["created_at"]),
                seq=row["seq"],
                rating=row["rating"],
                rateable=bool(row["rateable"]),
            )
            for row in rows
        ]


def _session_from_row(row: object) -> ChatSession:
    return ChatSession(
        id=row["id"],  # type: ignore[index]
        title=row["title"],  # type: ignore[index]
        created_at=datetime.fromisoformat(row["created_at"]),  # type: ignore[index]
        updated_at=datetime.fromisoformat(row["updated_at"]),  # type: ignore[index]
        project_id=row["project_id"],  # type: ignore[index]
        title_source=row["title_source"],  # type: ignore[index]
    )
