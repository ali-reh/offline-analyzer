"""Work out where each document would go: <base>/<category>/<year>/<file name>.

This half of the organizer is pure. It never reads or writes a file itself; whether a
path is taken is asked through `exists`, so the service passes `Path.exists` and the
tests pass a set. Applying the plan, and undoing it, is `OrganizeService`'s job.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path

from offline_analyzer.core.models import Document, OrganizePlan, PlanItem, PlanItemStatus

#: (document, how sure the classifier was of its category; None when unknown)
PlanEntry = tuple[Document, float | None]

_MAX_FOLDER_NAME = 100
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{n}" for n in range(1, 10)),
    *(f"LPT{n}" for n in range(1, 10)),
}  # fmt: skip


def safe_folder_name(name: str) -> str:
    """A category as a folder name that Windows accepts.

    Characters Windows forbids become `_`, trailing dots and surrounding spaces go
    (Explorer silently drops them, so the folder would not be where the log says),
    and reserved device names such as CON get a `_` so they stop being devices.
    Arabic and every other script pass through unchanged.
    """
    cleaned = _INVALID.sub("_", name).strip().rstrip(". ")
    cleaned = cleaned[:_MAX_FOLDER_NAME].rstrip(". ")
    if not cleaned:
        return "_"
    if cleaned.split(".")[0].upper() in _RESERVED:
        return cleaned + "_"
    return cleaned


def build_plan(
    entries: Iterable[PlanEntry],
    *,
    base: Path,
    exists: Callable[[Path], bool],
) -> OrganizePlan:
    """Propose a destination for every document, without touching the disk.

    Documents are visited in source-path order, so the same library always gives the
    same plan, and when two files want one name the first keeps it.
    """
    items: list[PlanItem] = []
    # Destinations already promised to an earlier row, compared case-insensitively
    # because Windows treats Lease.pdf and lease.pdf as one file.
    claimed: set[str] = set()

    for document, confidence in sorted(entries, key=lambda entry: str(entry[0].path)):
        items.append(_plan_one(document, confidence, base, exists, claimed))

    return OrganizePlan(base=base, items=items)


def _plan_one(
    document: Document,
    confidence: float | None,
    base: Path,
    exists: Callable[[Path], bool],
    claimed: set[str],
) -> PlanItem:
    year = document.modified_at.year

    def skipped(reason: str) -> PlanItem:
        return PlanItem(
            document_id=document.id,
            source=document.path,
            category=document.category,
            year=year,
            confidence=confidence,
            status=PlanItemStatus.SKIPPED,
            reason=reason,
        )

    # Never summarized is a complete state, not an unfinished one: leave it alone
    # rather than invent a category for it.
    if not document.category:
        return skipped("not categorized yet")
    if not exists(document.path):
        return skipped("file not found")

    wanted = base / safe_folder_name(document.category) / str(year) / document.path.name
    if _same(wanted, document.path):
        return skipped("already in place")

    destination = _free_name(wanted, exists, claimed)
    claimed.add(_key(destination))
    return PlanItem(
        document_id=document.id,
        source=document.path,
        destination=destination,
        category=document.category,
        year=year,
        confidence=confidence,
        status=PlanItemStatus.READY if destination == wanted else PlanItemStatus.RENAMED,
    )


def _free_name(wanted: Path, exists: Callable[[Path], bool], claimed: set[str]) -> Path:
    """`wanted`, or the first of `name (2).ext`, `name (3).ext`, ... that is free."""
    candidate, n = wanted, 2
    while exists(candidate) or _key(candidate) in claimed:
        candidate = wanted.with_name(f"{wanted.stem} ({n}){wanted.suffix}")
        n += 1
    return candidate


def _key(path: Path) -> str:
    return str(path).casefold()


def _same(a: Path, b: Path) -> bool:
    return _key(a) == _key(b)


def with_category(
    plan: OrganizePlan,
    document_id: str,
    category: str,
    *,
    exists: Callable[[Path], bool],
) -> OrganizePlan:
    """`plan` with one row filed under `category` instead: a new destination by the
    same rules, never one another row already has. Still only a plan."""
    claimed = {
        _key(item.destination)
        for item in plan.items
        if item.destination is not None and item.document_id != document_id
    }
    items = []
    for item in plan.items:
        if item.document_id != document_id or item.year is None:
            items.append(item)
            continue
        wanted = plan.base / safe_folder_name(category) / str(item.year) / item.source.name
        if _same(wanted, item.source):
            update = {"status": PlanItemStatus.SKIPPED, "destination": None}
            items.append(
                item.model_copy(
                    update={**update, "category": category, "reason": "already in place"}
                )
            )
            continue
        destination = _free_name(wanted, exists, claimed)
        status = PlanItemStatus.READY if destination == wanted else PlanItemStatus.RENAMED
        items.append(
            item.model_copy(
                update={
                    "category": category,
                    "destination": destination,
                    "status": status,
                    "reason": None,
                }
            )
        )
    return OrganizePlan(base=plan.base, items=items)
