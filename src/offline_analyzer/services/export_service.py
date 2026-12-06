"""Write selected documents through each configured Exporter (OA-23).

The service owns the two things every format shares: which documents are in scope,
and what is known about each one. It assembles those rows once and hands the same
sequence to `export` or to `preview`, which is what keeps the screen's preview and
the written file from drifting apart.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from offline_analyzer.core.errors import AnalyzerError
from offline_analyzer.core.models import (
    Document,
    ExportFormat,
    ExportOptions,
    ExportReport,
    ExportRow,
    ExportScope,
)
from offline_analyzer.core.ports import DocumentRepository, Exporter

logger = logging.getLogger(__name__)

#: Rows a preview shows when the caller does not say. Enough to see the shape of the
#: file, few enough that a preview of a 10,000-document library is still instant.
DEFAULT_PREVIEW_LIMIT = 20


class UnknownExportFormat(AnalyzerError):
    """Asked for a format this build cannot write."""


def _nobody_importing() -> set[str]:
    return set()


class ExportService:
    def __init__(
        self,
        *,
        documents: DocumentRepository,
        exporters: dict[ExportFormat, Exporter],
        out_dir: Path,
        importing: Callable[[], set[str]] = _nobody_importing,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._documents = documents
        self._exporters = exporters
        self._out_dir = out_dir
        #: Ids of documents an import is still working on. Left out of every export,
        #: count and preview: half a document is not something to hand anyone.
        self._importing = importing
        self._now = now

    @property
    def out_dir(self) -> Path:
        """Where an export goes when the caller does not say."""
        return self._out_dir

    @out_dir.setter
    def out_dir(self, out_dir: Path) -> None:
        self._out_dir = out_dir

    def count(self, scope: ExportScope | None = None) -> int:
        """How many documents `scope` covers, without reading their text."""
        return len(self._documents_in(scope or ExportScope()))

    @property
    def formats(self) -> list[ExportFormat]:
        return list(self._exporters)

    def export(
        self,
        fmt: ExportFormat,
        *,
        scope: ExportScope | None = None,
        options: ExportOptions | None = None,
        out_dir: Path | None = None,
    ) -> ExportReport:
        """Write the selection in one format and say which files it produced.

        Into a folder of its own under `out_dir`, named for when it was made, so an
        export never replaces an earlier one -- whatever the format, TXT's file per
        document included.
        """
        exporter = self._exporter(fmt)
        rows = self.rows(scope, options)
        files = exporter.export(rows, self._new_folder(out_dir or self._out_dir))
        logger.info("Exported %d document(s) as %s to %d file(s)", len(rows), fmt.value, len(files))
        return ExportReport(format=fmt, files=files, documents=len(rows))

    def preview(
        self,
        fmt: ExportFormat,
        *,
        scope: ExportScope | None = None,
        options: ExportOptions | None = None,
        limit: int = DEFAULT_PREVIEW_LIMIT,
    ) -> str:
        """Exactly what `export` would write for the first `limit` documents."""
        return self._exporter(fmt).preview(self.rows(scope, options), limit)

    def rows(
        self, scope: ExportScope | None = None, options: ExportOptions | None = None
    ) -> list[ExportRow]:
        """The selection, in path order, with everything the formats may need.

        One pass over the library rather than a query per format, so exporting the
        same scope four times reads the same rows four times in the same order.
        """
        options = options or ExportOptions()
        rows = []
        for document in self._documents_in(scope or ExportScope()):
            rows.append(
                ExportRow(
                    document=document,
                    summary=self._documents.get_summary(document.id),
                    chunks=self._documents.get_chunks(document.id),
                    text=self._text(document.id) if options.include_text else "",
                )
            )
        return rows

    def _documents_in(self, scope: ExportScope) -> list[Document]:
        """The documents `scope` covers whose import has finished."""
        busy = self._importing()
        return [
            document
            for document in self._documents.list_all()
            if document.id not in busy and scope.matches(document)
        ]

    def _new_folder(self, base: Path) -> Path:
        """`export-2026-09-30-1432`, or `export-2026-09-30-1432 (2)` for a second
        export in the same minute. Not created here; the exporter creates it."""
        stem = f"export-{self._now():%Y-%m-%d-%H%M}"
        folder, copy = base / stem, 1
        while folder.exists():
            copy += 1
            folder = base / f"{stem} ({copy})"
        return folder

    def _exporter(self, fmt: ExportFormat) -> Exporter:
        exporter = self._exporters.get(fmt)
        if exporter is None:
            known = ", ".join(sorted(f.value for f in self._exporters))
            raise UnknownExportFormat(f"No exporter for {fmt.value!r}. This build writes: {known}.")
        return exporter

    def _text(self, document_id: str) -> str:
        """The document's text as the extractor left it, pages joined in order. Blank
        for a document that was never extracted, which is a state, not an error."""
        return "\n\n".join(page.text for page in self._documents.get_pages(document_id))
