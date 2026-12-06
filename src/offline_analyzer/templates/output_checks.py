"""Checking what was generated and exported, by opening it again (TF22).

The filler is trusted to write; this reads the result back and looks for what would
embarrass the person once the file is sent:

After generating (the DOCX):
- a placeholder left in the text ({{key}}, [Bracket], <<Merge>>) for a field that
  has a value;
- a required field that is empty in the file;
- a font the template does not use (a value pasted with its own font);
- a repeated table row missing (three jobs given, two in the table);
- more pages than the template (a one-page CV that became two), when a converter
  can count them.

After exporting a PDF:
- a page count that is not the DOCX's;
- a font that is not embedded (it prints differently elsewhere);
- an approved value that is not in the PDF's text.

Each problem is an OutputIssue; ProjectService keeps them with the version and the
checklist (TF17) shows them.
"""

from __future__ import annotations

import re
import unicodedata
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import (
    FieldContent,
    FieldKind,
    MarkerStyle,
    OutputIssue,
    TemplateField,
)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_PARTS = re.compile(r"word/(document|header\d+|footer\d+)\.xml")
#: Markers that only ever mean "a value goes here": none may survive filling.
_LEFTOVER = re.compile(r"\{\{[^}]+\}\}|«[^»]+»")
#: Marker styles whose marker text is replaced by the value.
_REPLACED = {MarkerStyle.PLACEHOLDER, MarkerStyle.BRACKET, MarkerStyle.MERGE_FIELD}


def docx_text(path: Path) -> str:
    """Every paragraph of the body, headers and footers, one per line."""
    from lxml import etree

    lines = []
    with zipfile.ZipFile(path) as archive:
        for name in sorted(n for n in archive.namelist() if _PARTS.fullmatch(n)):
            root = etree.fromstring(archive.read(name))
            for paragraph in root.iter(f"{_W}p"):
                lines.append("".join(t.text or "" for t in paragraph.iter(f"{_W}t")))
    return "\n".join(lines)


def docx_fonts(path: Path) -> set[str]:
    """The fonts a DOCX's runs and styles name."""
    from lxml import etree

    fonts: set[str] = set()
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not (_PARTS.fullmatch(name) or name == "word/styles.xml"):
                continue
            root = etree.fromstring(archive.read(name))
            for element in root.iter(f"{_W}rFonts"):
                for attribute in ("ascii", "hAnsi", "cs"):
                    font = element.get(f"{_W}{attribute}")
                    if font:
                        fonts.add(font)
    return fonts


class OutputChecker:
    """Implements the OutputChecker port for DOCX output and PDF export."""

    def check_docx(
        self,
        template: Path,
        output: Path,
        fields: Sequence[TemplateField],
        values: Mapping[str, FieldContent | None],
        to_pdf: Callable[[Path, Path], None] | None = None,
    ) -> list[OutputIssue]:
        """With `to_pdf`, both files are converted and their pages counted."""
        text = docx_text(output)
        issues: list[OutputIssue] = []
        for item in fields:
            if item.leave_blank:
                continue
            value = values.get(item.key)
            if _empty(value):
                if item.required:
                    issues.append(
                        OutputIssue(
                            key=item.key,
                            check="required_empty",
                            message=f"{item.label} is required and empty in the document.",
                        )
                    )
                continue
            for location in item.locations:
                if location.style in _REPLACED and location.marker and location.marker in text:
                    issues.append(
                        OutputIssue(
                            key=item.key,
                            check="placeholder_left",
                            message=f'"{location.marker}" is still in the document.',
                        )
                    )
                    break
            if item.kind is FieldKind.TABLE_ROW and isinstance(value, list):
                missing = [
                    number
                    for number, row in enumerate(value, start=1)
                    if isinstance(row, dict)
                    and (first := next((str(v) for v in row.values() if str(v).strip()), ""))
                    and _norm(first) not in _norm(text)
                ]
                if missing:
                    issues.append(
                        OutputIssue(
                            key=item.key,
                            check="rows_missing",
                            message=f"{item.label}: row {', '.join(map(str, missing))} is "
                            "not in the document.",
                        )
                    )
        for leftover in sorted(set(_LEFTOVER.findall(text))):
            if not any(leftover == loc.marker for item in fields for loc in item.locations):
                issues.append(
                    OutputIssue(
                        key="",
                        check="placeholder_left",
                        message=f'"{leftover}" is still in the document.',
                    )
                )
        extra = sorted(docx_fonts(output) - docx_fonts(template))
        if extra:
            issues.append(
                OutputIssue(
                    key="",
                    check="fonts",
                    message=f"Fonts the template does not use: {', '.join(extra)}.",
                )
            )
        if to_pdf is not None:
            before, after = pdf_pages(template, to_pdf), pdf_pages(output, to_pdf)
            if before and after and after > before:
                issues.append(
                    OutputIssue(
                        key="",
                        check="page_count",
                        message=f"The document has {after} pages; the template has {before}.",
                    )
                )
        return issues

    def page_count(self, pdf: Path) -> int:
        return page_count(pdf)

    def text(self, docx: Path) -> str:
        return docx_text(docx)

    def check_pdf(
        self,
        pdf: Path,
        values: Mapping[str, FieldContent | None],
        labels: Mapping[str, str],
        expected_pages: int | None = None,
    ) -> list[OutputIssue]:
        import pymupdf

        open_document: Any = pymupdf.open
        issues: list[OutputIssue] = []
        try:
            document = open_document(pdf)
        except Exception:  # any reason it cannot be opened is the finding
            return [
                OutputIssue(check="pdf_unreadable", message="The PDF cannot be opened to check.")
            ]
        with document:
            pages = document.page_count
            text = _norm("\n".join(page.get_text() for page in document))
            unembedded = sorted(
                {
                    font[3]
                    for page in document
                    for font in page.get_fonts()
                    if font[1] == "n/a" or not font[0]
                }
            )
        if expected_pages is not None and pages != expected_pages:
            issues.append(
                OutputIssue(
                    key="",
                    check="pdf_pages",
                    message=f"The PDF has {pages} pages; the document has {expected_pages}.",
                )
            )
        if unembedded:
            issues.append(
                OutputIssue(
                    key="",
                    check="pdf_fonts",
                    message=f"Fonts not embedded in the PDF: {', '.join(unembedded)}.",
                )
            )
        for key, value in values.items():
            for piece in _pieces(value):
                if _norm(piece) not in text:
                    issues.append(
                        OutputIssue(
                            key=key,
                            check="pdf_value_missing",
                            message=f'{labels.get(key, key)}: "{piece[:60]}" is not in the PDF.',
                        )
                    )
                    break
        return issues


def pdf_pages(docx: Path, to_pdf: Callable[[Path, Path], None]) -> int | None:
    """How many pages a DOCX has, through a PDF made in a folder of its own."""
    import tempfile

    import pymupdf

    open_document: Any = pymupdf.open
    with tempfile.TemporaryDirectory(prefix="oa-pages-") as folder:
        target = Path(folder) / "pages.pdf"
        try:
            to_pdf(docx, target)
            with open_document(target) as document:
                return int(document.page_count)
        except Exception:  # a count that cannot be made is not a problem to report
            return None


def page_count(pdf: Path) -> int:
    import pymupdf

    open_document: Any = pymupdf.open
    with open_document(pdf) as document:
        return int(document.page_count)


def _pieces(value: FieldContent | None) -> list[str]:
    """The text a value should leave on the page; long prose is checked by its start,
    since a PDF breaks lines and hyphenates."""
    if value is None:
        return []
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            out += [str(v) for v in item.values()] if isinstance(item, dict) else [str(item)]
        return [p[:40] for p in out if p.strip()]
    text = str(value).strip()
    return [text.split("\n")[0][:40]] if text else []


def _norm(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(folded.split())


def _empty(value: object) -> bool:
    return value is None or value == "" or value == []
