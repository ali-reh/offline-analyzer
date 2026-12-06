"""The organizer's pure half (OA-22, step 2): where each document would go.

Nothing here touches a disk. `exists` is passed in, so every test states exactly
which paths are taken and the plan can be checked without a single file.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from offline_analyzer.analysis.organizer import build_plan, safe_folder_name
from offline_analyzer.core.models import (
    NEEDS_REVIEW,
    Document,
    FileType,
    PlanItemStatus,
)

BASE = Path("/out")


def doc(
    name: str,
    category: str | None = "Contract",
    year: int = 2024,
    folder: str = "/in",
    doc_id: str | None = None,
) -> Document:
    return Document(
        id=doc_id or f"{folder}/{name}",
        path=Path(folder) / name,
        sha256=f"sha-{folder}-{name}",
        file_type=FileType.TEXT,
        size_bytes=1,
        modified_at=datetime(year, 6, 1, tzinfo=UTC),
        category=category,
    )


def exists_in(*paths: str) -> Callable[[Path], bool]:
    taken = {Path(p) for p in paths}
    return lambda path: path in taken


# --- folder names --------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "safe"),
    [
        ("Contract", "Contract"),
        ("Contract/Lease", "Contract_Lease"),
        ('a<b>c:d"e\\f|g?h*i', "a_b_c_d_e_f_g_h_i"),
        ("Report...", "Report"),
        ("  Report  ", "Report"),
        ("CON", "CON_"),
        ("lpt1", "lpt1_"),
        ("عقود", "عقود"),
        ("...", "_"),
        ("", "_"),
    ],
)
def test_safe_folder_name(raw: str, safe: str) -> None:
    assert safe_folder_name(raw) == safe


def test_safe_folder_name_is_bounded() -> None:
    assert len(safe_folder_name("x" * 500)) <= 100


# --- destinations --------------------------------------------------------------


def test_destination_is_category_then_year() -> None:
    plan = build_plan([(doc("lease.pdf"), 0.92)], base=BASE, exists=exists_in("/in/lease.pdf"))

    (item,) = plan.items
    assert item.destination == BASE / "Contract" / "2024" / "lease.pdf"
    assert item.status is PlanItemStatus.READY
    assert item.category == "Contract"
    assert item.year == 2024


def test_confidence_is_carried_through() -> None:
    plan = build_plan([(doc("a.pdf"), 0.61)], base=BASE, exists=exists_in("/in/a.pdf"))

    assert plan.items[0].confidence == 0.61


def test_needs_review_is_a_folder_like_any_other() -> None:
    plan = build_plan(
        [(doc("a.pdf", category=NEEDS_REVIEW), 0.3)], base=BASE, exists=exists_in("/in/a.pdf")
    )

    assert plan.items[0].destination == BASE / NEEDS_REVIEW / "2024" / "a.pdf"


def test_category_is_made_safe_for_windows() -> None:
    plan = build_plan(
        [(doc("a.pdf", category="Legal: Leases"), None)], base=BASE, exists=exists_in("/in/a.pdf")
    )

    assert plan.items[0].destination == BASE / "Legal_ Leases" / "2024" / "a.pdf"
    # The plan still reports the category as the library knows it.
    assert plan.items[0].category == "Legal: Leases"


# --- documents that are left alone ---------------------------------------------


def test_uncategorized_document_is_skipped_not_forced_into_a_folder() -> None:
    # Never summarized is a normal, complete state; the organizer must not treat it
    # as a problem or invent a category for it.
    plan = build_plan(
        [(doc("a.pdf", category=None), None)], base=BASE, exists=exists_in("/in/a.pdf")
    )

    (item,) = plan.items
    assert item.status is PlanItemStatus.SKIPPED
    assert item.destination is None
    assert item.reason == "not categorized yet"


def test_missing_source_is_skipped() -> None:
    plan = build_plan([(doc("gone.pdf"), 0.9)], base=BASE, exists=exists_in())

    (item,) = plan.items
    assert item.status is PlanItemStatus.SKIPPED
    assert item.reason == "file not found"


def test_file_already_in_place_is_skipped() -> None:
    placed = doc("a.pdf", folder="/out/Contract/2024")

    plan = build_plan([(placed, 0.9)], base=BASE, exists=exists_in("/out/Contract/2024/a.pdf"))

    (item,) = plan.items
    assert item.status is PlanItemStatus.SKIPPED
    assert item.reason == "already in place"


def test_ready_leaves_out_skipped_items() -> None:
    plan = build_plan(
        [(doc("a.pdf"), 0.9), (doc("b.pdf", category=None), None)],
        base=BASE,
        exists=exists_in("/in/a.pdf", "/in/b.pdf"),
    )

    assert [i.document_id for i in plan.ready] == ["/in/a.pdf"]


# --- name clashes --------------------------------------------------------------


def test_clash_with_a_file_already_on_disk_is_renamed() -> None:
    plan = build_plan(
        [(doc("lease.pdf"), 0.9)],
        base=BASE,
        exists=exists_in("/in/lease.pdf", "/out/Contract/2024/lease.pdf"),
    )

    (item,) = plan.items
    assert item.destination == BASE / "Contract" / "2024" / "lease (2).pdf"
    assert item.status is PlanItemStatus.RENAMED


def test_clash_between_two_documents_in_the_same_plan_is_renamed() -> None:
    plan = build_plan(
        [(doc("lease.pdf", folder="/in/a"), 0.9), (doc("lease.pdf", folder="/in/b"), 0.9)],
        base=BASE,
        exists=exists_in("/in/a/lease.pdf", "/in/b/lease.pdf"),
    )

    destinations = sorted(str(i.destination) for i in plan.items)
    assert destinations == [
        str(BASE / "Contract" / "2024" / "lease (2).pdf"),
        str(BASE / "Contract" / "2024" / "lease.pdf"),
    ]


def test_clash_counter_skips_numbers_already_taken() -> None:
    plan = build_plan(
        [(doc("lease.pdf"), 0.9)],
        base=BASE,
        exists=exists_in(
            "/in/lease.pdf",
            "/out/Contract/2024/lease.pdf",
            "/out/Contract/2024/lease (2).pdf",
        ),
    )

    assert plan.items[0].destination == BASE / "Contract" / "2024" / "lease (3).pdf"


def test_names_that_differ_only_in_case_clash() -> None:
    # Windows treats Lease.pdf and lease.pdf as the same file.
    plan = build_plan(
        [(doc("Lease.pdf", folder="/in/a"), 0.9), (doc("lease.pdf", folder="/in/b"), 0.9)],
        base=BASE,
        exists=exists_in("/in/a/Lease.pdf", "/in/b/lease.pdf"),
    )

    names = {i.destination.name.casefold() for i in plan.items if i.destination}
    assert len(names) == 2


def test_the_same_documents_always_give_the_same_plan() -> None:
    entries = [(doc("lease.pdf", folder="/in/b"), 0.9), (doc("lease.pdf", folder="/in/a"), 0.9)]
    exists = exists_in("/in/a/lease.pdf", "/in/b/lease.pdf")

    first = build_plan(entries, base=BASE, exists=exists)
    second = build_plan(list(reversed(entries)), base=BASE, exists=exists)

    assert {(i.document_id, i.destination) for i in first.items} == {
        (i.document_id, i.destination) for i in second.items
    }
