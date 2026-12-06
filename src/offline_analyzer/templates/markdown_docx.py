"""A Word file from Markdown: what the rewriter returns ("reorganize this contract into
clear sections") made into a document the person can open, keep and send.

Headings, paragraphs, bullet and numbered lists, tables and **bold** -- the Markdown the
rewrite prompt asks for (llm/prompts/rewrite_chunk.md), nothing more. A paragraph in
Arabic is laid out right to left. The house style, when there is one, is applied by the
caller afterwards, as to every Word file the app makes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*[-*+•]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_ARABIC = re.compile(r"[؀-ۿ]")


def write_docx(markdown: str, out: Path, *, title: str | None = None) -> Path:
    """Write `markdown` as a Word file at `out`; `title` first, as the document's title,
    unless the text already starts with it as a heading."""
    from docx import Document

    document = Document()
    lines = markdown.replace("\r\n", "\n").split("\n")
    first = _HEADING.match(next((line for line in lines if line.strip()), ""))
    starts_with_it = (
        first is not None and _plain(first.group(2)).casefold() == (title or "").casefold()
    )
    if title and not starts_with_it:
        _rtl(document.add_heading(title, level=0), title)
    paragraph_lines: list[str] = []

    def flush() -> None:
        if paragraph_lines:
            text = " ".join(line.strip() for line in paragraph_lines)
            _rtl(_runs(document.add_paragraph(), text), text)
            paragraph_lines.clear()

    n = 0
    while n < len(lines):
        line = lines[n]
        if not line.strip():
            flush()
            n += 1
            continue
        if heading := _HEADING.match(line):
            flush()
            text = _plain(heading.group(2))
            level = min(len(heading.group(1)), 4)
            _rtl(document.add_heading(text, level=level), text)
        elif _is_table_row(line) and n + 1 < len(lines) and _TABLE_RULE.match(lines[n + 1]):
            flush()
            rows = [_cells(line)]
            n += 2
            while n < len(lines) and _is_table_row(lines[n]):
                rows.append(_cells(lines[n]))
                n += 1
            _table(document, rows)
            continue
        elif bullet := _BULLET.match(line):
            flush()
            text = bullet.group(1)
            _rtl(_runs(document.add_paragraph(style="List Bullet"), text), text)
        elif numbered := _NUMBERED.match(line):
            flush()
            text = numbered.group(1)
            _rtl(_runs(document.add_paragraph(style="List Number"), text), text)
        else:
            paragraph_lines.append(line)
        n += 1
    flush()
    out.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(out))
    return out


def _is_table_row(line: str) -> bool:
    return line.strip().startswith("|") and line.strip().endswith("|") and line.count("|") >= 2


def _cells(line: str) -> list[str]:
    return [_plain(cell.strip()) for cell in line.strip().strip("|").split("|")]


def _table(document: Any, rows: list[list[str]]) -> None:
    width = max(len(row) for row in rows)
    table = document.add_table(rows=len(rows), cols=width)
    table.style = "Table Grid"
    for r, row in enumerate(rows):
        for c in range(width):
            cell = table.cell(r, c)
            cell.text = row[c] if c < len(row) else ""
            if r == 0:
                for run in cell.paragraphs[0].runs:
                    run.bold = True
            _rtl(cell.paragraphs[0], cell.text)


def _runs(paragraph: Any, text: str) -> Any:
    """`text` into `paragraph`, **bold** parts bold."""
    at = 0
    for found in _BOLD.finditer(text):
        if found.start() > at:
            paragraph.add_run(text[at : found.start()])
        paragraph.add_run(found.group(1) or found.group(2)).bold = True
        at = found.end()
    if at < len(text):
        paragraph.add_run(text[at:])
    return paragraph


def _plain(text: str) -> str:
    return _BOLD.sub(lambda m: m.group(1) or m.group(2), text).strip()


def _rtl(paragraph: Any, text: str) -> Any:
    """Arabic laid out right to left: the paragraph's bidi mark, aligned right."""
    if not _ARABIC.search(text):
        return paragraph
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    properties = paragraph._p.get_or_add_pPr()
    bidi = OxmlElement("w:bidi")
    bidi.set(qn("w:val"), "1")
    properties.append(bidi)
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for run in paragraph.runs:
        run_properties = run._r.get_or_add_rPr()
        rtl = OxmlElement("w:rtl")
        rtl.set(qn("w:val"), "1")
        run_properties.append(rtl)
    return paragraph
