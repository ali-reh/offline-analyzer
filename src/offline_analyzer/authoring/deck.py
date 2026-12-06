"""A deck spec drawn as a PowerPoint: 16:9, one designed layout per slide kind.

The look is the theme's: a cover in its primary colour with a few soft shapes, section
dividers in the same colour, and content slides on white -- the title at the top left
with a short accent rule under it, the content in one area below, the organisation and
the slide number in a quiet footer. Each layout places its own shapes (cards for KPIs,
chevrons for a process, a line with dots for a timeline); text is sized to its box
(textfit) and every box that still overflows at the smallest size is reported.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lxml import etree
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

from offline_analyzer.authoring.charts import add_chart
from offline_analyzer.authoring.spec import DocumentSpec, Kpi, Slide, Table
from offline_analyzer.authoring.textfit import fit, wrapped_lines
from offline_analyzer.authoring.themes import Theme, on, rgb, theme

WIDTH, HEIGHT = 13.333, 7.5
LEFT, RIGHT = 0.6, 0.6
INNER = WIDTH - LEFT - RIGHT
TOP, BOTTOM = 1.6, 6.85
_NUMERIC = re.compile(r"^[\s$€£(+\-\u2212]*\d[\d,.\s]*[%kKmMbB)]*\s*\w{0,4}$")


@dataclass
class DeckReport:
    slides: int = 0
    charts: int = 0
    tables: int = 0
    layouts: list[str] = field(default_factory=list)
    #: Text boxes that did not fit even at their smallest size.
    overflows: list[str] = field(default_factory=list)


class _Deck:
    def __init__(self, spec: DocumentSpec) -> None:
        self.spec = spec
        self.theme: Theme = theme(spec.theme, rtl=spec.rtl)
        self.rtl = spec.rtl
        self.prs = Presentation()
        self.prs.slide_width = Inches(WIDTH)
        self.prs.slide_height = Inches(HEIGHT)
        self.report = DeckReport()
        self.sections = 0
        self.where = ""

    # --- shapes -----------------------------------------------------------------------

    def new_slide(self) -> Any:
        return self.prs.slides.add_slide(self.prs.slide_layouts[6])

    def rect(
        self,
        slide: Any,
        box: tuple[float, float, float, float],
        fill: str | None,
        *,
        kind: Any = MSO_SHAPE.RECTANGLE,
        line: str | None = None,
        alpha: int | None = None,
    ) -> Any:
        x, y, w, h = box
        shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
        # The theme style would add a shadow and an outline LibreOffice draws.
        style = shape._element.find(qn("p:style"))
        if style is not None:
            shape._element.remove(style)
        if fill is None:
            shape.fill.background()
        else:
            shape.fill.solid()
            shape.fill.fore_color.rgb = rgb(fill)
            if alpha is not None:
                color = shape.fill._xPr.find(".//" + qn("a:srgbClr"))
                etree.SubElement(color, qn("a:alpha")).set("val", str(alpha * 1000))
        if line is None:
            shape.line.fill.background()
        else:
            shape.line.color.rgb = rgb(line)
            shape.line.width = Pt(1)
        if kind == MSO_SHAPE.ROUNDED_RECTANGLE:
            shape.adjustments[0] = 0.08
        return shape

    def text(
        self,
        slide: Any,
        box: tuple[float, float, float, float],
        paragraphs: Sequence[str],
        *,
        size: float,
        smallest: float | None = None,
        color: str | None = None,
        font: str | None = None,
        bold: bool = False,
        italic: bool = False,
        align: str = "left",
        anchor: str = "top",
        bullets: bool = False,
        bullet_color: str | None = None,
        what: str = "text",
        shape: Any = None,
    ) -> float:
        """Paragraphs in a box, at the largest size up to `size` that fits it."""
        x, y, w, h = box
        family = font or self.theme.body_font
        indent = 0.32 if bullets else 0.0
        texts = [_plain(p) for p in paragraphs if p is not None]
        fitted = fit(
            texts,
            w - 0.12,
            h - 0.08,
            family=family,
            largest=size,
            smallest=smallest if smallest is not None else max(size * 0.6, 9),
            bold=bold,
            paragraph_gap=0.5 if bullets else 0.25,
            indent_in=indent,
        )
        if not fitted.fits:
            self.report.overflows.append(f"{self.where}: {what}")
        if shape is None:
            shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        frame = shape.text_frame
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.NONE
        frame.margin_left = frame.margin_right = Inches(0.06)
        frame.margin_top = frame.margin_bottom = Inches(0.04)
        frame.vertical_anchor = {
            "top": MSO_ANCHOR.TOP,
            "middle": MSO_ANCHOR.MIDDLE,
            "bottom": MSO_ANCHOR.BOTTOM,
        }[anchor]
        side = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}
        alignment = side[align]
        if self.rtl and align == "left":
            alignment = PP_ALIGN.RIGHT
        for n, text in enumerate(paragraphs):
            paragraph = frame.paragraphs[0] if n == 0 else frame.add_paragraph()
            paragraph.alignment = alignment
            paragraph.line_spacing = 1.08
            paragraph.space_after = Pt(fitted.size * (0.5 if bullets else 0.25))
            _runs(
                paragraph,
                text,
                size=fitted.size,
                font=family,
                color=color or self.theme.dark,
                bold=bold,
                italic=italic,
            )
            p_pr = paragraph._p.get_or_add_pPr()
            if self.rtl:
                p_pr.set("rtl", "1")
            if bullets:
                _bullet(p_pr, indent, bullet_color or self.theme.accent)
        return fitted.size

    # --- chrome -----------------------------------------------------------------------

    def chrome(self, slide: Any, title: str, number: int) -> None:
        """Title, accent rule and footer of a content slide."""
        t = self.theme
        self.text(
            slide,
            (LEFT, 0.38, INNER, 0.95),
            [title],
            size=30,
            smallest=20,
            color=t.primary,
            font=t.heading_font,
            anchor="bottom",
            what="title",
        )
        rule_x = WIDTH - RIGHT - 0.9 if self.rtl else LEFT
        self.rect(slide, (rule_x + 0.06, 1.36, 0.9, 0.06), t.accent)
        footer = "  |  ".join(x for x in (self.spec.organization, self.spec.title) if x)
        self.text(
            slide,
            (LEFT, 7.0, INNER - 1.0, 0.32),
            [footer],
            size=10,
            smallest=8,
            color=t.muted,
            what="footer",
        )
        self.text(
            slide,
            (WIDTH - RIGHT - 0.9, 7.0, 0.9, 0.32),
            [str(number)],
            size=10,
            color=t.muted,
            align="right" if not self.rtl else "left",
            what="number",
        )

    def note_box(self, slide: Any, box: tuple[float, float, float, float], note: str) -> None:
        x, y, w, h = box
        t = self.theme
        self.rect(slide, box, t.light)
        bar_x = x + w - 0.08 if self.rtl else x
        self.rect(slide, (bar_x, y, 0.08, h), t.accent)
        self.text(
            slide,
            (x + 0.25, y, w - 0.4, h),
            [note],
            size=17,
            smallest=11,
            color=t.dark,
            font=t.heading_font,
            anchor="middle",
            what="note",
        )

    # --- the deck ---------------------------------------------------------------------

    def draw(self) -> None:
        self.cover()
        for number, slide in enumerate(self.spec.slides, 2):
            self.where = f"slide {number} ({slide.layout})"
            self.report.layouts.append(slide.layout)
            drawn = self.slide(slide, number)
            if slide.speaker_notes.strip():
                drawn.notes_slide.notes_text_frame.text = slide.speaker_notes
        self.report.slides = len(self.prs.slides)

    def slide(self, spec: Slide, number: int) -> Any:
        if spec.layout == "section":
            return self.section(spec)
        if spec.layout == "closing":
            return self.closing(spec)
        if spec.layout == "quote":
            return self.quote(spec, number)
        slide = self.new_slide()
        self.chrome(slide, spec.title, number)
        draw = {
            "agenda": self.agenda,
            "bullets": self.bullets,
            "two_column": self.two_column,
            "chart": self.chart,
            "kpis": self.kpis,
            "table": self.table,
            "timeline": self.timeline,
            "process": self.process,
            "comparison": self.comparison,
        }[spec.layout]
        draw(slide, spec)
        return slide

    def cover(self) -> None:
        self.where = "cover"
        t, spec = self.theme, self.spec
        slide = self.new_slide()
        self.rect(slide, (0, 0, WIDTH, HEIGHT), t.primary)
        self.rect(slide, (9.3, 2.6, 6.2, 6.2), t.secondary, kind=MSO_SHAPE.OVAL, alpha=55)
        self.rect(slide, (11.0, -1.6, 3.8, 3.8), t.accent, kind=MSO_SHAPE.OVAL, alpha=70)
        self.text(
            slide,
            (0.8, 1.5, 8.2, 2.9),
            [spec.title],
            size=42,
            smallest=24,
            color="FFFFFF",
            font=t.heading_font,
            anchor="bottom",
            what="cover title",
        )
        self.rect(slide, (0.86, 4.6, 1.3, 0.08), t.accent)
        if spec.subtitle:
            self.text(
                slide,
                (0.8, 4.85, 8.0, 1.2),
                [spec.subtitle],
                size=20,
                smallest=13,
                color=t.light,
                what="cover subtitle",
            )
        byline = "  ·  ".join(x for x in (spec.organization, spec.author, spec.date) if x)
        if byline:
            self.text(slide, (0.8, 6.45, 8.2, 0.5), [byline], size=13, smallest=10, color=t.light)

    def section(self, spec: Slide) -> Any:
        t = self.theme
        self.sections += 1
        slide = self.new_slide()
        self.rect(slide, (0, 0, WIDTH, HEIGHT), t.primary)
        self.rect(slide, (10.4, -1.0, 4.4, 4.4), t.secondary, kind=MSO_SHAPE.OVAL, alpha=45)
        self.text(
            slide,
            (0.8, 1.6, 4.0, 1.4),
            [f"{self.sections:02d}"],
            size=66,
            color=t.accent,
            font=t.heading_font,
            anchor="bottom",
        )
        self.text(
            slide,
            (0.8, 3.1, 10.5, 1.6),
            [spec.title],
            size=38,
            smallest=22,
            color="FFFFFF",
            font=t.heading_font,
            what="section title",
        )
        if spec.subtitle or spec.note:
            self.text(
                slide,
                (0.8, 4.8, 10.0, 1.2),
                [spec.subtitle or spec.note],
                size=18,
                smallest=12,
                color=t.light,
            )
        return slide

    def closing(self, spec: Slide) -> Any:
        t = self.theme
        slide = self.new_slide()
        self.rect(slide, (0, 0, WIDTH, HEIGHT), t.primary)
        self.rect(slide, (-1.2, 4.6, 4.2, 4.2), t.secondary, kind=MSO_SHAPE.OVAL, alpha=45)
        self.text(
            slide,
            (0.8, 0.9, 11.7, 1.3),
            [spec.title or "Thank you"],
            size=40,
            smallest=24,
            color="FFFFFF",
            font=t.heading_font,
            anchor="bottom",
            what="closing title",
        )
        self.rect(slide, (0.86, 2.35, 1.3, 0.08), t.accent)
        if spec.bullets:
            self.text(
                slide,
                (0.8, 2.7, 11.0, 3.4),
                spec.bullets,
                size=22,
                smallest=13,
                color="FFFFFF",
                bullets=True,
                bullet_color=t.accent,
                what="closing points",
            )
        if spec.subtitle or spec.note:
            self.text(
                slide,
                (0.8, 6.3, 11.5, 0.6),
                [spec.subtitle or spec.note],
                size=15,
                smallest=10,
                color=t.light,
            )
        return slide

    def quote(self, spec: Slide, number: int) -> Any:
        t = self.theme
        slide = self.new_slide()
        self.rect(slide, (0, 0, WIDTH, HEIGHT), t.light)
        self.rect(slide, (0, 0, 0.25, HEIGHT), t.primary)
        self.text(slide, (0.9, 0.5, 2.0, 1.8), ["“"], size=140, color=t.accent, font="Georgia")
        self.text(
            slide,
            (1.4, 1.9, 10.6, 3.4),
            [spec.quote],
            size=32,
            smallest=16,
            color=t.dark,
            font="Georgia",
            italic=True,
            anchor="middle",
            what="quote",
        )
        if spec.attribution:
            self.text(
                slide,
                (1.4, 5.5, 10.6, 0.6),
                [f"— {spec.attribution}"],
                size=18,
                smallest=12,
                color=t.muted,
            )
        if spec.title:
            self.text(slide, (1.4, 6.6, 10.6, 0.4), [spec.title], size=11, color=t.muted)
        return slide

    # --- content layouts ----------------------------------------------------------------

    def agenda(self, slide: Any, spec: Slide) -> None:
        t = self.theme
        items = spec.bullets
        columns = 1 if len(items) <= 5 else 2
        rows = -(-len(items) // columns)
        width = INNER / columns
        row_h = min(1.15, (BOTTOM - TOP) / max(rows, 1))
        top = TOP + ((BOTTOM - TOP) - rows * row_h) * 0.35
        for n, item in enumerate(items):
            col, row = divmod(n, rows)
            x = LEFT + col * width
            y = top + row * row_h
            circle = self.rect(slide, (x, y + 0.08, 0.6, 0.6), t.primary, kind=MSO_SHAPE.OVAL)
            self.text(
                slide,
                (x, y + 0.08, 0.6, 0.6),
                [str(n + 1)],
                size=18,
                color="FFFFFF",
                font=t.heading_font,
                align="center",
                anchor="middle",
                shape=circle,
            )
            self.text(
                slide,
                (x + 0.8, y, width - 1.0, row_h),
                [item],
                size=22,
                smallest=12,
                anchor="middle",
                what="agenda item",
            )

    def bullets(self, slide: Any, spec: Slide) -> None:
        bottom = BOTTOM - (1.05 if spec.note else 0)
        short = all(len(_plain(b)) <= 120 for b in spec.bullets)
        if 2 <= len(spec.bullets) <= 4 and short:
            self.cards(slide, spec.bullets, (LEFT, TOP + 0.1, INNER, bottom - TOP - 0.25))
        else:
            self.text(
                slide,
                (LEFT, TOP, INNER, bottom - TOP),
                spec.bullets,
                size=24,
                smallest=13,
                bullets=True,
                what="bullets",
            )
        if spec.note:
            self.note_box(slide, (LEFT, BOTTOM - 0.85, INNER, 0.85), spec.note)

    def cards(
        self, slide: Any, items: Sequence[str], box: tuple[float, float, float, float]
    ) -> None:
        """Short points as numbered cards side by side."""
        t = self.theme
        x0, y, w, room = box
        gap = 0.3
        width = (w - gap * (len(items) - 1)) / len(items)
        # As tall as the longest point at 18 pt, a little above the middle of the space.
        lines = max(wrapped_lines(i, width - 0.5, t.body_font, 18) for i in items)
        h = min(room, max(2.4, 1.45 + lines * 1.18 * 18 / 72 + 0.45))
        y += (room - h) * 0.4
        for n, item in enumerate(items):
            x = x0 + n * (width + gap)
            self.rect(slide, (x, y, width, h), t.light, kind=MSO_SHAPE.ROUNDED_RECTANGLE)
            self.rect(slide, (x + 0.3, y + 0.3, 0.7, 0.07), t.accent)
            self.text(
                slide,
                (x + 0.25, y + 0.45, width - 0.5, 0.9),
                [f"{n + 1:02d}"],
                size=34,
                color=t.primary,
                font=t.heading_font,
            )
            self.text(
                slide,
                (x + 0.25, y + 1.45, width - 0.5, h - 1.7),
                [item],
                size=20,
                smallest=12,
                what="card",
            )

    def two_column(self, slide: Any, spec: Slide) -> None:
        t = self.theme
        columns = spec.columns[:2]
        if len(columns) < 2:
            half = -(-len(spec.bullets) // 2)
            from offline_analyzer.authoring.spec import Column

            columns = [Column(bullets=spec.bullets[:half]), Column(bullets=spec.bullets[half:])]
        bottom = BOTTOM - (1.05 if spec.note else 0)
        gap = 0.5
        width = (INNER - gap) / 2
        for n, column in enumerate(columns):
            x = LEFT + n * (width + gap)
            top = TOP
            if column.heading:
                self.text(
                    slide,
                    (x, TOP, width, 0.6),
                    [column.heading],
                    size=22,
                    smallest=14,
                    color=t.primary,
                    font=t.heading_font,
                    what="column heading",
                )
                self.rect(slide, (x + 0.06, TOP + 0.66, width - 0.12, 0.03), t.grid)
                top = TOP + 0.85
            self.text(
                slide,
                (x, top, width, bottom - top),
                column.bullets,
                size=20,
                smallest=12,
                bullets=True,
                what="column",
            )
        if spec.note:
            self.note_box(slide, (LEFT, BOTTOM - 0.85, INNER, 0.85), spec.note)

    def chart(self, slide: Any, spec: Slide) -> None:
        t = self.theme
        assert spec.chart is not None
        self.report.charts += 1
        many = len(spec.chart.categories) > 6
        side = bool(spec.bullets or spec.note)
        width = 7.9 if side else INNER
        chart_x = WIDTH - RIGHT - width if (side and self.rtl) else LEFT
        add_chart(
            slide.shapes,
            spec.chart,
            t,
            (Inches(chart_x), Inches(TOP), Inches(width), Inches(BOTTOM - TOP)),
            font_pt=12 if many else 14,
        )
        if not side:
            return
        panel_x = LEFT if self.rtl else LEFT + width + 0.35
        panel_w = INNER - width - 0.35
        # A takeaway alone sits level with the middle of the chart, not over empty space.
        y = TOP + 0.1 if spec.bullets else TOP + (BOTTOM - TOP - 1.9) / 2
        if spec.note:
            self.rect(slide, (panel_x, y, panel_w, 1.9), t.light, kind=MSO_SHAPE.ROUNDED_RECTANGLE)
            self.rect(slide, (panel_x + 0.3, y + 0.3, 0.6, 0.06), t.accent)
            self.text(
                slide,
                (panel_x + 0.25, y + 0.45, panel_w - 0.5, 1.35),
                [spec.note],
                size=20,
                smallest=12,
                color=t.primary,
                font=t.heading_font,
                what="takeaway",
            )
            y += 2.2
        if spec.bullets:
            self.text(
                slide,
                (panel_x, y, panel_w, BOTTOM - y),
                spec.bullets,
                size=16,
                smallest=11,
                bullets=True,
                what="chart points",
            )

    def kpis(self, slide: Any, spec: Slide) -> None:
        items = spec.kpis
        per_row = len(items) if len(items) <= 4 else 3
        rows = -(-len(items) // per_row)
        gap = 0.3
        bottom = BOTTOM - (1.05 if spec.note else 0)
        height = min(2.7, (bottom - TOP - 0.2 - gap * (rows - 1)) / rows)
        width = (INNER - gap * (per_row - 1)) / per_row
        top = TOP + 0.1 + ((bottom - TOP - 0.2) - (rows * height + (rows - 1) * gap)) / 2
        for n, kpi in enumerate(items):
            row, col = divmod(n, per_row)
            x = LEFT + col * (width + gap)
            y = top + row * (height + gap)
            self.kpi_card(slide, kpi, (x, y, width, height))
        if spec.note:
            self.note_box(slide, (LEFT, BOTTOM - 0.85, INNER, 0.85), spec.note)

    def kpi_card(self, slide: Any, kpi: Kpi, box: tuple[float, float, float, float]) -> None:
        t = self.theme
        x, y, w, h = box
        self.rect(slide, box, t.light, kind=MSO_SHAPE.ROUNDED_RECTANGLE)
        bar_x = x + w - 0.09 if self.rtl else x
        self.rect(slide, (bar_x, y + 0.25, 0.09, h - 0.5), t.primary)
        self.text(
            slide,
            (x + 0.3, y + 0.15, w - 0.5, h * 0.45),
            [kpi.value],
            size=44,
            smallest=20,
            color=t.primary,
            font=t.heading_font,
            anchor="bottom",
            what="kpi value",
        )
        self.text(
            slide,
            (x + 0.3, y + h * 0.47, w - 0.5, h * 0.3),
            [kpi.label],
            size=16,
            smallest=10,
            color=t.dark,
            what="kpi label",
        )
        if kpi.change:
            way, amount = kpi.trend()
            arrow = {"down": "▼ ", "up": "▲ "}.get(way, "")
            self.text(
                slide,
                (x + 0.3, y + h * 0.75, w - 0.5, h * 0.22),
                [f"{arrow}{amount}"],
                size=13,
                smallest=9,
                color={"down": t.bad, "up": t.good}.get(way, t.muted),
                bold=bool(way),
                what="kpi change",
            )

    def table(self, slide: Any, spec: Slide) -> None:
        assert spec.table is not None
        self.report.tables += 1
        bottom = BOTTOM - (1.05 if spec.note else 0)
        draw_table(self, slide, spec.table, (LEFT, TOP, INNER, bottom - TOP))
        if spec.note:
            self.note_box(slide, (LEFT, BOTTOM - 0.85, INNER, 0.85), spec.note)

    def timeline(self, slide: Any, spec: Slide) -> None:
        t = self.theme
        events = spec.events
        n = len(events)
        width = INNER / n
        bottom = BOTTOM - (1.05 if spec.note else 0)
        line_y = TOP + (bottom - TOP) * 0.38
        self.rect(slide, (LEFT + 0.2, line_y - 0.025, INNER - 0.4, 0.05), t.primary)
        order = list(range(n))[::-1] if self.rtl else list(range(n))
        for slot, index in enumerate(order):
            event = events[index]
            cx = LEFT + width * slot + width / 2
            self.rect(
                slide,
                (cx - 0.17, line_y - 0.17, 0.34, 0.34),
                t.accent,
                kind=MSO_SHAPE.OVAL,
                line="FFFFFF",
            )
            self.text(
                slide,
                (cx - width / 2 + 0.05, line_y - 1.45, width - 0.1, 1.15),
                [event.date],
                size=20,
                smallest=10,
                color=t.secondary,
                font=t.heading_font,
                align="center",
                anchor="bottom",
                what="timeline date",
            )
            self.text(
                slide,
                (cx - width / 2 + 0.05, line_y + 0.35, width - 0.1, 0.85),
                [event.title],
                size=19,
                smallest=10,
                color=t.dark,
                font=t.heading_font,
                align="center",
                what="timeline title",
            )
            if event.text:
                self.text(
                    slide,
                    (cx - width / 2 + 0.05, line_y + 1.25, width - 0.1, bottom - line_y - 1.25),
                    [event.text],
                    size=16,
                    smallest=9,
                    color=t.muted,
                    align="center",
                    what="timeline text",
                )
        if spec.note:
            self.note_box(slide, (LEFT, BOTTOM - 0.85, INNER, 0.85), spec.note)

    def process(self, slide: Any, spec: Slide) -> None:
        t = self.theme
        steps = spec.steps
        n = len(steps)
        overlap = 0.18
        width = (INNER + overlap * (n - 1)) / n
        y, h = TOP + 0.15, 1.15
        order = list(range(n))[::-1] if self.rtl else list(range(n))
        # The cards under the steps are as tall as their longest text at 15 pt, not as tall
        # as the slide: three short lines in a box down to the footer read as empty.
        room = BOTTOM - y - h - 0.25 - (1.05 if spec.note else 0)
        text_w = width - overlap - 0.35
        lines = max(
            (wrapped_lines(s.text, text_w, t.body_font, 15) for s in steps if s.text), default=0
        )
        card_h = min(room, max(1.4, lines * 1.18 * 15 / 72 + 0.6))
        # The steps and their cards sit a little above the middle of the space they have.
        y += max(0.0, room - card_h) * 0.4
        for slot, index in enumerate(order):
            step = steps[index]
            x = LEFT + slot * (width - overlap)
            kind = MSO_SHAPE.PENTAGON if slot == 0 else MSO_SHAPE.CHEVRON
            fill = t.primary if index % 2 == 0 else t.secondary
            shape = self.rect(slide, (x, y, width, h), fill, kind=kind)
            self.text(
                slide,
                (x + 0.35, y, width - 0.7, h),
                [f"{index + 1}. {step.title}"],
                size=17,
                smallest=10,
                color=on(fill),
                font=t.heading_font,
                align="center",
                anchor="middle",
                shape=shape,
                what="process step",
            )
            if step.text:
                card_x = x + (0.0 if slot == 0 else overlap)
                card_w = width - overlap - (0.0 if slot == 0 else 0.05)
                self.rect(
                    slide,
                    (card_x, y + h + 0.25, card_w, card_h),
                    t.light,
                    kind=MSO_SHAPE.ROUNDED_RECTANGLE,
                )
                self.text(
                    slide,
                    (card_x + 0.15, y + h + 0.45, card_w - 0.3, card_h - 0.4),
                    [step.text],
                    size=18,
                    smallest=9,
                    color=t.dark,
                    align="center",
                    what="process text",
                )
        if spec.note:
            self.note_box(slide, (LEFT, BOTTOM - 0.85, INNER, 0.85), spec.note)

    def comparison(self, slide: Any, spec: Slide) -> None:
        t = self.theme
        columns = spec.columns[:3]
        n = len(columns)
        gap = 0.35
        width = (INNER - gap * (n - 1)) / n
        bottom = BOTTOM - (1.05 if spec.note else 0)

        # Cards as tall as their longest list at 16 pt, a little above the middle of the
        # space: three bullets in a card down to the footer read as empty.
        def needed(points: list[str]) -> float:
            lines = sum(wrapped_lines(b, width - 0.65, t.body_font, 16) for b in points)
            return (lines + 0.35 * max(len(points) - 1, 0)) * 1.18 * 16 / 72 + 0.45

        body = min(bottom - TOP - 1.05, max([1.6] + [needed(c.bullets) for c in columns]))
        top = TOP + max(0.0, bottom - TOP - 1.05 - body) * 0.4
        for slot, column in enumerate(columns):
            x = LEFT + slot * (width + gap)
            chosen = spec.recommended == slot
            head_fill = t.accent if chosen else t.primary
            head_text = on(head_fill)
            self.rect(slide, (x, top, width, 1.05 + body), t.light)
            self.rect(slide, (x, top, width, 0.85), head_fill)
            self.text(
                slide,
                (x + 0.2, top, width - 0.4, 0.85),
                [column.heading + ("  ★" if chosen else "")],
                size=20,
                smallest=12,
                color=head_text,
                font=t.heading_font,
                anchor="middle",
                what="comparison heading",
            )
            self.text(
                slide,
                (x + 0.2, top + 1.05, width - 0.4, body - 0.15),
                column.bullets,
                size=20,
                smallest=10,
                bullets=True,
                what="comparison points",
            )
        if spec.note:
            self.note_box(slide, (LEFT, BOTTOM - 0.85, INNER, 0.85), spec.note)


def draw_table(
    deck: _Deck, slide: Any, table: Table, box: tuple[float, float, float, float]
) -> None:
    t = deck.theme
    x, y, w, h = box
    columns = table.columns or [""] * max((len(r) for r in table.rows), default=1)
    count = len(columns)
    rows = [list(r[:count]) + [""] * (count - len(r)) for r in table.rows]
    total_rows = len(rows) + 1
    size = 16 if total_rows <= 7 else 14 if total_rows <= 10 else 12 if total_rows <= 14 else 10
    row_h = min(0.62, h / total_rows)
    lengths = [max([len(columns[c])] + [len(r[c]) for r in rows]) + 4 for c in range(count)]
    shape = slide.shapes.add_table(
        total_rows, count, Inches(x), Inches(y), Inches(w), Inches(row_h * total_rows)
    )
    grid = shape.table
    grid.first_row = True
    grid.horz_banding = False
    whole = sum(lengths)
    for c in range(count):
        grid.columns[c].width = Emu(int(Inches(w) * lengths[c] / whole))
    for r in range(total_rows):
        grid.rows[r].height = Inches(row_h)
    numeric = [
        all(_NUMERIC.match(row[c].strip() or "0") for row in rows) and any(row[c] for row in rows)
        for c in range(count)
    ]
    for r in range(total_rows):
        values = columns if r == 0 else rows[r - 1]
        last = table.total_row and r == total_rows - 1
        for c in range(count):
            cell = grid.cell(r, c)
            cell.fill.solid()
            if r == 0:
                cell.fill.fore_color.rgb = rgb(t.primary)
            elif last:
                cell.fill.fore_color.rgb = rgb(t.grid)
            else:
                cell.fill.fore_color.rgb = rgb(t.light if r % 2 == 0 else "FFFFFF")
            cell.margin_left = cell.margin_right = Inches(0.1)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            frame = cell.text_frame
            frame.word_wrap = True
            paragraph = frame.paragraphs[0]
            paragraph.text = ""
            right = numeric[c] and r > 0
            if deck.rtl:
                paragraph.alignment = PP_ALIGN.LEFT if right else PP_ALIGN.RIGHT
                paragraph._p.get_or_add_pPr().set("rtl", "1")
            else:
                paragraph.alignment = PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT
            _runs(
                paragraph,
                str(values[c]),
                size=size,
                font=t.heading_font if r == 0 else t.body_font,
                color="FFFFFF" if r == 0 else t.dark,
                bold=last,
                italic=False,
            )


# --- text helpers -----------------------------------------------------------------------


def _plain(text: str) -> str:
    return text.replace("**", "")


def _runs(
    paragraph: Any, text: str, *, size: float, font: str, color: str, bold: bool, italic: bool
) -> None:
    """The text as runs: **bold** stretches bold."""
    parts = text.split("**")
    for n, part in enumerate(parts):
        if not part:
            continue
        run = paragraph.add_run()
        run.text = part
        run.font.size = Pt(size)
        run.font.name = font
        run.font.bold = bold or n % 2 == 1
        run.font.italic = italic
        run.font.color.rgb = rgb(color)
        r_pr = run._r.get_or_add_rPr()
        for script in ("a:latin", "a:cs"):
            tag = r_pr.find(qn(script))
            if tag is None:
                tag = etree.SubElement(r_pr, qn(script))
            tag.set("typeface", font)


def _bullet(p_pr: Any, indent: float, color: str) -> None:
    p_pr.set("marL", str(int(Inches(indent))))
    p_pr.set("indent", str(-int(Inches(indent))))
    for tag in ("a:buClr", "a:buSzPct", "a:buFont", "a:buChar", "a:buNone", "a:buAutoNum"):
        for old in p_pr.findall(qn(tag)):
            p_pr.remove(old)
    anchor = p_pr.find(qn("a:defRPr"))
    elements = []
    clr = etree.Element(qn("a:buClr"))
    etree.SubElement(clr, qn("a:srgbClr")).set("val", color)
    elements.append(clr)
    size = etree.Element(qn("a:buSzPct"))
    size.set("val", "110000")
    elements.append(size)
    font = etree.Element(qn("a:buFont"))
    font.set("typeface", "Arial")
    elements.append(font)
    char = etree.Element(qn("a:buChar"))
    char.set("char", "▪")
    elements.append(char)
    for element in elements:
        if anchor is not None:
            anchor.addprevious(element)
        else:
            p_pr.append(element)


def render_deck(spec: DocumentSpec, out: Path) -> DeckReport:
    deck = _Deck(spec)
    deck.draw()
    out.parent.mkdir(parents=True, exist_ok=True)
    deck.prs.save(str(out))
    return deck.report
