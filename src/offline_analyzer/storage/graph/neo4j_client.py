# ---------------------------------------------------------------------------
# COMMENTED OUT: Neo4j is not in use (OA-25 runs on SQLite, per ADR-0002).
# Kept rather than deleted because it was verified working against a real
# server (16/16 integration tests green) and backlog #16c may still want it.
# To bring it back: uncomment this file and the other blocks marked the same
# way in ports.py, bootstrap.py, entity_service.py and tests/fakes.py.
# ---------------------------------------------------------------------------

# """Connect to Neo4j, check it is there, and apply the Cypher migrations once.
#
# The driver is an optional extra (`pip install -e ".[graph]"`), so it is imported
# inside the functions that need it: a build without it loses the graph, not the app.
#
# Note for whoever reconciles the tickets: OA-25 is written against Neo4j, while
# ADR-0002 makes SQLite the system of record and the Neo4j graph a derived projection
# (backlog #16c). This module implements the ticket. If the ADR wins later, everything
# here stays valid as the projection it describes -- the graph model below is the one
# `docs/schema.md` already specifies, one-to-one with the SQLite tables.
# """
#
# from __future__ import annotations
#
# import logging
# from dataclasses import dataclass
# from typing import TYPE_CHECKING, Any
#
# from offline_analyzer.config.settings import GraphSection
# from offline_analyzer.core.errors import GraphUnavailableError
#
# if TYPE_CHECKING:  # pragma: no cover - typing only
#     from neo4j import Driver
#
# logger = logging.getLogger(__name__)
#
# #: Named Cypher migrations, applied in order and recorded so they run once.
# #:
# #: Each statement is separately `IF NOT EXISTS`, so re-running is harmless even on a
# #: database whose bookkeeping node was lost. The record exists so an operator can see
# #: what has been applied, which is the same reason `schema_migrations` exists in
# #: SQLite.
# MIGRATIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
#     (
#         "0001_entity_graph",
#         (
#             "CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (e:Entity) REQUIRE e.id IS UNIQUE",
#             # The resolver's rule, mirrored from the SQLite UNIQUE: one (type, name)
#             # is one entity, so a projection cannot invent a second.
#             "CREATE CONSTRAINT entity_type_name IF NOT EXISTS "
#             "FOR (e:Entity) REQUIRE (e.type, e.canonical_name) IS UNIQUE",
#             "CREATE CONSTRAINT entity_state_id IF NOT EXISTS "
#             "FOR (s:EntityState) REQUIRE s.id IS UNIQUE",
#             "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
#             "CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE",
#             "CREATE INDEX entity_type IF NOT EXISTS FOR (e:Entity) ON (e.type)",
#             # "What is true now" is the commonest read, as in SQLite.
#             "CREATE INDEX entity_state_open IF NOT EXISTS FOR (s:EntityState) ON (s.valid_to)",
#             # The counterpart of entity_names_fts: name search over canonical name
#             # and aliases together.
#             "CREATE FULLTEXT INDEX entity_names IF NOT EXISTS "
#             "FOR (e:Entity) ON EACH [e.canonical_name, e.aliases]",
#         ),
#     ),
# )
#
#
# @dataclass(frozen=True, slots=True)
# class GraphHealth:
#     """What the status bar and `system doctor` need to say about the graph."""
#
#     reachable: bool
#     detail: str
#     version: str | None = None
#     database: str | None = None
#
#     @property
#     def ok(self) -> bool:
#         return self.reachable
#
#
# class Neo4jClient:
#     """One driver for the process, plus the schema it needs.
#
#     The driver is built on first use rather than in `__init__`, so constructing a
#     client on a machine with no server costs nothing and fails where it is used.
#     """
#
#     def __init__(self, section: GraphSection) -> None:
#         self._section = section
#         self._driver: Driver | None = None
#         self._migrated = False
#
#     @property
#     def database(self) -> str:
#         return self._section.database
#
#     @property
#     def driver(self) -> Driver:
#         if self._driver is None:
#             self._driver = self._connect()
#         return self._driver
#
#     def _connect(self) -> Driver:
#         try:
#             from neo4j import GraphDatabase
#         except ImportError as exc:  # pragma: no cover - depends on the install
#             raise GraphUnavailableError(
#                 "The neo4j driver is not installed. Install the graph extra: "
#                 'pip install -e ".[graph]"'
#             ) from exc
#
#         return GraphDatabase.driver(
#             self._section.uri,
#             auth=(self._section.user, self._section.password.get_secret_value()),
#         )
#
#     def health(self) -> GraphHealth:
#         """Whether the graph can be reached, as a value rather than an exception.
#
#         Health checks are asked for precisely when something may be down, so this
#         one reports rather than raises: the status bar says "Neo4j: not running" and
#         every other feature carries on.
#         """
#         try:
#             self.driver.verify_connectivity()
#             records, _, _ = self.driver.execute_query(
#                 "CALL dbms.components() YIELD name, versions "
#                 "WHERE name = 'Neo4j Kernel' RETURN versions[0] AS version",
#                 database_=self.database,
#             )
#             version = records[0]["version"] if records else None
#         except GraphUnavailableError as exc:
#             return GraphHealth(reachable=False, detail=str(exc))
#         except Exception as exc:
#             return GraphHealth(reachable=False, detail=f"{type(exc).__name__}: {exc}")
#         return GraphHealth(
#             reachable=True,
#             detail=f"connected to {self._section.uri}",
#             version=version,
#             database=self.database,
#         )
#
#     def apply_migrations(self) -> list[str]:
#         """Run the migrations this database has not had, and say which ran."""
#         applied = self._applied()
#         ran: list[str] = []
#         for name, statements in MIGRATIONS:
#             if name in applied:
#                 continue
#             for statement in statements:
#                 self.execute(statement)
#             self.execute(
#                 "MERGE (m:SchemaMigration {name: $name}) ON CREATE SET m.applied_at = datetime()",
#                 {"name": name},
#             )
#             ran.append(name)
#             logger.info("Applied Cypher migration %s", name)
#         self._migrated = True
#         return ran
#
#     def ensure_schema(self) -> None:
#         """Apply the migrations once per process, however often this is called."""
#         if not self._migrated:
#             self.apply_migrations()
#
#     def _applied(self) -> set[str]:
#         records, _, _ = self.driver.execute_query(
#             "MATCH (m:SchemaMigration) RETURN m.name AS name", database_=self.database
#         )
#         return {record["name"] for record in records}
#
#     def execute(self, query: str, parameters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
#         """Run one statement and return its rows as plain dicts.
#
#         Plain dicts rather than driver Records, so nothing above this module has to
#         import neo4j to read a result.
#         """
#         records, _, _ = self.driver.execute_query(query, parameters or {}, database_=self.database)
#         return [dict(record) for record in records]
#
#     def close(self) -> None:
#         if self._driver is not None:
#             self._driver.close()
#             self._driver = None
#
