"""How many pages a state makes, measured -- not guessed by the model.

`LibreOfficePages` draws the Word file, converts it with LibreOffice and counts the
PDF's pages: what Word and a printer will show, within a line or two. One LibreOffice
profile is kept for the whole run, so each count after the first takes a second or
two, and a state already counted is not counted again.

`EstimatedPages` is the fallback when LibreOffice is not here: a count from the
fonts' average character widths and the line heights. It is close for plain text and
used by the fast tests; the app uses LibreOffice whenever it can.
"""

from __future__ import annotations

import hashlib
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol

from offline_analyzer.builder.render import drawn, write_docx
from offline_analyzer.builder.state import DocState, Section

_PT_PER_CM = 72 / 2.54


class PageCounter(Protocol):
    def pages(self, state: DocState) -> int: ...


def _key(state: DocState) -> str:
    shown = drawn(state).model_copy(update={"id": "", "name": "", "format": "docx"})
    return hashlib.sha256(shown.model_dump_json().encode("utf-8")).hexdigest()


class LibreOfficePages:
    """Pages counted from LibreOffice's PDF of the Word drawing."""

    def __init__(self, soffice: Path | None = None, *, timeout: float = 120.0) -> None:
        from offline_analyzer.templates.pdf_converter import find_soffice

        self._soffice = find_soffice(soffice)
        self._timeout = timeout
        self._profile = Path(tempfile.gettempdir()) / f"oa-measure-profile-{os.getpid()}"
        self._counted: dict[str, int] = {}

    @property
    def available(self) -> bool:
        return self._soffice is not None

    def pages(self, state: DocState) -> int:
        key = _key(state)
        if key in self._counted:
            return self._counted[key]
        if self._soffice is None:
            raise RuntimeError("LibreOffice is not installed here")
        with tempfile.TemporaryDirectory(prefix="oa-measure-") as work:
            word = Path(work) / "measure.docx"
            write_docx(drawn(state), word)
            count = self.pages_of(word, Path(work))
        self._counted[key] = count
        return count

    def heading_pages(self, state: DocState, ids: list[str]) -> dict[str, int]:
        """The page each of the sections `ids` starts on, read from LibreOffice's PDF: a
        Latin marker is put in each title of a copy (Arabic comes out of a PDF garbled)."""
        import pymupdf

        if self._soffice is None:
            raise RuntimeError("LibreOffice is not installed here")
        marked = state.model_copy(deep=True)
        markers = {}
        for n, section in enumerate(marked.sections):
            if section.id in ids:
                markers[section.id] = f"QZ{n}ZQ"
                section.title = f"{section.title} QZ{n}ZQ"
        found: dict[str, int] = {}
        with tempfile.TemporaryDirectory(prefix="oa-measure-") as work:
            word = Path(work) / "measure.docx"
            write_docx(drawn(marked), word)
            self.pages_of(word, Path(work))
            opened = pymupdf.open
            with opened(str(Path(work) / "measure.pdf")) as document:  # type: ignore[no-untyped-call]
                for number, page in enumerate(document, 1):
                    text = page.get_text()
                    for section_id, marker in markers.items():
                        if section_id not in found and marker in text:
                            found[section_id] = number
        return found

    def pages_of(self, word: Path, work: Path) -> int:
        """The pages of a Word file already drawn."""
        assert self._soffice is not None
        command = [
            str(self._soffice),
            f"-env:UserInstallation={self._profile.as_uri()}",
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            str(work),
            str(word),
        ]
        # Our own fixed command, a list of arguments: no shell.
        subprocess.run(
            command,
            capture_output=True,
            timeout=self._timeout,
            check=False,
            env={**os.environ, "SAL_USE_VCLPLUGIN": "svp"},
        )
        pdf = work / f"{word.stem}.pdf"
        if not pdf.is_file():
            raise RuntimeError(f"LibreOffice could not convert {word.name}")
        return pdf_pages(pdf)

    def close(self) -> None:
        shutil.rmtree(self._profile, ignore_errors=True)


def pdf_pages(pdf: Path) -> int:
    import pymupdf

    opened = pymupdf.open
    with opened(str(pdf)) as document:  # type: ignore[no-untyped-call]
        return int(document.page_count)


#: Average character width as a share of the font size.
_WIDTHS = {
    "calibri": 0.47, "arial": 0.52, "helvetica": 0.52, "times new roman": 0.45,
    "georgia": 0.5, "garamond": 0.44, "cambria": 0.48, "verdana": 0.58,
    "tahoma": 0.52, "courier new": 0.6, "segoe ui": 0.5, "aptos": 0.49,
    "century gothic": 0.55, "trebuchet ms": 0.5, "book antiqua": 0.47,
    "palatino linotype": 0.47, "arial narrow": 0.42, "roboto": 0.5, "open sans": 0.53,
    "lato": 0.5,
}  # fmt: skip


class EstimatedPages:
    """Pages estimated from text length, font sizes, spacing and the page."""

    def pages(self, state: DocState) -> int:
        shown = drawn(state)
        layout = shown.layout
        width_pt = layout.text_width_cm() * _PT_PER_CM
        height_pt = (layout.page_cm()[1] - layout.margin_top - layout.margin_bottom) * _PT_PER_CM
        top = self._header(shown, width_pt)
        if layout.columns == 2 and any(s.column == "side" for s in shown.sections):
            side_w = width_pt * layout.side_width
            main_w = width_pt - side_w - 0.5 * _PT_PER_CM
            main = sum(
                self._section(shown, s, main_w) for s in shown.sections if s.column == "main"
            )
            side = sum(
                self._section(shown, s, side_w) for s in shown.sections if s.column == "side"
            )
            total = top + max(main, side)
        else:
            total = top + sum(self._section(shown, s, width_pt) for s in shown.sections)
        return max(1, math.ceil(total / height_pt - 0.02))

    @staticmethod
    def _char(state: DocState, size: float, font: str | None = None) -> float:
        family = (font or state.typography.body_font).casefold()
        return size * _WIDTHS.get(family, 0.5)

    def _lines(
        self, state: DocState, text: str, size: float, width: float, font: str | None = None
    ) -> int:
        clean = text.replace("**", "").replace("*", "")
        per_line = max(1, int(width / self._char(state, size, font)))
        return max(1, math.ceil(len(clean) / per_line)) if clean.strip() else 1

    def _line_h(self, state: DocState, size: float) -> float:
        return size * 1.2 * state.typography.line_height

    def _header(self, state: DocState, width: float) -> float:
        t, header = state.typography, state.header
        total = 0.0
        if header.title:
            total += (
                self._lines(state, header.title, t.title_size, width, t.headings)
                * t.title_size
                * 1.25
                + 2
            )
        if header.subtitle:
            size = t.body_size + 1.5
            total += (
                self._lines(state, header.subtitle, size, width) * self._line_h(state, size) + 2
            )
        if header.details:
            size = max(8.0, t.body_size - 0.5)
            text = "  |  ".join(header.details)
            total += (
                self._lines(state, text, size, width) * self._line_h(state, size)
                + t.paragraph_spacing
            )
        return total

    def _section(self, state: DocState, section: Section, width: float) -> float:
        t = state.typography
        size = section.style.size or t.body_size
        font = section.style.font
        line = self._line_h(state, size)
        total = 0.0
        if section.style.space_before:
            total += section.style.space_before
        if section.title and not section.hide_title:
            total += t.section_spacing + t.heading_size * 1.25 + max(2.0, t.paragraph_spacing)
        indent = 0.55 * _PT_PER_CM

        def para(text: str, w: float = width) -> float:
            return self._lines(state, text, size, w, font) * line

        if section.kind == "text":
            total += sum(para(p) + t.paragraph_spacing for p in section.paragraphs)
        elif section.kind == "list" and section.inline:
            total += para("  \u00b7  ".join(section.items)) + t.paragraph_spacing
        elif section.kind == "list":
            total += sum(para(i, width - indent) + t.paragraph_spacing * 0.5 for i in section.items)
            total += sum(para(p) + t.paragraph_spacing for p in section.paragraphs)
        elif section.kind == "entries":
            for entry in section.entries:
                head = ", ".join(p for p in (entry.title, entry.org) if p) + "    " + entry.dates
                total += para(head)
                if entry.location:
                    total += para(entry.location)
                if entry.text:
                    total += para(entry.text) + t.paragraph_spacing * 0.5
                total += sum(
                    para(b, width - indent) + t.paragraph_spacing * 0.5 for b in entry.bullets
                )
                total += t.paragraph_spacing
        elif section.kind == "pairs":
            total += sum(
                para(f"{p.label}: {p.value}") + max(1.0, t.paragraph_spacing / 2)
                for p in section.pairs
            )
        elif section.kind == "table" and section.table is not None:
            table = section.table
            cols = max(len(table.columns), max((len(r) for r in table.rows), default=0), 1)
            cell_w = width / cols - 8
            rows = ([table.columns] if table.columns else []) + table.rows
            for row in rows:
                total += (
                    max((self._lines(state, c, size, cell_w, font) for c in row), default=1) * line
                    + 3
                )
            total += t.paragraph_spacing
        elif section.kind == "signature":
            total += len(section.signers or [""]) * (18 + 2 * line)
        return total


def best_counter(soffice: Path | None = None) -> PageCounter:
    """LibreOffice when it is here, else the estimate."""
    counter = LibreOfficePages(soffice)
    return counter if counter.available else EstimatedPages()
