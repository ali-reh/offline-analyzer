"""Entities, aliases, mentions and the duplicate queue, in SQLite.

ADR-0002 makes these tables the system of record; `Neo4jGraphStore` is a projection
rebuilt from them and may be absent. Nothing in this module knows Neo4j exists.

Its own file rather than another class in `repositories.py`: the entity model is five
tables with an FTS index over two of them, and it is read by a different half of the
app than documents and jobs are.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import uuid4

from offline_analyzer.core.models import (
    ConnectedEntity,
    DocumentEntity,
    DocumentMentions,
    DuplicateCandidate,
    DuplicateVerdict,
    Entity,
    EntityPicture,
    EntityRelation,
    EntityState,
    Mention,
    MergeReceipt,
    TimelineEntry,
)
from offline_analyzer.processing.cleaning import fold_name, rejection_key
from offline_analyzer.storage.sqlite.database import Database

logger = logging.getLogger(__name__)


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _maybe(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _state_from_row(row: sqlite3.Row) -> EntityState:
    return EntityState(
        id=row["id"],
        entity_id=row["entity_id"],
        attributes=json.loads(row["attributes"] or "{}"),
        valid_from=_maybe(row["valid_from"]),
        valid_to=_maybe(row["valid_to"]),
        recorded_at=datetime.fromisoformat(row["recorded_at"]),
        source_document_id=row["source_document_id"],
        source_chunk_id=row["source_chunk_id"],
    )


def _entity_from_row(row: sqlite3.Row, aliases: Sequence[str] = ()) -> Entity:
    return Entity(
        id=row["id"],
        entity_type=row["entity_type"],
        canonical_name=row["canonical_name"],
        aliases=list(aliases),
        latin_name=row["latin_name"],
    )


class SqliteEntityRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    def set_latin_names(self, names: dict[str, str]) -> None:
        with self._database.connection as connection:
            connection.executemany(
                "UPDATE entities SET latin_name = ? WHERE id = ?",
                [(latin, entity_id) for entity_id, latin in names.items()],
            )

    # --- entities -----------------------------------------------------------

    def upsert_entity(self, entity: Entity) -> Entity:
        """Store an entity, or return the one already filed under its name.

        `UNIQUE (entity_type, canonical_name)` is the resolver's rule made
        enforceable, so a second writer racing to create the same person loses
        harmlessly and gets the winner's id back instead of an error.
        """
        with self._database.connection as connection:
            connection.execute(
                """
                INSERT INTO entities (id, entity_type, canonical_name, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (entity_type, canonical_name) DO NOTHING
                """,
                (
                    entity.id,
                    entity.entity_type,
                    entity.canonical_name,
                    _timestamp(datetime.now(UTC)),
                ),
            )
            row = connection.execute(
                "SELECT id FROM entities WHERE entity_type = ? AND canonical_name = ?",
                (entity.entity_type, entity.canonical_name),
            ).fetchone()
            entity_id: str = row["id"]
            _write_aliases(connection, entity_id, [entity.canonical_name], canonical=True)
            _write_aliases(connection, entity_id, entity.aliases, canonical=False)
        return entity.model_copy(update={"id": entity_id})

    def add_aliases(self, entity_id: str, aliases: Sequence[str]) -> None:
        with self._database.connection as connection:
            _write_aliases(connection, entity_id, aliases, canonical=False)

    def list_entities(self, entity_type: str | None = None) -> list[Entity]:
        """Every entity with its aliases, ordered by name, so a resolver seeded from
        here behaves the same whatever order the rows were written in."""
        # Merged entities are folded away: they must not seed the resolver, or the
        # next document would resolve a name straight back onto the duplicate a
        # person just got rid of.
        sql = "SELECT * FROM entities WHERE merged_into IS NULL"
        parameters: tuple[str, ...] = ()
        if entity_type is not None:
            sql += " AND entity_type = ?"
            parameters = (entity_type,)
        rows = self._database.connection.execute(
            sql + " ORDER BY entity_type, canonical_name", parameters
        ).fetchall()
        aliases = self._aliases_by_entity()
        return [_entity_from_row(row, aliases.get(row["id"], [])) for row in rows]

    def entities_in_document(self, document_id: str) -> list[DocumentEntity]:
        """Who and what one document mentions, most mentioned first. Merged
        entities are left out: their mentions were moved onto the one they joined."""
        rows = self._database.connection.execute(
            """
            SELECT e.*, COUNT(*) AS mention_count, GROUP_CONCAT(DISTINCT m.page) AS pages
            FROM mentions m
            JOIN entities e ON e.id = m.entity_id
            WHERE m.document_id = ? AND e.merged_into IS NULL
            GROUP BY e.id
            ORDER BY mention_count DESC, e.canonical_name
            """,
            (document_id,),
        ).fetchall()
        aliases = self._aliases_by_entity()
        return [
            DocumentEntity(
                entity=_entity_from_row(row, aliases.get(row["id"], [])),
                mentions=row["mention_count"],
                pages=sorted(int(p) for p in (row["pages"] or "").split(",") if p),
            )
            for row in rows
        ]

    def entities_in_chunks(self, chunk_ids: Sequence[str]) -> dict[str, list[Entity]]:
        """Who and what each chunk mentions, most mentioned first, for chat to say
        who its passages are about. Merged records are left out like everywhere: a
        merge moves the mentions onto the record kept, so "Ali Haddad" on one page and
        "Ali" on another come back as the one record."""
        if not chunk_ids:
            return {}
        marks = ",".join("?" * len(chunk_ids))
        rows = self._database.connection.execute(
            f"""
            SELECT m.chunk_id AS chunk_id, e.*, COUNT(*) AS mention_count
            FROM mentions m
            JOIN entities e ON e.id = m.entity_id
            WHERE m.chunk_id IN ({marks}) AND e.merged_into IS NULL
            GROUP BY m.chunk_id, e.id
            ORDER BY m.chunk_id, mention_count DESC, e.canonical_name
            """,
            list(chunk_ids),
        ).fetchall()
        aliases = self._aliases_by_entity()
        found: dict[str, list[Entity]] = {}
        for row in rows:
            entity = _entity_from_row(row, aliases.get(row["id"], []))
            found.setdefault(row["chunk_id"], []).append(entity)
        return found

    def find_entities(self, name: str, entity_type: str | None = None) -> list[Entity]:
        """Name search over canonical names and aliases alike.

        Both sides are folded: the index holds `alias_folded` and the query goes
        through the same `fold_name`. FTS5's own `remove_diacritics` covers only
        Latin, Greek and Cyrillic, so leaving Arabic to it would mean أحمد never
        finds احمد -- measured, and written up in migration 0007.
        """
        if not name.strip():
            return []
        sql = """
            SELECT DISTINCT e.* FROM entity_names_fts f
            JOIN entity_aliases a ON a.seq = f.rowid
            JOIN entities e ON e.id = a.entity_id
            WHERE entity_names_fts MATCH ? AND e.merged_into IS NULL
        """
        parameters = [_fts_query(fold_name(name))]
        if entity_type is not None:
            sql += " AND e.entity_type = ?"
            parameters.append(entity_type)
        rows = self._database.connection.execute(
            sql + " ORDER BY e.canonical_name", parameters
        ).fetchall()
        aliases = self._aliases_by_entity()
        return [_entity_from_row(row, aliases.get(row["id"], [])) for row in rows]

    def entities_named_in(self, text: str, limit: int = 8) -> list[Entity]:
        """The entities `text` names: by a whole name ("Ali Haddad") or by one word of
        a name ("Haddad", "Ali"), canonical or alias, for chat to say who a question is
        about.

        Word by word, as the name index holds them, so "Ali" finds "Ali Haddad" and
        not "Alice". The words every question has ("how", "many", "people") are left
        out first, or "named" would find a company called Named. Merged records are
        never returned: their names live on in the record they were merged into, which
        is the point of merging.

        A name said in full ranks first, then the record matching more of the words,
        then the more mentioned: "Ali Haddad" asked about by name is the subject, and
        a third Ali with one mention is the least likely to be.
        """
        words = [
            word
            for word in dict.fromkeys(_WORD.findall(fold_name(text).casefold()))
            if len(word) >= _NAME_WORD and word not in _QUESTION_WORDS
        ]
        if not words:
            return []
        connection = self._database.connection
        matched: dict[str, set[str]] = {}
        whole: set[str] = set()
        for word in words:
            rows = connection.execute(
                """
                SELECT a.entity_id AS entity_id, a.alias AS alias
                FROM entity_names_fts f
                JOIN entity_aliases a ON a.seq = f.rowid
                JOIN entities e ON e.id = a.entity_id
                WHERE entity_names_fts MATCH ? AND e.merged_into IS NULL
                """,
                (_fts_query(word),),
            ).fetchall()
            for row in rows:
                matched.setdefault(row["entity_id"], set()).add(word)
                if set(_WORD.findall(fold_name(row["alias"]).casefold())) <= set(words):
                    whole.add(row["entity_id"])
        if not matched:
            return []
        mentions = {entity_id: self.mention_counts(entity_id)[0] for entity_id in matched}
        ranked = sorted(
            matched,
            key=lambda entity_id: (
                entity_id not in whole,
                -len(matched[entity_id]),
                -mentions[entity_id],
            ),
        )[:limit]
        marks = ",".join("?" * len(ranked))
        rows = connection.execute(
            f"SELECT * FROM entities WHERE id IN ({marks})", ranked
        ).fetchall()
        aliases = self._aliases_by_entity()
        by_id = {row["id"]: _entity_from_row(row, aliases.get(row["id"], [])) for row in rows}
        return [by_id[entity_id] for entity_id in ranked if entity_id in by_id]

    def _aliases_by_entity(self) -> dict[str, list[str]]:
        """Non-canonical aliases for every entity, in one query rather than one per."""
        rows = self._database.connection.execute(
            "SELECT entity_id, alias FROM entity_aliases WHERE is_canonical = 0 ORDER BY seq"
        ).fetchall()
        grouped: dict[str, list[str]] = {}
        for row in rows:
            grouped.setdefault(row["entity_id"], []).append(row["alias"])
        return grouped

    # --- mentions -----------------------------------------------------------

    def record_mentions(self, mentions: Sequence[Mention], entity_ids: Sequence[str]) -> None:
        with self._database.connection as connection:
            connection.executemany(
                """
                INSERT INTO mentions (id, entity_id, document_id, chunk_id, text, page,
                                      char_start, char_end, confidence, attributes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (entity_id, chunk_id, char_start) DO NOTHING
                """,
                [
                    (
                        uuid4().hex,
                        entity_id,
                        mention.document_id,
                        mention.chunk_id,
                        mention.text,
                        mention.page,
                        mention.char_start,
                        mention.char_end,
                        mention.confidence,
                        json.dumps(mention.attributes, ensure_ascii=False),
                    )
                    for mention, entity_id in zip(mentions, entity_ids, strict=True)
                ],
            )

    def clear_document(self, document_id: str) -> None:
        """Forget what one document said, so re-running its stage replaces rather
        than doubles its mentions. Entities stay: other documents still point at them."""
        with self._database.connection as connection:
            connection.execute("DELETE FROM mentions WHERE document_id = ?", (document_id,))

    def document_has_mentions(self, document_id: str) -> bool:
        """Whether this document has already been through the entity stage. What
        makes a catch-up run cheap to restart: it asks this instead of remembering."""
        row = self._database.connection.execute(
            "SELECT 1 FROM mentions WHERE document_id = ? LIMIT 1", (document_id,)
        ).fetchone()
        return row is not None

    def mark_extracted(self, document_id: str) -> None:
        """Record that this document has been through the entity stage, whether or
        not it named anybody."""
        with self._database.connection as connection:
            connection.execute(
                "INSERT INTO entity_extractions (document_id, extracted_at) VALUES (?, ?) "
                "ON CONFLICT (document_id) DO UPDATE SET extracted_at = excluded.extracted_at",
                (document_id, _timestamp(datetime.now(UTC))),
            )

    def is_extracted(self, document_id: str) -> bool:
        """Whether the entity stage has run on this document since its chunks last
        changed. What makes a catch-up run cheap to restart -- including for the
        documents that honestly mention nobody, which `document_has_mentions` cannot
        tell from ones never processed."""
        row = self._database.connection.execute(
            "SELECT 1 FROM entity_extractions WHERE document_id = ?", (document_id,)
        ).fetchone()
        return row is not None

    def mention_counts(self, entity_id: str) -> tuple[int, int]:
        row = self._database.connection.execute(
            """
            SELECT COUNT(*) AS total, COUNT(DISTINCT document_id) AS documents
            FROM mentions WHERE entity_id = ?
            """,
            (entity_id,),
        ).fetchone()
        return (row["total"], row["documents"])

    # --- duplicate queue ----------------------------------------------------

    def record_duplicates(self, candidates: Sequence[DuplicateCandidate]) -> int:
        """Queue pairs for review and say how many were new.

        `DO NOTHING` rather than an upsert: the row that is already there may carry a
        verdict, and re-offering a pair somebody marked "keep separate" is the exact
        thing this table was added to prevent.
        """
        queued = 0
        with self._database.connection as connection:
            for candidate in candidates:
                first, second = candidate.pair
                cursor = connection.execute(
                    """
                    INSERT INTO entity_duplicate_candidates
                        (id, entity_id, other_id, score, reason, verdict, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (entity_id, other_id) DO NOTHING
                    """,
                    (
                        candidate.id,
                        first,
                        second,
                        candidate.score,
                        candidate.reason,
                        candidate.verdict.value,
                        _timestamp(candidate.recorded_at),
                    ),
                )
                queued += cursor.rowcount
        return queued

    def list_duplicates(
        self, verdict: DuplicateVerdict | None = DuplicateVerdict.PENDING
    ) -> list[DuplicateCandidate]:
        sql = "SELECT * FROM entity_duplicate_candidates"
        parameters: tuple[str, ...] = ()
        if verdict is not None:
            sql += " WHERE verdict = ?"
            parameters = (verdict.value,)
        rows = self._database.connection.execute(
            sql + " ORDER BY recorded_at, id", parameters
        ).fetchall()
        return [
            DuplicateCandidate(
                id=row["id"],
                entity_id=row["entity_id"],
                other_id=row["other_id"],
                score=row["score"],
                reason=row["reason"],
                verdict=DuplicateVerdict(row["verdict"]),
                recorded_at=datetime.fromisoformat(row["recorded_at"]),
            )
            for row in rows
        ]

    def set_duplicate_verdict(self, candidate_id: str, verdict: DuplicateVerdict) -> None:
        with self._database.connection as connection:
            connection.execute(
                "UPDATE entity_duplicate_candidates SET verdict = ? WHERE id = ?",
                (verdict.value, candidate_id),
            )

    # --- states and relations (OA-25) ---------------------------------------

    def record_state(self, state: EntityState) -> None:
        """Append a version of what is known, closing the one it replaces.

        The bi-temporal write. The state that was open is closed at the moment the
        new one becomes true, and the new row points back at it through
        `supersedes_id` -- the SQL form of the `:NEXT` chain. Nothing is deleted or
        overwritten, so the whole timeline stays queryable.

        One transaction, so a reader can never catch the entity with two open states
        or with none.
        """
        moment = _timestamp(state.valid_from or state.recorded_at)
        with self._database.connection as connection:
            open_row = connection.execute(
                """
                SELECT id FROM entity_states
                WHERE entity_id = ? AND valid_to IS NULL
                ORDER BY recorded_at DESC LIMIT 1
                """,
                (state.entity_id,),
            ).fetchone()
            supersedes = open_row["id"] if open_row else None
            if supersedes is not None:
                connection.execute(
                    "UPDATE entity_states SET valid_to = ? WHERE id = ?",
                    (moment, supersedes),
                )
            connection.execute(
                """
                INSERT INTO entity_states (id, entity_id, attributes, valid_from, valid_to,
                                           recorded_at, supersedes_id, source_document_id,
                                           source_chunk_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state.id,
                    state.entity_id,
                    json.dumps(state.attributes, ensure_ascii=False),
                    _timestamp(state.valid_from) if state.valid_from else None,
                    _timestamp(state.valid_to) if state.valid_to else None,
                    _timestamp(state.recorded_at),
                    supersedes,
                    state.source_document_id,
                    state.source_chunk_id,
                ),
            )

    def record_relation(self, relation: EntityRelation) -> None:
        """One connection, with its window and the document that claimed it.

        The same claim from two documents is two rows, because provenance is per
        document; the same claim from one document twice is one, which is what the
        UNIQUE this upserts against encodes.
        """
        with self._database.connection as connection:
            connection.execute(
                """
                INSERT INTO entity_relations (id, source_entity_id, target_entity_id,
                                              relation_type, valid_from, valid_to,
                                              confidence, source_document_id, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (source_entity_id, target_entity_id, relation_type,
                             valid_from, source_document_id)
                DO UPDATE SET valid_to = excluded.valid_to, confidence = excluded.confidence
                """,
                (
                    uuid4().hex,
                    relation.source_entity_id,
                    relation.target_entity_id,
                    relation.relation_type,
                    _timestamp(relation.valid_from) if relation.valid_from else None,
                    _timestamp(relation.valid_to) if relation.valid_to else None,
                    relation.confidence,
                    relation.source_document_id,
                    _timestamp(datetime.now(UTC)),
                ),
            )

    def entity_history(self, entity_id: str) -> list[EntityState]:
        """Every version this entity has had, oldest first."""
        return [entry.state for entry in self._timeline(entity_id)]

    def entity_picture(self, entity_id: str) -> EntityPicture | None:
        """Everything the Entities screen draws for one name."""
        row = self._database.connection.execute(
            "SELECT * FROM entities WHERE id = ?", (entity_id,)
        ).fetchone()
        if row is None:
            return None
        return EntityPicture(
            entity=_entity_from_row(row, self._aliases_by_entity().get(entity_id, [])),
            timeline=self._timeline(entity_id),
            documents=self._documents(entity_id),
            connections=self._connections(entity_id),
        )

    def _timeline(self, entity_id: str) -> list[TimelineEntry]:
        """States oldest first, each with the page its evidence sits on.

        Ordered by when the fact was true, falling back to when it was learned: a
        state with no `valid_from` still has to land somewhere, and the moment it
        was recorded is the only honest answer available.
        """
        rows = self._database.connection.execute(
            """
            SELECT s.*, c.page_start AS page, d.title AS document_title
            FROM entity_states s
            LEFT JOIN chunks c ON c.id = s.source_chunk_id
            LEFT JOIN documents d ON d.id = s.source_document_id
            WHERE s.entity_id = ?
            ORDER BY COALESCE(s.valid_from, s.recorded_at), s.recorded_at
            """,
            (entity_id,),
        ).fetchall()
        return [
            TimelineEntry(
                state=_state_from_row(row),
                page=row["page"],
                document_title=row["document_title"],
            )
            for row in rows
        ]

    def _documents(self, entity_id: str) -> list[DocumentMentions]:
        """Every document mentioning this entity, with the pages it appears on."""
        rows = self._database.connection.execute(
            """
            SELECT m.document_id AS document_id, d.title AS title, d.path AS path,
                   COUNT(*) AS mentions,
                   GROUP_CONCAT(DISTINCT m.page) AS pages
            FROM mentions m
            LEFT JOIN documents d ON d.id = m.document_id
            WHERE m.entity_id = ?
            GROUP BY m.document_id, d.title, d.path
            ORDER BY d.title, m.document_id
            """,
            (entity_id,),
        ).fetchall()
        return [
            DocumentMentions(
                document_id=row["document_id"],
                title=row["title"],
                path=row["path"],
                pages=sorted(int(p) for p in (row["pages"] or "").split(",") if p),
                mentions=row["mentions"],
            )
            for row in rows
        ]

    def _connections(self, entity_id: str, when: datetime | None = None) -> list[ConnectedEntity]:
        """Who this entity is connected to and how, in both directions.

        One edge read from two ends: landlord-of outgoing is tenant-of incoming, and
        the screen needs it from the side of the entity it is drawing.
        """
        rows = self._database.connection.execute(
            """
            SELECT r.relation_type AS relation_type, r.valid_from AS valid_from,
                   r.valid_to AS valid_to, r.confidence AS confidence,
                   r.source_document_id AS source_document_id,
                   CASE WHEN r.source_entity_id = :id THEN 'out' ELSE 'in' END AS direction,
                   o.id AS entity_id, o.entity_type AS entity_type,
                   o.canonical_name AS canonical_name
            FROM entity_relations r
            JOIN entities o
              ON o.id = CASE WHEN r.source_entity_id = :id
                             THEN r.target_entity_id ELSE r.source_entity_id END
            WHERE (r.source_entity_id = :id OR r.target_entity_id = :id)
              AND o.merged_into IS NULL
              AND (:moment IS NULL OR (
                    (r.valid_from IS NULL OR r.valid_from <= :moment)
                AND (r.valid_to   IS NULL OR r.valid_to   >  :moment)
              ))
            ORDER BY o.canonical_name, r.relation_type
            """,
            {"id": entity_id, "moment": _timestamp(when) if when else None},
        ).fetchall()
        return [
            ConnectedEntity(
                entity_id=row["entity_id"],
                entity_type=row["entity_type"],
                canonical_name=row["canonical_name"],
                relation_type=row["relation_type"],
                direction=row["direction"],
                valid_from=_maybe(row["valid_from"]),
                valid_to=_maybe(row["valid_to"]),
                confidence=row["confidence"],
                source_document_id=row["source_document_id"],
            )
            for row in rows
        ]

    def related_at(self, entity_id: str, when: datetime) -> list[ConnectedEntity]:
        """How this entity's connections stood on a given day."""
        return self._connections(entity_id, when)

    def state_at(self, entity_id: str, when: datetime) -> EntityState | None:
        """What was believed about this entity on a given day.

        Half-open: a state covers [valid_from, valid_to), so the day one closes is
        the first day of the next rather than a day belonging to both.
        """
        moment = _timestamp(when)
        row = self._database.connection.execute(
            """
            SELECT * FROM entity_states
            WHERE entity_id = ?
              AND (valid_from IS NULL OR valid_from <= ?)
              AND (valid_to IS NULL OR valid_to > ?)
            ORDER BY COALESCE(valid_from, recorded_at) DESC LIMIT 1
            """,
            (entity_id, moment, moment),
        ).fetchone()
        return _state_from_row(row) if row else None

    # --- reversible merge (OA-25) -------------------------------------------

    def current_id(self, entity_id: str) -> str | None:
        """The live entity an id stands for now: itself, or where its merges led.

        None for an id that was never stored. A duplicate candidate recorded before
        one of its entities was merged away still names the old id; this is how the
        service finds the entity that id became.
        """
        row = self._database.connection.execute(
            """
            WITH RECURSIVE chain(id, merged_into, depth) AS (
                SELECT id, merged_into, 0 FROM entities WHERE id = ?
                UNION ALL
                SELECT e.id, e.merged_into, chain.depth + 1
                FROM entities e JOIN chain ON e.id = chain.merged_into
                WHERE chain.depth < 64
            )
            SELECT id FROM chain WHERE merged_into IS NULL LIMIT 1
            """,
            (entity_id,),
        ).fetchone()
        return row["id"] if row else None

    def merge_entities(self, keep_id: str, merged_id: str) -> MergeReceipt:
        """Fold one entity into another, moving aliases, mentions, states and
        connections.

        Reversible, which is the hard half. Every column value moved is written to
        `entity_merge_moves` (0017), and the merged entity's row survives marked
        `merged_into`, so `unmerge_entities` puts back exactly what this moved -- even
        after a later merge has carried the rows on somewhere else.

        Some rows stay where they are, on the merged entity, which is hidden from then
        on and brings them back with it on an unmerge:

        * a mention, connection or name the keeper already has. Moving it would
          break a UNIQUE constraint and roll the whole merge back -- and the pairs
          the duplicate queue offers are exactly the ones that share claims;
        * a connection between the two of them, which would become a self-loop.
          It used to be deleted, and so could never be restored.

        Both entities must still be live: merging into or out of one that was already
        merged away would bury its rows on a hidden entity.
        """
        if keep_id == merged_id:
            raise ValueError("An entity cannot be merged into itself.")
        with self._database.connection as connection:
            rows = connection.execute(
                "SELECT id, merged_into FROM entities WHERE id IN (?, ?)", (keep_id, merged_id)
            ).fetchall()
            if len(rows) != 2:
                raise ValueError(f"No such entity pair: {keep_id!r}, {merged_id!r}")
            hidden = [row["id"] for row in rows if row["merged_into"] is not None]
            if hidden:
                raise ValueError(
                    f"Entity {hidden[0]!r} was already merged into another entity; "
                    "merge the entity it now belongs to."
                )

            def move(table: str, column: str, movable: str) -> int:
                return _move(connection, table, column, movable, keep_id, merged_id)

            mentions = move(
                "mentions",
                "entity_id",
                """
                SELECT m.id FROM mentions m
                WHERE m.entity_id = :merged
                  AND NOT EXISTS (
                      SELECT 1 FROM mentions k
                      WHERE k.entity_id = :keep AND k.chunk_id = m.chunk_id
                        AND k.char_start = m.char_start
                  )
                """,
            )
            states = move(
                "entity_states",
                "entity_id",
                "SELECT id FROM entity_states WHERE entity_id = :merged",
            )
            # `IS` rather than `=` for valid_from: UNIQUE lets two NULLs through, but
            # the keeper showing the same undated claim twice is still a duplicate.
            outgoing = move(
                "entity_relations",
                "source_entity_id",
                """
                SELECT r.id FROM entity_relations r
                WHERE r.source_entity_id = :merged AND r.target_entity_id <> :keep
                  AND NOT EXISTS (
                      SELECT 1 FROM entity_relations k
                      WHERE k.source_entity_id = :keep
                        AND k.target_entity_id = r.target_entity_id
                        AND k.relation_type = r.relation_type
                        AND k.valid_from IS r.valid_from
                        AND k.source_document_id = r.source_document_id
                  )
                """,
            )
            incoming = move(
                "entity_relations",
                "target_entity_id",
                """
                SELECT r.id FROM entity_relations r
                WHERE r.target_entity_id = :merged AND r.source_entity_id <> :keep
                  AND NOT EXISTS (
                      SELECT 1 FROM entity_relations k
                      WHERE k.target_entity_id = :keep
                        AND k.source_entity_id = r.source_entity_id
                        AND k.relation_type = r.relation_type
                        AND k.valid_from IS r.valid_from
                        AND k.source_document_id = r.source_document_id
                  )
                """,
            )

            moved = self._move_aliases(connection, keep_id, merged_id)
            connection.execute(
                "UPDATE entities SET merged_into = ? WHERE id = ?", (keep_id, merged_id)
            )

        logger.info(
            "Merged entity %s into %s: %d mention(s), %d state(s), %d connection(s)",
            merged_id,
            keep_id,
            mentions,
            states,
            outgoing + incoming,
        )
        return MergeReceipt(
            kept_id=keep_id,
            merged_id=merged_id,
            mentions_moved=mentions,
            states_moved=states,
            relations_moved=outgoing + incoming,
            aliases_moved=moved,
        )

    def unmerge_entities(self, merged_id: str) -> MergeReceipt:
        """Put back everything a merge moved off this entity."""
        with self._database.connection as connection:
            row = connection.execute(
                "SELECT merged_into FROM entities WHERE id = ?", (merged_id,)
            ).fetchone()
            if row is None or row["merged_into"] is None:
                raise ValueError(f"Entity {merged_id!r} is not the result of a merge.")
            keep_id: str = row["merged_into"]

            journal = connection.execute(
                "SELECT seq, table_name, row_key, column_name FROM entity_merge_moves "
                "WHERE merged_id = ? ORDER BY seq",
                (merged_id,),
            ).fetchall()
            if journal:
                receipt = _restore(connection, merged_id, keep_id, journal)
            else:
                # Merged before 0017: only the `merged_from` stamps say what moved.
                receipt = _restore_stamped(connection, merged_id, keep_id)

            # The merge demoted the entity's own name to an alias of the keeper.
            connection.execute(
                "UPDATE entity_aliases SET is_canonical = 1 WHERE entity_id = ? "
                "AND alias = (SELECT canonical_name FROM entities WHERE id = ?)",
                (merged_id, merged_id),
            )
            connection.execute("UPDATE entities SET merged_into = NULL WHERE id = ?", (merged_id,))
        return receipt

    # --- a person's corrections -------------------------------------------

    def update_entity(
        self, entity_id: str, *, name: str | None = None, entity_type: str | None = None
    ) -> Entity:
        """Rename an entity, change its type, or both.

        The old name stays as an alias, so the next document that uses it still
        resolves here. A name and type another entity already has is refused: that
        is two records of one thing, which Merge is for.
        """
        with self._database.connection as connection:
            row = connection.execute(
                "SELECT * FROM entities WHERE id = ? AND merged_into IS NULL", (entity_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"No entity {entity_id!r}.")
            new_name = (name or row["canonical_name"]).strip()
            new_type = (entity_type or row["entity_type"]).strip()
            if not new_name or not new_type:
                raise ValueError("An entity needs a name and a type.")
            taken = connection.execute(
                "SELECT id FROM entities WHERE entity_type = ? AND canonical_name = ? AND id <> ?",
                (new_type, new_name, entity_id),
            ).fetchone()
            if taken is not None:
                raise ValueError(
                    f"There is already a {new_type.lower()} called {new_name}. "
                    "Merge the two instead."
                )
            connection.execute(
                # A new name needs a new spelling: the old one was of the old name.
                "UPDATE entities SET canonical_name = ?, entity_type = ?, "
                "latin_name = CASE WHEN canonical_name = ? THEN latin_name END WHERE id = ?",
                (new_name, new_type, new_name, entity_id),
            )
            if new_name != row["canonical_name"]:
                connection.execute(
                    "UPDATE entity_aliases SET is_canonical = 0 WHERE entity_id = ?", (entity_id,)
                )
                _write_aliases(connection, entity_id, [new_name], canonical=True)
                connection.execute(
                    "UPDATE entity_aliases SET is_canonical = 1 WHERE entity_id = ? AND alias = ?",
                    (entity_id, new_name),
                )
        updated = next(e for e in self.list_entities() if e.id == entity_id)
        return updated

    def delete_entity(self, entity_id: str) -> int:
        """Delete an entity a person says is wrong, and remember it as rejected.

        Its mentions, history, connections and duplicate questions go with it
        (ON DELETE CASCADE), and so do the records merged into it, which would
        otherwise come back as entities of their own. Every name it was known by is
        kept in entity_rejections, so no later import or backfill files it again.
        Returns how many mentions went.
        """
        with self._database.connection as connection:
            row = connection.execute(
                "SELECT entity_type FROM entities WHERE id = ?", (entity_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"No entity {entity_id!r}.")
            # Itself, and whatever was merged into it, however many merges deep.
            family = [
                r["id"]
                for r in connection.execute(
                    """
                    WITH RECURSIVE folded(id) AS (
                        SELECT ?
                        UNION SELECT e.id FROM entities e JOIN folded f ON e.merged_into = f.id
                    )
                    SELECT id FROM folded
                    """,
                    (entity_id,),
                ).fetchall()
            ]
            marks = ",".join("?" * len(family))
            names = connection.execute(
                f"SELECT alias FROM entity_aliases WHERE entity_id IN ({marks}) "
                f"UNION SELECT canonical_name FROM entities WHERE id IN ({marks})",
                (*family, *family),
            ).fetchall()
            now = _timestamp(datetime.now(UTC))
            connection.executemany(
                """
                INSERT INTO entity_rejections (entity_type, name_folded, name, rejected_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (entity_type, name_folded) DO NOTHING
                """,
                [
                    (row["entity_type"], rejection_key(r[0]), r[0], now)
                    for r in names
                    if r[0].strip()
                ],
            )
            [mentions] = connection.execute(
                f"SELECT COUNT(*) FROM mentions WHERE entity_id IN ({marks})", family
            ).fetchone()
            # Merged records first: their merged_into points at the one going.
            connection.execute(f"DELETE FROM entities WHERE id IN ({marks})", family)
        return int(mentions)

    def rejected_names(self) -> set[tuple[str, str]]:
        """(entity type, folded name) for every name a person deleted."""
        rows = self._database.connection.execute(
            "SELECT entity_type, name_folded FROM entity_rejections"
        ).fetchall()
        return {(r["entity_type"], r["name_folded"]) for r in rows}

    @staticmethod
    def _move_aliases(connection: sqlite3.Connection, keep_id: str, merged_id: str) -> list[str]:
        """Move the merged entity's names onto the keeper, skipping any it already
        answers to. A name the keeper already had is left on the merged entity rather
        than moved, so an unmerge does not take one of the keeper's own names away."""
        known = {
            r["alias"].casefold()
            for r in connection.execute(
                "SELECT alias FROM entity_aliases WHERE entity_id = ?", (keep_id,)
            ).fetchall()
        }
        moving = [
            (r["seq"], r["alias"])
            for r in connection.execute(
                "SELECT seq, alias FROM entity_aliases WHERE entity_id = ? ORDER BY seq",
                (merged_id,),
            ).fetchall()
            if r["alias"].casefold() not in known
        ]
        connection.executemany(
            "INSERT INTO entity_merge_moves (merged_id, table_name, row_key, column_name) "
            "VALUES (?, 'entity_aliases', ?, 'entity_id')",
            [(merged_id, str(seq)) for seq, _ in moving],
        )
        connection.executemany(
            "UPDATE entity_aliases SET entity_id = ?, is_canonical = 0, "
            "merged_from = COALESCE(merged_from, ?) WHERE seq = ?",
            [(keep_id, merged_id, seq) for seq, _ in moving],
        )
        return [alias for _, alias in moving]


#: The primary key a journal row's `row_key` holds, per table. Table and column names
#: are only ever taken from here and from literals, never from input.
_ROW_KEY = {
    "mentions": "id",
    "entity_states": "id",
    "entity_relations": "id",
    "entity_aliases": "seq",
}


def _move(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    movable: str,
    keep_id: str,
    merged_id: str,
) -> int:
    """Point `column` of the rows `movable` selects at the keeper, journaling each.

    `merged_from` keeps the first merge that moved the row: a later merge in a chain
    must not overwrite it, or the older merge loses track of its rows.
    """
    keys = [
        r[0] for r in connection.execute(movable, {"keep": keep_id, "merged": merged_id}).fetchall()
    ]
    if not keys:
        return 0
    connection.executemany(
        "INSERT INTO entity_merge_moves (merged_id, table_name, row_key, column_name) "
        "VALUES (?, ?, ?, ?)",
        [(merged_id, table, str(key), column) for key in keys],
    )
    connection.executemany(
        f"UPDATE {table} SET {column} = ?, merged_from = COALESCE(merged_from, ?) "
        f"WHERE {_ROW_KEY[table]} = ?",
        [(keep_id, merged_id, key) for key in keys],
    )
    return len(keys)


def _restore(
    connection: sqlite3.Connection,
    merged_id: str,
    keep_id: str,
    journal: Sequence[sqlite3.Row],
) -> MergeReceipt:
    """Write every journaled column back to `merged_id`, wherever the row is now.

    The journal rows go too, and so do any a *later* merge wrote for the same column:
    that merge moved the row while it belonged to its keeper, and the row is not the
    keeper's any more. Earlier merges' rows stay -- unmerging K before M, when M was
    merged into K, must leave M's own unmerge intact.
    """
    counts = {"mentions": 0, "entity_states": 0, "entity_relations": 0}
    aliases: list[str] = []
    for entry in journal:
        table, column, key = entry["table_name"], entry["column_name"], entry["row_key"]
        if table not in _ROW_KEY or column not in {
            "entity_id",
            "source_entity_id",
            "target_entity_id",
        }:
            raise ValueError(f"Unexpected merge journal entry: {table}.{column}")
        row_key: object = int(key) if table == "entity_aliases" else key
        changed = connection.execute(
            f"UPDATE {table} SET {column} = ?, "
            "merged_from = CASE WHEN merged_from = ? THEN NULL ELSE merged_from END "
            f"WHERE {_ROW_KEY[table]} = ?",
            (merged_id, merged_id, row_key),
        ).rowcount
        connection.execute(
            "DELETE FROM entity_merge_moves "
            "WHERE table_name = ? AND row_key = ? AND column_name = ? AND seq >= ?",
            (table, key, column, entry["seq"]),
        )
        if not changed:
            continue  # the row itself is gone (its document was deleted)
        if table == "entity_aliases":
            alias = connection.execute(
                "SELECT alias FROM entity_aliases WHERE seq = ?", (row_key,)
            ).fetchone()
            aliases.append(alias["alias"])
        else:
            counts[table] += 1
    return MergeReceipt(
        kept_id=keep_id,
        merged_id=merged_id,
        mentions_moved=counts["mentions"],
        states_moved=counts["entity_states"],
        relations_moved=counts["entity_relations"],
        aliases_moved=aliases,
    )


def _restore_stamped(connection: sqlite3.Connection, merged_id: str, keep_id: str) -> MergeReceipt:
    """The pre-0017 unmerge, for a merge made before the journal existed: whatever
    still carries this entity's `merged_from` stamp goes back."""
    mentions = connection.execute(
        "UPDATE mentions SET entity_id = ?, merged_from = NULL WHERE merged_from = ?",
        (merged_id, merged_id),
    ).rowcount
    states = connection.execute(
        "UPDATE entity_states SET entity_id = ?, merged_from = NULL WHERE merged_from = ?",
        (merged_id, merged_id),
    ).rowcount
    outgoing = connection.execute(
        "UPDATE entity_relations SET source_entity_id = ?, merged_from = NULL "
        "WHERE merged_from = ? AND source_entity_id = ?",
        (merged_id, merged_id, keep_id),
    ).rowcount
    incoming = connection.execute(
        "UPDATE entity_relations SET target_entity_id = ?, merged_from = NULL "
        "WHERE merged_from = ? AND target_entity_id = ?",
        (merged_id, merged_id, keep_id),
    ).rowcount
    aliases = [
        r["alias"]
        for r in connection.execute(
            "SELECT alias FROM entity_aliases WHERE merged_from = ?", (merged_id,)
        ).fetchall()
    ]
    connection.execute(
        "UPDATE entity_aliases SET entity_id = ?, merged_from = NULL WHERE merged_from = ?",
        (merged_id, merged_id),
    )
    return MergeReceipt(
        kept_id=keep_id,
        merged_id=merged_id,
        mentions_moved=mentions,
        states_moved=states,
        relations_moved=outgoing + incoming,
        aliases_moved=aliases,
    )


def _write_aliases(
    connection: sqlite3.Connection, entity_id: str, aliases: Sequence[str], *, canonical: bool
) -> None:
    connection.executemany(
        """
        INSERT INTO entity_aliases (entity_id, alias, is_canonical, alias_folded)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (entity_id, alias) DO NOTHING
        """,
        [
            (entity_id, alias, int(canonical), fold_name(alias))
            for alias in aliases
            if alias.strip()
        ],
    )


#: A word, as the name index splits one: letters and digits in any script.
_WORD = re.compile(r"\w+")
#: Shorter words are not looked up as names: "al" or "de" would find half the library.
_NAME_WORD = 3
#: Words of a question that are never what it is about, in the app's three languages,
#: folded as `fold_name` folds them. Not a full stop-word list: only the words a
#: question about people, places and organisations is made of.
_QUESTION_TEXT = """
    the and for are was were has have had did does doing done with without about from
    into what which who whom whose when where why how many much there their they them
    his her hers its this that these those all any some each every not but also
    tell show give list name names named called call people person persons someone
    anyone everyone man woman men women company companies organisation organization
    organisations organizations place places mentioned mention mentions document
    documents file files library say says said know
    les des une est sont qui que quoi quel quelle quels quelles comment combien dans
    avec pour par sur ont été personne personnes nommé nommée nommés appelé appelée
    société sociétés lieu lieux mentionné mentionnée
    ما ماذا من كم هل في عن على الى إلى مع هذا هذه ذلك تلك الذي التي الذين كل بعض
    شخص اشخاص أشخاص الاشخاص الأشخاص اسم اسمه اسمها المسمى المسماة يسمى شركة الشركة
    مكان المكان مستند المستند مستندات المستندات الوثائق مذكور المذكور ذكر
    """
_QUESTION_WORDS = frozenset(fold_name(word).casefold() for word in _QUESTION_TEXT.split())


def _fts_query(name: str) -> str:
    """One FTS5 phrase, quoted, so a name carrying a hyphen, an apostrophe or the
    word AND is searched for rather than parsed as an operator."""
    return '"' + name.replace('"', '""') + '"'
