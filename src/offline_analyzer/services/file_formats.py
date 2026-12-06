"""A document's words in other file formats (Ali, 2026-11-05: "make the model send files
directly, all kinds of files. if i need an md file it sends me").

Everything goes through Markdown, the one shape every format here can be written from
and read back to: a Word file's headings, lists and tables become `#`, `-` and pipe
rows; a PDF's pages become paragraphs. From Markdown come the plain text, the web page,
the Word file (templates/markdown_docx.py) and, through Word, the PDF. Tables go to
Excel or CSV on their own.

Nothing here reads or writes the library; the delivery hands it the text and the file.
"""

from __future__ import annotations

import csv
import html
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import ExtractedPage

#: A Markdown table row: "| a | b |".
_ROW = re.compile(r"^\s*\|.*\|\s*$")
_RULE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^\s*[-*•]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
#: A line that ends a sentence, or one that stands alone (a heading, a list item).
_ENDS = re.compile(r"[.!?:;؟…\"')\]]\s*$")
_LIST_START = re.compile(r"^\s*(?:[-*•▪◦]|\d+[.)]|[a-z][.)])\s+")
#: A short line with no full stop, in title case or capitals: a heading in a PDF's text.
_HEADING_LINE_WORDS = 10


def docx_markdown(path: Path) -> str:
    """A Word file as Markdown, in its own order: headings by their style, list items,
    paragraphs and tables."""
    from docx import Document as open_docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = open_docx(str(path))
    lines: list[str] = []
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            lines.append(_paragraph_markdown(Paragraph(child, document)))
        elif tag == "tbl":
            rows = [
                [cell.text.strip() for cell in row.cells] for row in Table(child, document).rows
            ]
            lines.append(table_markdown(rows))
    return _joined(lines)


def _paragraph_markdown(paragraph: Any) -> str:
    text = str(paragraph.text).strip()
    if not text:
        return ""
    style = (paragraph.style.name if paragraph.style is not None else "").lower()
    if style == "title":
        return f"# {text}"
    level = re.match(r"heading\s*(\d)", style)
    if level:
        return f"{'#' * min(int(level.group(1)) + 1, 6)} {text}"
    if "list number" in style:
        return f"1. {text}"
    if "list" in style:
        return f"- {text}"
    bold = all(run.bold for run in paragraph.runs if run.text.strip()) and paragraph.runs
    if bold and len(text.split()) <= _HEADING_LINE_WORDS and not _ENDS.search(text):
        return f"## {text}"
    return text


def pages_markdown(pages: Sequence[ExtractedPage]) -> str:
    """A document's extracted pages as Markdown paragraphs: a page's broken lines
    joined back into sentences, a short line alone kept as a heading."""
    lines: list[str] = []
    for page in pages:
        lines.extend(_reflowed(page.text))
    return _joined(lines)


def _reflowed(text: str) -> list[str]:
    blocks: list[str] = []
    current: list[str] = []

    def close() -> None:
        if current:
            blocks.append(" ".join(current))
            current.clear()

    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            close()
            continue
        if _ROW.match(line) or _HEADING.match(line):
            close()
            blocks.append(line)
            continue
        if _LIST_START.match(line):
            close()
            current.append(f"- {_LIST_START.sub('', line)}")
            continue
        if not current and _looks_like_heading(line):
            blocks.append(f"## {line}")
            continue
        current.append(line)
        if _ENDS.search(line):
            close()
    close()
    return blocks


def _looks_like_heading(line: str) -> bool:
    words = line.split()
    if not words or len(words) > _HEADING_LINE_WORDS or _ENDS.search(line):
        return False
    letters = [w for w in words if w[:1].isalpha()]
    return bool(letters) and (line.isupper() or all(w[:1].isupper() for w in letters))


def _joined(lines: Sequence[str]) -> str:
    """Markdown blocks apart by blank lines, list items and table rows kept together."""
    out: list[str] = []
    for line in (line for line in lines if line.strip()):
        tight = out and (
            (_BULLET.match(line) or _NUMBERED.match(line))
            and (_BULLET.match(out[-1]) or _NUMBERED.match(out[-1]))
        )
        if out and not tight:
            out.append("")
        out.append(line)
    return "\n".join(out).strip() + "\n"


def with_title(markdown: str, title: str) -> str:
    """The Markdown with `title` as its first heading, unless it starts with it."""
    first = next((line for line in markdown.splitlines() if line.strip()), "")
    plain = _HEADING.sub(r"\2", first).strip().casefold()
    if not title.strip() or plain == title.strip().casefold():
        return markdown
    return f"# {title.strip()}\n\n{markdown}"


def table_markdown(rows: Sequence[Sequence[str]]) -> str:
    rows = [[" ".join(cell.split()).replace("|", "/") for cell in row] for row in rows if row]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [list(row) + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(row) + " |" for row in rows[1:]]
    return "\n".join(lines)


def markdown_tables(markdown: str) -> list[list[list[str]]]:
    """The pipe tables of a Markdown text, each a list of rows."""
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in [*markdown.splitlines(), ""]:
        if _ROW.match(line):
            if not _RULE.match(line):
                current.append([cell.strip() for cell in line.strip().strip("|").split("|")])
            continue
        if current:
            tables.append(current)
            current = []
    return tables


def docx_tables(path: Path) -> list[list[list[str]]]:
    from docx import Document as open_docx

    return [
        [[cell.text.strip() for cell in row.cells] for row in table.rows]
        for table in open_docx(str(path)).tables
    ]


def write_tables(tables: Sequence[Sequence[Sequence[str]]], out: Path, fmt: str) -> Path:
    """Tables as an Excel workbook (a sheet each) or a CSV file (one after another, a
    blank row between)."""
    if not tables:
        raise ValueError("it has no tables")
    if fmt == "csv":
        with out.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            for number, table in enumerate(tables):
                if number:
                    writer.writerow([])
                writer.writerows(table)
        return out
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    for number, table in enumerate(tables, 1):
        if number > 1:
            sheet = book.create_sheet()
        sheet.title = f"Table {number}"
        for row in table:
            sheet.append([_cell_value(cell) for cell in row])
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for column in sheet.columns:
            longest = max((len(str(c.value or "")) for c in column), default=8)
            sheet.column_dimensions[column[0].column_letter].width = min(max(10, longest + 2), 60)
    book.save(str(out))
    return out


def _cell_value(cell: str) -> object:
    """A number written as one ("1,250.00", "12%") as a number Excel can sum."""
    text = cell.strip()
    plain = text.replace(",", "")
    if re.fullmatch(r"-?\d+(?:\.\d+)?", plain):
        return float(plain) if "." in plain else int(plain)
    return text


def markdown_text(markdown: str) -> str:
    """Markdown as plain text: no marks, tables as tab-separated rows."""
    lines: list[str] = []
    for line in markdown.splitlines():
        if _RULE.match(line):
            continue
        if _ROW.match(line):
            lines.append("\t".join(cell.strip() for cell in line.strip().strip("|").split("|")))
            continue
        heading = _HEADING.match(line)
        if heading:
            text = _inline_plain(heading.group(2))
            lines.append(text.upper() if len(heading.group(1)) <= 2 else text)
            continue
        bullet = _BULLET.match(line)
        lines.append(f"- {_inline_plain(bullet.group(1))}" if bullet else _inline_plain(line))
    return "\n".join(lines).strip() + "\n"


def _inline_plain(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(
        r"(?<!\w)\*(.+?)\*(?!\w)|(?<!\w)_(.+?)_(?!\w)", lambda m: m.group(1) or m.group(2), text
    )
    return re.sub(r"`([^`]+)`", r"\1", text)


def markdown_html(markdown: str, title: str) -> str:
    """Markdown as a web page of its own: headings, paragraphs, lists, tables; right
    to left when it is mostly Arabic."""
    body: list[str] = []
    lines = markdown.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        if _ROW.match(line):
            rows: list[list[str]] = []
            while index < len(lines) and _ROW.match(lines[index]):
                if not _RULE.match(lines[index]):
                    rows.append([c.strip() for c in lines[index].strip().strip("|").split("|")])
                index += 1
            body.append(_html_table(rows))
            continue
        heading = _HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            body.append(f"<h{level}>{_inline_html(heading.group(2))}</h{level}>")
            index += 1
            continue
        if _BULLET.match(line) or _NUMBERED.match(line):
            ordered = bool(_NUMBERED.match(line))
            items: list[str] = []
            while index < len(lines) and (
                _BULLET.match(lines[index]) or _NUMBERED.match(lines[index])
            ):
                found = _BULLET.match(lines[index]) or _NUMBERED.match(lines[index])
                assert found is not None
                items.append(f"<li>{_inline_html(found.group(1))}</li>")
                index += 1
            tag = "ol" if ordered else "ul"
            body.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue
        paragraph: list[str] = []
        while (
            index < len(lines)
            and lines[index].strip()
            and not (
                _ROW.match(lines[index])
                or _HEADING.match(lines[index])
                or _BULLET.match(lines[index])
            )
        ):
            paragraph.append(lines[index].strip())
            index += 1
        body.append(f"<p>{_inline_html(' '.join(paragraph))}</p>")
    arabic = len(re.findall(r"[؀-ۿ]", markdown)) > len(re.findall(r"[A-Za-z]", markdown))
    direction = "rtl" if arabic else "ltr"
    return (
        "<!doctype html>\n"
        f'<html lang="{"ar" if arabic else "en"}" dir="{direction}">\n'
        '<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n<style>\n{_PAGE_STYLE}</style>\n</head>\n<body>\n"
        + "\n".join(body)
        + "\n</body>\n</html>\n"
    )


def _html_table(rows: Sequence[Sequence[str]]) -> str:
    if not rows:
        return ""
    head = "".join(f"<th>{_inline_html(c)}</th>" for c in rows[0])
    rest = "".join(
        "<tr>" + "".join(f"<td>{_inline_html(c)}</td>" for c in row) + "</tr>" for row in rows[1:]
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{rest}</tbody></table>"


def _inline_html(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\w)\*(.+?)\*(?!\w)", r"<em>\1</em>", escaped)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)


#: The web page's look: readable on its own, printed or on a phone.
_PAGE_STYLE = """\
body { font: 16px/1.6 "Segoe UI", system-ui, sans-serif; color: #1f2933; background: #fff;
  max-width: 46rem; margin: 2.5rem auto; padding: 0 1rem; }
h1, h2, h3 { line-height: 1.25; margin: 1.6em 0 0.5em; }
h1 { font-size: 1.8rem; } h2 { font-size: 1.35rem; } h3 { font-size: 1.1rem; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; }
th, td { border: 1px solid #d5dbe1; padding: 0.4em 0.6em; text-align: start; }
th { background: #f2f5f8; }
"""


def write_markdown(markdown: str, out: Path, fmt: str, *, title: str | None) -> Path:
    """Markdown written as `fmt`: md, txt, html or docx (a PDF goes through Word). A
    Word file gets `title` as its first heading unless it is None; a web page has it
    as its window's name."""
    if fmt == "md":
        out.write_text(markdown, encoding="utf-8")
    elif fmt == "txt":
        out.write_text(markdown_text(markdown), encoding="utf-8")
    elif fmt == "html":
        out.write_text(markdown_html(markdown, title or out.stem), encoding="utf-8")
    elif fmt == "docx":
        from offline_analyzer.templates.markdown_docx import write_docx

        write_docx(markdown, out, title=title)
    else:
        raise ValueError(f"Markdown cannot be written as {fmt} here")
    return out


def spec_markdown(spec: Any) -> str:
    """A made document's spec (authoring/spec.py) as Markdown: its title, then each
    block or slide in order -- charts as tables of their numbers."""
    lines = [f"# {spec.title}"] if spec.title else []
    if spec.subtitle:
        lines.append(f"*{spec.subtitle}*")
    for block in spec.blocks:
        lines.extend(_block_markdown(block))
    for number, slide in enumerate(spec.slides, 1):
        lines.append(f"## {slide.title or f'Slide {number}'}")
        if slide.subtitle:
            lines.append(slide.subtitle)
        lines.extend(f"- {item}" for item in slide.bullets)
        lines.extend(f"- **{k.value}** {k.label}" for k in slide.kpis)
        if slide.table is not None:
            lines.append(table_markdown([slide.table.columns, *slide.table.rows]))
        if slide.chart is not None:
            lines.append(_chart_markdown(slide.chart))
        for column in slide.columns:
            if column.heading:
                lines.append(f"### {column.heading}")
            lines.extend(f"- {item}" for item in column.bullets)
        if slide.note:
            lines.append(slide.note)
    return _joined(lines)


def _block_markdown(block: Any) -> list[str]:
    kind = block.type
    if kind == "heading":
        return [f"{'#' * min(block.level + 1, 6)} {block.text}"]
    if kind in ("bullets", "list"):
        return [
            f"{n}. {item}" if block.ordered else f"- {item}"
            for n, item in enumerate(block.items, 1)
        ]
    if kind == "table" and block.table is not None:
        return [table_markdown([block.table.columns, *block.table.rows])]
    if kind == "chart" and block.chart is not None:
        return [_chart_markdown(block.chart), *([block.caption] if block.caption else [])]
    if kind == "kpis":
        return [
            f"- **{k.value}** {k.label}" + (f" ({k.change})" if k.change else "")
            for k in block.kpis
        ]
    if kind == "callout":
        return [f"**{block.title}** {block.text}".strip()]
    if kind == "quote":
        return [f"> {block.text}"]
    if kind == "timeline":
        return [
            f"- **{e.date}** {e.title}" + (f": {e.text}" if e.text else "") for e in block.events
        ]
    if kind == "key_values":
        return [f"- **{p.label}**: {p.value}" for p in block.pairs]
    if kind in ("page_break", "signatures"):
        return []
    lines = [block.text] if block.text else []
    lines += [f"- {item}" for item in block.items]
    return lines


def _chart_markdown(chart: Any) -> str:
    columns = ["", *[s.name for s in chart.series]]
    rows = [
        [category, *[_number(s.values[n]) if n < len(s.values) else "" for s in chart.series]]
        for n, category in enumerate(chart.categories)
    ]
    title = f"**{chart.title}**\n\n" if chart.title else ""
    return title + table_markdown([columns, *rows])


def _number(value: float) -> str:
    return f"{value:g}"
