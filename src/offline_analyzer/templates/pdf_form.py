"""PDF form templates (TF33): the fields of a PDF's AcroForm, found and filled with
PyMuPDF.

A PDF with form fields is filled like a DOCX template: each widget is a field, keyed
by its name. A flat PDF -- blank lines drawn as text -- has none and stays a
reference (D1): it is stored and previewed, never filled. The template file is only
read; the filled form is a new file.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import (
    FieldContent,
    FieldKind,
    FieldLocation,
    FieldPart,
    FillReport,
    MarkerStyle,
    TemplateField,
)

_DATE = re.compile(r"date|birth|dob|\bday\b", re.IGNORECASE)


def _open(path: Path) -> Any:
    import pymupdf

    opener: Any = pymupdf.open  # untyped, held the way the extractors hold it
    return opener(path)


def _key(name: str) -> str:
    return re.sub(r"[^\w]+", "_", name.strip()).strip("_").lower() or "field"


def _label(name: str) -> str:
    words = re.sub(r"[_\-.]+", " ", name).strip()
    return words[:1].upper() + words[1:]


class PdfFormReader:
    """The TemplateFieldReader port for PDF forms."""

    def read(self, path: Path) -> list[TemplateField]:
        if path.suffix.lower() != ".pdf":
            return []
        fields: dict[str, TemplateField] = {}
        with _open(path) as document:
            for page in document:
                for widget in page.widgets() or []:
                    name = widget.field_name or ""
                    if not name or widget.field_type_string in ("Button", "Signature"):
                        continue
                    key = _key(name)
                    location = FieldLocation(
                        part=FieldPart.BODY,
                        style=MarkerStyle.FORM_WIDGET,
                        marker=name,
                        xml_part=f"page {page.number + 1}",
                        path=name,
                    )
                    if key in fields:
                        fields[key].locations.append(location)
                        continue
                    fields[key] = TemplateField(
                        key=key,
                        label=widget.field_label or _label(name),
                        kind=FieldKind.DATE if _DATE.search(name) else FieldKind.TEXT,
                        locations=[location],
                    )
        return list(fields.values())

    def outline(self, path: Path) -> str:
        with _open(path) as document:
            return "\n".join(page.get_text() for page in document)

    def headings(self, path: Path, fields: Sequence[TemplateField]) -> dict[str, str]:
        return {}


class PdfFormFiller:
    """The TemplateFiller port for PDF forms: each widget gets its field's value."""

    def fill(
        self,
        template: Path,
        fields: Sequence[TemplateField],
        values: Mapping[str, FieldContent | None],
        out: Path,
    ) -> FillReport:
        report = FillReport()
        by_name = {loc.marker: item for item in fields for loc in item.locations}
        out.parent.mkdir(parents=True, exist_ok=True)
        with _open(template) as document:
            for page in document:
                for widget in page.widgets() or []:
                    item = by_name.get(widget.field_name or "")
                    if item is None:
                        continue
                    value = values.get(item.key)
                    text = _text(value)
                    if not text:
                        if item.key not in report.left_empty:
                            report.left_empty.append(item.key)
                        continue
                    widget.field_value = text
                    widget.update()
                    if item.key not in report.written:
                        report.written.append(item.key)
            document.save(out, garbage=3, deflate=True)
        return report


class ByFileType:
    """A reader and a filler that pass each file to the one for its type: DOCX to the
    DOCX reader and filler (TF7, TF12), PDF to the form's (TF33)."""

    def __init__(self, docx_reader: Any, docx_filler: Any) -> None:
        self._readers = {".docx": docx_reader, ".pdf": PdfFormReader()}
        self._fillers = {".docx": docx_filler, ".pdf": PdfFormFiller()}

    def read(self, path: Path) -> list[TemplateField]:
        reader = self._readers.get(path.suffix.lower())
        return reader.read(path) if reader else []

    def outline(self, path: Path) -> str:
        reader = self._readers.get(path.suffix.lower())
        return reader.outline(path) if reader else ""

    def headings(self, path: Path, fields: Sequence[TemplateField]) -> dict[str, str]:
        reader = self._readers.get(path.suffix.lower())
        return reader.headings(path, fields) if reader else {}

    def fill(
        self,
        template: Path,
        fields: Sequence[TemplateField],
        values: Mapping[str, FieldContent | None],
        out: Path,
    ) -> FillReport:
        filler = self._fillers[template.suffix.lower()]
        report: FillReport = filler.fill(template, fields, values, out)
        return report


class PdfPassThrough:
    """A DocumentConverter that leaves a PDF as it is and hands anything else on, so
    a filled PDF form is exported and previewed without LibreOffice."""

    def __init__(self, converter: Any) -> None:
        self._converter = converter

    def unavailable(self) -> str | None:
        reason: str | None = self._converter.unavailable()
        return reason

    def to_pdf(self, source: Path, target: Path) -> None:
        if source.suffix.lower() == ".pdf":
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            return
        self._converter.to_pdf(source, target)


def _text(value: FieldContent | None) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "; ".join(
            ", ".join(str(v) for v in item.values()) if isinstance(item, dict) else str(item)
            for item in value
        )
    return str(value).strip()
