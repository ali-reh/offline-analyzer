"""Turn the Search screen's filter bar into a SQL predicate on `documents`.

Written once and used by both searches, so keyword and semantic cannot drift into
disagreeing about what "category = contracts" means.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from offline_analyzer.core.models import SearchFilters


def where_clause(filters: SearchFilters, alias: str = "d") -> tuple[str, list[Any]]:
    """The predicate and its parameters, or ("", []) when nothing is filtered.

    `alias` is the documents table's alias in the caller's query. It is chosen by the
    calling code, never by a user, which is why it can be interpolated; every value
    below is bound.
    """
    clauses: list[str] = []
    params: list[Any] = []

    for column, values in (
        ("file_type", [file_type.value for file_type in filters.file_types]),
        ("category", list(filters.categories)),
        ("language", list(filters.languages)),
        ("status", [status.value for status in filters.statuses]),
        ("id", list(filters.document_ids)),
    ):
        if values:
            clauses.append(f"{alias}.{column} IN ({','.join('?' * len(values))})")
            params.extend(values)

    # modified_at is stored as ISO-8601 in UTC, so a string comparison is a date
    # comparison -- as long as both sides are normalised the same way, which is what
    # _boundary does for a naive value.
    if filters.modified_from is not None:
        clauses.append(f"{alias}.modified_at >= ?")
        params.append(_boundary(filters.modified_from))
    if filters.modified_to is not None:
        clauses.append(f"{alias}.modified_at <= ?")
        params.append(_boundary(filters.modified_to))

    # Searching inside one entity (OA-51). A subquery rather than a join, so this
    # composes with whatever the caller already selected from and cannot multiply
    # rows when a document mentions the entity many times.
    if filters.entity_id is not None:
        clauses.append(f"{alias}.id IN (SELECT document_id FROM mentions WHERE entity_id = ?)")
        params.append(filters.entity_id)

    # The period a question asks about: the documents dated in it (0036_records.sql).
    if filters.dated_from is not None and filters.dated_to is not None:
        clauses.append(
            f"{alias}.id IN (SELECT document_id FROM record_documents WHERE day BETWEEN ? AND ?)"
        )
        params.extend([filters.dated_from.isoformat(), filters.dated_to.isoformat()])

    return " AND ".join(clauses), params


def _boundary(value: datetime) -> str:
    """A naive datetime is read as UTC, matching how the repository writes one, rather
    than being shifted by whatever timezone the machine happens to be in."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()
