"""Vector search on the sqlite-vec table chunk_vectors (cosine distance).

Finds "rental contract" in a document that says "lease agreement", and does it across
languages: the embedding model puts عقد إيجار near both, which no amount of keyword
matching will.
"""

from __future__ import annotations

import logging
import struct
from collections.abc import Sequence

from offline_analyzer.core.errors import ConfigurationError
from offline_analyzer.core.models import Chunk, SearchFilters, SearchHit, SearchMode
from offline_analyzer.core.ports import Embedder
from offline_analyzer.search.filters import where_clause
from offline_analyzer.storage.sqlite.database import Database

logger = logging.getLogger(__name__)

#: Qwen3-Embedding is instruction-tuned: a query is prefixed with the task, a document
#: is embedded bare. Skipping this on the query side costs real retrieval quality --
#: the model was trained to expect it -- and applying it to documents would be worse
#: still, because then every stored vector carries the instruction's own meaning.
QUERY_INSTRUCTION = "Given a search query, retrieve relevant passages from the user's documents"

_SEARCH = """
SELECT c.id           AS chunk_id,
       c.document_id  AS document_id,
       c.text         AS text,
       c.page_start   AS page_start,
       v.distance     AS distance
FROM (
    SELECT chunk_seq, distance
    FROM chunk_vectors
    WHERE embedding MATCH ? AND k = ?
) AS v
JOIN chunks c ON c.seq = v.chunk_seq
JOIN documents d ON d.id = c.document_id
{filters}
ORDER BY v.distance
LIMIT ?
"""

#: How many extra neighbours to ask for when a filter is on. A vec0 `k` is applied
#: inside the index, before anything can be joined or filtered, so the excluded
#: documents have to be fetched and discarded. Too small and a narrow filter returns
#: an empty list while matches exist; unbounded and every query pays for the worst
#: case, so it is capped.
FILTER_OVERSAMPLE = 8
MAX_NEIGHBOURS = 2000


def as_query(text: str) -> str:
    """Wrap a search query the way Qwen3-Embedding expects one."""
    return f"Instruct: {QUERY_INSTRUCTION}\nQuery: {text}"


def serialize(vector: Sequence[float]) -> bytes:
    """Pack a vector the way sqlite-vec reads it: little-endian float32, no header."""
    return struct.pack(f"<{len(vector)}f", *vector)


class SemanticSearch:
    """sqlite-vec nearest-neighbour search. Implements the VectorIndex port."""

    def __init__(
        self,
        database: Database,
        embedder: Embedder,
        *,
        snippet_chars: int = 200,
    ) -> None:
        self._database = database
        self._embedder = embedder
        self._snippet_chars = snippet_chars

    @property
    def embedder(self) -> Embedder:
        return self._embedder

    # --- writing ------------------------------------------------------------

    def add(self, chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]]) -> None:
        """Store one vector per chunk, replacing any the chunk already had.

        Replacing rather than appending matters on a re-import: chunks.seq is a rowid,
        and SQLite reuses the numbers of deleted rows, so a stale vector left behind
        could otherwise attach itself to an unrelated chunk.
        """
        if len(chunks) != len(vectors):
            raise ValueError(f"{len(chunks)} chunks but {len(vectors)} vectors")
        if not chunks:
            return

        rows = [
            (seq, serialize(self._checked(vector)))
            for seq, vector in zip(self._sequences(chunks), vectors, strict=True)
        ]
        connection = self._database.connection
        with connection:
            connection.executemany(
                "DELETE FROM chunk_vectors WHERE chunk_seq = ?", [(seq,) for seq, _ in rows]
            )
            connection.executemany(
                "INSERT INTO chunk_vectors(chunk_seq, embedding) VALUES (?, ?)", rows
            )

    def remove_document(self, document_id: str) -> None:
        connection = self._database.connection
        with connection:
            connection.execute(
                "DELETE FROM chunk_vectors WHERE chunk_seq IN "
                "(SELECT seq FROM chunks WHERE document_id = ?)",
                (document_id,),
            )

    def remove_chunks(self, chunk_ids: Sequence[str]) -> None:
        """Drop the vectors of chunks that are about to be deleted. Before the delete,
        not after: the vectors key on the chunk's seq, which goes with its row."""
        connection = self._database.connection
        with connection:
            connection.executemany(
                "DELETE FROM chunk_vectors WHERE chunk_seq IN "
                "(SELECT seq FROM chunks WHERE id = ?)",
                [(chunk_id,) for chunk_id in chunk_ids],
            )

    # --- reading ------------------------------------------------------------

    def search(
        self,
        vector: Sequence[float],
        top_k: int = 20,
        filters: SearchFilters | None = None,
    ) -> list[SearchHit]:
        filters = filters or SearchFilters()
        predicate, filter_params = where_clause(filters)
        neighbours = top_k if filters.is_empty else min(top_k * FILTER_OVERSAMPLE, MAX_NEIGHBOURS)
        rows = self._database.connection.execute(
            _SEARCH.format(filters=f"WHERE {predicate}" if predicate else ""),
            (serialize(self._checked(vector)), neighbours, *filter_params, top_k),
        ).fetchall()
        return [
            SearchHit(
                document_id=row["document_id"],
                chunk_id=row["chunk_id"],
                # Cosine distance runs 0 (identical) to 2 (opposite); turned into a
                # similarity so a bigger number is a better hit, as everywhere else.
                score=1.0 - row["distance"],
                snippet=self._snippet(row["text"]),
                page=row["page_start"],
                mode=SearchMode.SEMANTIC,
                found_by=[SearchMode.SEMANTIC],
            )
            for row in rows
        ]

    def search_text(
        self, query: str, top_k: int = 20, filters: SearchFilters | None = None
    ) -> list[SearchHit]:
        """Embed the query with the instruction prefix, then search."""
        (vector,) = self._embedder.embed([as_query(query)])
        return self.search(vector, top_k, filters)

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Passages are embedded bare -- the instruction belongs to queries only."""
        return self._embedder.embed(texts)

    # --- helpers ------------------------------------------------------------

    def _checked(self, vector: Sequence[float]) -> Sequence[float]:
        """A vec0 table's width is fixed when it is created, so a mismatch here is a
        configuration problem, not a bad row: say which two numbers disagree."""
        if len(vector) != self._embedder.dimensions:
            raise ConfigurationError(
                f"The embedder returned {len(vector)} dimensions but is configured for "
                f"{self._embedder.dimensions}."
            )
        return vector

    def _sequences(self, chunks: Sequence[Chunk]) -> list[int]:
        """chunks.seq for each chunk, in order. The domain Chunk carries its uuid, not
        the rowid the vector table keys on, so it is looked up here rather than leaking
        a storage detail into the model."""
        placeholders = ",".join("?" * len(chunks))
        found = dict(
            self._database.connection.execute(
                f"SELECT id, seq FROM chunks WHERE id IN ({placeholders})",
                [chunk.id for chunk in chunks],
            ).fetchall()
        )
        missing = [chunk.id for chunk in chunks if chunk.id not in found]
        if missing:
            raise ValueError(f"{len(missing)} chunk(s) are not stored yet, e.g. {missing[0]}")
        return [found[chunk.id] for chunk in chunks]

    def _snippet(self, text: str) -> str:
        collapsed = " ".join(text.split())
        if len(collapsed) <= self._snippet_chars:
            return collapsed
        return collapsed[: self._snippet_chars].rstrip() + "…"
