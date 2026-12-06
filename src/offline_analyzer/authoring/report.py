"""A document spec drawn as a Word file: reports, proposals, memos, letters, minutes,
contracts, invoices and one-pagers, in the theme's colours.

The first page says what kind of document it is: a report, proposal or policy opens
on a cover (a band in the primary colour with the title, then who and when); a memo
on its To / From / Date / Subject lines; a letter on a letterhead; the rest on a
title band. Blocks follow in order -- numbered headings with a hairline under the
first level, callouts, KPI cards, native charts with numbered captions, tables with
a coloured header and light zebra rows, a timeline, signature lines. Every run sets
its complex-script size and font too, so Arabic text is drawn at the size asked for
and right to left.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part, XmlPart
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from offline_analyzer.authoring.charts import chart_part_blobs
from offline_analyzer.authoring.spec import Block, Chart, DocumentSpec, Kpi, Table
from offline_analyzer.authoring.themes import Theme, theme

PAGE_W, PAGE_H = 8.27, 11.69
MARGIN = 0.9
TEXT_W = PAGE_W - 2 * MARGIN
_NUMERIC = re.compile(r"^[\s$€£(+\-\u2212]*\d[\d,.\s]*[%kKmMbB)]*\s*\w{0,4}$")
_NUMBERED = re.compile(r"^\s*(\d{1,2}(\.\d{1,2})*[.)]?|[IVX]+\.)\s")
_TONES = {
    "info": None,
    "success": ("E9F7EF", "1E8449"),
    "warning": ("FEF5E7", "B9770E"),
    "danger": ("FDEDEC", "C0392B"),
}
_CHART_CT = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
_XLSX_CT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_COVERED = ("report", "proposal", "policy")
#: Words the page itself writes, by language.
_WORDS = {
    "en": {
        "figure": "Figure",
        "table": "Table",
        "by": "Prepared by",
        "for": "Prepared for",
        "date": "Date",
        "to": "To",
        "from": "From",
        "subject": "Subject",
        "cc": "Cc",
        "memo": "MEMO",
        "signed": "Date: ____________",
    },
    "ar": {
        "figure": "الشكل",
        "table": "الجدول",
        "by": "إعداد",
        "for": "مقدَّم إلى",
        "date": "التاريخ",
        "to": "إلى",
        "from": "من",
        "subject": "الموضوع",
        "cc": "نسخة إلى",
        "memo": "مذكرة",
        "signed": "التاريخ: ____________",
    },
}
_NUMBERED_KINDS = ("report", "proposal", "policy", "contract")
#: A recipient line of people copied in: "cc: Elie Karam".
_CC_LINE = re.compile(r"cc\b", re.IGNORECASE)


@dataclass
class DocReport:
    blocks: int = 0
    charts: int = 0
    tables: int = 0
    headings: int = 0
    kinds: list[str] = field(default_factory=list)


class _Report:
    def __init__(self, spec: DocumentSpec) -> None:
        self.spec = spec
        self.theme: Theme = theme(spec.theme, rtl=spec.rtl)
        self.rtl = spec.rtl
        self.doc = Document()
        self.report = DocReport()
        self.figures = 0
        self.table_count = 0
        self.charts_made = 0
        self.drawing_id = 1000
        self.numbers = [0, 0, 0]
        self.words = _WORDS["ar" if self.rtl else "en"]
        self._setup()

    # --- page, styles, footer -----------------------------------------------------------

    def _setup(self) -> None:
        t = self.theme
        section = self.doc.sections[0]
        section.page_width, section.page_height = Inches(PAGE_W), Inches(PAGE_H)
        for side in ("left_margin", "right_margin"):
            setattr(section, side, Inches(MARGIN))
        section.top_margin, section.bottom_margin = Inches(0.85), Inches(0.8)
        section.header_distance, section.footer_distance = Inches(0.4), Inches(0.4)

        styles = self.doc.styles
        normal = styles["Normal"]
        normal.font.size = Pt(10.5)
        normal.font.color.rgb = RGBColor.from_string(t.dark)
        _fonts(normal.element.get_or_add_rPr(), t.body_font)
        _cs_size(normal.element.get_or_add_rPr(), 10.5)
        normal.paragraph_format.space_after = Pt(6)
        normal.paragraph_format.line_spacing = 1.15
        for level, (size, color) in enumerate(
            ((17, t.primary), (13.5, t.secondary), (11.5, t.dark)), start=1
        ):
            style = styles[f"Heading {level}"]
            style.font.size = Pt(size)
            style.font.bold = level == 3
            style.font.italic = False
            style.font.color.rgb = RGBColor.from_string(color)
            r_pr = style.element.get_or_add_rPr()
            _fonts(r_pr, t.heading_font)
            _cs_size(r_pr, size)
            fmt = style.paragraph_format
            fmt.space_before = Pt(18 if level == 1 else 12 if level == 2 else 8)
            fmt.space_after = Pt(6 if level == 1 else 4)
            fmt.keep_with_next = True
        for name in ("List Bullet", "List Number"):
            styles[name].paragraph_format.space_after = Pt(3)
        self._footer(section)

    def _footer(self, section: Any) -> None:
        t = self.theme
        paragraph = section.footer.paragraphs[0]
        paragraph.paragraph_format.tab_stops.add_tab_stop(Inches(TEXT_W), WD_TAB_ALIGNMENT.RIGHT)
        left = "  ·  ".join(x for x in (self.spec.organization, self.spec.title) if x)
        self._run(paragraph, left, size=8, color=t.muted)
        self._run(paragraph, "\t", size=8, color=t.muted)
        if self.rtl:
            self._run(paragraph, "", size=8, color=t.muted)
        self._field(paragraph, "PAGE", size=8, color=t.muted)
        self._run(paragraph, " / ", size=8, color=t.muted)
        self._field(paragraph, "NUMPAGES", size=8, color=t.muted)
        top = paragraph._p.get_or_add_pPr()
        borders = parse_xml(
            f'<w:pBdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:top w:val="single" w:sz="4" w:space="6" w:color="{t.grid}"/></w:pBdr>'
        )
        top.append(borders)
        self._bidi(paragraph)

    # --- runs and paragraphs ------------------------------------------------------------

    def _run(
        self,
        paragraph: Any,
        text: str,
        *,
        size: float | None = None,
        color: str | None = None,
        bold: bool = False,
        italic: bool = False,
        font: str | None = None,
    ) -> Any:
        run = paragraph.add_run(text)
        r_pr = run._r.get_or_add_rPr()
        if size is not None:
            run.font.size = Pt(size)
            _cs_size(r_pr, size)
        if color is not None:
            run.font.color.rgb = RGBColor.from_string(color)
        if bold:
            run.font.bold = True
            r_pr.append(parse_xml(_w("<w:bCs/>")))
        if italic:
            run.font.italic = True
        if font is not None:
            _fonts(r_pr, font)
        if self.rtl:
            r_pr.append(parse_xml(_w("<w:rtl/>")))
        return run

    def _rich(self, paragraph: Any, text: str, **style: Any) -> None:
        """**bold** stretches of `text` as bold runs."""
        for n, part in enumerate(text.split("**")):
            if part:
                bold = style.pop("bold", False) if n == 0 else False
                self._run(paragraph, part, bold=bold or n % 2 == 1, **style)

    def _field(self, paragraph: Any, code: str, *, size: float, color: str) -> None:
        for kind, text in (("begin", None), ("instr", code), ("separate", None), ("end", None)):
            run = self._run(paragraph, "", size=size, color=color)
            if kind == "instr":
                run._r.append(
                    parse_xml(_w(f'<w:instrText xml:space="preserve"> {text} </w:instrText>'))
                )
            else:
                run._r.append(parse_xml(_w(f'<w:fldChar w:fldCharType="{kind}"/>')))
                if kind == "separate":
                    run._r.append(parse_xml(_w("<w:t>1</w:t>")))

    def _bidi(self, paragraph: Any, *, align: str = "start") -> None:
        if not self.rtl:
            return
        p_pr = paragraph._p.get_or_add_pPr()
        p_pr.insert(0, parse_xml(_w("<w:bidi/>")))
        if align == "start":
            paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    def paragraph(self, text: str = "", *, style: str | None = None, **run: Any) -> Any:
        paragraph = self.doc.add_paragraph(style=style)
        if text:
            self._rich(paragraph, text, **run)
        self._bidi(paragraph)
        return paragraph

    # --- first page ---------------------------------------------------------------------

    def opening(self) -> None:
        kind = self.spec.kind
        if kind in _COVERED:
            self.cover()
        elif kind == "memo":
            self.memo_head()
        elif kind == "letter":
            self.letterhead()
        else:
            self.band()

    def cover(self) -> None:
        t, spec = self.theme, self.spec
        self.doc.sections[0].different_first_page_header_footer = True
        spacer = self.paragraph()
        spacer.paragraph_format.space_after = Pt(60)
        band = self._box(fill=t.primary, height=3.4)
        cell = band.cell(0, 0)
        cell.vertical_alignment = 1
        first = cell.paragraphs[0]
        first.paragraph_format.left_indent = Inches(0.3)
        self._run(first, (spec.organization or "").upper(), size=10, color=t.light, bold=True)
        self._bidi(first)
        title = cell.add_paragraph()
        title.paragraph_format.left_indent = Inches(0.3)
        title.paragraph_format.space_before = Pt(10)
        title.paragraph_format.line_spacing = 1.0
        self._run(title, spec.title, size=30, color="FFFFFF", font=t.heading_font)
        self._bidi(title)
        if spec.subtitle:
            sub = cell.add_paragraph()
            sub.paragraph_format.left_indent = Inches(0.3)
            sub.paragraph_format.space_before = Pt(8)
            self._run(sub, spec.subtitle, size=14, color=t.light)
            self._bidi(sub)
        self._box(fill=t.accent, height=0.12)
        gap = self.paragraph()
        gap.paragraph_format.space_after = Pt(40)
        for label, value in (
            (self.words["by"], spec.author or spec.organization),
            (self.words["for"], spec.recipient),
            (self.words["date"], spec.date),
        ):
            if value:
                line = self.paragraph()
                line.paragraph_format.space_after = Pt(2)
                self._run(line, f"{label}  ", size=9, color=t.muted, bold=True)
                self._run(line, value, size=11, color=t.dark)
        breaker = self.doc.add_paragraph()
        breaker.add_run().add_break(WD_BREAK.PAGE)

    def band(self) -> None:
        t, spec = self.theme, self.spec
        band = self._box(fill=t.primary, height=None)
        cell = band.cell(0, 0)
        top = cell.paragraphs[0]
        top.paragraph_format.left_indent = Inches(0.2)
        top.paragraph_format.space_before = Pt(10)
        label = "" if self.rtl or spec.kind == "deck" else spec.kind.replace("_", " ").upper()
        if spec.organization:
            label = f"{spec.organization.upper()}   {label}".strip()
        self._run(top, label, size=8.5, color=t.light, bold=True)
        self._bidi(top)
        title = cell.add_paragraph()
        title.paragraph_format.left_indent = Inches(0.2)
        title.paragraph_format.line_spacing = 1.0
        self._run(title, spec.title, size=22, color="FFFFFF", font=t.heading_font)
        self._bidi(title)
        line = " · ".join(x for x in (spec.subtitle, spec.date) if x)
        sub = cell.add_paragraph()
        sub.paragraph_format.left_indent = Inches(0.2)
        sub.paragraph_format.space_after = Pt(10)
        if line:
            self._run(sub, line, size=10.5, color=t.light)
        self._bidi(sub)
        self._box(fill=t.accent, height=0.06)
        self.paragraph().paragraph_format.space_after = Pt(4)

    def memo_head(self) -> None:
        t, spec = self.theme, self.spec
        heading = self.paragraph()
        self._run(heading, self.words["memo"], size=26, color=t.primary, font=t.heading_font)
        self._bidi(heading)
        # "Maya Haddad, COO\ncc: Elie Karam and Lina Sfeir": a To row and a Cc row.
        lines = [line.strip() for line in spec.recipient.split("\n") if line.strip()]
        copied = [re.sub(r"^cc\s*:?\s*", "", x, flags=re.I) for x in lines if _CC_LINE.match(x)]
        rows = [
            (self.words["to"], ", ".join(x for x in lines if not _CC_LINE.match(x))),
            (self.words["cc"], ", ".join(copied)),
            (self.words["from"], spec.author or spec.organization),
            (self.words["date"], spec.date),
            (self.words["subject"], spec.title),
        ]
        self.key_values([(label, value) for label, value in rows if value], rule=True)
        self.paragraph().paragraph_format.space_after = Pt(2)

    def letterhead(self) -> None:
        t, spec = self.theme, self.spec
        head = self.paragraph()
        self._run(
            head, spec.organization or spec.author, size=18, color=t.primary, font=t.heading_font
        )
        if spec.subtitle:
            sub = self.paragraph()
            self._run(sub, spec.subtitle, size=9, color=t.muted)
        self._box(fill=t.accent, height=0.05)
        if spec.date:
            date = self.paragraph()
            date.paragraph_format.space_before = Pt(14)
            self._run(date, spec.date, color=t.muted)
        if spec.recipient:
            for n, line in enumerate(spec.recipient.split("\n")):
                to = self.paragraph()
                to.paragraph_format.space_after = Pt(0)
                self._run(to, line, bold=n == 0)
        if spec.title:
            subject = self.paragraph()
            subject.paragraph_format.space_before = Pt(12)
            self._run(subject, spec.title, bold=True, color=t.primary)

    # --- tables as layout ----------------------------------------------------------------

    def _box(self, *, fill: str, height: float | None) -> Any:
        """A one-cell, full-width table used as a coloured band."""
        table = self.doc.add_table(rows=1, cols=1)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        cell = table.cell(0, 0)
        cell.width = Inches(TEXT_W)
        _shade(cell, fill)
        _no_borders(table)
        if height is not None:
            row = table.rows[0]
            row.height = Inches(height)
            tr_pr = row._tr.get_or_add_trPr()
            tr_pr.append(
                parse_xml(_w(f'<w:trHeight w:val="{int(height * 1440)}" w:hRule="exact"/>'))
            )
        if self.rtl:
            table._tbl.tblPr.append(parse_xml(_w("<w:bidiVisual/>")))
        return table

    def _grid(self, rows: int, cols: int, widths: list[float]) -> Any:
        table = self.doc.add_table(rows=rows, cols=cols)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False
        for row in table.rows:
            for c, cell in enumerate(row.cells):
                cell.width = Inches(widths[c])
        grid = table._tbl.tblGrid
        for c, col in enumerate(grid.findall(qn("w:gridCol"))):
            col.set(qn("w:w"), str(int(widths[c] * 1440)))
        if self.rtl:
            table._tbl.tblPr.append(parse_xml(_w("<w:bidiVisual/>")))
        return table

    # --- blocks ---------------------------------------------------------------------------

    def draw(self) -> None:
        self.opening()
        for block in self.spec.blocks:
            self.report.blocks += 1
            self.report.kinds.append(block.type)
            getattr(self, f"b_{block.type}")(block)
        self._last_line()

    def _last_line(self) -> None:
        """The empty paragraph a table leaves at the very end, one point high: at full
        height it went onto a page of its own after signatures that filled the page."""
        body = self.doc.element.body
        last = body[-2] if len(body) > 1 and body[-1].tag == qn("w:sectPr") else body[-1]
        if last.tag != qn("w:p") or "".join(last.itertext()).strip():
            return
        paragraph = self.doc.paragraphs[-1]
        fmt = paragraph.paragraph_format
        fmt.space_before = fmt.space_after = Pt(0)
        fmt.line_spacing = Pt(1)
        p_pr = paragraph._p.get_or_add_pPr()
        p_pr.append(parse_xml(_w('<w:rPr><w:sz w:val="2"/><w:szCs w:val="2"/></w:rPr>')))

    def b_heading(self, block: Block) -> None:
        level = min(max(block.level, 1), 3)
        self.report.headings += 1
        text = block.text
        parent_numbered = level == 1 or self.numbers[level - 2] > 0
        if (
            self.spec.kind in _NUMBERED_KINDS
            and level <= 2
            and parent_numbered
            and not _NUMBERED.match(text)
        ):
            self.numbers[level - 1] += 1
            for deeper in range(level, 3):
                self.numbers[deeper] = 0
            number = ".".join(str(n) for n in self.numbers[:level])
            text = f"{number}{'.' if level == 1 else ''}  {text}"
        paragraph = self.doc.add_heading(level=level)
        self._run(paragraph, text)
        self._bidi(paragraph)
        if level == 1:
            p_pr = paragraph._p.get_or_add_pPr()
            p_pr.append(
                parse_xml(
                    _w(
                        f'<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="4" '
                        f'w:color="{self.theme.grid}"/></w:pBdr>'
                    )
                )
            )

    def b_paragraph(self, block: Block) -> None:
        self.paragraph(block.text)

    def b_bullets(self, block: Block) -> None:
        t = self.theme
        for n, item in enumerate(block.items, 1):
            if block.ordered:
                paragraph = self.paragraph()
                fmt = paragraph.paragraph_format
                fmt.left_indent, fmt.first_line_indent = Inches(0.3), Inches(-0.25)
                fmt.space_after = Pt(3)
                self._run(paragraph, f"{n}.", bold=True, color=t.primary)
                self._run(paragraph, "\t")
                fmt.tab_stops.add_tab_stop(Inches(0.3))
                self._rich(paragraph, item)
            else:
                paragraph = self.doc.add_paragraph(style="List Bullet")
                self._rich(paragraph, item)
                self._bidi(paragraph)

    def b_callout(self, block: Block) -> None:
        t = self.theme
        fill, edge = _TONES[block.tone] or (t.light, t.primary)
        table = self._box(fill=fill, height=None)
        cell = table.cell(0, 0)
        side = "right" if self.rtl else "left"
        _cell_border(cell, side, edge, 36)
        _cell_margins(cell, 0.2, 0.12)
        first = cell.paragraphs[0]
        first.paragraph_format.space_after = Pt(2)
        if block.title:
            self._run(first, block.title, bold=True, color=edge, font=t.heading_font)
            self._bidi(first)
            body = cell.add_paragraph()
        else:
            body = first
        self._rich(body, block.text or "\n".join(block.items))
        body.paragraph_format.space_after = Pt(2)
        self._bidi(body)
        _together(table)
        self._after_table()

    def b_kpis(self, block: Block) -> None:
        items = block.kpis[:4] if len(block.kpis) <= 4 else block.kpis[:6]
        per_row = len(items) if len(items) <= 4 else 3
        rows = -(-len(items) // per_row)
        table = self._grid(rows, per_row, [TEXT_W / per_row] * per_row)
        for n, kpi in enumerate(items):
            self._kpi(table.cell(n // per_row, n % per_row), kpi)
        for r in range(rows):
            for c in range(per_row):
                cell = table.cell(r, c)
                if r * per_row + c >= len(items):
                    _shade(cell, "FFFFFF")
                for side in ("left", "right", "top", "bottom"):
                    _cell_border(cell, side, "FFFFFF", 48)
        _together(table)
        self._after_table()

    def _kpi(self, cell: Any, kpi: Kpi) -> None:
        t = self.theme
        _shade(cell, t.light)
        _cell_margins(cell, 0.15, 0.1)
        value = cell.paragraphs[0]
        value.paragraph_format.space_after = Pt(0)
        self._run(value, kpi.value, size=20, color=t.primary, font=t.heading_font)
        self._bidi(value)
        label = cell.add_paragraph()
        label.paragraph_format.space_after = Pt(1)
        self._run(label, kpi.label, size=8.5, color=t.muted)
        self._bidi(label)
        if kpi.change:
            way, text = kpi.trend()
            change = cell.add_paragraph()
            change.paragraph_format.space_after = Pt(0)
            arrow = {"down": "▼ ", "up": "▲ "}.get(way, "")
            self._run(
                change,
                f"{arrow}{text}",
                size=8.5,
                bold=bool(way),
                color={"down": t.bad, "up": t.good}.get(way, t.muted),
            )
            self._bidi(change)

    def b_chart(self, block: Block) -> None:
        assert block.chart is not None
        self.report.charts += 1
        width = Inches(TEXT_W)
        height = Inches(3.3 if block.chart.type not in ("pie", "doughnut") else 3.0)
        self._chart(block.chart, int(width), int(height))
        self.figures += 1
        caption = block.caption or block.chart.title
        if caption:
            line = self.paragraph()
            line.alignment = WD_ALIGN_PARAGRAPH.CENTER
            self._run(
                line,
                f"{self.words['figure']} {self.figures}. ",
                size=8.5,
                color=self.theme.muted,
                bold=True,
            )
            self._run(line, caption, size=8.5, color=self.theme.muted, italic=True)

    def _chart(self, chart: Chart, width: int, height: int) -> None:
        self.charts_made += 1
        n = self.charts_made
        source = chart.model_copy(update={"title": ""})
        xml, xlsx = chart_part_blobs(source, self.theme, width, height, font_pt=9)
        package = self.doc.part.package
        element = parse_xml(xml)
        chart_part = XmlPart(PackURI(f"/word/charts/chart{n}.xml"), _CHART_CT, element, package)
        workbook = Part(
            PackURI(f"/word/embeddings/Microsoft_Excel_Sheet{n}.xlsx"), _XLSX_CT, xlsx, package
        )
        workbook_id = chart_part.relate_to(workbook, RT.PACKAGE)
        external = element.find(qn("c:externalData"))
        if external is not None:
            external.set(qn("r:id"), workbook_id)
        chart_id = self.doc.part.relate_to(chart_part, RT.CHART)
        self.drawing_id += 1
        drawing = parse_xml(
            '<w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
            ' xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
            ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
            ' xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
            ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{width}"'
            f' cy="{height}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
            f'<wp:docPr id="{self.drawing_id}" name="Chart {n}"/><wp:cNvGraphicFramePr/>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            f'<c:chart r:id="{chart_id}"/></a:graphicData></a:graphic></wp:inline></w:drawing>'
        )
        holder = self.doc.add_paragraph()
        holder.alignment = WD_ALIGN_PARAGRAPH.CENTER
        holder.paragraph_format.space_before = Pt(6)
        holder.paragraph_format.keep_with_next = True
        holder.add_run()._r.append(drawing)

    def b_table(self, block: Block) -> None:
        assert block.table is not None
        self.report.tables += 1
        self.table_count += 1
        t = self.theme
        if block.caption or block.title:
            line = self.paragraph()
            line.paragraph_format.keep_with_next = True
            line.paragraph_format.space_before = Pt(6)
            self._run(
                line,
                f"{self.words['table']} {self.table_count}. ",
                size=8.5,
                color=t.muted,
                bold=True,
            )
            self._run(line, block.caption or block.title, size=8.5, color=t.muted, italic=True)
        self.data_table(block.table)

    def data_table(self, table: Table) -> None:
        t = self.theme
        columns = table.columns or [""] * max((len(r) for r in table.rows), default=1)
        count = len(columns)
        rows = [list(r[:count]) + [""] * (count - len(r)) for r in table.rows]
        lengths = [max([len(columns[c])] + [len(r[c]) for r in rows]) + 6 for c in range(count)]
        widths = [TEXT_W * x / sum(lengths) for x in lengths]
        grid = self._grid(len(rows) + 1, count, widths)
        _table_borders(grid, t.grid)
        numeric = [
            all(_NUMERIC.match(r[c].strip() or "0") for r in rows) and any(r[c] for r in rows)
            for c in range(count)
        ]
        size = 9.5 if len(rows) <= 12 else 8.5
        for r in range(len(rows) + 1):
            last = table.total_row and r == len(rows)
            values = columns if r == 0 else rows[r - 1]
            for c in range(count):
                cell = grid.cell(r, c)
                _cell_margins(cell, 0.08, 0.04)
                if r == 0:
                    _shade(cell, t.primary)
                elif last:
                    _shade(cell, t.light)
                    _cell_border(cell, "top", t.dark, 8)
                elif r % 2 == 0:
                    _shade(cell, t.light)
                paragraph = cell.paragraphs[0]
                paragraph.paragraph_format.space_after = Pt(0)
                right = numeric[c] and r > 0
                paragraph.alignment = (
                    WD_ALIGN_PARAGRAPH.RIGHT if right != self.rtl else WD_ALIGN_PARAGRAPH.LEFT
                )
                if self.rtl:
                    paragraph._p.get_or_add_pPr().insert(0, parse_xml(_w("<w:bidi/>")))
                self._run(
                    paragraph,
                    str(values[c]),
                    size=size,
                    color="FFFFFF" if r == 0 else t.dark,
                    bold=r == 0 or last,
                )
        _together(grid, header=True)
        self._after_table()

    def b_quote(self, block: Block) -> None:
        t = self.theme
        paragraph = self.paragraph()
        fmt = paragraph.paragraph_format
        fmt.left_indent = Inches(0.4)
        fmt.space_before, fmt.space_after = Pt(8), Pt(2)
        side = "right" if self.rtl else "left"
        paragraph._p.get_or_add_pPr().append(
            parse_xml(
                _w(
                    f'<w:pBdr><w:{side} w:val="single" w:sz="24" w:space="12" '
                    f'w:color="{t.accent}"/></w:pBdr>'
                )
            )
        )
        self._run(paragraph, block.text, size=12.5, italic=True, color=t.dark, font="Georgia")
        if block.attribution:
            who = self.paragraph()
            who.paragraph_format.left_indent = Inches(0.4)
            self._run(who, f"— {block.attribution}", size=9.5, color=t.muted)

    def b_timeline(self, block: Block) -> None:
        t = self.theme
        if block.title:
            self.paragraph(
                block.title, bold=True, color=t.primary
            ).paragraph_format.keep_with_next = True
        table = self._grid(len(block.events), 2, [1.45, TEXT_W - 1.45])
        for r, event in enumerate(block.events):
            date, body = table.cell(r, 0), table.cell(r, 1)
            _cell_margins(date, 0.05, 0.06)
            _cell_margins(body, 0.18, 0.06)
            _cell_border(body, "right" if self.rtl else "left", t.primary, 18)
            first = date.paragraphs[0]
            first.paragraph_format.space_after = Pt(0)
            self._run(first, event.date, bold=True, color=t.secondary, size=10)
            self._bidi(first)
            head = body.paragraphs[0]
            head.paragraph_format.space_after = Pt(1)
            self._run(head, event.title, bold=True, size=10.5)
            self._bidi(head)
            if event.text:
                text = body.add_paragraph()
                text.paragraph_format.space_after = Pt(4)
                self._rich(text, event.text, size=9.5, color=t.muted)
                self._bidi(text)
        _together(table)
        self._after_table()

    def b_key_values(self, block: Block) -> None:
        if block.title:
            title = self.paragraph(block.title, bold=True, color=self.theme.primary)
            title.paragraph_format.keep_with_next = True
        self.key_values([(p.label, p.value) for p in block.pairs])

    def key_values(self, pairs: list[tuple[str, str]], *, rule: bool = False) -> None:
        t = self.theme
        table = self._grid(len(pairs), 2, [1.7, TEXT_W - 1.7])
        for r, (label, value) in enumerate(pairs):
            left, right = table.cell(r, 0), table.cell(r, 1)
            for cell in (left, right):
                _cell_margins(cell, 0.05, 0.04)
                _cell_border(cell, "bottom", t.grid, 4)
            head = left.paragraphs[0]
            head.paragraph_format.space_after = Pt(0)
            self._run(head, label, bold=True, size=9.5, color=t.muted)
            self._bidi(head)
            body = right.paragraphs[0]
            body.paragraph_format.space_after = Pt(0)
            self._rich(body, value, size=10)
            self._bidi(body)
        if rule:
            for cell in table.rows[-1].cells:
                _cell_border(cell, "bottom", t.primary, 12)
        _together(table)
        self._after_table()

    def b_columns(self, block: Block) -> None:
        t = self.theme
        columns = block.columns[:3] or []
        if not columns:
            return
        gap = 0.25
        width = (TEXT_W - gap * (len(columns) - 1)) / len(columns)
        widths: list[float] = []
        for n in range(len(columns)):
            widths.append(width)
            if n < len(columns) - 1:
                widths.append(gap)
        table = self._grid(1, len(widths), widths)
        for n, column in enumerate(columns):
            cell = table.cell(0, n * 2)
            _shade(cell, t.light)
            _cell_margins(cell, 0.14, 0.1)
            head = cell.paragraphs[0]
            self._run(head, column.heading, bold=True, color=t.primary, font=t.heading_font)
            self._bidi(head)
            for item in column.bullets:
                line = cell.add_paragraph()
                line.paragraph_format.space_after = Pt(2)
                line.paragraph_format.left_indent = Inches(0.15)
                line.paragraph_format.first_line_indent = Inches(-0.15)
                self._run(line, "▪ ", color=t.accent)
                self._rich(line, item, size=9.5)
                self._bidi(line)
        _together(table)
        self._after_table()

    def b_signatures(self, block: Block) -> None:
        t = self.theme
        people = block.pairs
        if not people:
            return
        if block.title:
            self.paragraph(
                block.title, bold=True, color=t.primary
            ).paragraph_format.keep_with_next = True
        table = self._grid(1, len(people), [TEXT_W / len(people)] * len(people))
        for n, person in enumerate(people):
            cell = table.cell(0, n)
            _cell_margins(cell, 0.1, 0.1)
            gap = cell.paragraphs[0]
            gap.paragraph_format.space_before = Pt(28)
            self._run(gap, "_" * 30, color=t.muted)
            name = cell.add_paragraph()
            name.paragraph_format.space_after = Pt(0)
            self._run(name, person.value, bold=True)
            role = cell.add_paragraph()
            self._run(role, person.label, size=9, color=t.muted)
            date = cell.add_paragraph()
            self._run(date, self.words["signed"], size=9, color=t.muted)
            for paragraph in cell.paragraphs:
                self._bidi(paragraph)
        self._after_table()

    def b_page_break(self, block: Block) -> None:
        del block
        self.doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    def _after_table(self) -> None:
        spacer = self.doc.add_paragraph()
        spacer.paragraph_format.space_after = Pt(4)
        spacer.paragraph_format.line_spacing = 0.8


# --- XML helpers ------------------------------------------------------------------------

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _w(xml: str) -> str:
    """`xml` with the w: namespace declared on its root element."""
    end = next((i for i, ch in enumerate(xml[1:], 1) if ch in " />"), len(xml))
    return f'{xml[:end]} xmlns:w="{_W}"{xml[end:]}'


def _together(table: Any, *, header: bool = False) -> None:
    """Rows that are not split over a page, kept on the page with the next row when the
    table is short; the first row repeated on the next page when it is not."""
    rows = table.rows
    short = len(rows) <= 16
    for n, row in enumerate(rows):
        tr_pr = row._tr.get_or_add_trPr()
        tr_pr.append(parse_xml(_w("<w:cantSplit/>")))
        if header and n == 0:
            tr_pr.append(parse_xml(_w("<w:tblHeader/>")))
        if short and n < len(rows) - 1:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.keep_with_next = True


def _fonts(r_pr: Any, family: str) -> None:
    fonts = r_pr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = parse_xml(_w("<w:rFonts/>"))
        r_pr.insert(0, fonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(attr), family)
    for theme_attr in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
        fonts.attrib.pop(qn(theme_attr), None)


def _cs_size(r_pr: Any, size: float) -> None:
    for old in r_pr.findall(qn("w:szCs")):
        r_pr.remove(old)
    r_pr.append(parse_xml(_w(f'<w:szCs w:val="{int(size * 2)}"/>')))


def _shade(cell: Any, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for old in tc_pr.findall(qn("w:shd")):
        tc_pr.remove(old)
    tc_pr.append(parse_xml(_w(f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>')))


def _cell_border(cell: Any, side: str, color: str, size: int) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    borders = tc_pr.find(qn("w:tcBorders"))
    if borders is None:
        borders = parse_xml(_w("<w:tcBorders/>"))
        tc_pr.append(borders)
    for old in borders.findall(qn(f"w:{side}")):
        borders.remove(old)
    borders.append(
        parse_xml(_w(f'<w:{side} w:val="single" w:sz="{size}" w:space="0" w:color="{color}"/>'))
    )


def _cell_margins(cell: Any, side: float, vertical: float) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for old in tc_pr.findall(qn("w:tcMar")):
        tc_pr.remove(old)
    s, v = int(side * 1440), int(vertical * 1440)
    tc_pr.append(
        parse_xml(
            _w(
                f'<w:tcMar><w:top w:w="{v}" w:type="dxa"/><w:left w:w="{s}" w:type="dxa"/>'
                f'<w:bottom w:w="{v}" w:type="dxa"/><w:right w:w="{s}" w:type="dxa"/></w:tcMar>'
            )
        )
    )


def _no_borders(table: Any) -> None:
    _set_table_borders(table, "none", "auto", 0)


def _table_borders(table: Any, color: str) -> None:
    _set_table_borders(table, "single", color, 4, inner_vertical=False)


def _set_table_borders(
    table: Any, kind: str, color: str, size: int, *, inner_vertical: bool = False
) -> None:
    tbl_pr = table._tbl.tblPr
    for old in tbl_pr.findall(qn("w:tblBorders")):
        tbl_pr.remove(old)
    parts = []
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        value = kind
        if side in ("left", "right", "top") and kind != "none":
            value = "none"
        if side == "insideV" and not inner_vertical:
            value = "none"
        parts.append(f'<w:{side} w:val="{value}" w:sz="{size}" w:space="0" w:color="{color}"/>')
    tbl_pr.append(parse_xml(_w(f"<w:tblBorders>{''.join(parts)}</w:tblBorders>")))
    style = tbl_pr.find(qn("w:tblStyle"))
    if style is not None:
        tbl_pr.remove(style)


def render_report(spec: DocumentSpec, out: Path) -> DocReport:
    report = _Report(spec)
    report.draw()
    out.parent.mkdir(parents=True, exist_ok=True)
    report.doc.save(str(out))
    return report.report
