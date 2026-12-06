"""A document written from a brief by the local model: a deck, a Word report, a PDF.

The model does what only it can -- reads the notes, picks a structure and the layout of
each slide or block, writes the words, turns series of numbers into charts -- and
returns a spec (authoring/spec.py) under a JSON schema. Everything else is code: the
format and language come from the request, what is missing or malformed is repaired,
and the design engine draws it (authoring/render.py), so a document from an 8B model
gets the same typography, colours, native charts and fitted text as a hand-made one.

Numbers are the risk: a model asked for a "professional" deck likes to add figures.
`invented` lists the numbers in a spec that are nowhere in the brief, so the caller can
see them (and the evaluation counts them).
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from offline_analyzer.authoring.spec import (
    Block,
    Chart,
    DocumentSpec,
    Format,
    Kpi,
    Series,
    Slide,
    Table,
    problems,
    repaired,
)
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.prompts.loader import render as render_prompt
from offline_analyzer.services.skills import Skill, Skills

if TYPE_CHECKING:  # the renderer needs python-docx; the CLI's --help must not
    from offline_analyzer.authoring.render import Rendered

logger = logging.getLogger(__name__)

_ARABIC = re.compile(r"[؀-ۿ]")
_DECK = re.compile(
    r"\b(deck|slides?|presentation|power\s?point|pptx|pitch|keynote)\b"
    r"|عرض تقديمي|شرائح"
    r"|باور\s?بوينت|بوربوينت",
    re.IGNORECASE,
)
_PDF = re.compile(r"\bpdf\b|بي دي اف", re.IGNORECASE)
_SLIDE_COUNT = re.compile(r"(\d{1,2})\s*-?\s*(?:slides?|شريحة|شرائح)", re.IGNORECASE)
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")

KINDS_DECK = ["deck"]
KINDS_DOC = [
    "report",
    "proposal",
    "policy",
    "memo",
    "letter",
    "minutes",
    "contract",
    "invoice",
    "one_pager",
    "brochure",
]
THEMES = ["ocean", "forest", "sunset", "graphite", "royal", "teal", "berry", "sand"]
SLIDE_LAYOUTS = [
    "agenda",
    "section",
    "bullets",
    "two_column",
    "chart",
    "kpis",
    "table",
    "timeline",
    "process",
    "comparison",
    "quote",
    "closing",
]
BLOCK_TYPES = [
    "heading",
    "paragraph",
    "bullets",
    "callout",
    "kpis",
    "chart",
    "table",
    "quote",
    "timeline",
    "key_values",
    "columns",
    "signatures",
    "page_break",
]

_DECK_LAYOUTS = """\
Return "slides": a list. The cover slide is drawn from the top-level title and
subtitle: do not add one. Each slide has a "layout" and only the fields it uses:
- agenda: title, bullets (the sections, 3-7)
- section: title, subtitle (a divider: only in decks of 14 or more slides, each before 3+ slides)
- bullets: title, bullets (2-6), note
- two_column: title, columns: 2 x {heading, bullets}, note
- chart: title, chart, note (the takeaway), bullets (0-3 short points beside it)
- kpis: title, kpis: 2-6 x {value, label, change ("+12% vs 2025")}, note
- table: title, table {columns, rows, total_row}, note
- timeline: title, events: 3-6 x {date, title, text}
- process: title, steps: 3-5 x {title, text}, note
- comparison: title, columns: 2-3 x {heading, bullets}, recommended (the heading of
  the option recommended, word for word), note
- quote: quote, attribution
- closing: title, bullets (the asks or next steps), subtitle (contact)
Use at least 5 different layouts; never two plain bullets slides in a row."""

_DOC_LAYOUTS = """\
Return "blocks": a list, in reading order. Each block has a "type" and only the
fields it uses:
- heading: text, level (1-3) -- do not number headings yourself
- paragraph: text (**bold** allowed)
- bullets: items, ordered
- callout: title (what the box holds: "What we ask", "Decision for the Fund", "Lesson
  from phase 1"; each callout its own title, never "Key insight" again and again), text
  (always: the decision, risk or ask itself, in one or two sentences), tone
  (info|success|warning|danger)
- kpis: kpis: 2-4 x {value, label, change}
- chart: chart, caption
- table: table {columns, rows, total_row}, caption
- quote: text, attribution
- timeline: events: {date, title, text}, title
- key_values: pairs: [{label, value}], title -- parties, invoice details, attendees
- columns: columns: 2-3 x {heading, bullets} -- side-by-side lists
- signatures: pairs: [{label: role, value: name}], title
- page_break
A report, proposal or policy gets a cover page from the top-level fields; a memo or
letter gets its header from title, author, recipient and date. Keep to the length
given below: say more in fewer blocks rather than adding blocks."""

#: A few slides of a good answer, for the shape and the tone (not the content). About
#: organisations that are in no test brief, so nothing of them can leak into a document.
_DECK_EXAMPLE = """{"kind": "deck", "theme": "teal", "organization": "Bluewave Swim School",
 "author": "Nour Saleh, Director", "date": "May 2025", "recipient": "Owners",
 "title": "A second pool would end the 300-child waiting list",
 "subtitle": "Growth plan for the owners' meeting",
 "slides": [
  {"layout": "kpis", "title": "Enrolment is up 35% and every class is full",
   "kpis": [{"value": "1,240", "label": "Children enrolled", "change": "+35% vs 2024"},
            {"value": "300", "label": "On the waiting list", "change": "+120"}],
   "note": "We turn away more children than one pool can teach."},
  {"layout": "chart", "title": "Weekend classes fill first: 98% full",
   "chart": {"type": "bar", "categories": ["Saturday", "Sunday", "Weekdays"],
             "series": [{"name": "Occupancy", "values": [98, 95, 71]}], "unit": "%"},
   "note": "Weekday afternoons are the only room left."},
  {"layout": "closing", "title": "Decision requested",
   "bullets": ["Approve the second-pool study", "Open two weekday evening slots"]}]}"""

_DOC_EXAMPLE = """{"kind": "report", "theme": "sand", "organization": "Maple Street Library",
 "author": "Joe Karam, Head Librarian", "date": "10 January 2025",
 "recipient": "Library trustees",
 "title": "Annual Report 2024", "subtitle": "Visits, loans and the reading programme",
 "blocks": [
  {"type": "heading", "text": "Executive summary", "level": 1},
  {"type": "paragraph",
   "text": "Visits rose to **48,200**, up 12%, driven by the children's programme."},
  {"type": "kpis", "kpis": [{"value": "48,200", "label": "Visits", "change": "+12%"},
                            {"value": "61,000", "label": "Loans", "change": "+8%"}]},
  {"type": "callout", "title": "Decision for the trustees", "tone": "info",
   "text": "Extend Saturday opening to 6 pm."},
  {"type": "heading", "text": "Children's books are half of all loans", "level": 1},
  {"type": "chart", "caption": "Loans by section, 2024",
   "chart": {"type": "doughnut", "categories": ["Children", "Fiction", "Other"],
             "series": [{"name": "Loans", "values": [30500, 18300, 12200]}]}}]}"""


@dataclass
class Made:
    spec: DocumentSpec
    #: The model's reply as it came.
    raw: str = ""
    seconds: float = 0.0
    attempts: int = 1
    #: What was still wrong after repair.
    problems: list[str] = field(default_factory=list)
    #: Numbers in the document that are nowhere in the brief.
    invented: list[str] = field(default_factory=list)
    #: The skill it was written with; "" when the request named no kind.
    skill: str = ""


class DocumentMaker:
    def __init__(
        self,
        model: LanguageModel,
        *,
        max_tokens: int = 8192,
        think: bool = False,
        temperature: float = 0.3,
        polish: bool = True,
        skills: Skills | None = None,
    ) -> None:
        """`skills`: the kinds of document it knows (services/skills.py); the app's own
        when not given."""
        self._model = model
        self.skills = skills if skills is not None else Skills.builtin()
        self._polish = polish
        self._max_tokens = max_tokens
        self._think = think
        self._temperature = temperature

    def skill_for(
        self, brief: str, *, format: Format | None = None, skill: str | None = None
    ) -> tuple[Skill | None, Format, bool]:
        """The skill `brief` is written with, its format, and whether it is a deck:
        `skill` when there is one of that name and it fits the format (the chat card's
        choice), else the one the request names by its trigger words, else -- for a
        deck -- the deck skill; None for a document whose kind the request does not
        name (the model then says which it is)."""
        named = self.skills.get(skill)
        said = _said_format(brief)
        chosen: Format = format or said or _skill_format(named) or "docx"
        deck = chosen == "pptx" or (
            chosen == "pdf"
            and (bool(_DECK.search(_request(brief))) or (named is not None and named.deck))
        )
        used = (
            self.skills.fitting(skill, deck=deck)
            or self.skills.pick(brief, deck=deck)
            or (next(iter(self.skills.base(deck=True)), None) if deck else None)
        )
        if format is None and said is None and named is None and used is not None:
            chosen = _skill_format(used) or chosen
        return used, chosen, deck

    def make(self, brief: str, *, format: Format | None = None, skill: str | None = None) -> Made:
        """The spec for `brief`, repaired; raises ValueError when the model's reply
        cannot be read twice in a row. `skill` names the kind of document to write (the
        chat card's choice); otherwise the request's own words say it."""
        if not brief.strip():
            raise ValueError("Say what the document is about")
        used, chosen, deck = self.skill_for(brief, format=format, skill=skill)
        language = "ar" if is_arabic(brief) else "en"
        kind_title, kind_rules, example = self._kind_part(used, deck)
        prompt = render_prompt(
            "document_make",
            what=_what(chosen, deck, brief),
            language="Arabic" if language == "ar" else "English",
            layouts=_DECK_LAYOUTS if deck else _DOC_LAYOUTS,
            kind_title=kind_title,
            kind_rules=kind_rules,
            example=example,
            brief=brief.strip(),
        )
        started = time.monotonic()
        last = ""
        for attempt in (1, 2):
            last = self._model.chat(
                single_turn(prompt),
                json_schema=schema(deck=deck, kinds=[used.kind] if used is not None else None),
                max_tokens=self._max_tokens,
                temperature=self._temperature,
                think=self._think,
            )
            try:
                reply = json.loads(last)
            except ValueError:
                logger.info("Document reply was not JSON (attempt %d)", attempt)
                continue
            if not isinstance(reply, dict):
                continue
            reply.update(format=chosen, language=language)
            if used is not None:
                reply["kind"] = used.kind  # the kind the skill draws, whatever was said
            _recommended_by_heading(reply)
            _callouts_as_headings(reply)
            self._fill_callouts(reply, brief, language)
            if deck:
                reply["kind"], reply["blocks"] = "deck", []
            else:
                reply["slides"] = []
            try:
                drafted = DocumentSpec.model_validate(reply)
            except ValueError:  # JSON of the wrong shape: asked again, like no JSON
                logger.info("Document reply did not fit the spec (attempt %d)", attempt)
                continue
            spec = without_invented(repaired(drafted), brief)
            if deck:
                spec = self._with_gaps(self._with_charts(tidied(spec), brief), brief)
                spec = self._polished(without_repeats(spec), brief)
            else:
                # The engine paginates; the model's page breaks left near-empty pages.
                spec.blocks = [b for b in spec.blocks if b.type != "page_break"]
                if spec.kind in ("memo", "letter") and not spec.recipient.strip():
                    spec.recipient = recipient_from(brief)
                spec = with_totals(self._with_table(spec, brief, used), brief)
                spec = charted(self._with_gaps(self._with_charts(spec, brief), brief))
                spec = without_repeats(spec)
            _unlinked(spec)
            return Made(
                spec,
                last,
                time.monotonic() - started,
                attempt,
                problems(spec),
                invented_numbers(spec, brief),
                used.name if used is not None else "",
            )
        raise ValueError("The model's document could not be read; try again")

    def revise(self, spec: DocumentSpec, request: str) -> Made:
        """`spec` changed as `request` asks, by the model, everything else kept (Ali,
        2026-11-05: "i can modify with the model as much as i want while talking in the
        chatbot"). Its format, kind and language stay unless the request changes them;
        raises ValueError when the model's reply cannot be read twice in a row."""
        if not request.strip():
            raise ValueError("Say what to change")
        deck = bool(spec.slides)
        prompt = render_prompt(
            "document_revise",
            request=request.strip(),
            spec=spec.model_dump_json(exclude_defaults=True, indent=1),
        )
        started = time.monotonic()
        last = ""
        for attempt in (1, 2):
            last = self._model.chat(
                single_turn(prompt),
                json_schema=schema(deck=deck),
                max_tokens=self._max_tokens,
                temperature=self._temperature,
                think=self._think,
            )
            try:
                reply = json.loads(last)
            except ValueError:
                logger.info("Revised document was not JSON (attempt %d)", attempt)
                continue
            if not isinstance(reply, dict):
                continue
            reply.setdefault("format", spec.format)
            reply["format"] = spec.format
            if deck:
                reply["kind"], reply["blocks"] = "deck", []
            else:
                reply["slides"] = []
                reply["blocks"] = [
                    b
                    for b in reply.get("blocks") or []
                    if not (isinstance(b, dict) and b.get("type") == "page_break")
                ]
            try:
                revised = repaired(DocumentSpec.model_validate(reply))
            except ValueError:
                logger.info("Revised document did not fit the spec (attempt %d)", attempt)
                continue
            if not (revised.blocks or revised.slides):
                continue  # an empty document is no revision
            return Made(
                revised,
                last,
                time.monotonic() - started,
                attempt,
                problems(revised),
                [],
                spec.kind,
            )
        raise ValueError("The changed document could not be read; try again")

    def _kind_part(self, used: Skill | None, deck: bool) -> tuple[str, str, str]:
        """What the prompt says about the kind of document: the skill's rules and its
        example when there is one -- that kind alone, for a small model -- else the
        kinds there are, a line each, for the model to say which it is."""
        if used is not None:
            rules = used.rules + (f"\n- Length: {used.length}." if used.length else "")
            fallback = _DECK_EXAMPLE if deck else _DOC_EXAMPLE
            return f"This document: {used.title.lower()}", rules, used.example or fallback
        kinds = "\n".join(
            f"- {s.kind}{f' ({s.length})' if s.length else ''}: {s.description}"
            for s in self.skills.base(deck=False)
        )
        rules = 'Set "kind" to the one it is:\n' + kinds
        report = self.skills.get("report")
        if report is not None:
            rules += "\n\nWhen in doubt, it is a report:\n" + report.rules
        return "The kind of document", rules, _DOC_EXAMPLE

    def _polished(self, spec: DocumentSpec, brief: str) -> DocumentSpec:
        """The deck read once more as an editor would: each title rewritten to state
        the slide's point, a takeaway added where a chart, table or set of cards has
        none. A title or takeaway that brings in a number the brief does not have is
        not taken."""
        if not self._polish or not spec.slides:
            return spec
        lines = [f"{n}. [{s.layout}] {s.title} :: {_gist(s)}" for n, s in enumerate(spec.slides)]
        prompt = render_prompt(
            "document_polish", slides="\n".join(lines), language=_language_name(spec)
        )
        try:
            raw = self._model.chat(
                single_turn(prompt),
                json_schema=_POLISH_SCHEMA,
                max_tokens=2048,
                temperature=0.2,
                think=False,
            )
            reply = json.loads(raw)
        except Exception:  # the pass improves a deck; without it the deck still stands
            logger.info("The editor's pass did not run", exc_info=True)
            return spec
        polished = spec.model_copy(deep=True)
        given = _given(brief) | _derived(brief)
        titles = [x.title.strip().lower() for x in spec.slides]
        for item in reply.get("slides", []) if isinstance(reply, dict) else []:
            if not isinstance(item, dict):
                continue
            n = _slide_meant(item, titles)
            if n is None:
                continue
            slide = polished.slides[n]
            own = _numbers_in(_gist(spec.slides[n]) + " " + spec.slides[n].title)
            title = str(item.get("title", "")).strip()
            if (
                title
                and slide.layout not in ("agenda", "section", "closing", "quote")
                and len(title) <= 90
                and _fits_slide(title, own, given)
            ):
                slide.title = title
            note = str(item.get("note", "")).strip()
            if (
                note
                and not slide.note
                and slide.layout in ("chart", "kpis", "table", "bullets", "two_column")
                and len(note) <= 140
                and _fits_slide(note, own, given)
                and not _restates(note, _gist(slide))
            ):
                slide.note = note
        return polished

    def _fill_callouts(self, reply: dict[str, Any], brief: str, language: str) -> None:
        """Callouts the model named and left empty ("Decision for shareholders", "Risk:
        Dora full") get their text from one short call: what the decision, risk or ask
        is, from the request. Left as they are when that call fails."""
        empty = [
            b
            for b in reply.get("blocks") or []
            if isinstance(b, dict)
            and b.get("type") == "callout"
            and not str(b.get("text") or "").strip()
            and not b.get("items")
            and str(b.get("title") or "").strip()
        ]
        if not empty or not self._polish:
            return
        titles = "\n".join(f"{n}. {b['title']}" for n, b in enumerate(empty))
        prompt = render_prompt(
            "document_callouts",
            titles=titles,
            brief=brief.strip(),
            language="Arabic" if language == "ar" else "English",
        )
        try:
            raw = self._model.chat(
                single_turn(prompt),
                json_schema=_CALLOUTS_SCHEMA,
                max_tokens=1024,
                temperature=0.2,
                think=False,
            )
            answer = json.loads(raw)
        except Exception:  # the boxes keep their titles; the repair shows them
            logger.info("The callouts pass did not run", exc_info=True)
            return
        given = _given(brief) | _derived(brief)
        for item in answer.get("callouts", []) if isinstance(answer, dict) else []:
            if not isinstance(item, dict) or not isinstance(item.get("n"), int):
                continue
            n, text = item["n"], str(item.get("text", "")).strip()
            if (
                0 <= n < len(empty)
                and text
                and _numbers_in(text) - _small(text) <= given
                and not _ABOUT_ITSELF.search(text)
            ):
                empty[n]["text"] = text

    def _with_gaps(self, spec: DocumentSpec, brief: str) -> DocumentSpec:
        """What the notes say that the document left out, put back: the figures and
        names of the brief missing from the spec are listed with the lines they came
        from, and the model says where each one that matters goes, in a sentence or a
        bullet. A 14B model writing a whole document in one reply drops details (a
        funder's name, a per-school cost); this asks about exactly those."""
        if not self._polish:
            return spec
        lines = missing_lines(spec, brief)
        if len(lines) < GAP_MIN:
            return spec
        if spec.slides:
            places = [f"slide {n}: {s.title}" for n, s in enumerate(spec.slides)]
        else:
            places = [b.text for b in spec.blocks if b.type == "heading" and b.text.strip()]
        prompt = render_prompt(
            "document_gaps",
            language=_language_name(spec),
            places="\n".join(f"- {x}" for x in places) or "- (one section)",
            missing="\n".join(f"- {x}" for x in lines[:24]),
        )
        try:
            raw = self._model.chat(
                single_turn(prompt),
                json_schema=_GAPS_SCHEMA,
                max_tokens=2048,
                temperature=0.2,
                think=False,
            )
            reply = json.loads(raw)
        except Exception:  # the document stands without them
            logger.info("The gaps pass did not run", exc_info=True)
            return spec
        given = _given(brief) | _derived(brief)
        made = spec.model_copy(deep=True)
        room = GAPS_SHORT if spec.kind in SHORT_KINDS else GAPS_LONG
        sections: dict[str, list[str]] = {}
        for item in reply.get("additions", [])[:room] if isinstance(reply, dict) else []:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text", "")).strip()
            where = str(item.get("where", "")).strip()
            if not text or len(text) > 220 or not _numbers_in(text) <= given | _small(text):
                continue
            if made.slides:
                _add_to_slide(made, where, text)
            elif _prose(text):
                sections.setdefault(where, []).append(text if text[-1] in ".!?" else text + ".")
        # The sentences for one section make one paragraph, not a stack of one-liners.
        for where, texts in sections.items():
            _place(made, Block(type="paragraph", text=" ".join(texts)), where)
        return made

    def _with_table(
        self, spec: DocumentSpec, brief: str, used: Skill | None = None
    ) -> DocumentSpec:
        """The table a kind of document cannot do without -- an invoice's line items,
        the actions agreed in minutes, a contract's fees -- asked for on its own when
        the model left it out: qwen3:14b wrote an invoice with every detail but its
        lines -- and any table the request asks for in so many words (an Arabic brochure
        asked for "a table of the hubs and their opening dates" came without one). Taken
        only when most of its numbers are in the brief."""
        # The skill's table; the model having said the kind, that kind's.
        base = used if used is not None else self.skills.get(spec.kind)
        need = (base.table if base is not None else "") or None
        asked = _ASKS_TABLE.search(re.split(_NOTES, brief, maxsplit=1)[0])
        if need is None and asked is not None:
            need = f'what the request asks for: "{asked.group(0).strip()}"'
        if need is None or not self._polish or any(b.type == "table" for b in spec.blocks):
            return spec
        prompt = render_prompt(
            "document_table",
            kind=spec.kind,
            what=need,
            brief=brief.strip(),
            language=_language_name(spec),
        )
        try:
            raw = self._model.chat(
                single_turn(prompt),
                json_schema=_TABLE_SCHEMA,
                max_tokens=2048,
                temperature=0.1,
                think=False,
            )
            reply = json.loads(raw)
            table = Table.model_validate(reply.get("table") or {})
        except Exception:  # the document stands without it; the checks will say so
            logger.info("The %s table could not be added", spec.kind, exc_info=True)
            return spec
        if len(table.rows) < 1 or len(table.columns) < 2:
            return spec
        numbers = {_normal(x) for row in table.rows for cell in row for x in _NUMBER.findall(cell)}
        if numbers and len(numbers - _given(brief) - _small(" ".join(numbers))) > len(numbers) / 5:
            return spec
        made = spec.model_copy(deep=True)
        block = Block(type="table", table=table, caption=str(reply.get("caption", "")).strip())
        anchor = next(
            (n + 1 for n, b in enumerate(made.blocks) if b.type == "key_values"),
            None,
        )
        if spec.kind == "contract":
            anchor = next(
                (
                    n + 2
                    for n, b in enumerate(made.blocks)
                    if b.type == "heading" and _FEES.search(b.text)
                ),
                anchor,
            )
        if spec.kind not in ("invoice", "minutes", "contract"):  # under its section
            _place(made, block, _closest_heading(made, block.caption))
            return made
        if anchor is None or spec.kind == "minutes":
            anchor = next(
                (n for n, b in enumerate(made.blocks) if b.type == "signatures"),
                len(made.blocks),
            )
        made.blocks.insert(min(anchor, len(made.blocks)), block)
        return made

    def _with_charts(self, spec: DocumentSpec, brief: str) -> DocumentSpec:
        """A report, proposal or one-pager with fewer than MIN_CHARTS charts gets the
        charts its notes call for, from a second, short call: the series in the brief,
        each placed under the section it belongs to. A chart with a value the brief
        does not have is not taken."""
        deck = bool(spec.slides)
        if not self._polish or not (deck or spec.kind in CHARTED_KINDS):
            return spec
        # A one-page document has room for one chart (as the doc lab's references do).
        short = not deck and spec.kind in SHORT_KINDS
        if len(spec.charts()) >= (MIN_DECK_CHARTS if deck else 1 if short else MIN_CHARTS):
            return spec
        if deck:
            headings = [f"slide {n}: {s.title}" for n, s in enumerate(spec.slides)]
        else:
            headings = [b.text for b in spec.blocks if b.type == "heading" and b.text.strip()]
        if not headings:
            return spec
        prompt = render_prompt(
            "document_charts",
            language=_language_name(spec),
            headings="\n".join(f"- {h}" for h in headings),
            have=str(len(spec.charts())),
            brief=brief.strip(),
        )
        try:
            raw = self._model.chat(
                single_turn(prompt),
                json_schema=_CHARTS_SCHEMA,
                max_tokens=2048,
                temperature=0.2,
                think=False,
            )
            reply = json.loads(raw)
        except Exception:  # charts improve a report; without them it still stands
            logger.info("The charts pass did not run", exc_info=True)
            return spec
        given = _given(brief)
        made = spec.model_copy(deep=True)
        have = {_chart_key(c) for c in made.charts()}
        added = 0
        most = 1 if short else MIN_CHARTS + 1
        for item in reply.get("charts", []) if isinstance(reply, dict) else []:
            if added >= 2 or len(have) >= most or not isinstance(item, dict):
                break
            try:
                chart = Chart.model_validate(item.get("chart") or {})
            except ValueError:
                continue
            values = {_normal(f"{v:.6f}") for s in chart.series for v in s.values}
            if (
                len(chart.categories) < 2
                or not chart.series
                or any(len(x.values) != len(chart.categories) for x in chart.series)
                or not values <= given
                or _chart_key(chart) in have
            ):
                continue
            have.add(_chart_key(chart))
            added += 1
            caption = str(item.get("caption", "")).strip() or chart.title
            if deck:
                _insert_slide(
                    made,
                    Slide(
                        layout="chart", title=caption, chart=chart.model_copy(update={"title": ""})
                    ),
                    str(item.get("after", "")),
                )
                continue
            block = Block(
                type="chart", chart=chart.model_copy(update={"title": ""}), caption=caption
            )
            _place(made, block, str(item.get("after", "")))
        return made

    def write(
        self, brief: str, out: Path, *, format: Format | None = None
    ) -> tuple[Made, Rendered]:
        made = self.make(brief, format=format)
        from offline_analyzer.authoring.render import render

        return made, render(made.spec, out)


#: A deck with fewer charts than this is asked for the charts its notes call for.
MIN_DECK_CHARTS = 3
#: Slides a section divider needs behind it to be kept.
SECTION_MIN = 3
#: A document with data and fewer charts than this gets charts drawn from its tables.
MIN_CHARTS = 2
#: The kinds of document a chart belongs in; an invoice's line items or a contract's
#: fee schedule are tables, not figures.
CHARTED_KINDS = ("report", "proposal", "policy", "one_pager", "brochure", "memo")
_PERIOD = re.compile(
    r"^(19|20)\d\d$|^q[1-4]\b|\bq[1-4]$|^h[12]\b|^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|"
    r"nov|dec)[a-z]*\.?( \d{2,4})?$|^week|^month|^year",
    re.IGNORECASE,
)


def charted(spec: DocumentSpec) -> DocumentSpec:
    """A report whose model wrote its numbers only as tables gets a chart under each
    table that holds a series worth drawing, until it has MIN_CHARTS: the local
    models write tables readily and charts rarely, and a designer would pair them."""
    if spec.kind not in CHARTED_KINDS or len(spec.charts()) >= MIN_CHARTS:
        return spec
    made = spec.model_copy(deep=True)
    blocks: list[Block] = []
    have = {_chart_key(c) for c in made.charts()}
    for block in made.blocks:
        blocks.append(block)
        if block.type != "table" or block.table is None:
            continue
        if len(have) >= MIN_CHARTS:
            continue
        chart = chart_from_table(block.table, block.caption or block.title)
        if chart is not None and _chart_key(chart) not in have:
            have.add(_chart_key(chart))
            blocks.append(Block(type="chart", chart=chart, caption=chart.title))
    made.blocks = blocks
    return made


def chart_from_table(table: Table, caption: str = "") -> Chart | None:
    """The table's first column as categories and its first numeric column (or the
    numeric columns sharing its unit) as the series; None when there is no series of
    three or more numbers to draw."""
    rows = [r for r in table.rows if r and not _is_total(r[0])]
    if len(rows) < 3 or len(table.columns) < 2:
        return None
    numeric = [
        c
        for c in range(1, len(table.columns))
        if all(_cell_number(r[c] if c < len(r) else "") is not None for r in rows)
    ]
    if not numeric:
        return None
    first = numeric[0]
    unit = _unit(rows[0][first])
    columns = [c for c in numeric if _unit(rows[0][c]) == unit][:3]
    if any("%" in table.columns[c] or "change" in table.columns[c].lower() for c in columns):
        columns = [c for c in columns if "change" not in table.columns[c].lower()] or columns[:1]
    categories = [r[0] for r in rows][:12]
    series = [
        Series(name=table.columns[c], values=[_cell_number(r[c]) or 0.0 for r in rows][:12])
        for c in columns
    ]
    periods = all(_PERIOD.search(c.strip()) for c in categories)
    values = series[0].values
    whole = unit == "%" and len(series) == 1 and 95 <= sum(values) <= 105
    if whole and len(values) <= 6:
        kind = "doughnut"
    elif periods and len(categories) >= 4:
        kind = "line"
    elif periods:
        kind = "column"
    elif max(len(c) for c in categories) > 14 or len(categories) > 6:
        kind = "bar"
    else:
        kind = "column"
    title = caption or f"{table.columns[columns[0]]} by {table.columns[0].lower()}"
    return Chart(type=kind, title=title, categories=categories, series=series, unit=unit)  # type: ignore[arg-type]


_TOTAL_LABEL = re.compile(
    r"total|sum|average|overall|\u0627\u0644\u0645\u062c\u0645\u0648\u0639", re.IGNORECASE
)


def _chart_key(chart: Chart) -> tuple[str, ...]:
    return tuple(chart.categories[:3])


def _is_total(label: str) -> bool:
    return bool(_TOTAL_LABEL.search(label))


def _cell_number(cell: str) -> float | None:
    text = cell.strip().replace("\u2212", "-")
    if not text or not re.search(r"\d", text):
        return None
    if re.search(r"[a-z]{4,}", text, re.IGNORECASE) and not re.search(
        r"\d\s*(million|thousand|billion)", text, re.IGNORECASE
    ):
        return None
    match = _NUMBER.search(text.replace(" ", ""))
    if match is None:
        return None
    value = float(match.group(0).replace(",", ""))
    return -value if text.lstrip("($ ").startswith("-") or text.startswith("(") else value


def _unit(cell: str) -> str:
    text = cell.strip()
    prefix = "$" if "$" in text else "€" if "€" in text else ""
    if text.endswith("%"):
        return prefix + "%"
    tail = re.search(r"\d\s*([kKmMbB]|bn)\b", text)
    return prefix + (tail.group(1).upper() if tail else "")


_CALLOUTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "callouts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["n", "text"],
            },
        }
    },
    "required": ["callouts"],
}

_POLISH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "slides": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer"},
                    "current": {"type": "string"},
                    "title": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["n", "current", "title", "note"],
            },
        }
    },
    "required": ["slides"],
}


#: The table each kind of document must have, as the follow-up call asks for it.
_FEES = re.compile(r"fee|payment|price|consideration|compensation|schedule", re.IGNORECASE)
_TABLE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"caption": {"type": "string"}, "table": None},
    "required": ["caption", "table"],
}

_CHARTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "charts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "after": {"type": "string"},
                    "caption": {"type": "string"},
                    "chart": None,  # filled below: the same chart as the document's
                },
                "required": ["after", "caption", "chart"],
            },
        }
    },
    "required": ["charts"],
}


_NOTES = re.compile(
    r"^(?:my |the |some )?notes?\s*[:\-]|^\u0645\u0644\u0627\u062d\u0638\u0627\u062a", re.IGNORECASE
)
#: Kinds that must stay short, and how many sentences the gaps pass may add to them
#: and to the others: a one-pager that grows to three pages is no longer one.
SHORT_KINDS = ("one_pager", "brochure", "memo", "letter", "invoice")
GAPS_SHORT = 3
GAPS_LONG = 8
#: Missing details below this many are not worth a call.
GAP_MIN = 1
_NAME = re.compile(r"\b[A-Z][a-z]+(?:\s+(?:[A-Z][a-z]+|al|el|de|of|and))*\s+[A-Z][a-z]+\b")
#: A number, the money sign before it and the unit after it: "$3,500", "6%", "12 bays".
_MEASURE = re.compile(r"(\$\s?)?(\d[\d,]*(?:\.\d+)?)(\s?%|\s?[A-Za-z]+)?")
#: Words after a number that do not make it a measure: ordinals, months, list words.
_NOT_UNITS = {
    "st",
    "nd",
    "rd",
    "th",
    "x",
    "and",
    "or",
    "to",
    "of",
    "in",
    "on",
    "at",
    "for",
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "sept",
    "oct",
    "nov",
    "dec",
    "january",
    "february",
    "march",
    "april",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
}
#: One-word names with a capital inside ("TideWatch", "GymBuddy") and codes
#: ("FOC-SP-2025-07", "MFT-2026-0418").
_CAMEL = re.compile(r"\b[A-Z][a-z]+[A-Z][A-Za-z]+\b")
_CODE = re.compile(r"\b[A-Z]{2,}[A-Z0-9]*-[A-Z0-9][A-Z0-9-]{2,}\b")
_GAPS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "additions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"where": {"type": "string"}, "text": {"type": "string"}},
                "required": ["where", "text"],
            },
        }
    },
    "required": ["additions"],
}


def missing_lines(spec: DocumentSpec, brief: str) -> list[str]:
    """The lines of the brief holding a figure or a name the spec does not show,
    once each, in the brief's order. A small number counts when it measures
    something ("6% of net sales", "12 bays", "$3,500"), not when it numbers a list."""
    shown_text = spec.model_dump_json()
    shown = _given(shown_text) | _derived_light(shown_text)
    plain = shown_text.lower()
    found: list[str] = []
    lines = brief.splitlines()
    # The request itself ("a 12-slide deck for the board, from ...") is not notes.
    marker = next((n for n, x in enumerate(lines) if _NOTES.match(x.strip())), None)
    request, lines = (
        (lines[: marker + 1], lines[marker + 1 :])
        if marker is not None
        else (
            lines[:1],
            lines[1:],
        )
    )
    # But a deck's gaps go to its speaker notes, so the people its request names can too:
    # run6 decks left out the board ("Hala Tabet chair, Samir Rizk of Levant Seed
    # Partners"), which my decks keep in the notes.
    for line in request if spec.slides else []:
        names = [m for m in _NAME.findall(line) if m.lower() not in plain]
        if names:
            found.append(f"{line.strip()[:220]}  -- not in the document yet: {', '.join(names)}")
    for line in lines:
        line = line.strip(" -*\t")
        if not line:
            continue
        absent = False
        wanted_numbers: list[str] = []
        for match in _MEASURE.finditer(line):
            money, raw, tail = match.group(1), match.group(2), (match.group(3) or "").strip()
            number = _normal(raw)
            whole = number.isdigit()
            if whole and 1990 <= int(number) <= 2035:
                continue
            unit = tail.lower()
            measured = (
                bool(money) or unit.startswith("%") or (unit.isalpha() and unit not in _NOT_UNITS)
            )
            if whole and int(number) <= 12:
                if not measured:
                    continue
                phrase = f"{raw}{tail}" if unit.startswith("%") else f"{raw} {unit}"
                if phrase.lower() not in plain and f"{raw}{unit}" not in plain:
                    absent = True
                    wanted_numbers.append(phrase)
            elif number not in shown:
                absent = True
                wanted_numbers.append(raw)
        names = [
            m
            for m in _NAME.findall(line) + _CAMEL.findall(line) + _CODE.findall(line)
            if m.lower() not in plain
        ]
        if absent or names:
            missing = [x for x in wanted_numbers if x not in shown] + names
            note = f"  -- not in the document yet: {', '.join(missing)}" if missing else ""
            found.append(line[:220] + note)
    return found


def _derived_light(text: str) -> set[str]:
    """Numbers as a document may round what it shows: 4.5 for "4.50"."""
    return {
        _normal(f"{float(n):.1f}")
        for n in (_normal(x) for x in _NUMBER.findall(text))
        if n.replace(".", "", 1).isdigit()
    }


def _add_to_slide(spec: DocumentSpec, where: str, text: str) -> None:
    """`text` in the speaker notes of the slide `where` names ("slide 3: ..."): the
    detail is in the deck for the presenter, and the slide stays as designed."""
    match = re.search(r"\d+", where)
    if match is None:
        return
    n = int(match.group(0))
    if not 0 <= n < len(spec.slides):
        return
    slide = spec.slides[n]
    slide.speaker_notes = f"{slide.speaker_notes} {text}".strip()


#: Words of a sentence about the document being written, or about the notes, rather
#: than about the subject: "... are missing from the document", "approve the annual
#: report for shareholders, authored by ..., include an executive summary".
_ABOUT_ITSELF = re.compile(
    r"\bmissing from\b|\bmissing (?:\w+ )?in the (?:document|report|deck)\b"
    r"|\bnot (?:yet )?(?:included |shown |mentioned )?in the (?:document|report|deck)\b"
    # Arabic: "was not included", "was not mentioned", "not listed".
    "|\u0644\u0645 \u064a\u062a\u0645 \u062a\u0636\u0645\u064a\u0646"
    "|\u0644\u0645 \u064a\u062a\u0645 \u0630\u0643\u0631"
    "|\u063a\u064a\u0631 \u0645\u0630\u0643\u0648\u0631|\u063a\u064a\u0631 \u0645\u062f\u0631\u062c"
    r"|\bthe (?:notes|request|brief)\b|\bexecutive summary\b|\bauthored by\b"
    r"|\b(?:this|the) (?:document|report|deck|presentation|memo) (?:should|will|must) "
    r"(?:include|cover|contain)\b|\b\d+[-\u2013]\d+ pages\b"
    # A part told what to say: "The cost overview should include that the VAT rate is
    # 11%", "Payment options should note that ..." (qwen3:14b's gap sentences, run6).
    r"|\b(?:should|must|needs? to) (?:also )?(?:mention|include|note|state|say|show|"
    r"cover|highlight|specify|explain) that\b",
    re.IGNORECASE,
)


def _prose(text: str) -> bool:
    """A sentence a reader can read, not a line of notes copied: it starts with a
    capital or a number, ends with a full stop, has no "->" or "a/b/c" lists of figures,
    and is not long."""
    words = text.split()
    return (
        bool(words)
        and len(words) <= 40
        and (text[0].isupper() or text[0].isdigit() or not text[0].isascii())
        and text.rstrip().endswith((".", "\u06d4", "!"))
        and "->" not in text
        and not re.search(r"\d\s*/\s*\d+\s*/\s*\d", text)
        and text.count(";") <= 1
        and not _ABOUT_ITSELF.search(text)
    )


def _insert_slide(spec: DocumentSpec, slide: Slide, after: str) -> None:
    """`slide` after the one `after` names ("slide 3: ..."), before the closing slide
    when it names none."""
    match = re.search(r"\d+", after)
    closing = next(
        (n for n, s in enumerate(spec.slides) if s.layout == "closing"), len(spec.slides)
    )
    at = int(match.group(0)) + 1 if match is not None else closing
    spec.slides.insert(max(0, min(at, closing)), slide)


#: A request asking for a table in so many words, in English or Arabic ("جدول"), and where
#: a brief's notes start (the notes' own "table tennis" asks for nothing).
_ASKS_TABLE = re.compile(r"[^.,;\n]*(?:\btables?\b|جدول)[^.,;\n]*", re.I)
_NOTES = re.compile(r"\bnotes?\s*:|ملاحظات", re.I)


def _closest_heading(spec: DocumentSpec, text: str) -> str:
    """The heading that shares the most word stems with `text` (four letters, after an
    Arabic "ال", "و" or "ب": "المراكز" meets "مراكزنا"); "" when none shares one."""

    def stems(words: str) -> set[str]:
        found = set()
        for word in re.findall(r"[^\W\d_]{4,}", words.lower()):
            word = re.sub("^(?:و|ب)?ال", "", word)
            if len(word) >= 4:
                found.add(word[:4])
        return found

    wanted = stems(text)
    best, most = "", 0
    for block in spec.blocks:
        if block.type == "heading":
            shared = len(wanted & stems(block.text))
            if shared > most:
                best, most = block.text, shared
    return best


def _place(spec: DocumentSpec, block: Block, after: str) -> None:
    """`block` at the end of the section whose heading is `after` (before the next
    heading of the same or a higher level); at the end of the first section when no
    heading matches."""
    wanted = after.strip().lower()
    blocks = spec.blocks
    start = next(
        (
            n
            for n, b in enumerate(blocks)
            if b.type == "heading"
            and wanted
            and (wanted in b.text.lower() or b.text.lower() in wanted)
        ),
        None,
    )
    if start is None:
        start = next((n for n, b in enumerate(blocks) if b.type == "heading"), 0)
    level = blocks[start].level if blocks and blocks[start].type == "heading" else 1
    end = start + 1
    while end < len(blocks) and not (
        blocks[end].type in ("heading", "page_break", "signatures")
        and (blocks[end].type != "heading" or blocks[end].level <= level)
    ):
        end += 1
    blocks.insert(end, block)


def _fits_slide(text: str, own: set[str], given: set[str]) -> bool:
    """A title or takeaway's figures are all in the brief, and when it has any, at
    least one is on the slide itself: a title moved onto the wrong slide carries the
    wrong slide's figures."""
    numbers = _numbers_in(text) - _small(text)
    return numbers <= given and (not numbers or bool(numbers & own))


def _slide_meant(item: dict[str, Any], titles: list[str]) -> int | None:
    """Which slide an editor's answer is about: by the current title it repeats, then
    by its number (counted from 0 or, as models often do, from 1) when that slide has
    the title it repeats. None when neither holds."""
    current = str(item.get("current", "")).strip().lower()
    n = item.get("n")
    if current:
        for guess in (n, n - 1) if isinstance(n, int) else ():
            if 0 <= guess < len(titles) and titles[guess] == current:
                return guess
        found = [i for i, t in enumerate(titles) if t == current]
        if len(found) == 1:
            return found[0]
        return None
    return None


def _gist(slide: Slide) -> str:
    """What a slide shows, in one line, for the editor's pass."""
    parts: list[str] = []
    if slide.chart is not None:
        chart = slide.chart
        for series in chart.series[:3]:
            pairs = ", ".join(
                f"{c} {_with_unit(v, chart.unit)}"
                for c, v in zip(chart.categories, series.values, strict=False)
            )
            parts.append(f"{series.name}: {pairs}")
    parts.extend(f"{k.value} {k.label} {k.change}".strip() for k in slide.kpis)
    if slide.table is not None:
        parts.extend(" | ".join(r) for r in slide.table.rows[:6])
    parts.extend(slide.bullets[:6])
    parts.extend(f"{e.date} {e.title}" for e in slide.events)
    parts.extend(s.title for s in slide.steps)
    parts.extend(f"{c.heading}: {'; '.join(c.bullets[:3])}" for c in slide.columns)
    if slide.note:
        parts.append(f"(takeaway: {slide.note})")
    return " ; ".join(parts)[:600]


def _restates(note: str, gist: str) -> bool:
    """A takeaway that only lists what the slide already shows: two of its figures or
    more and no word the slide does not have. qwen3:8b's "190 Farms on drip by Sept
    2025; 200 Target for 2025; 31% Water saved vs furrow" under those three cards."""
    shown = gist.lower()
    words = [w for w in re.findall(r"[^\W\d_]{3,}", note.lower()) if w not in _GLUE]
    return len(_numbers_in(note)) >= 2 and all(w in shown for w in words)


#: Words a list of figures is joined with, which say nothing of their own.
_GLUE = frozenset({"and", "the", "for", "with", "from", "per", "while", "than"})


def _with_unit(value: float, unit: str) -> str:
    """4.2 with "$M" -> "$4.2M"; with "%" -> "4.2%"; with " t" -> "4.2 t"."""
    stripped = unit.strip()
    prefix = next((c for c in ("$", "€", "£") if stripped.startswith(c)), "")
    suffix = unit[unit.index(prefix) + len(prefix) :] if prefix else unit
    return f"{prefix}{value:g}{suffix}"


def _language_name(spec: DocumentSpec) -> str:
    return "Arabic" if spec.language == "ar" else "English"


def _numbers_in(text: str) -> set[str]:
    return {_normal(x) for x in _NUMBER.findall(text)}


def _small(text: str) -> set[str]:
    """Counts up to twelve: allowed in a title without being in the brief."""
    return {n for n in _numbers_in(text) if n.isdigit() and int(n) <= 12}


def _callouts_as_headings(reply: dict[str, Any]) -> None:
    """A callout with a title, no text and the section's text right under it is a
    heading the model wrote as a box: qwen3:14b titled a memo's sections that way
    ("Cost of Delay", "Next Steps"), and the boxes, filled, said the paragraphs again."""
    blocks = [b for b in reply.get("blocks") or [] if isinstance(b, dict)]
    levels = [b.get("level") for b in blocks if b.get("type") == "heading"]
    level = min((x for x in levels if isinstance(x, int)), default=1)
    for block, after in pairwise(blocks):
        if (
            block.get("type") == "callout"
            and str(block.get("title") or "").strip()
            and not str(block.get("text") or "").strip()
            and not block.get("items")
            and after.get("type") in ("paragraph", "bullets")
        ):
            title = str(block["title"]).strip()
            block.clear()
            block.update(type="heading", text=title, level=level)


def _recommended_by_heading(reply: dict[str, Any]) -> None:
    """A comparison names its recommended option by heading; the spec holds its place.
    qwen3:14b gave "recommended": 2 for the second of three, counting from 1, and the
    wrong option was drawn as the one recommended. A name that holds more than one
    heading ("2024 vs 2025") recommends none."""
    for slide in reply.get("slides") or []:
        if not isinstance(slide, dict) or "recommended" not in slide:
            continue
        named = str(slide.get("recommended") or "").strip().lower()
        headings = [
            str(c.get("heading", "")).strip().lower()
            for c in slide.get("columns") or []
            if isinstance(c, dict)
        ]
        exact = [n for n, h in enumerate(headings) if named and named == h]
        within = [n for n, h in enumerate(headings) if named and h and (named in h or h in named)]
        slide["recommended"] = exact[0] if exact else within[0] if len(within) == 1 else None


def without_invented(spec: DocumentSpec, brief: str) -> DocumentSpec:
    """The model's draft without the figures it made up where they would be believed:
    a chart with a value that the brief neither states nor gives exactly by sum, change
    or share goes, and so does a KPI card whose value is made up (a made-up change is
    just cleared). qwen3:14b drew "utilisation by time of day" at 65/58/35/22% from a
    brief saying only "gyms ~35% full 10:00-16:00". The charts pass can add a chart
    the brief does support. A cover organisation or author the brief never names is
    cleared too: qwen3:8b put "Dora Logistics" (Dora is the hub) and "Ahmad Al-Masri,
    Accounts Manager" on covers whose briefs named neither."""
    known = _given(brief) | _derived(brief)

    def made_up(text: str) -> bool:
        return bool(_numbers_in(text) - _small(text) - known)

    def chart_made_up(chart: Chart) -> bool:
        return any(
            _normal(f"{v:.6f}") not in known and not (float(v).is_integer() and 0 <= v <= 12)
            for series in chart.series
            for v in series.values
        )

    made = spec.model_copy(deep=True)
    slides = []
    for slide in made.slides:
        if slide.chart is not None and chart_made_up(slide.chart):
            logger.info("Dropped a chart with made-up values: %s", slide.title)
            slide.chart = None
            if not (slide.bullets or slide.note):
                continue
        _clean_kpis(slide.kpis, made_up)
        if slide.layout == "kpis" and not slide.kpis:
            continue
        slides.append(slide)
    made.slides = slides
    blocks = []
    for block in made.blocks:
        if block.chart is not None and chart_made_up(block.chart):
            logger.info("Dropped a chart with made-up values: %s", block.caption)
            continue
        _clean_kpis(block.kpis, made_up)
        if block.type == "kpis" and not block.kpis:
            continue
        blocks.append(block)
    made.blocks = [
        b
        for b in blocks
        if not (b.type == "quote" and _quote_made_up(b.text, b.attribution, brief))
    ]
    made.slides = [
        s
        for s in made.slides
        if not (s.layout == "quote" and _quote_made_up(s.quote, s.attribution, brief))
    ]
    if made.organization and not _named_in(brief, made.organization):
        logger.info("Dropped a made-up organisation: %s", made.organization)
        made.organization = ""
    if made.author and not _named_in(brief, made.author.split(",")[0]):
        logger.info("Dropped a made-up author: %s", made.author)
        made.author = ""
    if made.recipient and not _named_in(brief, re.split(r"[,\n(]", made.recipient)[0]):
        logger.info("Dropped a made-up recipient: %s", made.recipient)
        made.recipient = ""
    return made


#: Who a memo or letter goes to, as a request says it: "memo from me (...) to Maya Haddad,
#: COO, cc Elie Karam, Lina Sfeir and Joelle Frem, dated 9 June 2026", "to all our
#: franchise partners, dated 31 July 2026:". The phrase ends at the cc, the date, a colon
#: or a sentence's end ("Prof. Nadine Haddad" goes on).
_PHRASE_END = (
    r"(?=,? cc\b|,? dated\b|,? (?:on )?\d{1,2} [A-Z][a-z]+ \d{4}|:|"
    r"(?<!\bDr)(?<!\bProf)(?<!\bMr)(?<!\bMs)(?<!\bMrs)(?<!\bEng)\.(?:\s|$)|\n|$)"
)
_TO = re.compile(r"\b(?:memo|letter|note|email)\b[^:\n]*?\bto (.+?)" + _PHRASE_END, re.I)
_CC = re.compile(r"\bcc:? (.+?)" + _PHRASE_END)
#: A recipient starts with a name or "all", "the", "our" ...; "a memo to announce" names
#: no one.
_WHO = re.compile(r"[A-Z]|(?:all|the|our|every|each|both)\b")


def recipient_from(brief: str) -> str:
    """The memo's or letter's recipient (and who is copied in, on a "cc:" line) from the
    request before its notes; "" when it names no one. qwen3:14b left a memo "to Maya
    Haddad, COO, cc ..." without its To line."""
    request = re.split(_NOTES, brief, maxsplit=1)[0]
    to = _TO.search(request)
    if to is None or not _WHO.match(to.group(1)):
        return ""
    who = to.group(1).strip()
    cc = _CC.search(request, to.end(1))
    return who[0].upper() + who[1:] + (f"\ncc: {cc.group(1).strip()}" if cc else "")


def _quote_made_up(text: str, attribution: str, brief: str) -> bool:
    """A quote neither said by someone the brief names nor half in the brief's words:
    qwen3:14b closed an Arabic brochure on "we believe precise, reliable delivery is the
    key to our customers' success", which no one in the brief said. A quote the brief
    gives, reworded or translated, keeps its speaker."""
    if not text.strip():
        return False
    plain = brief.lower()
    speaker = re.findall(r"[^\W\d_]{3,}", attribution.split(",")[0].lower())
    if speaker and all(word in plain for word in speaker):
        return False
    words = re.findall(r"[^\W\d_]{3,}", text.lower())
    return bool(words) and sum(word in plain for word in words) < len(words) / 2


def _named_in(brief: str, name: str) -> bool:
    """Whether each word of a name (of three Latin letters or more) is in the brief, as
    a word or within one ("Atlas Markets" from rania@atlasmarkets.example)."""
    text = brief.lower()
    return all(word in text for word in re.findall(r"[a-z]{3,}", name.lower()))


def _clean_kpis(kpis: list[Kpi], made_up: Any) -> None:
    for kpi in list(kpis):
        if made_up(kpi.value):
            kpis.remove(kpi)
        elif kpi.change and made_up(kpi.change):
            kpi.change = ""


#: "Subtotal $148,000", "VAT 11% $16,280", "total due $164,280" in an invoice's notes.
_TOTALS = re.compile(
    r"\b(sub-?total|vat(?:\s*\d+(?:\.\d+)?\s*%)?|tax(?:\s*\d+(?:\.\d+)?\s*%)?"
    r"|less\s+\d+(?:\.\d+)?\s*%\s*retention|retention|total(?:\s+due)?|amount\s+due"
    r"|balance\s+due)\s*[:=]?\s*(-?\$\s?[\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)


def with_totals(spec: DocumentSpec, brief: str) -> DocumentSpec:
    """An invoice's subtotal, tax and total, as the brief states them, at the foot of
    its line items when the table has left them out (the local models list the lines
    and stop): one row each, the label first and the amount last, the total as the
    total row."""
    if spec.kind != "invoice":
        return spec
    table = next((b.table for b in spec.blocks if b.table is not None), None)
    if table is None or not table.columns:
        return spec
    have = {_normal(x) for row in table.rows for cell in row for x in _NUMBER.findall(cell)}
    rows: list[list[str]] = []
    for label, found in _TOTALS.findall(brief):
        amount = found.rstrip(",.")
        number = _normal(_NUMBER.findall(amount)[0]) if _NUMBER.findall(amount) else ""
        if not number or number in have:
            continue
        have.add(number)
        width = len(table.columns)
        row = [label[:1].upper() + label[1:]] + [""] * max(width - 2, 0) + [amount.replace(" ", "")]
        rows.append(row[:width])
    if not rows:
        return spec
    made = spec.model_copy(deep=True)
    target = next(b.table for b in made.blocks if b.table is not None)
    target.rows.extend(rows)
    target.total_row = bool(re.search(r"total|due", target.rows[-1][0], re.IGNORECASE))
    return made


def tidied(spec: DocumentSpec) -> DocumentSpec:
    """Section dividers only where they divide something: one stays when at least
    SECTION_MIN slides follow it before the next divider or the closing slide, and a
    lone divider left over goes too. qwen3:14b put a divider before every agenda item
    of a 17-slide deck, six of them, most with one slide behind it."""
    slides = spec.slides
    keep: list[Slide] = []
    for n, slide in enumerate(slides):
        if slide.layout == "section":
            following = 0
            for later in slides[n + 1 :]:
                if later.layout in ("section", "closing"):
                    break
                following += 1
            if following < SECTION_MIN:
                continue
        keep.append(slide)
    if sum(1 for s in keep if s.layout == "section") == 1:
        keep = [s for s in keep if s.layout != "section"]
    # The agenda opens the deck; the model sometimes puts a slide or two before it.
    agenda = next((n for n, s in enumerate(keep) if s.layout == "agenda"), None)
    if agenda is not None and 0 < agenda <= 2:
        keep.insert(0, keep.pop(agenda))
    # The closing slide closes it; qwen3:8b put a quote slide after it.
    keep = [s for s in keep if s.layout != "closing"] + [s for s in keep if s.layout == "closing"]
    made = spec.model_copy(deep=True)
    made.slides = [s.model_copy(deep=True) for s in keep]
    return made


#: Callout titles that name a kind of box, not what it says.
_GENERIC_TITLE = re.compile(
    r"(?:key |main )?(?:insight|takeaway|point|note|tip|highlight|finding|fact)s?$"
    r"|important$|did you know|remember|reminder",
    re.IGNORECASE,
)


def without_repeats(spec: DocumentSpec) -> DocumentSpec:
    """The deck or document without a chart, or a row of cards, it has already shown:
    qwen3:8b's 11-slide deck drew the same sales by location four times, under four
    titles, and the same three cards twice. A slide goes when all it shows is a
    repeat; a chart or cards block goes on its own, and so does a section under a
    heading already used, a paragraph or quote said already, a second callout of one
    title saying the first again, and a heading left with nothing under it."""

    def chart_key(chart: Chart) -> tuple[object, ...]:
        return ("chart", tuple(chart.categories), tuple(tuple(s.values) for s in chart.series))

    def kpis_key(kpis: list[Kpi]) -> tuple[object, ...]:
        return ("kpis", tuple(k.value.strip() for k in kpis))

    seen: set[tuple[object, ...]] = set()

    def repeated(keys: list[tuple[object, ...]]) -> bool:
        again = bool(keys) and all(k in seen for k in keys)
        seen.update(keys)
        return again

    made = spec.model_copy(deep=True)
    made.slides = [
        s
        for s in made.slides
        if not repeated(
            ([chart_key(s.chart)] if s.chart is not None else [])
            + ([kpis_key(s.kpis)] if s.kpis else [])
        )
    ]
    blocks: list[Block] = []
    headings: set[str] = set()
    texts: set[str] = set()
    callouts: dict[str, set[str]] = {}
    leaving: int | None = None  # the level of a repeated section being left out
    # The cover says the title; a first heading saying it again goes (alone, not its
    # section): "Fast-track zone now open" under "Fast-Track Zone Now Open" in run6.
    first = made.blocks[0] if made.blocks else None
    if first and first.type == "heading" and _words_of(first.text) == _words_of(made.title):
        made.blocks = made.blocks[1:]
    for b in made.blocks:
        if leaving is not None:
            if b.type != "heading" or b.level > leaving:
                continue
            leaving = None
        if b.type == "heading":
            # qwen3:8b wrote a 3-page brochure twice over, its sections under the same
            # headings: the second section of a name goes, all of it.
            name = re.sub(r"^[\d.\s]+", "", b.text).strip().lower()
            if name in headings:
                leaving = b.level
                continue
            headings.add(name)
        elif b.type in ("paragraph", "quote") and b.text.strip():
            if b.text.strip() in texts:
                continue
            texts.add(b.text.strip())
        elif b.type == "callout" and b.title.strip():
            # A second box of one title goes when it says the first again; "Key insight"
            # three times over three different findings stays. A box of a title of its
            # own ("Decision for the Shareholders", "Action required") is one thing: its
            # second telling, in other words (38-47% of them shared in run6), goes too.
            words = set(re.findall(r"\w{4,}", b.text.lower()))
            said = callouts.get(b.title.strip().lower())
            share = 0.6 if _GENERIC_TITLE.match(b.title.strip()) else 0.3
            if said is not None and len(words & said) >= share * max(min(len(words), len(said)), 1):
                continue
            callouts[b.title.strip().lower()] = words
        if repeated(
            ([chart_key(b.chart)] if b.type == "chart" and b.chart is not None else [])
            + ([kpis_key(b.kpis)] if b.type == "kpis" and b.kpis else [])
        ):
            continue
        blocks.append(b)
    # A heading with nothing under it: the next block is a heading of its level or above.
    made.blocks = [
        b
        for n, b in enumerate(blocks)
        if not (
            b.type == "heading"
            and (
                n + 1 == len(blocks)
                or (blocks[n + 1].type == "heading" and blocks[n + 1].level <= b.level)
            )
        )
    ]
    return made


def _words_of(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", re.sub(r"^[\d.\s]+", "", text).lower())


#: A markdown link, "[connect.northgate.example](http://connect.northgate.example)":
#: the engine writes text as it is, so run6 printed the brackets and the address twice.
_LINK = re.compile(r"\[([^\]\n]+)\]\(((?:https?://|mailto:|www\.)[^)\s]+)\)")
_SCHEME = re.compile(r"^(?:https?://|mailto:)?(?:www\.)?")


def _link_text(match: re.Match[str]) -> str:
    text, address = match.group(1).strip(), _SCHEME.sub("", match.group(2)).rstrip("/")
    return (
        text
        if _SCHEME.sub("", text).rstrip("/").lower() == address.lower()
        else f"{text} ({address})"
    )


def _unlinked(model: Any) -> None:
    """Every text of the spec with its markdown links written out: the link's words,
    and its address in brackets when the words are not the address itself."""

    def plain(value: Any) -> Any:
        if isinstance(value, str):
            return _LINK.sub(_link_text, value) if "](" in value else value
        if isinstance(value, list):
            return [plain(item) for item in value]
        if isinstance(value, BaseModel):
            _unlinked(value)
        return value

    for name in type(model).model_fields:
        value = getattr(model, name)
        cleaned = plain(value)  # nested specs are cleaned in place
        if isinstance(value, str | list) and cleaned != value:
            setattr(model, name, cleaned)


def format_of(brief: str) -> Format:
    """What the request asks for: a PDF when it says so, a deck when it speaks of
    slides or a presentation, otherwise a Word document."""
    return _said_format(brief) or "docx"


def _request(brief: str) -> str:
    """The request before its notes: a memo whose notes mention "the March board deck"
    is no deck (run6 had three such briefs read as slides)."""
    return re.split(_NOTES, brief, maxsplit=1)[0]


def _said_format(brief: str) -> Format | None:
    request = _request(brief)
    if _PDF.search(request):
        return "pdf"
    if _DECK.search(request):
        return "pptx"
    return None


def _skill_format(skill: Skill | None) -> Format | None:
    if skill is None:
        return None
    if skill.deck:
        return "pptx" if skill.format in ("", "pptx") else "pdf"
    return "pdf" if skill.format == "pdf" else None


def is_arabic(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(bool(_ARABIC.match(c)) for c in letters) / len(letters) > 0.3


def _what(chosen: Format, deck: bool, brief: str) -> str:
    if deck:
        count = _SLIDE_COUNT.search(brief)
        size = f"about {count.group(1)} slides" if count else "9 to 13 slides"
        medium = "a PDF of slides" if chosen == "pdf" else "a PowerPoint deck"
        return f"{medium}, {size} after the cover."
    if chosen == "pdf":
        return "a PDF document (drawn like a Word document), as long as the request says."
    return "a Word document, as long as the request says."


def invented_numbers(spec: DocumentSpec, brief: str) -> list[str]:
    """Numbers in the spec that the brief does not contain, ignoring small counts (1-12,
    which are slide numbers, steps and ordinals) and numbers the brief has in another
    form ("4.2" for "4,200,000" is not caught; "4.20" for "4.2" is)."""
    given = _given(brief)
    derived = _derived(brief)
    seen: list[str] = []
    text = spec.model_dump_json()
    for raw in _NUMBER.findall(text):
        number = _normal(raw)
        if number in given or number in seen or number in derived:
            continue
        try:
            value = float(number)
        except ValueError:
            continue
        if value <= 12 and float(value).is_integer():
            continue
        seen.append(number)
    return seen


def _given(brief: str) -> set[str]:
    """Every number the brief states, in each form it may be meant: "180,170,200" is
    both a list (180, 170, 200) and one number; "$180,000" may be drawn as 180 ($k) or
    0.18 ($M); "36%" as 0.36."""
    found: set[str] = set()
    for raw in _NUMBER.findall(brief):
        forms = [raw]
        parts = raw.split(",")
        if len(parts) > 1 and all(1 <= len(p.split(".")[0]) <= 3 for p in parts):
            forms.extend(parts)
        for form in forms:
            number = _normal(form)
            found.add(number)
            try:
                value = float(number)
            except ValueError:
                continue
            for scale in (1e3, 1e6, 100):
                found.add(_normal(f"{value / scale:.6f}"))
                found.add(_normal(f"{value * scale:.6f}"))
    return found


def _derived(brief: str) -> set[str]:
    """Numbers worked out exactly from two the brief states: a change in percent
    ((6.0 - 5.1) / 5.1 = 17.6), a share in percent (1.9 / 14.2 = 13.4), a sum, a
    difference, a ratio -- rounded to one decimal and to a whole number. Only values
    with decimals or of 100 and more count: a small whole number matches some pair of
    any brief by chance."""
    values: list[float] = []
    for raw in _NUMBER.findall(brief):
        parts = raw.split(",")
        forms = (
            parts if len(parts) > 1 and all(1 <= len(p.split(".")[0]) <= 3 for p in parts) else []
        )
        for form in [raw.replace(",", ""), *forms]:
            try:
                values.append(float(form))
            except ValueError:
                continue
    values = list(dict.fromkeys(v for v in values if v != 0))[:150]
    found: set[str] = set()
    for a in values:
        for b in values:
            if a == b:
                continue
            for result in (
                (a - b) / b * 100,
                a / b * 100,
                a + b,
                a - b,
                a / b,
            ):
                for text in (f"{result:.1f}", f"{result:.0f}", f"{result:.2f}"):
                    number = _normal(text.lstrip("-"))
                    if "." in number or abs(result) >= 100:
                        found.add(number)
    return found


def _normal(number: str) -> str:
    plain = number.replace(",", "")
    if "." in plain:
        plain = plain.rstrip("0").rstrip(".")
    return plain


# --- the schema the model is held to ----------------------------------------------------


def _strings() -> dict[str, Any]:
    return {"type": "array", "items": {"type": "string"}}


def _chart() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "type": {
                "type": "string",
                "enum": [
                    "column",
                    "bar",
                    "stacked_column",
                    "stacked_bar",
                    "line",
                    "area",
                    "pie",
                    "doughnut",
                ],
            },
            "title": {"type": "string"},
            "categories": _strings(),
            "series": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "values": {"type": "array", "items": {"type": "number"}},
                    },
                    "required": ["name", "values"],
                },
            },
            "unit": {"type": "string"},
        },
        "required": ["type", "categories", "series"],
    }


def _objects(*names: str, required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {name: {"type": "string"} for name in names},
            "required": list(required or names[:1]),
        },
    }


def _table() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "columns": _strings(),
            "rows": {"type": "array", "items": _strings()},
            "total_row": {"type": "boolean"},
        },
        "required": ["columns", "rows"],
    }


def _columns() -> dict[str, Any]:
    return {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"heading": {"type": "string"}, "bullets": _strings()},
            "required": ["heading", "bullets"],
        },
    }


def schema(*, deck: bool, kinds: list[str] | None = None) -> dict[str, Any]:
    """The reply's shape; `kinds` narrows "kind" to the skill's (the model cannot
    write an invoice when a quotation's skill is in its prompt)."""
    # The cover's fields come first and cannot be left empty: qwen3:14b otherwise
    # returned "" for the organisation, author and date the notes named.
    head: dict[str, Any] = {
        "kind": {"type": "string", "enum": kinds or (KINDS_DECK if deck else KINDS_DOC)},
        "theme": {"type": "string", "enum": THEMES},
        "organization": {"type": "string"},
        "author": {"type": "string", "minLength": 2},
        "date": {"type": "string", "minLength": 4},
        "recipient": {"type": "string"},
        "title": {"type": "string", "minLength": 5},
        "subtitle": {"type": "string", "minLength": 10},
    }
    if deck:
        item = {
            "type": "object",
            "properties": {
                "layout": {"type": "string", "enum": SLIDE_LAYOUTS},
                "title": {"type": "string"},
                "subtitle": {"type": "string"},
                "bullets": _strings(),
                "note": {"type": "string"},
                "chart": _chart(),
                "kpis": _objects("value", "label", "change", required=("value", "label")),
                "table": _table(),
                "events": _objects("date", "title", "text", required=("date", "title")),
                "steps": _objects("title", "text"),
                "columns": _columns(),
                "recommended": {"type": "string"},
                "quote": {"type": "string"},
                "attribution": {"type": "string"},
            },
            "required": ["layout", "title"],
        }
        body = {"slides": {"type": "array", "items": item}}
    else:
        item = {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": BLOCK_TYPES},
                "text": {"type": "string"},
                "level": {"type": "integer"},
                "items": _strings(),
                "ordered": {"type": "boolean"},
                "title": {"type": "string"},
                "tone": {"type": "string", "enum": ["info", "success", "warning", "danger"]},
                "chart": _chart(),
                "caption": {"type": "string"},
                "table": _table(),
                "kpis": _objects("value", "label", "change", required=("value", "label")),
                "events": _objects("date", "title", "text", required=("date", "title")),
                "pairs": _objects("label", "value", required=("label", "value")),
                "columns": _columns(),
                "attribution": {"type": "string"},
            },
            "required": ["type"],
        }
        body = {"blocks": {"type": "array", "items": item}}
    return {
        "type": "object",
        "properties": {**head, **body},
        "required": [
            "kind",
            "theme",
            "organization",  # may be empty: never made up when the request names none
            "author",
            # May be empty too; left optional, qwen3:14b never wrote it (0 of 17 run6
            # documents whose request names who they are for: proposals, reports, invoices).
            "recipient",
            "date",
            "title",
            "subtitle",
            "slides" if deck else "blocks",
        ],
    }


_CHARTS_SCHEMA["properties"]["charts"]["items"]["properties"]["chart"] = _chart()
_TABLE_SCHEMA["properties"]["table"] = _table()
