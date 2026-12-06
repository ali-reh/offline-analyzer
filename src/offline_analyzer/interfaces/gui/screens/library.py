"""The document rows the Overview and Documents screens share, and what both say
when nothing has been imported. Each screen has its own module."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from offline_analyzer.interfaces.gui.screens.base import EmptySpec
from offline_analyzer.interfaces.gui.screens.common import (
    KIND,
    document_status,
    short_date,
)
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    Icon,
    Status,
)

Go = Callable[[ScreenId], None]


def nothing_imported(go: Go) -> EmptySpec:
    return EmptySpec(
        Icon.IMPORT,
        "Nothing imported yet",
        "Import a folder of PDFs, Word and PowerPoint files, or scans. They are read, "
        "summarized and made searchable here, on this machine.",
        primary=Action("Import documents", lambda: go(ScreenId.IMPORT)),
    )


@dataclass(frozen=True)
class DocumentRow:
    id: str
    title: str
    kind: str
    pages: int
    status: Status
    category: str
    language: str
    modified: str
    modified_at: datetime  # for ordering and filtering; `modified` is how it reads


def document_rows(services: AppServices) -> list[DocumentRow]:
    """Every document in the library, the newest first (the redesign's Documents)."""
    documents = services.documents
    rows = []
    for document in documents.list_all():
        rows.append(
            DocumentRow(
                id=document.id,
                title=document.title or document.path.name,
                kind=KIND[document.file_type],
                pages=documents.count_pages(document.id),
                status=document_status(document, documents.get_summary(document.id)),
                category=document.category or "",
                language=document.language or "",
                # A change made here counts: a new category is news about the file.
                modified=short_date(document.last_modified),
                modified_at=document.last_modified,
            )
        )
    return sorted(rows, key=lambda row: row.modified_at, reverse=True)
