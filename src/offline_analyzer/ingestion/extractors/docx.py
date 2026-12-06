"""DOCX extractor for paragraphs, headers, tables and charts (a chart's series and
values, read from its own part where they live -- chart_text.py)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from docx import Document as WordDocument
from docx.document import Document as DocumentObject
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree

from offline_analyzer.core.models import ExtractedPage, ExtractionResult, FileType
from offline_analyzer.ingestion.extractors.chart_text import chart_lines

_CHART = "{http://schemas.openxmlformats.org/drawingml/2006/chart}chart"
_RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


class DocxExtractor:
    file_types = frozenset({FileType.DOCX})

    def extract(self, path: Path) -> ExtractionResult:
        document = WordDocument(str(path))
        headers, footers = self._header_footer_text(document)
        parts = headers
        parts.extend(self._body_text(document))
        parts.extend(footers)
        return ExtractionResult(pages=[ExtractedPage(number=1, text="\n".join(parts))])

    @staticmethod
    def _header_footer_text(document: DocumentObject) -> tuple[list[str], list[str]]:
        headers: list[str] = []
        footers: list[str] = []
        seen_headers: set[str] = set()
        seen_footers: set[str] = set()
        for section in document.sections:
            part_name = str(section.header.part.partname)
            if part_name not in seen_headers:
                seen_headers.add(part_name)
                headers.extend(p.text for p in section.header.paragraphs if p.text)
            part_name = str(section.footer.part.partname)
            if part_name not in seen_footers:
                seen_footers.add(part_name)
                footers.extend(p.text for p in section.footer.paragraphs if p.text)
        return headers, footers

    @classmethod
    def _body_text(cls, document: DocumentObject) -> list[str]:
        parts: list[str] = []
        for element in document.element.body.iterchildren():
            if isinstance(element, CT_P):
                text = Paragraph(element, document).text
                if text:
                    parts.append(text)
                parts.extend(cls._charts(element, document))
            elif isinstance(element, CT_Tbl):
                parts.extend(cls._table_text(Table(element, document)))
        return parts

    @staticmethod
    def _charts(element: Any, document: DocumentObject) -> list[str]:
        """The charts drawn in a paragraph, read from their parts."""
        lines: list[str] = []
        for chart in element.iter(_CHART):
            part = document.part.related_parts.get(chart.get(_RID, ""))
            if part is None:
                continue
            try:
                lines.extend(chart_lines(etree.fromstring(part.blob)))
            except (ValueError, etree.XMLSyntaxError):
                continue
        return lines

    @staticmethod
    def _table_text(table: Table) -> list[str]:
        parts: list[str] = []
        for row in table.rows:
            values: list[str] = []
            seen_cells: set[int] = set()
            for cell in row.cells:
                cell_id = id(cell._tc)
                if cell_id in seen_cells:
                    continue
                seen_cells.add(cell_id)
                values.append(cell.text)
            if values:
                parts.append(" | ".join(values))
        return parts
