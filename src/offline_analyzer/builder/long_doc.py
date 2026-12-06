# ruff: noqa: RUF001, E501
"""Long documents, written the way a person writes one (Ali, 2026-11-09: "documents of
more than 10 pages each ... 80-90% pro documents"). One model reply cannot hold ten pages
-- the maker's single 8,192-token answer came out at three -- so the work is split:

1. an outline, with the model thinking: a title, 8-14 sections with what each is for and
   how long, and the tables (with their charts) the document needs;
2. each section written on its own, in the document's language (Arabic written in
   Arabic, never translated), told what the other sections cover so they do not repeat;
3. the document put together in code: a title block, contents, numbered sections, tables
   with real Word charts and captions, a running header and page numbers, right to left
   in Arabic;
4. measured, and the shortest sections deepened until the pages asked are reached;
5. reviewed in code: leftover markdown, sentences said twice, Latin words inside Arabic
   (the paragraph written again), empty sections;
6. reported as it is: pages, words, tables, charts, and what could not be done.

Figures: made up only when the request asks for illustrative content (and then said so in
the document); from the sources given when there are some; otherwise only well-known
facts, approximate figures said to be approximate, never invented dated events.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from itertools import combinations
from typing import Any, cast

from offline_analyzer.builder.measure import PageCounter
from offline_analyzer.builder.model import BadReply, BuilderModel
from offline_analyzer.builder.state import DocState, Section, Table, TableChart, slug

logger = logging.getLogger(__name__)

#: "10 صفحات", "12 pages", "4-5 pages", «عشر صفحات».
_PAGES = re.compile(
    r"(?P<n>\d{1,3})\s*(?:[-–]\s*(?P<m>\d{1,3})\s*)?(?:pages?\b|صفحات|صفحة|صفحه|ورقات|ورقة)",
    re.IGNORECASE,
)
_WORD_PAGES = {
    "صفحتين": 2, "ثلاث صفحات": 3, "أربع صفحات": 4, "اربع صفحات": 4, "خمس صفحات": 5,
    "ست صفحات": 6, "سبع صفحات": 7, "ثماني صفحات": 8, "ثمان صفحات": 8, "تسع صفحات": 9,
    "عشر صفحات": 10, "عشرين صفحة": 20, "خمسة عشر صفحة": 15, "خمس عشرة صفحة": 15,
    "ten pages": 10, "twenty pages": 20, "fifteen pages": 15, "twelve pages": 12,
}  # fmt: skip
#: Large without a number: «مستند كبير», "a detailed report".
_LARGE = re.compile(
    r"\b(?:large|long|big|detailed|comprehensive|in-depth|extensive)\b"
    r"|(?<!\w)(?:كبير|مفصل|مفصّل|شامل|موسع|موسّع|مطول|مطوّل|طويل)[ةه]?(?!\w)",
    re.IGNORECASE,
)
#: Made-up figures asked for: "illustrative", "sample data", «أرقام توضيحية».
ILLUSTRATIVE = re.compile(
    r"\b(?:illustrative|sample|fake|random|dummy|filler|fillers|made[- ]up|hypothetical)\b"
    r"|(?<!\w)[وبل]?(?:توضيحي[ةه]?|افتراضي[ةه]?|وهمي[ةه]?|عشوائي[ةه]?|تجريبي[ةه]?)(?!\w)",
    re.IGNORECASE,
)
#: Estimated figures asked for: «بأرقام تقديرية», "estimates".
ESTIMATED = re.compile(
    r"\b(?:estimated?|estimates|approximate)\b|(?<!\w)[وبل]?(?:تقديري[ةه]?|تقديرات)(?!\w)",
    re.IGNORECASE,
)
CHART_WORDS = _CHARTS = re.compile(
    r"\b(?:charts?|graphs?|plots?)\b|رسوم?\s*بياني|رسم\s*بياني|مخطط|رسوم", re.IGNORECASE
)
_PIE = re.compile(r"\bpie\b|دائري|دائرية|كعك", re.IGNORECASE)
_BAR = re.compile(r"\bbars?\b|\bcolumns?\b|أعمدة|اعمدة|عمودي", re.IGNORECASE)
#: Kinds that have their own short form (a CV, a letter ...): never written long.
SHORT_KINDS = frozenset(
    {"cv", "cv_two_column", "cover_letter", "letter", "invoice", "certificate", "memo"}
)
WORDS_PER_PAGE = 380


def pages_wanted(request: str) -> int | None:
    """The pages a request asks for, when it asks for a long document (4 or more, or
    "large" / «مفصل» without a number: 6); None otherwise."""
    asked = request.split("\n\n")[0]
    found = _PAGES.search(asked)
    if found:
        n = int(found.group("m") or found.group("n"))
        return n if n >= 4 else None
    lower = asked.casefold()
    for words, n in _WORD_PAGES.items():
        if words in lower:
            return n if n >= 4 else None
    return 6 if _LARGE.search(asked) else None


@dataclass
class Written:
    state: DocState
    pages: int | None = None
    words: int = 0
    tables: int = 0
    charts: int = 0
    done: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


_OUTLINE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "subtitle": {"type": "string"},
        "facts": {"type": "array", "items": {"type": "string"}},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "purpose": {"type": "string"},
                    "words": {"type": "integer"},
                    "table": {
                        "type": ["object", "null"],
                        "properties": {
                            "title": {"type": "string"},
                            "columns": {"type": "array", "items": {"type": "string"}},
                            "rows": {
                                "type": "array",
                                "items": {"type": "array", "items": {"type": "string"}},
                            },
                            "chart": {
                                "type": ["object", "null"],
                                "properties": {
                                    "type": {
                                        "type": "string",
                                        "enum": ["bar", "column", "pie", "line"],
                                    },
                                    "title": {"type": "string"},
                                },
                            },
                        },
                    },
                },
                "required": ["title", "purpose", "words"],
            },
        },
    },
    "required": ["title", "subtitle", "facts", "sections"],
}
_SECTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "paragraphs": {"type": "array", "items": {"type": "string"}},
        "bullets": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["paragraphs"],
}
_TABLE_ITEM: dict[str, Any] = {
    "type": "object",
    "properties": {
        "section": {"type": "integer"},
        "title": {"type": "string"},
        "columns": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
        "chart": {
            "type": ["object", "null"],
            "properties": {
                "type": {"type": "string", "enum": ["bar", "column", "pie", "line"]},
                "title": {"type": "string"},
            },
        },
    },
    "required": ["section", "title", "columns", "rows"],
}
_ONE_TABLE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "columns": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
        "chart": {
            "type": ["object", "null"],
            "properties": {
                "type": {"type": "string", "enum": ["bar", "column", "pie", "line"]},
                "title": {"type": "string"},
            },
        },
    },
    "required": ["title", "columns", "rows"],
}
_TABLES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"tables": {"type": "array", "items": _TABLE_ITEM}},
    "required": ["tables"],
}
_PARTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "parts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "heading": {"type": "string"},
                    "paragraphs": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["heading", "paragraphs"],
            },
        },
        "bullets": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["parts"],
}
_PARAGRAPHS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"paragraphs": {"type": "array", "items": {"type": "string"}}},
    "required": ["paragraphs"],
}


class LongWriter:
    """Writes one long document with `model` (thinking for the outline only) and measures
    it with `counter`."""

    def __init__(self, model: BuilderModel, counter: PageCounter | None) -> None:
        self._model = model
        self._thinker = BuilderModel(model._model, think=True, max_tokens=8192)
        self._counter = counter
        #: Paragraphs that may still be said again directly (round 12): a cap on the time.
        self.direct_budget = 18

    # --- 1. the outline ---------------------------------------------------------------

    def _rules(self, illustrative: bool, sources: str, estimated: bool = False) -> str:
        if estimated and not sources:
            return (
                "FIGURES: the person asked for estimated figures: give realistic estimates, "
                "each said to be an estimate ('about' / «نحو» / «تقديريًا»); never present an "
                "estimate as an official statistic, never invent a dated event or a quote."
            )
        if illustrative:
            # Only the figures may be made up (2026-11-09: a "2021 war" and the wrong party
            # in 2006 were invented) -- said without examples the model could repeat.
            return (
                "FIGURES: the person asked for illustrative content, so you may use made-up "
                "but realistic figures; the document will say they are illustrative. Only "
                "the figures: events, dates, wars, names and who did what must be real and "
                "well known -- never an event that did not happen."
            )
        if sources:
            return (
                "FIGURES: use only figures found in the SOURCES below, exactly as they give "
                "them (the same currency, the same amounts); never invent a number, a date, a "
                "name or a document. Where the sources say nothing about something, say that "
                "they are silent on it -- that is useful analysis -- never fill the gap."
            )
        return (
            "FIGURES: no sources were given and there is no internet. Use only well-known, "
            "stable facts; give a figure only if you are sure of it, and say 'about' / "
            "«نحو» when it is approximate; never invent a dated event, a statistic or a quote."
        )

    def outline(
        self,
        request: str,
        arabic: bool,
        pages: int,
        sources: str,
        illustrative: bool,
        structure: Sequence[str] = (),
    ) -> dict[str, Any]:
        total = pages * WORDS_PER_PAGE
        # A template's sections the model leaves out are put back from it: fewer will do.
        lowest = min(3, len(structure)) if structure else 5
        language = (
            "Write every title in Modern Standard Arabic."
            if arabic
            else "Write in the request's language."
        )
        charts = (
            "The person asked for charts: plan at least 3 tables with a chart each"
            + (
                ", at least one pie chart (shares that add up to 100)"
                if _PIE.search(request)
                else ""
            )
            + (", at least one bar or column chart" if _BAR.search(request) else "")
            + "."
            if _CHARTS.search(request)
            else "Plan 2-3 tables where figures help; give a table a chart only if it compares numbers."
        )
        prompt = "\n\n".join(
            [
                f'Someone asked: "{request.split(chr(10) + chr(10))[0].strip()}"',
                f"Today is {_month(False)}: 'until today' / «حتى اليوم» means up to now -- "
                "cover the latest events you know of, not only older ones.",
                f"Plan a professional document of {pages} pages (about {total} words of text "
                "plus tables and charts) -- the kind a consultancy or a ministry would publish.",
                "A short title (at most 8 words) and a one-line subtitle. "
                + (
                    "Sections: exactly these, in this order, with these titles -- the template "
                    "the person chose: "
                    + "; ".join(f"{n}. {s}" for n, s in enumerate(structure, 1))
                    + ". For each: its title as given, its purpose in one sentence, and its "
                    f"length in words (80-450); the lengths add up to about {total}."
                    if structure
                    else f"Sections: between {_sections_for(pages)[0]} and {_sections_for(pages)[1]}, each with its own subject (no two overlapping), "
                    + _shape(request)
                    + " A section is a subject: never "
                    "a section for a table, a chart, an appendix or the figures (a table belongs "
                    "to the section it supports). For each: a short title (no "
                    "number), its purpose in one sentence, and its length in words (120-450); the "
                    f"lengths add up to about {total}."
                ),
                charts + " A table: a title, 2-4 columns, 3-8 rows; the first column holds labels, "
                "the others numbers (a number only, with its unit in the column title). A "
                "chart: its type and a title.",
                "FACTS: also give 'facts', 5-12 short lines that every section and table "
                "must agree with: the one currency used throughout, the main totals, counts, "
                "years, places and names (e.g. 'Currency: US dollars', 'Staff: <the number>'). The "
                "tables use the same figures. Every figure is realistic for the subject's "
                "scale (one restaurant earns hundreds of thousands of dollars a year, not "
                "hundreds of millions; a young startup, a few million at most); a business "
                "in Lebanon counts in US dollars. Name no country, city or place that the "
                "request and the sources do not name (the leases report, 2026-11-10: «عقود "
                "الإيجار في لبنان», for leases that name no country).",
                self._rules(illustrative, sources),
                language + ' Return {"title", "subtitle", "facts", "sections": [...]}.',
                f"SOURCES:\n{sources[:9000]}" if sources else "",
            ]
        )
        try:
            plan = self._thinker.ask(prompt, _OUTLINE_SCHEMA, max_tokens=8192, temperature=0.3)
        except BadReply:
            plan = {}
        sections = [s for s in plan.get("sections", []) if isinstance(s, dict) and s.get("title")]
        if len(sections) < lowest:
            # Once more without thinking, the sources shorter: with many documents' notes the
            # thinking used up the reply (5-after D1).
            logger.info("Outline thin (%d sections): once more, without thinking", len(sections))
            shorter = prompt.replace(sources[:9000], sources[:5000]) if sources else prompt
            plan = self._model.ask(shorter, _OUTLINE_SCHEMA, max_tokens=6000, temperature=0.3)
            sections = [
                s for s in plan.get("sections", []) if isinstance(s, dict) and s.get("title")
            ]
        if len(sections) < lowest:
            raise BadReply("the outline came back too thin")
        asked = request.split(chr(10) * 2)[0]
        if structure:
            # The template's sections, by its titles, in its order -- one the model left
            # out written all the same (its references, its takeaways).
            by_title = {str(s.get("title", "")).strip(): s for s in sections}
            plan["sections"] = [
                by_title.get(title)
                or (sections[n] if n < len(sections) else None)
                or {"title": title, "purpose": title, "words": 200, "table": None}
                for n, title in enumerate(structure)
            ]
            for title, section in zip(structure, plan["sections"], strict=False):
                section["title"] = title
            plan["title"] = _short_title(str(plan.get("title") or ""))
            return cast(dict[str, Any], plan)
        sections = _subjects_only(sections)
        if (
            pages >= 6
            and not _MANUAL.search(asked)
            and not any(_SUMMARY_TITLE.search(str(s.get("title", ""))) for s in sections)
        ):
            # A report or a plan opens with its summary (2026-11-09: the Lebanon-Israel
            # report began with «المقدمة»).
            sections.insert(
                0,
                {
                    "title": "الملخص التنفيذي" if arabic else "Executive summary",
                    "purpose": "the document's main findings and figures in brief, for a reader "
                    "who reads nothing else",
                    "words": 220,
                    "table": None,
                },
            )
        plan["sections"] = _in_order(sections[: _sections_for(pages)[1] + 1])
        if _MANUAL.search(asked) and plan["sections"]:
            # A manual ends with its final provisions (2026-11-09: «13. الأخير»).
            last = plan["sections"][-1]
            if _LOOSE_END.search(str(last.get("title", "")).strip()):
                last["title"] = "أحكام ختامية" if arabic else "Final provisions"
        plan["title"] = _short_title(str(plan.get("title") or ""))
        return cast(dict[str, Any], plan)

    def ensure_tables(
        self, plan: dict[str, Any], request: str, arabic: bool, rules: str, sources: str = ""
    ) -> int:
        """Tables (with their charts) added where the outline gave too few: 3 when charts
        are asked (a pie among them when a pie is), 2 otherwise. How many were added."""
        charts_asked = bool(_CHARTS.search(request))
        wanted = 3 if charts_asked else 2
        sections = plan["sections"]

        def has_table(s: dict[str, Any]) -> bool:
            table = s.get("table")
            return (
                isinstance(table, dict)
                and bool(table.get("rows"))
                and not _placeholders(table.get("rows"))
            )

        def is_pie(s: dict[str, Any]) -> bool:
            chart = (s.get("table") or {}).get("chart") if has_table(s) else None
            return isinstance(chart, dict) and chart.get("type") == "pie"

        total = 0
        for _try in range(2):  # a second try when a table landed where one already was
            have = [i for i, s in enumerate(sections) if has_table(s)]
            pie_needed = bool(_PIE.search(request)) and not any(is_pie(s) for s in sections)
            missing = max(0, wanted - len(have)) or (1 if pie_needed else 0)
            if not missing:
                break
            listing = "\n".join(
                f"{i}. {s['title']} -- {s.get('purpose', '')}"
                for i, s in enumerate(sections)
                if i not in have
            )
            prompt = "\n\n".join(
                [
                    f"The document \u201c{plan.get('title', '')}\u201d has these sections:\n{listing}",
                    f"Give {missing} table(s) for the sections where figures help most (by their "
                    "number). A table: a title, 2-4 columns, 3-8 rows; the first column holds "
                    "labels, the others plain numbers (the unit in the column title). Each table "
                    "gets a chart: its type (bar, column, pie or line) and a title"
                    + (
                        "; one of them MUST be a pie chart of shares that add up to 100"
                        if pie_needed
                        else ""
                    )
                    + ".",
                    rules,
                    _facts(plan),
                    (
                        "Copy every figure exactly from the SOURCES; one row per document "
                        "they name (by its name).\nSOURCES:\n" + sources[:7000]
                        if sources
                        else ""
                    ),
                    ("Write titles and labels in Modern Standard Arabic." if arabic else "")
                    + ' Return {"tables": [{"section", "title", "columns", "rows", "chart"}]}.',
                ]
            )
            reply = self._model.ask(prompt, _TABLES_SCHEMA, max_tokens=3000, temperature=0.3)
            added = 0
            for table in reply.get("tables", []) if isinstance(reply, dict) else []:
                index = table.get("section")
                if isinstance(index, str) and index.strip().isdigit():
                    index = int(index.strip())  # "3" for 3
                if not isinstance(index, int) or not 0 <= index < len(sections) or index in have:
                    continue
                if not table.get("columns") or not table.get("rows"):
                    continue
                if _placeholders(table["rows"]):
                    continue  # «value» in every cell (Ali's leases report, 2026-11-10)
                sections[index]["table"] = {
                    "title": table.get("title", ""),
                    "columns": table["columns"],
                    "rows": table["rows"],
                    "chart": (
                        table.get("chart")
                        or (
                            {"type": "column", "title": table.get("title", "")}
                            if charts_asked
                            else None
                        )
                    )
                    if charts_asked or not _MANUAL.search(request)
                    else None,
                }
                have.append(index)
                added += 1
            total += added
            logger.info("Tables: try %d added %d (%d wanted)", _try + 1, added, missing)
        have = [i for i, s in enumerate(sections) if has_table(s)]
        if charts_asked and len(have) < wanted:
            # The last resort: one table for one chosen section at a time -- a body section,
            # not the summary nor the ending (4-hard H4 came out with none).
            body = [
                i
                for i, s in enumerate(sections)
                if i not in have and i > 0 and not _END_TITLE.search(str(s.get("title", "")))
            ]
            for index in body[: wanted - len(have)]:
                one = self._one_table(
                    plan, sections[index], arabic, rules, pie_needed=False, sources=sources
                )
                if one is not None:
                    sections[index]["table"] = one
                    total += 1
            logger.info("Tables: %d after one at a time", sum(1 for s in sections if has_table(s)))
        return total

    def _one_table(
        self,
        plan: dict[str, Any],
        section: dict[str, Any],
        arabic: bool,
        rules: str,
        *,
        pie_needed: bool,
        sources: str = "",
    ) -> dict[str, Any] | None:
        """One table (with its chart) for `section`, or None -- from the sources when
        there are some: without them it wrote «value» in every cell (2026-11-10)."""
        prompt = "\n\n".join(
            [
                f"The document \u201c{plan.get('title', '')}\u201d has a section \u201c{section.get('title', '')}\u201d "
                f"({section.get('purpose', '')}).",
                "Give ONE table of figures for it: a title, 2-4 columns, 3-8 rows; the first "
                "column holds labels, the others plain numbers (the unit in the column "
                "title); and a chart of it: its type (bar, column, pie or line) and a title.",
                rules,
                _facts(plan),
                (
                    "Copy every figure exactly from the SOURCES.\nSOURCES:\n" + sources[:7000]
                    if sources
                    else ""
                ),
                ("Write titles and labels in Modern Standard Arabic." if arabic else "")
                + ' Return {"title", "columns", "rows", "chart"}.',
            ]
        )
        try:
            reply = self._model.ask(prompt, _ONE_TABLE_SCHEMA, max_tokens=1500, temperature=0.3)
        except BadReply:
            return None
        columns, rows = reply.get("columns"), reply.get("rows")
        if not isinstance(columns, list) or not isinstance(rows, list) or len(rows) < 2:
            return None
        if _placeholders(rows):
            return None
        return {
            "title": reply.get("title", ""),
            "columns": columns,
            "rows": rows,
            "chart": reply.get("chart") or {"type": "column", "title": reply.get("title", "")},
        }

    # --- 2. the sections ---------------------------------------------------------------

    def section(
        self,
        plan: dict[str, Any],
        n: int,
        arabic: bool,
        sources: str,
        illustrative: bool,
        covered: list[str] | None = None,
    ) -> dict[str, Any]:
        part = plan["sections"][n]
        others = "; ".join(s["title"] for i, s in enumerate(plan["sections"]) if i != n)
        words = max(120, min(500, int(part.get("words") or 250)))
        language = (
            "Write in formal Modern Standard Arabic only: no English word (names given in the "
            "request excepted), no transliteration."
            if arabic
            else "Write in the request's language."
        )
        prompt = "\n\n".join(
            [
                f"You are writing one section of the document “{plan.get('title', '')}”.",
                f"This section: “{part['title']}” -- {part.get('purpose', '')}.",
                f"The other sections (do not repeat what they cover): {others}.",
                (
                    "Sub-headings the sections before this one already used -- do not use "
                    "them again or cover their points again: " + "; ".join(covered[-40:]) + "."
                    if covered
                    else ""
                ),
                _facts(plan),
                _table_told(part),
                f"Write about {words} words, in 2-4 parts. EVERY part has a heading: a short "
                "sub-heading of 2-6 words of its own (not the section's title), then 1-2 "
                "paragraphs of at most 90 words, specific and concrete (who, what, "
                "where, how much), in a professional report's voice. Optionally up to 5 bullet "
                "points where a list reads better -- items the paragraphs do not already say "
                "(never the paragraphs' facts again as bullets). Say each thing directly, with its figure, "
                "name or example: no filler openers (not «يُعتبر/تُعتبر»، «يُعد»، «تُساهم»، "
                "«بالإضافة إلى ذلك»، «من ناحية أخرى»، «في هذا السياق»، «لا شك أن»; not 'it "
                "is worth noting', 'in addition', 'plays a vital role'). Every paragraph is whole sentences ending with a full stop -- never end one on 'such as' / «مثل» to lead into a list. No markdown, no section number, no greeting, "
                "no 'in this section'.",
                self._rules(
                    illustrative, sources, ESTIMATED.search(plan.get("_request", "")) is not None
                ),
                language,
                'Return {"parts": [{"heading": "...", "paragraphs": ["..."]}], "bullets": [...]}.',
                f"SOURCES:\n{sources[:7000]}" if sources else "",
            ]
        )
        reply = self._model.ask(prompt, _PARTS_SCHEMA, max_tokens=3072, temperature=0.4)
        parts = []
        for part_ in reply.get("parts", []) if isinstance(reply, dict) else []:
            if not isinstance(part_, dict):
                continue
            texts = [p for p in part_.get("paragraphs", []) if isinstance(p, str) and p.strip()]
            if texts:
                parts.append(
                    {"heading": str(part_.get("heading") or "").strip(), "paragraphs": texts}
                )
        if not parts and isinstance(reply, dict) and reply.get("paragraphs"):
            parts = [
                {
                    "heading": "",
                    "paragraphs": [p for p in reply["paragraphs"] if isinstance(p, str)],
                }
            ]
        bullets = [b for b in reply.get("bullets", []) if isinstance(b, str) and b.strip()]
        if not parts:
            raise BadReply(f"section {n + 1} came back empty")
        return {"parts": parts, "bullets": bullets}

    def deepen(
        self,
        plan: dict[str, Any],
        title: str,
        text: str,
        words: int,
        arabic: bool,
        sources: str,
        illustrative: bool,
    ) -> list[str]:
        """More paragraphs for a section, saying what it does not say yet."""
        language = "Formal Modern Standard Arabic only." if arabic else ""
        prompt = "\n\n".join(
            [
                f"The document “{plan.get('title', '')}” has a section “{title}”:",
                text[:4000],
                _facts(plan),
                f"Write about {words} more words for it: 1-3 NEW paragraphs that add what is "
                "not said yet (examples, causes, effects, figures, steps). Do not repeat or "
                "summarise what is there. No heading, no markdown.",
                self._rules(illustrative, sources),
                language + ' Return {"paragraphs": [...]}.',
            ]
        )
        reply = self._model.ask(prompt, _PARAGRAPHS_SCHEMA, max_tokens=2048, temperature=0.4)
        return [p for p in reply.get("paragraphs", []) if isinstance(p, str) and p.strip()]

    def direct(self, paragraph: str, arabic: bool) -> str:
        """`paragraph` said directly: its empty phrases out, every fact kept."""
        prompt = (
            (
                (
                    "أعد كتابة هذه الفقرة بالعربية الفصحى بأسلوب مباشر: اذكر كل حقيقة أو قاعدة أو "
                    "رقم مباشرة، واحذف العبارات الفارغة مثل «تُساهم في»، «تُعتبر»، «تُعد»، «مما يُسهم "
                    "في»، «يلعب دورًا»، «بالإضافة إلى ذلك». احتفظ بكل رقم واسم وقاعدة، ولا تضف شيئًا "
                    "جديدًا."
                )
                if arabic
                else (
                    "Rewrite this paragraph directly: state each fact, rule or figure plainly and "
                    "drop empty phrases ('contributes to', 'plays a vital role', 'it is worth "
                    "noting'). Keep every figure, name and rule; add nothing."
                )
            )
            + f"\n\n{paragraph}\n\n"
            + 'Return {"paragraphs": ["..."]}.'
        )
        reply = self._model.ask(prompt, _PARAGRAPHS_SCHEMA, max_tokens=1536, temperature=0.2)
        out = [p for p in reply.get("paragraphs", []) if isinstance(p, str) and p.strip()]
        said = " ".join(out)
        # Not taken when it lost figures or most of the paragraph.
        if not said or not _numbers_kept(paragraph, said) or len(said) < len(paragraph) * 0.5:
            return paragraph
        return said

    def in_language(self, paragraph: str) -> str:
        prompt = (
            "Rewrite this paragraph in formal Modern Standard Arabic only, keeping every "
            "fact, number and name; replace every English word with its Arabic term.\n\n"
            f"{paragraph}\n\n" + 'Return {"paragraphs": ["..."]}.'
        )
        reply = self._model.ask(prompt, _PARAGRAPHS_SCHEMA, max_tokens=1536, temperature=0.2)
        out = [p for p in reply.get("paragraphs", []) if isinstance(p, str) and p.strip()]
        return " ".join(out) if out else paragraph

    # --- the whole -------------------------------------------------------------------------

    def write(
        self,
        base: DocState,
        request: str,
        *,
        arabic: bool,
        pages: int,
        sources: str = "",
        allowed_latin: set[str] | None = None,
        structure: Sequence[str] = (),
    ) -> Written:
        """`structure`: the section titles of a template the person chose, in its order."""
        asked = request.split("\n\n")[0]
        illustrative = bool(ILLUSTRATIVE.search(asked))
        estimated = bool(ESTIMATED.search(asked))
        plan = self.outline(request, arabic, pages, sources, illustrative, structure)
        plan["_request"] = asked
        for same in _same_sources(sources):
            # «lease_copy» is «lease_ar» word for word: one contract, not two (4-hard H6).
            plan.setdefault("facts", []).append(same)
        if not _CHARTS.search(asked) and _MANUAL.search(asked):
            # A manual, a policy, a contract: tables of rules, no charts unless asked
            # (2026-11-09: bars of "8 hours a day, 5 days a week" in an HR manual).
            for section in plan["sections"]:
                if isinstance(section.get("table"), dict):
                    section["table"]["chart"] = None
        written: list[dict[str, Any]] = []
        problems: list[str] = []
        rules = self._rules(illustrative, sources, estimated)
        # Figures checked against the sources -- unless made-up or estimated figures were
        # asked for (then the sources are notes, not the only facts).
        grounded = bool(sources) and not illustrative and not estimated
        try:
            self.ensure_tables(plan, asked, arabic, rules, sources)
            if grounded and _grounded_tables(plan, sources):
                # A table with figures the sources do not have was taken out: one more try.
                self.ensure_tables(plan, asked, arabic, rules, sources)
                _grounded_tables(plan, sources)
        except BadReply as exc:
            problems.append(str(exc))
        covered: list[str] = []
        for n in range(len(plan["sections"])):
            try:
                written.append(self.section(plan, n, arabic, sources, illustrative, covered))
                covered.extend(
                    str(p.get("heading") or "").strip()
                    for p in written[-1].get("parts", [])
                    if str(p.get("heading") or "").strip()
                )
            except BadReply as exc:
                problems.append(str(exc))
                written.append({"paragraphs": [], "bullets": []})
        state = _assembled(base, plan, written, arabic, illustrative, estimated)
        out = Written(state=state, problems=problems)
        named = f"{request}\n{sources}"
        _unasked_places(state, named)
        _reviewed(state, out, arabic, allowed_latin or set(), self, sources if grounded else "")
        self._to_length(state, plan, pages, arabic, sources, illustrative, out)
        _unasked_places(state, named)
        _reviewed(state, out, arabic, allowed_latin or set(), self, sources if grounded else "")
        _paged_contents(state, self._counter)
        out.words = sum(len(t.split()) for s in state.sections for t in s.paragraphs)
        out.tables = sum(1 for s in state.sections if s.kind == "table")
        out.charts = sum(len(s.charts) for s in state.sections)
        if self._counter is not None:
            try:
                out.pages = self._counter.pages(state)
            except Exception as exc:
                logger.info("Pages not measured: %s", exc)
        if _CHARTS.search(asked) and out.charts == 0:
            out.problems.append(
                "طُلبت رسوم بيانية ولم أجد جداول أرقام أرسمها منها"
                if arabic
                else "charts were asked for but there was no table of figures to draw them from"
            )
        if out.pages is not None and out.pages < pages:
            out.problems.append(
                f"{out.pages} صفحات بدل {pages}" if arabic else f"{out.pages} pages, not {pages}"
            )
        return out

    def _to_length(
        self,
        state: DocState,
        plan: dict[str, Any],
        pages: int,
        arabic: bool,
        sources: str,
        illustrative: bool,
        out: Written,
    ) -> None:
        """Deepened, the thinnest sections first, until the pages asked are reached."""
        if self._counter is None:
            return
        for _round in range(5):
            try:
                now = self._counter.pages(state)
            except Exception:
                return
            if now >= pages:
                return
            missing = (pages - now) * WORDS_PER_PAGE
            texts = [s for s in state.sections if s.kind == "text" and s.id.startswith("part-")]
            if not texts:
                return
            texts.sort(key=lambda s: sum(len(p.split()) for p in s.paragraphs))
            chosen = texts[: max(2, min(6, missing // 250 + 1))]
            each = max(150, min(450, missing // len(chosen)))
            for section in chosen:
                try:
                    more = self.deepen(
                        plan,
                        section.title,
                        "\n".join(section.paragraphs),
                        each,
                        arabic,
                        sources,
                        illustrative,
                    )
                except BadReply as exc:
                    out.problems.append(str(exc))
                    continue
                bullets = [p for p in section.paragraphs if p.startswith("• ")]
                body = [p for p in section.paragraphs if not p.startswith("• ")]
                section.paragraphs = body + [_clean(p) for p in more] + bullets
            out.done.append(f"deepened {len(chosen)} sections ({now} of {pages} pages)")


# --- putting it together ------------------------------------------------------------------

_NUMBER = re.compile(r"-?\d[\d,.٫٬]*")


def _number(cell: str) -> str:
    """A table cell as a plain number when it holds one ("1,200 MW" -> "1200")."""
    found = _NUMBER.search(cell.replace("٬", ",").replace("٫", "."))
    if not found:
        return cell.strip()
    rest = cell[: found.start()] + cell[found.end() :]
    if len(rest.split()) > 2:
        return cell.strip()  # a text with a number in it ("عقد رقم 91 لمدة سنة")
    plain = found.group(0).replace(",", "")
    # Thousands written with commas (4,800,000), as a reader reads them -- the charts
    # read the commas too (2026-11-09: «4800000» in the annual report's table).
    if re.fullmatch(r"-?\d{5,}", plain):
        return f"{int(plain):,}"
    if re.fullmatch(r"-?\d{5,}\.\d+", plain):
        whole, _, part = plain.partition(".")
        return f"{int(whole):,}.{part}"
    return plain


def _grouped(rows: list[list[str]]) -> list[list[str]]:
    """A column with thousands written with commas has all of them so: «14,500» above
    «4500» read as two kinds of number (the leases report, 2026-11-10). A column of years
    has no number of five digits, and stays as it is."""
    for j in range(1, max((len(r) for r in rows), default=0)):
        cells = [r[j] for r in rows if j < len(r)]
        if not any(re.fullmatch(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", c) for c in cells):
            continue
        for r in rows:
            if j < len(r) and re.fullmatch(r"-?\d{4}(?:\.\d+)?", r[j]):
                whole, dot, part = r[j].partition(".")
                r[j] = f"{int(whole):,}{dot}{part}"
    return rows


def _assembled(
    base: DocState,
    plan: dict[str, Any],
    written: list[dict[str, Any]],
    arabic: bool,
    illustrative: bool,
    estimated: bool = False,
) -> DocState:
    state = base.model_copy(deep=True)
    state.role, state.doc_type, state.fill, state.hints = "document", "report", None, {}
    title = str(plan.get("title") or "").strip() or ("تقرير" if arabic else "Report")
    state.name = title[:80]
    state.header.title = title
    state.header.subtitle = str(plan.get("subtitle") or "").strip()
    state.header.details = []
    contents_title = "المحتويات" if arabic else "Contents"
    sections: list[Section] = []
    numbered = [str(p["title"]).strip() for p in plan["sections"]]
    sections.append(
        Section(
            id="contents",
            title=contents_title,
            kind="text",
            paragraphs=[f"{n}. {t}" for n, t in enumerate(numbered, 1)],
        )
    )
    table_n = 0
    for n, (part, text) in enumerate(zip(plan["sections"], written, strict=False), 1):
        paragraphs = [_clean(p) for p in text.get("paragraphs", []) if _clean(p)]
        for part_ in text.get("parts", []):
            heading = _clean(part_.get("heading", "")).rstrip(":\u061b.")
            body = [_clean(p) for p in part_.get("paragraphs", []) if _clean(p)]
            if heading and body:
                paragraphs.append(f"**{heading}**")
            paragraphs.extend(body)
        bullets = [
            "• " + b
            for b in _split_points(text.get("bullets", []))
            if len(b.split()) >= 3  # «• مطعم»: cut off, left out
        ]
        sections.append(
            Section(
                id=f"part-{n}",
                title=f"{n}. {numbered[n - 1]}",
                kind="text",
                paragraphs=paragraphs + bullets,
            )
        )
        table = part.get("table")
        if isinstance(table, dict) and table.get("columns") and table.get("rows"):
            columns = [_clean(str(c)) for c in table["columns"]][:5]
            rows = _grouped(
                [
                    [_clean(str(r[0]))] + [_number(str(c)) for c in r[1 : len(columns)]]
                    for r in table["rows"]
                    if isinstance(r, list) and len(r) >= 2 and any(str(c).strip() for c in r)
                ][:10]
            )
            if len(columns) >= 2 and len(rows) >= 2:
                table_n += 1
                caption = f"{'جدول' if arabic else 'Table'} {table_n}: {str(table.get('title') or numbered[n - 1]).strip()}"
                charts = []
                chart = table.get("chart")
                numeric = all(
                    _NUMBER.fullmatch(c.replace(",", "")) for r in rows for c in r[1:] if c
                )
                if isinstance(chart, dict) and numeric and _one_measure(rows):
                    kind = (
                        chart.get("type")
                        if chart.get("type") in ("bar", "column", "pie", "line")
                        else "column"
                    )
                    charts.append(
                        TableChart(
                            type=cast(Any, kind),
                            title=f"{'الشكل' if arabic else 'Figure'} {table_n}: {str(chart.get('title') or table.get('title') or '').strip()}",
                        )
                    )
                sections.append(
                    Section(
                        id=slug(f"table-{n}") or f"table-{n}",
                        title=caption,
                        kind="table",
                        table=Table(columns=columns, rows=rows),
                        charts=charts,
                    )
                )
    # On the cover, under the subtitle: the month it was written, then what the figures
    # are (2026-11-09: the note was a page of its own at the end).
    state.header.details = [_month(arabic)]
    if illustrative:
        state.header.details.append(
            "الأرقام الواردة توضيحية لأغراض العرض ولا تمثّل إحصاءات رسمية"
            if arabic
            else "Figures are illustrative, not official statistics"
        )
    elif estimated:
        state.header.details.append(
            "الأرقام الواردة تقديرية وتحتاج إلى تحقق من مصادر رسمية"
            if arabic
            else "Figures are estimates; check them against official sources"
        )
    state.sections = sections
    state.formats = [
        {"target": "section", "name": contents_title, "prop": "page_break_after", "value": True},
        {"target": "document", "name": "", "prop": "page_numbers", "value": "bottom center"},
        {"target": "document", "name": "", "prop": "header_text", "value": title[:90]},
    ]
    return state


_MARKDOWN = re.compile(r"\*\*|__|^#+\s*|^\s*[-*]\s+|`")


#: Letters of a script the document is not in: a Chinese 新 in the Arabic (2026-11-09).
_OTHER_SCRIPT = re.compile(r"[\u0400-\u04ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+")


#: A clause that ends a sentence and says nothing: «، مما يُسهم في تعزيز ثقافة العمل».
_EMPTY_TAIL = re.compile(
    r"[،,]\s*(?:مما|وهو ما|الأمر الذي|حيث)\s+(?:يُ?سهم|يُ?ساهم|تُ?سهم|تُ?ساهم|يُ?عزز|تُ?عزز|يُ?ساعد"
    r"|تُ?ساعد|يُ?عكس|تُ?عكس)\s+[^.!?؟،]*(?=[.!?؟])"
)
#: Connectors that open a sentence and say nothing, taken out with their comma.
_EMPTY_OPENER = re.compile(
    r"(?:(?<=^)|(?<=[.!?؟]\s))(?:و?بالإضافة إلى ذلك|و?علاوة على ذلك|و?من ناحية أخرى|و?في هذا السياق"
    r"|و?في هذا الإطار|و?من الجدير بالذكر أن|و?مما لا شك فيه أن|و?لا شك أن"
    r"|In addition|Moreover|Furthermore|It is worth noting that)[،,]?\s+",
    re.IGNORECASE,
)


#: Country names that take no article, written with one («اللبنان» in a table, 2026-11-09).
_NO_ARTICLE = re.compile(r"(?<!\w)(?:ال)(لبنان|إسرائيل|اسرائيل|مصر|سوريا|الأردن|قطر|فلسطين)(?!\w)")


#: The article written apart from its word («ال سنة», a table header, 2026-11-09).
_DETACHED_AL = re.compile(r"(?<!\w)ال\s+(?=[ء-ي])")


def _clean(text: str) -> str:
    out = _OTHER_SCRIPT.sub("", str(text).strip())
    out = _NO_ARTICLE.sub(r"\1", out)
    out = _DETACHED_AL.sub("ال", out)  # «ال سنة» -> «السنة»
    out = _OVER_PRECISE.sub(lambda m: f"{float(m.group(1)):.1f}", out)  # 46.875% -> 46.9%
    out = _without_openers(out)
    out = _EMPTY_TAIL.sub("", out)
    out = _MARKDOWN.sub("", out)
    out = re.sub(r"(?<!\*)\*(?!\*)", "", out)
    return " ".join(out.split())


_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]{2,}")


#: A table cell that holds no figure: «value» in every cell (2026-11-10).
_PLACEHOLDER = re.compile(
    r"^(?:values?|numbers?|amounts?|figures?|n/?a|tbd|x+|\.{2,}|…|-+|قيمة|القيمة|رقم|عدد"
    r"|\[.*\])$",
    re.IGNORECASE,
)


def _placeholders(rows: Any) -> bool:
    """Whether a table's figures are placeholders."""
    cells = [str(c).strip() for r in rows if isinstance(r, list) for c in r[1:] if str(c).strip()]
    return bool(cells) and sum(bool(_PLACEHOLDER.match(c)) for c in cells) * 2 >= len(cells)


#: Countries a writer sets a subject in unasked -- «عقود الإيجار في لبنان» for leases that
#: name no country, from a request in Lebanese (2026-11-10) -- with the stem of their
#: adjective and cities that name them.
_COUNTRIES = (
    (
        "لبنان",
        "لبناني",
        "لبنان|بيروت|طرابلس|صيدا|صور|جبيل|زحل[ةه]|جونيه|بعلبك|النبطي[ةه]|Lebanon|Beirut",
    ),
    ("سوريا|سوري[ةه]", "سوري", "سوري|دمشق|حلب|حمص|Syria"),
    ("مصر", "مصري", "مصر|القاهر[ةه]|الاسكندري[ةه]|الإسكندري[ةه]|Egypt|Cairo"),
    ("الأردن|الاردن", "[أا]ردني", "[أا]ردن|عمّان|Jordan|Amman"),
    ("العراق", "عراقي", "عراق|بغداد|Iraq"),
    ("السعودي[ةه]", "سعودي", "سعودي|الرياض|جد[ةه]|Saudi|Riyadh"),
    ("الإمارات|الامارات", "[إا]ماراتي", "[إا]مارات|دبي|أبوظبي|ابوظبي|Emirates|UAE|Dubai"),
)


def _unasked_places(state: DocState, said: str) -> int:
    """A country that neither the request nor the sources name, taken out: «في لبنان» from
    the title and the text, «اللبنانية» after a noun, and a sentence still about it."""
    taken = 0
    for country, adjective, named in _COUNTRIES:
        if re.search(named, said, re.IGNORECASE):
            continue
        phrase = re.compile(rf"\s*،?\s*(?:في|ب|داخل)\s*(?:{country})(?!\w)")
        quality = re.compile(rf"\s+(?:ال)?{adjective}(?:[ةه]|ين|ون|يين|ات)?(?!\w)")
        alone = re.compile(rf"(?<!\w)(?:{country}|(?:ال)?{adjective}(?:[ةه]|ين|ون|يين)?)(?!\w)")

        def clean(
            text: str, phrase: re.Pattern[str] = phrase, quality: re.Pattern[str] = quality
        ) -> str:
            return quality.sub("", phrase.sub("", text)).strip()

        state.header.title = clean(state.header.title)
        state.header.subtitle = clean(state.header.subtitle)
        state.name = clean(state.name).strip(" :،")
        for section in state.sections:
            section.title = clean(section.title)
            if section.kind != "text":
                continue
            kept = []
            for paragraph in section.paragraphs:
                before = paragraph
                paragraph = clean(paragraph)
                sentences = re.split(r"(?<=[.!?؟])\s+", paragraph)
                left = [s for s in sentences if not alone.search(s)]
                taken += (paragraph != before) + len(sentences) - len(left)
                if left:
                    kept.append(" ".join(left))
            section.paragraphs = kept
    return taken


def _reviewed(
    state: DocState,
    out: Written,
    arabic: bool,
    allowed: set[str],
    writer: LongWriter,
    sources: str = "",
) -> None:
    """Sentences said twice taken out; Latin words in an Arabic paragraph written again in
    Arabic (names the request gave kept); empty sections dropped."""
    seen: set[str] = set()
    removed = 0
    for section in state.sections:
        if section.kind != "text":
            continue
        kept = []
        for paragraph in section.paragraphs:
            sentences = re.split(r"(?<=[.!?؟۔])\s+", paragraph)
            fresh = []
            for sentence in sentences:
                key = re.sub(r"\W+", " ", sentence).strip().casefold()
                if len(key.split()) >= 7 and key in seen:
                    removed += 1
                    continue
                seen.add(key)
                fresh.append(sentence)
            if fresh:
                kept.append(_whole(" ".join(fresh)))
        section.paragraphs = [p for p in kept if p]
    if sources:
        unfounded = _ungrounded_sentences(state, sources)
        if unfounded:
            out.done.append(f"{unfounded} sentences with figures not in the sources removed")
    dropped = _repeated_points(state) + _repeated_headings(state)
    _bare_headings(state)
    if removed or dropped:
        out.done.append(f"{removed + dropped} repeated sentences and points removed")
    if arabic:
        allowed_folded = {a.casefold() for a in allowed}
        rewritten = 0
        for section in state.sections:
            if section.kind != "text":
                continue
            for i, paragraph in enumerate(section.paragraphs):
                latin = [
                    w for w in _LATIN_WORD.findall(paragraph) if w.casefold() not in allowed_folded
                ]
                if len(latin) >= 2 and rewritten < 12:
                    try:
                        section.paragraphs[i] = _clean(writer.in_language(paragraph))
                        rewritten += 1
                    except BadReply:
                        continue
        if rewritten:
            out.done.append(f"{rewritten} paragraphs rewritten in Arabic (English words in them)")
    tightened = 0
    for section in state.sections:
        if section.kind != "text" or section.id == "contents":
            continue
        for i, paragraph in enumerate(section.paragraphs):
            if writer.direct_budget <= 0:
                break
            if paragraph.startswith(("• ", "**")) or len(_FILLER.findall(paragraph)) < 2:
                continue
            writer.direct_budget -= 1
            try:
                section.paragraphs[i] = _clean(writer.direct(paragraph, arabic))
                tightened += 1
            except BadReply:
                continue
    if tightened:
        out.done.append(f"{tightened} paragraphs said more directly")
    before = len(state.sections)
    state.sections = [s for s in state.sections if s.kind != "text" or s.paragraphs]
    if len(state.sections) < before:
        out.problems.append(
            f"{before - len(state.sections)} sections came back empty and were left out"
        )


def _short_title(title: str, most: int = 70) -> str:
    """A title cut at a word to `most` characters, the cut said with nothing (no "...")."""
    title = " ".join(title.split()).strip(" :\u061b-")
    if len(title) <= most:
        return title
    cut = title[:most].rsplit(" ", 1)[0]
    return cut.rstrip(" ,\u060c:\u061b-")


_SUMMARY_TITLE = re.compile(r"ملخص|موجز|تنفيذي|summary", re.IGNORECASE)
_EXECUTIVE_INTRO = re.compile(r"^(?:ال)?مقدمة\s+(?:ال)?تنفيذية$")
_END_TITLE = re.compile(
    r"خاتمة|الخاتمة|الخلاصة|الاستنتاج|استنتاجات|توصيات|التوصيات|ختامي|conclusion|recommendation|final provisions|next steps",
    re.IGNORECASE,
)


def _in_order(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The executive summary first and the conclusions / recommendations last, whatever
    order the outline came in (2026-11-09: "Introduction" before the summary)."""
    for s in sections:
        if _EXECUTIVE_INTRO.match(str(s.get("title", "")).strip()):
            s["title"] = "الملخص التنفيذي"
    summary = [s for s in sections if _SUMMARY_TITLE.search(str(s.get("title", "")))][:1]
    ending = [
        s for s in sections if _END_TITLE.search(str(s.get("title", ""))) and s not in summary
    ]
    middle = [s for s in sections if s not in summary and s not in ending]
    return summary + middle + ending


def _facts(plan: dict[str, Any]) -> str:
    """The facts every section agrees with, as the outline gave them."""
    facts = [str(f).strip() for f in plan.get("facts") or [] if str(f).strip()][:12]
    if not facts:
        return ""
    return (
        "FACTS the whole document agrees with -- use these same figures and this same "
        "currency, never a different value for them:\n- " + "\n- ".join(facts)
    )


def _table_told(part: dict[str, Any]) -> str:
    """The section's own table, so its text says the same figures."""
    table = part.get("table")
    if not isinstance(table, dict) or not table.get("rows"):
        return ""
    rows = "\n".join(
        " | ".join(str(c) for c in row) for row in table["rows"][:8] if isinstance(row, list)
    )
    columns = " | ".join(str(c) for c in table.get("columns") or [])
    return (
        f"This section has a table, “{table.get('title', '')}”, shown after the text; any "
        f"figure you give from it must be the same:\n{columns}\n{rows}"
    )


#: A section that is a table, the charts or an appendix, not a subject.
_NOT_A_SUBJECT = re.compile(
    r"^(?:ال)?جدول\b|^table\b|^(?:ال)?(?:رسوم|أشكال|اشكال)\s+(?:ال)?بياني|^charts?\b|^figures?\b"
    r"|^(?:ال)?ملاحق?\b|^appendi"
    # references with no sources to list: they would be made up (4-hard H4)
    r"|^(?:ال)?(?:مراجع|مصادر)\b|^references\b|^bibliograph|^sources\b",
    re.IGNORECASE,
)


def _subjects_only(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sections that are a table or "the charts" left out, their table given to a section
    of the body that has none (2026-11-09: three table sections and a charts section came
    after the conclusion)."""
    kept = [s for s in sections if not _NOT_A_SUBJECT.search(str(s.get("title", "")).strip())]
    if len(kept) < 5:
        return sections
    homeless = [
        s["table"]
        for s in sections
        if s not in kept and isinstance(s.get("table"), dict) and s["table"].get("rows")
    ]
    body = [
        s
        for s in kept[1:]
        if not _END_TITLE.search(str(s.get("title", "")))
        and not (isinstance(s.get("table"), dict) and s["table"].get("rows"))
    ]
    for table, section in zip(homeless, body, strict=False):
        section["table"] = table
    return kept


#: A manual, a policy, a guide, a contract: rules, not findings.
_MANUAL = re.compile(
    r"دليل|سياسات|سياسة|لائحة|نظام داخلي|إجراءات|اجراءات|عقد|manual|handbook|polic(?:y|ies)"
    r"|guidelines?|procedures?|contract|terms",
    re.IGNORECASE,
)
#: ... a plan: what will be done.
_PLAN = re.compile(r"خطة|خطه|business plan|plan\b|مقترح|proposal", re.IGNORECASE)


def _shape(request: str) -> str:
    """The order of sections for the kind of document asked for."""
    asked = request.split("\n\n")[0]
    if _MANUAL.search(asked) and not re.search(r"تقرير|دراسة|report|study", asked, re.IGNORECASE):
        return (
            "in a logical order: an introduction (purpose, scope, definitions) first, then "
            "the policies or terms, one subject a section, each with clear rules (who, "
            "what, how many days or how much, what happens otherwise), then final "
            "provisions last («أحكام ختامية» / 'Final provisions'). No 'conclusions' or "
            "'recommendations' sections in a manual."
        )
    if _PLAN.search(asked):
        return (
            "in a logical order: an executive summary first, then the project, the market, "
            "the plan's parts (each its own section), the finances and the risks, then "
            "a conclusion with the next steps last (one conclusion only)."
        )
    return (
        "in a logical order: an executive summary first, an introduction and background, "
        "the main body in several sections, then conclusions and recommendations last "
        "(one conclusion only)."
    )


_ENDS = ".!?؟:»)\"'”"


def _whole(paragraph: str) -> str:
    """A paragraph cut off mid-sentence («... إلى دعم ح») ended at its last whole
    sentence; a bullet, a sub-heading or a short line is left as it is."""
    text = paragraph.rstrip()
    if not text or text.startswith(("• ", "**")) or len(text.split()) < 12 or text[-1] in _ENDS:
        return text
    last = max(text.rfind(c) for c in ".!?؟")
    if last >= len(text) * 0.4:
        return text[: last + 1]
    return text + "."


def _paged_contents(state: DocState, counter: PageCounter | None) -> None:
    """The contents' lines with the page each section starts on ("3. النتائج<tab>7"), when
    the counter can tell; left as they are otherwise."""
    pages_of = getattr(counter, "heading_pages", None)
    contents = next((s for s in state.sections if s.id == "contents"), None)
    if pages_of is None or contents is None:
        return
    parts = [s for s in state.sections if s.id.startswith("part-")]
    try:
        found = pages_of(state, [s.id for s in parts])
    except Exception as exc:
        logger.info("Contents not paged: %s", exc)
        return
    if len(found) < len(parts) * 0.8:
        return  # not found well enough to be trusted
    lines = []
    for section in parts:
        page = found.get(section.id)
        lines.append(f"{section.title}\t{page}" if page else section.title)
    contents.paragraphs = lines


def _without_openers(text: str) -> str:
    """`text` with the empty openers taken out, the next word capitalised in English."""
    chars = list(text)
    keep = [True] * len(chars)
    for found in _EMPTY_OPENER.finditer(text):
        for i in range(found.start(), found.end()):
            keep[i] = False
        if found.end() < len(chars):
            chars[found.end()] = chars[found.end()].upper()
    return "".join(c for c, k in zip(chars, keep, strict=True) if k)


_WORD = re.compile(r"[\w%]+")
_DIACRITICS = re.compile(r"[\u064b-\u0652\u0640]")


def _words_of(text: str) -> set[str]:
    plain = _DIACRITICS.sub("", text).replace("أ", "ا").replace("إ", "ا").replace("ة", "ه")
    return {w for w in _WORD.findall(plain.casefold()) if len(w) > 2 or w.isdigit()}


def _repeated_points(state: DocState) -> int:
    """Bullets that say again what an earlier bullet or sentence said -- the same figures
    and mostly the same words -- taken out. How many."""
    seen: list[tuple[set[str], set[str]]] = []
    dropped = 0
    for section in state.sections:
        if section.kind != "text" or section.id == "contents":
            continue
        kept = []
        for paragraph in section.paragraphs:
            pieces = (
                [paragraph]
                if paragraph.startswith("• ")
                else re.split(r"(?<=[.!?؟])\s+", paragraph)
            )
            if paragraph.startswith("• "):
                words = _words_of(paragraph)
                numbers = {w for w in words if any(c.isdigit() for c in w)}
                if len(words) >= 3 and any(
                    (numbers <= n_seen if numbers else True)
                    and len(words & w_seen) >= (0.5 if numbers else 0.6) * len(words)
                    for w_seen, n_seen in seen
                ):
                    dropped += 1
                    continue
            for piece in pieces:
                words = _words_of(piece)
                seen.append((words, {w for w in words if any(c.isdigit() for c in w)}))
            kept.append(paragraph)
        section.paragraphs = kept
    return dropped


def _repeated_headings(state: DocState) -> int:
    """A sub-heading used again in a later section left out (its paragraphs kept). How
    many."""
    seen: set[str] = set()
    dropped = 0
    for section in state.sections:
        if section.kind != "text":
            continue
        kept = []
        for paragraph in section.paragraphs:
            if paragraph.startswith("**") and paragraph.endswith("**"):
                key = " ".join(sorted(_words_of(paragraph)))
                if key in seen:
                    dropped += 1
                    continue
                seen.add(key)
            kept.append(paragraph)
        section.paragraphs = kept
    return dropped


#: A share given to three decimals or more ("46.875%").
_OVER_PRECISE = re.compile(r"(\d+\.\d{3,})(?=\s*[%٪])")


def _split_points(bullets: list[Any]) -> list[str]:
    """Bullets as the model gave them, cleaned, one point each: "a. - b. - c." in one
    string (2026-11-09) split into three."""
    out: list[str] = []
    for bullet in bullets:
        text = _clean(str(bullet)).lstrip("-• ").strip()
        pieces = [p.strip(" -•") for p in re.split(r"(?<=[.!?؟])\s+[-•]\s+", text)]
        if len(pieces) > 1 and all(len(p.split()) >= 3 for p in pieces):
            out.extend(pieces)
        elif text:
            out.append(text)
    return out


#: Empty phrases a professional text does without (Qwen: 6-24 per 1000 words).
_FILLER = re.compile(
    r"(?<!\w)[وف]?(?:تُ?عتبر|يُ?عتبر|يُ?عد|تُ?عد|تُ?ساهم|يُ?ساهم|تُ?سهم|يُ?سهم|بالإضافة إلى ذلك"
    r"|من ناحية أخرى|علاوة على ذلك|في هذا السياق|يلعب دورًا|تلعب دورًا|لا شك أن"
    r"|contributes? to|plays? a (?:vital|key|crucial) role|it is worth noting)(?!\w)",
    re.IGNORECASE,
)


def _numbers_kept(before: str, after: str) -> bool:
    """Every figure of `before` still in `after`."""

    def figures(text: str) -> set[str]:
        return {n.replace(",", "") for n in re.findall(r"\d[\d,.]*", text)}

    return figures(before) <= figures(after)


def _bare_headings(state: DocState) -> None:
    """A sub-heading with no paragraph under it (its text removed as a repeat, or another
    sub-heading straight after it) taken out."""
    for section in state.sections:
        if section.kind != "text":
            continue
        kept: list[str] = []
        lines = section.paragraphs
        for i, paragraph in enumerate(lines):
            heading = paragraph.startswith("**") and paragraph.endswith("**")
            following = lines[i + 1] if i + 1 < len(lines) else ""
            if heading and (
                not following or (following.startswith("**") and following.endswith("**"))
            ):
                continue
            kept.append(paragraph)
        section.paragraphs = kept


#: The months as they are said in Lebanon and the Levant.
_MONTHS_AR = (
    "كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران",
    "تموز", "آب", "أيلول", "تشرين الأول", "تشرين الثاني", "كانون الأول",
)  # fmt: skip


def _month(arabic: bool, today: date | None = None) -> str:
    """ "تشرين الثاني 2026" / "November 2026"."""
    day = today or date.today()
    if arabic:
        return f"{_MONTHS_AR[day.month - 1]} {day.year}"
    return day.strftime("%B %Y")


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_FIGURE = re.compile(r"\d[\d,٬]*(?:[.٫]\d+)?")
#: Numbers the sources write in words («ستة أشهر», "sixty days").
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90, "hundred": 100,
    "واحد": 1, "اثنان": 2, "اثنين": 2, "ثلاثة": 3, "ثلاث": 3, "أربعة": 4, "اربعة": 4,
    "خمسة": 5, "ستة": 6, "ست": 6, "سبعة": 7, "ثمانية": 8, "تسعة": 9, "عشرة": 10,
    "عشر": 10, "عشرون": 20, "عشرين": 20, "ثلاثون": 30, "ثلاثين": 30,
    "أربعون": 40, "أربعين": 40, "خمسون": 50, "خمسين": 50, "ستون": 60, "ستين": 60,
    "تسعون": 90, "تسعين": 90, "مئة": 100, "مائة": 100,
}  # fmt: skip


def _figures(text: str) -> list[str]:
    """The figures in `text`, written plainly ("3,200.00" -> "3200")."""
    out = []
    for found in _FIGURE.finditer(text.translate(_DIGITS)):
        n = found.group(0).replace(",", "").replace("٬", "").replace("٫", ".")
        if "." in n:
            n = n.rstrip("0").rstrip(".")
        out.append(n)
    return out


def _source_figures(sources: str) -> set[str]:
    found = set(_figures(sources))
    lower = sources.casefold()
    for word, value in _NUMBER_WORDS.items():
        if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", lower):
            found.add(str(value))
    return found


def _unfounded(figure: str, known: set[str]) -> bool:
    """A figure the sources do not give: not in them, not a small count, not this year or
    last."""
    if figure in known:
        return False
    if figure.isdigit():
        value = int(figure)
        if value <= 10 or value in (date.today().year, date.today().year - 1):
            return False
    return not _derivable(figure, frozenset(known))


def _grounded_tables(plan: dict[str, Any], sources: str) -> int:
    """Rows of the tables whose figures the sources do not have, or that name a document
    the sources do not name, taken out; a table left with fewer than 2 rows dropped. How
    many tables were dropped."""
    known = _source_figures(sources)
    names = {n.strip().casefold() for n in re.findall(r"\[([^\]\n]+)\]", sources)}
    dropped = 0
    for section in plan["sections"]:
        table = section.get("table")
        if not isinstance(table, dict) or not table.get("rows"):
            continue
        kept = []
        for row in table["rows"]:
            if not isinstance(row, list) or not row:
                continue
            named = re.findall(r"\b\w+_\w+\b", str(row[0]))
            if names and named and not all(any(n.casefold() in s for s in names) for n in named):
                continue  # lease_ar_2: no such document
            figures = [f for cell in row[1:] for f in _figures(str(cell))]
            if figures and sum(_unfounded(f, known) for f in figures) > len(figures) / 2:
                continue
            kept.append(row)
        if len(kept) < 2:
            section["table"] = None
            dropped += 1
        else:
            table["rows"] = kept
    return dropped


def _ungrounded_sentences(state: DocState, sources: str) -> int:
    """Sentences giving a figure the sources do not have, taken out. How many."""
    known = _source_figures(sources)
    removed = 0
    for section in state.sections:
        if section.kind != "text" or section.id == "contents":
            continue
        kept = []
        for paragraph in section.paragraphs:
            if paragraph.startswith("**"):
                kept.append(paragraph)
                continue
            bullet = paragraph.startswith("• ")
            sentences = [paragraph] if bullet else re.split(r"(?<=[.!?؟])\s+", paragraph)
            good = []
            for sentence in sentences:
                if any(_unfounded(f, known) for f in _figures(sentence)):
                    removed += 1
                    continue
                good.append(sentence)
            if good:
                kept.append(" ".join(good))
        section.paragraphs = kept
    return removed


@lru_cache(maxsize=4096)
def _derivable(figure: str, known: frozenset[str]) -> bool:
    """`figure` worked out from the known figures: between two or three amounts (100 and
    more, years aside) a sum, difference, ratio, share in % or average; an amount times a
    small number (rent x 12 months); or two to four such products added up."""
    try:
        x = float(figure)
    except ValueError:
        return False
    numbers = {float(k) for k in known if re.fullmatch(r"\d+(?:\.\d+)?", k)}
    amounts = sorted(v for v in numbers if v >= 100 and not 1900 <= v <= 2100)
    times = sorted(v for v in numbers if 1 < v <= 60)

    def close(a: float) -> bool:
        return abs(a - x) <= max(0.51, abs(x) * 0.002)

    for i, a in enumerate(amounts):
        for b in amounts[i:]:
            pair = [a + b, (a + b) / 2]
            if a != b:
                pair += [abs(a - b), a / b, b / a, 100 * a / b, 100 * b / a]
                pair += [100 * abs(a - b) / a, 100 * abs(a - b) / b]
            if any(close(v) for v in pair):
                return True
    for combo in combinations(amounts, 3):
        if close(sum(combo)) or close(sum(combo) / 3):
            return True
    products = sorted({a * m for a in amounts for m in times} | set(amounts))
    if any(close(p) for p in products):
        return True
    for size in (2, 3, 4):
        for group in combinations(products, size):
            if close(sum(group)):
                return True
    return False


def _sections_for(pages: int) -> tuple[int, int]:
    """How many sections a document of `pages` has (2026-11-09: "at least 4 pages" got 12
    sections and came out at 9 pages)."""
    if pages <= 4:
        return 5, 7
    if pages <= 7:
        return 7, 10
    if pages <= 9:
        return 8, 12
    return 10, 14


#: A row that counts things («عدد المنازل», "number of homes").
_COUNT_LABEL = re.compile(r"^(?:ال)?عدد\b|^number\s+of\b|^count\b", re.IGNORECASE)
_TOTAL_LABEL = re.compile(
    r"^(?:ال)?(?:إجمالي|اجمالي|مجموع|المجموع|الإجمالي)|^total\b", re.IGNORECASE
)


def _one_measure(rows: list[list[str]]) -> bool:
    """The rows measure one thing and can be drawn on one axis: not a count beside amounts
    («عدد المنازل 5000» with «التوفير لكل منزل 150»; 2026-11-09), nor values a hundredfold
    apart."""
    body = [r for r in rows if r and not _TOTAL_LABEL.search(r[0].strip())]
    counts = [bool(_COUNT_LABEL.search(r[0].strip())) for r in body]
    if any(counts) and not all(counts):
        return False
    values = [
        float(c.replace(",", ""))
        for r in body
        for c in r[1:2]
        if _NUMBER.fullmatch(c.replace(",", "")) and float(c.replace(",", "")) > 0
    ]
    return not values or max(values) / min(values) <= 100


#: A manual's last section named loosely: «الأخير», «الخاتمة», «الخلاصة», "Conclusion".
_LOOSE_END = re.compile(
    r"(?<!\w)(?:ال)?(?:أخير|اخير|أخيرة|اخيرة|خاتمة|ختام|ختامية|خلاصة|نهائي|نهائية)(?!\w)"
    r"|^(?:conclusion|closing|final)",  # «التحفظات النهائية» too (6-hard H3)
    re.IGNORECASE,
)


def _same_sources(sources: str) -> list[str]:
    """For sources that are the same text under two names: "«b» is an exact copy of «a»
    (the same document, not another one)"."""
    texts: dict[str, str] = {}
    out = []
    for block in re.split(r"\n+(?=\[[^\]\n]+\]\n)", sources):
        found = re.match(r"\[([^\]\n]+)\]\n(.*)", block, re.DOTALL)
        if not found:
            continue
        name, text = found.group(1).strip(), " ".join(found.group(2).split())
        if len(text) < 40:
            continue
        twin = next((n for n, other in texts.items() if other == text), None)
        if twin is not None:
            out.append(
                f"«{name}» is an exact copy of «{twin}» -- the same document under two names, "
                "not another one; say so, and count it once."
            )
        else:
            texts[name] = text
    return out
