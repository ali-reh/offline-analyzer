"""Small translations every screen needs: a document's status as a pill, a date and a
file type as a person reads them."""

from __future__ import annotations

from datetime import datetime

from offline_analyzer.core.models import (
    NEEDS_REVIEW,
    Document,
    DocumentStatus,
    FileType,
    IngestStatus,
    Summary,
)
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.widgets import Status

KIND = {
    FileType.PDF: "PDF",
    FileType.DOCX: "Word",
    FileType.PPTX: "PowerPoint",
    FileType.IMAGE: "Image",
    FileType.TEXT: "Text",
    FileType.UNKNOWN: "Other",
}

#: Below this, a page read by OCR is flagged for a person to check: the default of
#: ocr.review_below, which puts the document in Needs review (a test keeps them equal).
#: The design's 84% scan passes; its 61% signature letter does not.
LOW_OCR = 0.7


def document_status(document: Document, summary: Summary | None) -> Status:
    if document.status is DocumentStatus.FAILED:
        return Status.FAILED
    if document.category == NEEDS_REVIEW or (summary is not None and summary.needs_review):
        return Status.NEEDS_REVIEW
    if document.status in (DocumentStatus.SUMMARIZED, DocumentStatus.ENTITIES_EXTRACTED):
        return Status.ANALYZED
    if document.status is DocumentStatus.DISCOVERED:
        return Status.QUEUED
    return Status.ANALYZING


def ingest_status(status: IngestStatus, ocr_confidence: float | None) -> Status:
    if status is IngestStatus.PROCESSED:
        low = ocr_confidence is not None and ocr_confidence < LOW_OCR
        return Status.NEEDS_REVIEW if low else Status.ANALYZED
    return {
        IngestStatus.SKIPPED: Status.SKIPPED,
        IngestStatus.NEEDS_PASSWORD: Status.NEEDS_PASSWORD,
        IngestStatus.FAILED: Status.FAILED,
        # Not imported yet: the next import picks it up.
        IngestStatus.CANCELLED: Status.QUEUED,
        IngestStatus.QUEUED: Status.QUEUED,
        IngestStatus.IMPORTING: Status.ANALYZING,
    }[status]


def short_date(moment: datetime | None) -> str:
    """ "4 Nov 2026", the month in the interface language."""
    return f"{moment.day} {t(f'{moment:%b}')} {moment.year}" if moment is not None else ""


def percent(value: float | None) -> str:
    return f"{round(value * 100)}%" if value is not None else ""
