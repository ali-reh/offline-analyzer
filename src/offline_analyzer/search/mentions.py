"""The passages that name an entity, read from the mentions table.

A search for "Ali" finds the chunks with the word "Ali" in them. The mentions table
knows more: the chunks that say "Mr. Haddad", or the other spelling a person merged
in on the Entities screen. So when chat knows who a question is about, it reads those
chunks too, and through the same filters as every search, so a chat scoped to three
documents never reads a fourth because someone in it is mentioned there.
"""

from __future__ import annotations

from collections.abc import Sequence

from offline_analyzer.core.models import SearchFilters
from offline_analyzer.search.filters import where_clause
from offline_analyzer.storage.sqlite.database import Database


class MentionIndex:
    def __init__(self, database: Database) -> None:
        self._database = database

    def chunk_ids(
        self,
        entity_ids: Sequence[str],
        filters: SearchFilters | None = None,
        limit: int = 40,
    ) -> list[str]:
        """Chunks mentioning any of `entity_ids`, in documents `filters` allows.

        The chunks naming the most of them first, then the most often, then in
        document and page order: "Ali and Sara" is answered first by the passage
        naming both, and one person's story reads in the order it was written.
        """
        if not entity_ids:
            return []
        predicate, params = where_clause(filters or SearchFilters())
        marks = ",".join("?" * len(entity_ids))
        rows = self._database.connection.execute(
            f"""
            SELECT m.chunk_id AS chunk_id
            FROM mentions m
            JOIN documents d ON d.id = m.document_id
            JOIN chunks c ON c.id = m.chunk_id
            WHERE m.entity_id IN ({marks}){f" AND {predicate}" if predicate else ""}
            GROUP BY m.chunk_id
            ORDER BY COUNT(DISTINCT m.entity_id) DESC, COUNT(*) DESC,
                     d.title, c.page_start, c.idx
            LIMIT ?
            """,
            (*entity_ids, *params, limit),
        ).fetchall()
        return [row["chunk_id"] for row in rows]
