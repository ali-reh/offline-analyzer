# ruff: noqa: RUF001 -- the quotes people type, matched as they are
"""Any formatting Word has, asked in words, kept as rules and put on a Word file (Ali,
2026-11-09: "i want to edit documents the way i want -- add a page break after ..., add
spacing, restyle header 1, font, colors, aligning, basically every possible edit in word").

A rule is one property on one part of the document, flat so a small model can be held
to it with a JSON schema too:

    {"target": "section", "name": "Budget", "prop": "page_break_after", "value": true}
    {"target": "heading1", "name": "", "prop": "font", "value": "Arial"}

Targets: "all", "title", "headings", "heading1" .. "heading3", "body", "tables",
"table_header", "section" (a heading and what is under it, by its heading's words),
"section_heading" (that heading only), "document" (page numbers, header and footer text,
columns).

Properties, on paragraphs: align, space_before, space_after (points), line_spacing
(times), indent_left, indent_right, first_line (centimetres), page_break_before,
page_break_after, keep_with_next, keep_together, border_bottom (a colour, or true),
shading (a colour behind it). On their words: font, size, color, highlight, bold, italic,
underline, strike, caps, small_caps, letter_spacing (points). On the document:
page_numbers ("bottom center", "bottom right", "top right" ... or false), header_text,
footer_text, columns (1-3).

`read` reads the common ways of asking (English, and Arabic for the main ones); the
model is asked for the rest (FORMAT_SCHEMA), and what it says is checked here
(`from_model`). The words and fields of the file are never touched.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: python-docx's paragraph and run wrappers want their story part; reading and
#: setting formatting on the element does not use it.
_NO_PARENT: Any = None

TARGETS = (
    "all", "title", "headings", "heading1", "heading2", "heading3", "body", "tables",
    "table_header", "section", "section_heading", "document",
)  # fmt: skip
PARAGRAPH_PROPS = (
    "align", "space_before", "space_after", "line_spacing", "indent_left", "indent_right",
    "first_line", "page_break_before", "page_break_after", "keep_with_next", "keep_together",
    "border_bottom", "shading",
)  # fmt: skip
RUN_PROPS = (
    "font", "size", "color", "highlight", "bold", "italic", "underline", "strike", "caps",
    "small_caps", "letter_spacing",
)  # fmt: skip
DOCUMENT_PROPS = ("page_numbers", "header_text", "footer_text", "columns")
PROPS = PARAGRAPH_PROPS + RUN_PROPS + DOCUMENT_PROPS
#: What the older look grammar (house_style.look_of, the builder's own rules) already
#: does well; a clause asking only these, of the parts it knows, is left to it.
_OLD_PROPS = frozenset(
    {"font", "size", "color", "bold", "italic", "align", "line_spacing", "columns"}
)
_OLD_TARGETS = frozenset({"all", "title", "headings", "body", "table_header", "section"})

#: The JSON a model answers with when the rules cannot read a request.
FORMAT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "rules": {
            "type": "array",
            "maxItems": 16,
            "items": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": list(TARGETS)},
                    "name": {"type": "string", "maxLength": 80},
                    "prop": {"type": "string", "enum": list(PROPS)},
                    "value": {"type": "string", "maxLength": 120},
                },
                "required": ["target", "name", "prop", "value"],
            },
        },
        "question": {"type": "string"},
    },
    "required": ["rules"],
}

_HIGHLIGHTS = {
    "yellow": "YELLOW", "green": "BRIGHT_GREEN", "bright green": "BRIGHT_GREEN",
    "cyan": "TURQUOISE", "turquoise": "TURQUOISE", "light blue": "TURQUOISE", "pink": "PINK",
    "magenta": "PINK", "blue": "BLUE", "red": "RED", "dark blue": "DARK_BLUE", "navy":
    "DARK_BLUE", "teal": "TEAL", "dark green": "GREEN", "violet": "VIOLET", "purple": "VIOLET",
    "dark red": "DARK_RED", "dark yellow": "DARK_YELLOW", "grey": "GRAY_25", "gray": "GRAY_25",
    "light grey": "GRAY_25", "light gray": "GRAY_25", "dark grey": "GRAY_50",
    "dark gray": "GRAY_50", "black": "BLACK",
}  # fmt: skip


@dataclass
class Read:
    """What a request asks of the formatting: the rules, the sections it named that the
    document does not have, and whether it asked something formatting-like the rules
    could not read (then the model is asked)."""

    rules: list[dict[str, Any]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    #: The part the clause was about: what "it" means in the next one ("double-space
    #: the summary and justify it").
    last: tuple[str, str] | None = None


# --- reading ------------------------------------------------------------------------------

_NUMBER = r"(\d+(?:[.,]\d+)?)"
_LEVEL_WORDS = {"1": 1, "one": 1, "first": 1, "2": 2, "two": 2, "second": 2, "3": 3,
                "three": 3, "third": 3}  # fmt: skip
_HEADING_LEVEL = re.compile(
    r"\b(?:heading|header|h|title)\s*-?\s*(1|2|3|one|two|three)\b"
    r"|\b(first|second|third)[- ]level\s+(?:headings?|headers?|titles?)\b"
)
_PAGE_BREAK = re.compile(
    r"\b(?P<no>remove|delete|take out|no)?\s*(?:the\s+|a\s+)?(?:page\s*break|new\s+page)s?\s+"
    r"(?P<where>before|after|above|below|under|ahead of|following)\s+(?P<what>.+)$"
)
_ON_NEW_PAGE = re.compile(
    r"^(?:please\s+)?(?:start|begin|put|move|place)\s+(?P<what>.+?)\s+(?:on|onto|at|to)\s+"
    r"(?:a\s+)?(?:new|separate|its own|the next)\s+page\b"
    r"|^(?P<what2>.+?)\s+(?:should\s+)?(?:start|begin)s?\s+(?:on\s+)?(?:a\s+)?new\s+page\b"
)
_EVERY_HEADING_PAGE = re.compile(
    r"\b(?:each|every|all)\s+(?:section|heading|chapter)s?\s+(?:on|starts?\s+on|begins?\s+on)\s+"
    r"(?:a\s+)?new\s+page\b|\bpage\s*break\s+before\s+(?:each|every|all)\s+(?:section|heading)s?\b"
)
_PAGE_NUMBERS = re.compile(
    r"\b(?P<no>remove|delete|no|without|hide|take out)?\s*(?:the\s+)?page\s*numbers?\b"
    r"|\bnumber\s+the\s+pages\b"
)
_HEADER_FOOTER_TEXT = re.compile(
    r"\b(?P<part>header|footer)\b(?!\s*-?\s*(?:[123]|one|two|three)\b).*?"
    r"(?:saying|that says|reading|with the (?:text|words?)|to say)\s+"
    r"[\"'“‘]?(?P<text>[^\"'”’]+?)[\"'”’]?\s*$"
    r"|[\"'“‘](?P<text2>[^\"'”’]+)[\"'”’]\s+(?:in|to|on|as|into)\s+(?:the\s+)?"
    r"(?P<part2>header|footer)\b"
    r"|\b(?:put|add|write|place|insert)\s+(?:the\s+)?(?:words?|text|line)?\s*[\"'“‘]?"
    r"(?P<text3>[^\"'”’]+?)[\"'”’]?\s+(?:in|into|on|at)\s+(?:the\s+)?(?P<part3>header|footer)\b",
    re.IGNORECASE,
)
_REMOVE_HEADER_FOOTER = re.compile(r"\b(?:remove|delete|clear)\s+(?:the\s+)?(header|footer)\b")
_COLUMNS = re.compile(r"\b(one|two|three|1|2|3)[- ]columns?\b|\bcolumns?\s*:?\s*(1|2|3)\b")

# Arabic, said as it is: the page breaks, page numbers and the heading levels.
_AR_PAGE_BREAK = re.compile(
    # «حط فاصل صفحات بعد المقدمة» (the plural, 2026-11-09: nothing was done), «شيل فاصل
    # الصفحة بعد ...».
    r"(?:(?P<no>شيل|شيلي|احذف|إحذف|ازل|أزل|الغ|إلغ)\s+)?"
    r"(?:فاصل\s+(?:ال)?صفح(?:[ةه]|ات)|صفح[ةه]\s+جديد[ةه])\s+(?P<where>بعد|قبل)\s+(?P<what>.+)$"
)
#: «خلي كل قسم يبلش بصفحة جديدة», «كل الأقسام بصفحة جديدة».
_AR_EVERY_HEADING_PAGE = re.compile(
    r"(?:كل|جميع)\s+(?:ال)?(?:قسم|أقسام|اقسام|عنوان|عناوين|فصل|فصول)\S*\s+.*?صفح[ةه]\s+جديد[ةه]"
    r"|فاصل\s+(?:ال)?صفح(?:[ةه]|ات)\s+قبل\s+(?:كل|جميع)\s+(?:ال)?(?:قسم|أقسام|اقسام|عناوين)"
)
_AR_ON_NEW_PAGE = re.compile(
    r"(?:ابدأ|ابدا|ضع|انقل)\s+(?P<what>.+?)\s+(?:في|على)\s+صفح[ةه]\s+جديد[ةه]"
)
_AR_PAGE_NUMBERS = re.compile(r"(?P<no>احذف|ازل|أزل|بدون)?\s*(?:ارقام|أرقام)\s+(?:ال)?صفحات")
_AR_HEADING_LEVEL = re.compile(
    r"(?:العنوان|عنوان)\s+(?:من\s+)?(?:المستوى\s+)?(الاول|الأول|1|الثاني|2|الثالث|3)"
)
_AR_LEVELS = {"الاول": 1, "الأول": 1, "1": 1, "الثاني": 2, "2": 2, "الثالث": 3, "3": 3}

_FONTS = (
    "times new roman", "arial", "calibri", "cambria", "georgia", "garamond", "helvetica",
    "verdana", "tahoma", "segoe ui", "aptos", "trebuchet ms", "courier new", "book antiqua",
    "palatino linotype", "century gothic", "traditional arabic", "simplified arabic",
    "arabic typesetting", "sakkal majalla", "amiri", "noto naskh arabic", "dubai", "lato",
    "roboto", "open sans", "constantia", "candara", "corbel", "consolas", "gill sans",
)  # fmt: skip
_FONT_SAID = re.compile(r"\b(" + "|".join(re.escape(f) for f in _FONTS) + r")\b")


def read(request: str, outline: Sequence[str] = ()) -> Read:
    """The formatting `request` asks for, against the document's headings `outline`."""
    from offline_analyzer.builder.rules import clauses

    out = Read()
    previous: tuple[str, str] | None = None
    for clause in clauses(request) or [request]:
        found = read_clause(clause, outline, previous)
        previous = found.last or previous
        out.rules += found.rules
        out.missing += found.missing
        out.unread += found.unread
    out.rules = merged([], out.rules)
    return out


def read_clause(
    clause: str, outline: Sequence[str] = (), previous: tuple[str, str] | None = None
) -> Read:
    """One clause: rules when it asks formatting the older look grammar does not do (a
    page break, underline, a heading level, a section's spacing ...), else nothing."""
    out = Read()
    text = " ".join(clause.strip().split())
    lower = text.casefold().rstrip(" .!")
    if not lower:
        return out
    # --- page breaks ---
    every = _EVERY_HEADING_PAGE.search(lower) or _AR_EVERY_HEADING_PAGE.search(text)
    if every:
        out.rules.append(_rule("headings", "", "page_break_before", True))
        return out
    found = _PAGE_BREAK.search(lower) or _AR_PAGE_BREAK.search(text)
    if found:
        where = found.group("where")
        after = where in ("after", "below", "under", "following", "بعد")
        removing = bool(found.groupdict().get("no"))
        name = _section_named(found.group("what"), outline)
        if name is None:
            out.missing.append(_bare(found.group("what")))
            return out
        prop = "page_break_after" if after else "page_break_before"
        part = "section" if after else "section_heading"
        out.rules.append(_rule(part, name, prop, not removing))
        return out
    found = _ON_NEW_PAGE.search(lower) or _AR_ON_NEW_PAGE.search(text)
    if found:
        what = found.groupdict().get("what") or found.groupdict().get("what2") or ""
        name = _section_named(what, outline)
        if name is None:
            out.missing.append(_bare(what))
            return out
        out.rules.append(_rule("section_heading", name, "page_break_before", True))
        return out
    # --- the page's furniture ---
    found = _PAGE_NUMBERS.search(lower)
    arabic_numbers = _AR_PAGE_NUMBERS.search(text)
    if found or arabic_numbers:
        off = bool((found and found.group("no")) or (arabic_numbers and arabic_numbers.group("no")))
        place = "bottom center"
        if not off:
            vertical = "top" if re.search(r"\b(?:top|header|above)\b", lower) else "bottom"
            side = (
                "right" if re.search(r"\bright\b", lower)
                else "left" if re.search(r"\bleft\b", lower) else "center"
            )  # fmt: skip
            place = f"{vertical} {side}"
        out.rules.append(_rule("document", "", "page_numbers", False if off else place))
    # "put CONFIDENTIAL in the header and number the pages": both, in one clause.
    words_in = _HEADER_FOOTER_TEXT.search(_PAGE_NUMBERS.sub(" ", text))
    if words_in:
        part = words_in.group("part") or words_in.group("part2") or words_in.group("part3") or ""
        words = words_in.group("text") or words_in.group("text2") or words_in.group("text3") or ""
        words = re.sub(r"\s+and\s*$", "", words.strip())
        if part and words:
            out.rules.append(_rule("document", "", f"{part.casefold()}_text", words))
    if out.rules:
        return out
    found = _REMOVE_HEADER_FOOTER.search(lower)
    if found:
        out.rules.append(_rule("document", "", f"{found.group(1)}_text", ""))
        return out
    # --- a part, and what it should look like ---
    from offline_analyzer.builder.look_words import in_english

    english = in_english(text) or ""
    # «لون رأس الجدول رمادي»: the part read in the rules' English too ("table header").
    target, name = _target_of(f"{lower} {english.casefold()}".strip(), text, outline)
    inherited = False
    if (
        previous is not None
        and target in (None, "all")
        and re.search(r"\b(?:it|them|this|those|its)\b|(?<!\w)(?:ه|ها)$", lower)
        and not re.search(r"\b(?:everything|whole|entire|document)\b", lower)
    ):
        target, name = previous  # "... and justify it": the part just named
        inherited = True
    props = _props(lower, text)
    if not props:
        return out
    if target not in (None, "missing"):
        out.last = (target, name)
    if target is None:
        if not any(p in _NEEDS_NO_TARGET for p, _ in props):
            return out
        target = "all"
    if target == "missing":
        if any(p not in _OLD_PROPS for p, _ in props):
            out.missing.append(name)  # else the older grammar says it is not there
        return out
    new_kind = inherited or target not in _OLD_TARGETS or any(p not in _OLD_PROPS for p, _ in props)
    if target in ("section", "section_heading") and any(p == "line_spacing" for p, _ in props):
        new_kind = True  # a section's own line spacing: only the rules here do it
    if not new_kind:
        return out  # the older grammar's to do: "make the headings blue"
    for prop, value in props:
        if prop == "columns":
            out.rules.append(_rule("document", "", "columns", value))
        else:
            out.rules.append(_rule(target, name, prop, value))
    return out


#: Properties that can be asked of the whole document without naming a part.
_NEEDS_NO_TARGET = frozenset({"underline", "strike", "highlight", "letter_spacing", "columns"})


def _rule(target: str, name: str, prop: str, value: Any) -> dict[str, Any]:
    return {"target": target, "name": name, "prop": prop, "value": value}


def _bare(what: str) -> str:
    """ "the budget section." -> "budget": the words that name a part."""
    what = re.sub(r"^(?:the|a|an|my|our|this)\s+", "", what.strip(" .!\"'“”«»"), flags=re.I)
    what = re.sub(
        r"\s+(?:section|part|heading|header|chapter|title|table|paragraph)s?$", "", what, flags=re.I
    )
    what = re.sub(
        r"^(?:section|part|heading|chapter)\s+(?:called|named|titled)?\s*", "", what, flags=re.I
    )
    return re.sub(r"^(?:ال)?(?:قسم|جزء|فقر[ةه]|عنوان)\s+", "", what).strip(" .!\"'“”«»")


def _section_named(what: str, outline: Sequence[str]) -> str | None:
    """The heading of `outline` that `what` names -- in any case or Arabic spelling, in
    part ("budget" for "Budget and costs"), or by place ("the second section")."""
    from offline_analyzer.templates.word_look import _one_spelling

    said = _bare(what)
    if not said or not outline:
        return None
    place = re.fullmatch(
        r"(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last)", said.casefold()
    )
    if place:
        order = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth",
                 "ninth", "tenth")  # fmt: skip
        word = place.group(1)
        n = len(outline) - 1 if word == "last" else order.index(word)
        return outline[n] if 0 <= n < len(outline) else None
    wanted = _one_spelling(said)
    for heading in outline:
        if _one_spelling(heading) == wanted:
            return heading
    for heading in outline:
        own = _one_spelling(heading)
        if own.startswith(wanted) or re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", own):
            return heading
    words = set(re.findall(r"\w{3,}", wanted))
    best = [h for h in outline if words and words <= set(re.findall(r"\w{3,}", _one_spelling(h)))]
    if len(best) == 1:
        return best[0]
    if _INTRODUCTION.fullmatch(said.strip()):
        # "the introduction" with none so named: the section that opens the document's body
        # -- «الخلفية…», «مدخل», "Background" (5-after A4).
        return next((h for h in outline if _OPENS.search(h)), None)
    return None


#: "the introduction", «المقدمة».
_INTRODUCTION = re.compile(r"(?:the\s+)?intro(?:duction)?|(?:ال)?مقدم[ةه]", re.IGNORECASE)
#: What an introduction is called otherwise.
_OPENS = re.compile(
    r"مقدم[ةه]|مدخل|تمهيد|خلفي[ةه]|نظر[ةه] عام[ةه]|introduction|background|overview",
    re.IGNORECASE,
)


_NOT_A_NAME = frozenset(
    {"table", "header", "footer", "page", "text", "body", "each", "every", "all", "this", "that",
     "next", "new", "whole", "first", "same", "other"}
)  # fmt: skip


def _target_of(lower: str, text: str, outline: Sequence[str]) -> tuple[str | None, str]:
    """The part a clause is about: (target, name) -- name for a section."""
    from offline_analyzer.templates.word_look import _one_spelling

    level = _HEADING_LEVEL.search(lower)
    if level:
        n = _LEVEL_WORDS[level.group(1) or level.group(2)]
        return f"heading{n}", ""
    arabic_level = _AR_HEADING_LEVEL.search(text)
    if arabic_level:
        return f"heading{_AR_LEVELS[arabic_level.group(1)]}", ""
    # A heading of the document said in its own words: "underline Budget", "the budget
    # heading" -- the longest one said.
    folded = _one_spelling(text)
    said = sorted(
        (
            h
            for h in outline
            if len(h) > 2 and re.search(rf"(?<!\w){re.escape(_one_spelling(h))}(?!\w)", folded)
        ),
        key=len,
        reverse=True,
    )
    if said:
        heading_only = re.search(
            rf"{re.escape(_one_spelling(said[0]))}\s+(?:heading|title)\b|\b(?:heading|title) of\b",
            folded,
        )
        return ("section_heading" if heading_only else "section"), said[0]
    named = re.search(
        r"\b(?:the|my|our|this)\s+(?P<name>[\w&'-]+(?:\s+[\w&'-]+){0,3}?)\s+(?P<kind>section|part|chapter|heading)\b",
        lower,
    ) or re.search(
        r"\b(?:section|heading|part)\s+(?:called|named|titled)\s+(?P<name>[\w\s&'-]{2,60})", lower
    )
    if named and named.group("name").split()[0] not in _NOT_A_NAME:
        name = _section_named(named.group("name"), outline)
        kind = named.groupdict().get("kind") or "section"
        if name is not None:
            return ("section_heading" if kind == "heading" else "section"), name
        if outline:
            return "missing", _bare(named.group("name"))
    arabic_section = re.search(r"(?:ال)?قسم\s+(?P<name>[^\s،,.]+(?:\s+[^\s،,.]+)?)", text)
    if arabic_section:
        name = _section_named(arabic_section.group("name"), outline)
        if name is not None:
            return "section", name
    if re.search(r"\btable (?:header|heading)s?\b|\bheader rows?\b", lower):
        return "table_header", ""
    if re.search(r"\btables?\b|(?<!\w)(?:ال)?جد(?:ول|اول)(?!\w)", lower):
        return "tables", ""
    if re.search(
        r"\b(?:headings|headers|section titles|section headings|subheadings)\b"
        r"|(?<!\w)العناوين(?!\w)",
        lower,
    ):
        return "headings", ""
    if re.search(r"\b(?:main )?title\b|(?<!\w)العنوان الرئيسي(?!\w)", lower):
        return "title", ""
    if re.search(
        r"\b(?:body|body text|text|paragraphs|content)\b|(?<!\w)(?:ال)?(?:نص|فقرات)(?!\w)", lower
    ):
        return "body", ""
    if re.search(
        r"\b(?:everything|the whole document|the document|all of it|the entire document|it)\b",
        lower,
    ):
        return "all", ""
    return None, ""


def _number_near(
    said: str, span: tuple[int, int], before: int = 14, after: int = 40
) -> float | None:
    """The number said just after a phrase ("space after the budget section 18 pt"), else
    just before it ("add 12pt space after ...")."""
    found = re.search(_NUMBER, said[span[1] : span[1] + after])
    if found is None:
        found = re.search(
            _NUMBER + r"\s*(?:pt|pts|points?|cm)?\s*$", said[max(0, span[0] - before) : span[0]]
        )
    return float(found.group(1).replace(",", ".")) if found else None


def _colour_after(said: str, end: int, names: Sequence[str]) -> tuple[str | None, int]:
    """A colour named right after `end` ("highlight in yellow"): (name, where it ends)."""
    rest = said[end:]
    lead = re.match(r"\s*(?:(?:it|them|in|with|to|colou?r|of)\s+)*", rest)
    start = end + (lead.end() if lead else 0)
    tail = said[start:]
    name = next(
        (c for c in sorted(names, key=len, reverse=True) if re.match(rf"{re.escape(c)}\b", tail)),
        None,
    )
    return name, start + (len(name) if name else 0)


def _props(lower: str, text: str) -> list[tuple[str, Any]]:
    """(property, value) pairs a clause asks for."""
    from offline_analyzer.builder.look_words import in_english

    COLORS = _colours()

    english = in_english(text) or ""
    said = f"{lower} {english.casefold()}" if english else lower
    found: list[tuple[str, Any]] = []
    no = r"(?:not|no longer|un|remove(?: the)?|without|no)\s*-?\s*"

    def flag(prop: str, pattern: str) -> None:
        if re.search(no + f"(?:{pattern})", said):
            found.append((prop, False))
        elif re.search(pattern, said):
            found.append((prop, True))

    flag("underline", r"\bunderline(?:d|s)?\b|(?<!\w)(?:تحته?\s+خط|مسطر)")
    flag("strike", r"\bstrike[- ]?(?:through|out)\b|\bstrikethrough\b|\bcrossed[- ]out\b")
    flag("small_caps", r"\bsmall[- ]caps\b")
    if not any(p == "small_caps" for p, _ in found):
        flag(
            "caps",
            r"\ball[- ]caps\b|\b(?:all )?upper[- ]?case\b|\bcapital letters\b|\bcapitali[sz]ed?\b",
        )
    flag("bold", r"\bbold(?:ed)?\b|(?<!\w)عريض")
    flag("italic", r"\bitalic(?:s|i[sz]ed?)?\b|(?<!\w)مائل")
    flag("keep_together", r"\bkeep\b.*\btogether\b|\b(?:on|in) one page\b.*\bkeep\b")
    flag("keep_with_next", r"\bkeep\b.*\bwith (?:the )?next\b")
    cut: list[tuple[int, int]] = []  # what is said of something else than the words' colour
    highlight = re.search(r"\bhighlight(?:ed|s|ing)?\b", said)
    if highlight and not re.search(no + r"highlight", said):
        name, end = _colour_after(said, highlight.end(), list(_HIGHLIGHTS))
        start = highlight.start()
        if name is None:  # "a yellow highlight"
            before = said[:start].rstrip()
            name = next(
                (c for c in sorted(_HIGHLIGHTS, key=len, reverse=True) if before.endswith(c)), None
            )
            start = len(before) - len(name) if name else start
            end = highlight.end()
        if name is None:  # "highlight the budget section in yellow"
            names = "|".join(re.escape(c) for c in sorted(_HIGHLIGHTS, key=len, reverse=True))
            later = re.search(rf"\b(?:in|with)\s+({names})\b", said[highlight.end() :])
            if later:
                name = later.group(1)
                cut.append((highlight.end() + later.start(), highlight.end() + later.end()))
        found.append(("highlight", name or "yellow"))
        cut.append((start, end))
    elif highlight:
        found.append(("highlight", False))
        cut.append(highlight.span())
    shading = re.search(r"\b(?:background|shading|shaded|fill(?:ed)?)\b", said)
    if shading:
        name, end = _colour_after(said, shading.end(), list(COLORS))
        start = shading.start()
        if name is None:  # "on a dark blue background"
            before = said[:start].rstrip()
            name = next(
                (c for c in sorted(COLORS, key=len, reverse=True) if before.endswith(c)), None
            )
            start, end = (len(before) - len(name) if name else start), shading.end()
        if name:
            found.append(("shading", COLORS[name]))
            cut.append((start, end))
    border = re.search(
        r"\b(?:line|border|rule)\s+(?:under|below|beneath)\b|\bbottom border\b"
        r"|\bborder at the bottom\b",
        said,
    )
    if border:
        # "a line under the headings in navy": the colour said after it is the line's.
        name = next(
            (
                c
                for c in sorted(COLORS, key=len, reverse=True)
                if re.search(rf"\b{re.escape(c)}\b", said[border.end() :])
            ),
            None,
        )
        found.append(("border_bottom", COLORS[name] if name else True))
        if name:
            where = re.search(rf"\b{re.escape(name)}\b", said[border.end() :])
            assert where is not None
            cut.append((border.end() + where.start(), border.end() + where.end()))
    # spacing first: its numbers are not sizes
    for prop, pattern in (
        ("space_before", r"\b(?:space|spacing|gap|room)\s+(?:before|above)\b"),
        ("space_after", r"\b(?:space|spacing|gap|room)\s+(?:after|below|under)\b"),
    ):
        spaced = re.search(pattern, said)
        if spaced:
            amount = _number_near(said, spaced.span())
            if re.search(r"\b(?:no|remove(?: the)?|zero)\s+(?:space|spacing|gap)", said):
                found.append((prop, 0.0))
            else:
                found.append((prop, amount if amount is not None and amount <= 96 else 12.0))
            ahead = re.search(_NUMBER + r"\s*(?:pt|pts|points?)?\s*$", said[: spaced.start()])
            cut.append(
                (ahead.start() if ahead else spaced.start(), min(len(said), spaced.end() + 40))
            )
    line = re.search(
        rf"\b(?:line spacing|line height)\s*(?:to\s+|of\s+)?{_NUMBER}"
        r"|\b(single|double)[- ]spac(?:e|ed|ing)\b",
        said,
    )
    if line:
        value = line.group(1)
        found.append(
            (
                "line_spacing",
                float(value.replace(",", "."))
                if value
                else (2.0 if line.group(2) == "double" else 1.0),
            )
        )
        cut.append(line.span())
    first = re.search(r"\bfirst[- ]line indent(?:ation)?\b", said)
    indent = first or re.search(r"\bindent(?:ed|ation|s)?\b", said)
    if indent:
        amount = _number_near(said, indent.span())
        if re.search(no + r"indent", said):
            amount = 0.0
        found.append(
            ("first_line" if first else "indent_left", amount if amount is not None else 1.27)
        )
        cut.append((indent.start(), min(len(said), indent.end() + 40)))
    letter = re.search(r"\b(?:letter|character) spacing\b", said)
    if letter:
        amount = _number_near(said, letter.span())
        found.append(("letter_spacing", amount if amount is not None else 1.0))
        cut.append((letter.start(), min(len(said), letter.end() + 20)))
    columns = _COLUMNS.search(said)
    if columns:
        word = columns.group(1) or columns.group(2)
        found.append(
            (
                "columns",
                {"one": 1, "two": 2, "three": 3}.get(word, int(word) if word.isdigit() else 1),
            )
        )
        cut.append(columns.span())
    level = _HEADING_LEVEL.search(said)
    if level:
        cut.append(level.span())  # the 1 of "heading 1" is no size
    rest = said
    for start, end in sorted(cut, reverse=True):
        rest = rest[: max(0, start)] + " " + rest[end:]
    # sizes and fonts, in what is left
    font = _FONT_SAID.search(rest)
    size = re.search(
        rf"\b(?:size|font size)\s*(?:to\s+|of\s+)?{_NUMBER}\b|\b{_NUMBER}\s*(?:pt|pts|points?)\b",
        rest,
    )
    if size is None and (font or level):
        # "header 1 to Arial 16 blue": a bare number beside a font is its size.
        size = re.search(
            r"(?<![\w.,])(\d{1,2}(?:[.,]5)?)(?![\w.%]|\s*(?:cm|mm|in|inch|x|times)\b)", rest
        )
    if size:
        value = float(next(g for g in size.groups() if g).replace(",", "."))
        if 6 <= value <= 72:
            found.append(("size", value))
    if font:
        found.append(("font", font.group(1).title().replace("Ui", "UI").replace("Ms", "MS")))
    colour_word = next(
        (
            c
            for c in sorted(COLORS, key=len, reverse=True)
            if re.search(rf"\b{re.escape(c)}\b", rest)
        ),
        None,
    )
    if colour_word:
        found.append(("color", COLORS[colour_word]))
    align = re.search(r"\b(cent(?:er|re)(?:ed)?|left|right|justif(?:y|ied))\b", rest)
    if align and re.search(
        r"\balign|\bcent(?:er|re)|\bjustif|\b(?:to the )?(?:left|right)\b", rest
    ):
        word = align.group(1)
        if not re.search(r"\b(?:margin|column)", rest):
            found.append(
                (
                    "align",
                    "center"
                    if word.startswith("cent")
                    else "justify"
                    if word.startswith("justif")
                    else word,
                )
            )
    return list(dict.fromkeys(found))


def _colours() -> dict[str, str]:
    """The builder's colour names, and white and yellow besides (text on a background)."""
    from offline_analyzer.builder.ops import COLORS

    return {**COLORS, "white": "#FFFFFF", "yellow": "#FFFF00", "light blue": "#DEEAF6"}


def from_model(raw: object, outline: Sequence[str] = ()) -> list[dict[str, Any]]:
    """The rules in a model's reply, each checked: a known target and property, a value
    of the right kind, a section the document has."""
    items = raw.get("rules") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    kept: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        target, prop = str(item.get("target", "")).strip(), str(item.get("prop", "")).strip()
        if target not in TARGETS or prop not in PROPS:
            continue
        name = str(item.get("name") or "").strip()
        if target in ("section", "section_heading"):
            found = _section_named(name, outline)
            if found is None:
                continue
            name = found
        value = _value(prop, item.get("value"))
        if value is None:
            continue
        kept.append(_rule("document" if prop in DOCUMENT_PROPS else target, name, prop, value))
    return merged([], kept)


def _value(prop: str, raw: object) -> Any:
    """`raw` as the value `prop` takes; None when it is not one."""
    COLORS = _colours()

    text = str(raw).strip() if raw is not None else ""
    folded = text.casefold()
    if prop in ("bold", "italic", "underline", "strike", "caps", "small_caps", "page_break_before",
                "page_break_after", "keep_with_next", "keep_together"):  # fmt: skip
        if isinstance(raw, bool):
            return raw
        return folded in ("true", "yes", "on", "1", "")
    if prop in ("size", "space_before", "space_after", "line_spacing", "indent_left",
                "indent_right", "first_line", "letter_spacing"):  # fmt: skip
        number = re.search(r"-?\d+(?:[.,]\d+)?", text)
        return float(number.group(0).replace(",", ".")) if number else None
    if prop in ("color", "shading", "border_bottom"):
        if prop == "border_bottom" and folded in ("true", "yes", "on", ""):
            return True
        if folded in ("false", "none", "no", "off"):
            return False
        if folded in COLORS:
            return COLORS[folded]
        found = re.fullmatch(r"#?([0-9a-f]{6})", folded)
        return f"#{found.group(1).upper()}" if found else None
    if prop == "highlight":
        if folded in ("false", "none", "no", "off"):
            return False
        return folded if folded in _HIGHLIGHTS else "yellow"
    if prop == "align":
        word = {"centre": "center", "centered": "center", "justified": "justify"}.get(
            folded, folded
        )
        return word if word in ("left", "right", "center", "justify") else None
    if prop == "columns":
        number = re.search(r"[123]", text)
        return int(number.group(0)) if number else None
    if prop == "page_numbers":
        if folded in ("false", "none", "no", "off", "remove"):
            return False
        return (
            folded
            if re.fullmatch(r"(?:top|bottom) (?:left|center|right)", folded)
            else "bottom center"
        )
    if prop == "font":
        return text[:60] if text else None
    if prop in ("header_text", "footer_text"):
        return text[:200]
    return None


def merged(old: Sequence[dict[str, Any]], new: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """`old` with `new` over it: one rule per part and property, the later one kept."""
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for rule in [*old, *new]:
        key = (rule["target"], (rule.get("name") or "").casefold(), rule["prop"])
        out.pop(key, None)
        out[key] = dict(rule)
    return list(out.values())


def describe(rule: dict[str, Any]) -> str:
    """One rule in words: "page break after “Budget”", "Heading 1 font Arial"."""
    target, name, prop, value = rule["target"], rule.get("name") or "", rule["prop"], rule["value"]
    part = {
        "all": "everything", "title": "the title", "headings": "headings", "heading1": "Heading 1",
        "heading2": "Heading 2", "heading3": "Heading 3", "body": "the text", "tables": "tables",
        "table_header": "table headers", "section": f"“{name}”",
        "section_heading": f"the “{name}” heading",
        "document": "the document",
    }.get(target, target)  # fmt: skip
    if prop == "page_break_after":
        return f"page break after “{name}”" if value else f"no page break after “{name}”"
    if prop == "page_break_before":
        where = f"“{name}”" if name else part
        return f"{where} starts on a new page" if value else f"no page break before {where}"
    if prop == "page_numbers":
        return f"page numbers at the {value}" if value else "no page numbers"
    if prop in ("header_text", "footer_text"):
        which = prop.split("_")[0]
        return f"{which}: “{value}”" if value else f"{which} text removed"
    if prop == "columns":
        return f"{value} column{'s' if value != 1 else ''}"
    words = {
        "space_before": "space before", "space_after": "space after",
        "line_spacing": "line spacing",
        "indent_left": "indent", "indent_right": "right indent", "first_line": "first-line indent",
        "keep_with_next": "kept with the next paragraph", "keep_together": "kept together",
        "border_bottom": "line under it", "small_caps": "small caps", "caps": "all caps",
        "letter_spacing": "letter spacing", "strike": "strikethrough",
    }.get(prop, prop)  # fmt: skip
    if isinstance(value, bool):
        return f"{part}: {words}" if value else f"{part}: no {words}"
    unit = {"space_before": " pt", "space_after": " pt", "size": " pt", "letter_spacing": " pt",
            "indent_left": " cm", "indent_right": " cm",
            "first_line": " cm"}.get(prop, "")  # fmt: skip
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f"{part}: {words} {value}{unit}"


# --- putting it on ----------------------------------------------------------------------------


def apply(path: Path, rules: Sequence[dict[str, Any]]) -> list[str]:
    """`rules` put on the Word file at `path`, in place; what was done, in words."""
    from docx import Document

    if not rules:
        return []
    document = Document(str(path))
    done = apply_document(document, rules)
    document.save(str(path))
    return done


def apply_document(document: Any, rules: Sequence[dict[str, Any]]) -> list[str]:
    """`rules` put on an open python-docx Document; what was done, in words. A rule
    whose section is not in the document is passed over."""
    done: list[str] = []
    for rule in rules:
        try:
            if _apply_one(document, rule):
                done.append(describe(rule))
        except (ValueError, KeyError, AttributeError, TypeError):
            continue
    return done


@dataclass
class _Para:
    element: Any
    kind: str  # "title" | "heading" | "body" | "table"
    level: int  # 0 title, 1-9 a heading's level, 99 not a heading


def _paragraphs(document: Any) -> list[_Para]:
    from offline_analyzer.templates.word_look import _kinds, _style_id

    styles = {s.style_id: (s.name or "") for s in document.styles}
    out: list[_Para] = []
    for element, kind in _kinds(document):
        level = 99
        if kind == "title":
            level = 0
        elif kind == "heading":
            name = styles.get(_style_id(element) or "", "")
            found = re.search(r"(\d)", name) if re.match(r"(?i)heading", name) else None
            level = int(found.group(1)) if found else 1
        out.append(_Para(element, kind, level))
    return out


def _text(element: Any) -> str:
    from docx.oxml.ns import qn

    return "".join(t.text or "" for t in element.iter(qn("w:t"))).strip()


def _span(paras: list[_Para], name: str, heading_only: bool) -> tuple[int, int] | None:
    """[start, end) of the section whose heading is `name`."""
    from offline_analyzer.templates.word_look import _one_spelling

    wanted = _one_spelling(name)
    start = next(
        (
            n
            for n, p in enumerate(paras)
            if p.kind in ("heading", "title") and _one_spelling(_text(p.element)) == wanted
        ),
        None,
    )
    if start is None:
        return None
    if heading_only:
        return start, start + 1
    level = paras[start].level
    end = next(
        (
            n
            for n in range(start + 1, len(paras))
            if paras[n].kind in ("heading", "title") and paras[n].level <= max(level, 1)
        ),
        len(paras),
    )
    return start, end


def _chosen(document: Any, paras: list[_Para], rule: dict[str, Any]) -> list[_Para]:
    target, name = rule["target"], rule.get("name") or ""
    if target == "all":
        return paras
    if target == "title":
        return [p for p in paras if p.kind == "title"]
    if target == "headings":
        return [p for p in paras if p.kind == "heading"]
    if target.startswith("heading") and target[-1].isdigit():
        return [p for p in paras if p.kind == "heading" and p.level == int(target[-1])]
    if target == "body":
        return [p for p in paras if p.kind == "body"]
    if target == "tables":
        return [p for p in paras if p.kind == "table"]
    if target == "table_header":
        rows = []
        for table in document.tables:
            if len(table.rows) >= 2:
                rows += [c._tc for c in table.rows[0].cells]
        cells = {id(c) for c in rows}
        return [
            p
            for p in paras
            if p.kind == "table" and any(id(a) in cells for a in p.element.iterancestors())
        ]
    if target in ("section", "section_heading"):
        span = _span(paras, name, target == "section_heading")
        return paras[span[0] : span[1]] if span else []
    return []


def _apply_one(document: Any, rule: dict[str, Any]) -> bool:
    prop, value = rule["prop"], rule["value"]
    if prop in DOCUMENT_PROPS:
        return _document_prop(document, prop, value)
    paras = _paragraphs(document)
    if prop == "page_break_after":
        return _break_after(document, paras, rule.get("name") or "", bool(value))
    chosen = _chosen(document, paras, rule)
    if not chosen:
        return False
    first_alone = rule["target"] == "headings" and prop == "page_break_before" and value
    if first_alone and _first_on_page(paras, chosen[0]):
        chosen = chosen[1:]  # not a page with the title alone on it
    if prop == "keep_together":
        for n, para in enumerate(chosen):
            fmt = _format(para.element)
            fmt.keep_together = bool(value)
            if n < len(chosen) - 1:
                fmt.keep_with_next = bool(value)
        return True
    for para in chosen:
        if prop in PARAGRAPH_PROPS:
            _paragraph_prop(para.element, prop, value)
        else:
            for run in _runs(para.element):
                _run_prop(run, prop, value)
    if rule["target"].startswith("heading") and rule["target"][-1:].isdigit():
        _style_prop(document, f"Heading {rule['target'][-1]}", prop, value)
    return True


def _first_on_page(paras: list[_Para], para: _Para) -> bool:
    """The first heading with nothing but the title before it: a break there would leave
    the title alone on page one."""
    before = paras[: paras.index(para)]
    return all(p.kind in ("title",) or not _text(p.element) for p in before) or len(before) <= 3


def _format(element: Any) -> Any:
    from docx.text.paragraph import Paragraph

    return Paragraph(element, _NO_PARENT).paragraph_format


def _runs(element: Any) -> list[Any]:
    from docx.oxml.ns import qn
    from docx.text.run import Run

    return [Run(r, _NO_PARENT) for r in element.iter(qn("w:r"))]


def _paragraph_prop(element: Any, prop: str, value: Any) -> None:
    from docx.shared import Cm, Pt

    from offline_analyzer.templates.word_look import _align

    fmt = _format(element)
    if prop == "align":
        _align(element, str(value))
    elif prop == "space_before":
        fmt.space_before = Pt(float(value))
    elif prop == "space_after":
        fmt.space_after = Pt(float(value))
    elif prop == "line_spacing":
        fmt.line_spacing = float(value)
    elif prop == "indent_left":
        fmt.left_indent = Cm(float(value))
    elif prop == "indent_right":
        fmt.right_indent = Cm(float(value))
    elif prop == "first_line":
        fmt.first_line_indent = Cm(float(value))
    elif prop == "page_break_before":
        fmt.page_break_before = bool(value)
    elif prop == "keep_with_next":
        fmt.keep_with_next = bool(value)
    elif prop == "border_bottom":
        _border_bottom(element, value)
    elif prop == "shading":
        _shading(element, value)


_AFTER_PBDR = (
    "w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct",
    "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
    "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
    "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
    "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange",
)  # fmt: skip


def _border_bottom(element: Any, value: Any) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    properties = element.get_or_add_pPr()
    for old in properties.findall(qn("w:pBdr")):
        properties.remove(old)
    if value is False:
        return
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "8")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), str(value).lstrip("#").upper() if isinstance(value, str) else "auto")
    borders.append(bottom)
    properties.insert_element_before(borders, *_AFTER_PBDR)


def _shading(element: Any, value: Any) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    properties = element.get_or_add_pPr()
    for old in properties.findall(qn("w:shd")):
        properties.remove(old)
    if not value:
        return
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), str(value).lstrip("#").upper())
    properties.insert_element_before(shading, *_AFTER_PBDR[1:])


def _run_prop(run: Any, prop: str, value: Any) -> None:
    from docx.enum.text import WD_COLOR_INDEX
    from docx.shared import Pt

    from offline_analyzer.templates.word_look import _run_colour, _run_flag, _run_sz, _set_fonts

    font = run.font
    if prop == "font":
        _set_fonts(run._r, str(value))
    elif prop == "size":
        _run_sz(run._r, float(value))
    elif prop == "color":
        if value:
            _run_colour(run._r, str(value))
    elif prop == "bold":
        _run_flag(run._r, "b", bool(value))
        _run_flag(run._r, "bCs", bool(value))
    elif prop == "italic":
        _run_flag(run._r, "i", bool(value))
        _run_flag(run._r, "iCs", bool(value))
    elif prop == "underline":
        font.underline = bool(value)
    elif prop == "strike":
        font.strike = bool(value)
    elif prop == "caps":
        font.all_caps = bool(value)
    elif prop == "small_caps":
        font.small_caps = bool(value)
    elif prop == "highlight":
        font.highlight_color = getattr(WD_COLOR_INDEX, _HIGHLIGHTS[value]) if value else None
    elif prop == "letter_spacing":
        spacing = run._r.get_or_add_rPr()
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        for old in spacing.findall(qn("w:spacing")):
            spacing.remove(old)
        element = OxmlElement("w:spacing")
        element.set(qn("w:val"), str(int(Pt(float(value)).pt * 20)))
        spacing.insert_element_before(
            element, "w:w", "w:kern", "w:position", "w:sz", "w:szCs", "w:highlight", "w:u",
            "w:effect", "w:bdr", "w:shd", "w:fitText", "w:vertAlign", "w:rtl", "w:cs", "w:em",
            "w:lang", "w:eastAsianLayout", "w:specVanish", "w:oMath",
        )  # fmt: skip


def _style_prop(document: Any, style_name: str, prop: str, value: Any) -> None:
    """A heading level's own style, so a heading added later in Word looks the same."""
    from docx.shared import Pt

    from offline_analyzer.templates.word_look import _rgb, _set_fonts

    try:
        style = document.styles[style_name]
    except KeyError:
        return
    font = style.font
    if prop == "font":
        font.name = str(value)
        _set_fonts(style.element, str(value))
    elif prop == "size":
        font.size = Pt(float(value))
    elif prop == "color" and value:
        font.color.rgb = _rgb(str(value))
    elif prop in ("bold", "italic", "underline", "strike", "small_caps"):
        setattr(font, prop, bool(value))
    elif prop == "caps":
        font.all_caps = bool(value)
    elif prop in ("space_before", "space_after"):
        setattr(style.paragraph_format, prop, Pt(float(value)))
    elif prop == "page_break_before":
        style.paragraph_format.page_break_before = bool(value)
    elif prop == "keep_with_next":
        style.paragraph_format.keep_with_next = bool(value)


def _break_after(document: Any, paras: list[_Para], name: str, on: bool) -> bool:
    """A page break after a section: the paragraph after it starts a new page; after the
    last section, a page-break paragraph at the end."""
    from docx.enum.text import WD_BREAK
    from docx.text.paragraph import Paragraph

    span = _span(paras, name, False)
    if span is None:
        return False
    _, end = span
    if end < len(paras):
        _format(paras[end].element).page_break_before = on
        return True
    last = paras[-1].element
    following = last.getnext()
    if not on:
        if following is not None and _is_break_paragraph(following):
            following.getparent().remove(following)
        return True
    if following is not None and _is_break_paragraph(following):
        return True
    added = last.makeelement(last.tag, {})
    last.addnext(added)
    Paragraph(added, _NO_PARENT).add_run().add_break(WD_BREAK.PAGE)
    return True


def _is_break_paragraph(element: Any) -> bool:
    from docx.oxml.ns import qn

    if element.tag != qn("w:p") or _text(element):
        return False
    return any(b.get(qn("w:type")) == "page" for b in element.iter(qn("w:br")))


def _document_prop(document: Any, prop: str, value: Any) -> bool:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    for section in document.sections:
        if prop == "columns":
            sect = section._sectPr
            cols = sect.find(qn("w:cols"))
            if cols is None:
                cols = OxmlElement("w:cols")
                sect.append(cols)
            cols.set(qn("w:num"), str(int(value)))
            cols.set(qn("w:space"), "708")
            continue
        if prop == "page_numbers":
            for part in (section.header, section.footer):
                for paragraph in part.paragraphs:
                    for fld in paragraph._p.findall(qn("w:fldSimple")):
                        if "PAGE" in (fld.get(qn("w:instr")) or ""):
                            paragraph._p.remove(fld)
            if not value:
                continue
            vertical, side = str(value).split()
            part = section.header if vertical == "top" else section.footer
            part.is_linked_to_previous = False
            paragraph = (
                part.add_paragraph() if part.paragraphs[0].text.strip() else part.paragraphs[0]
            )
            paragraph.alignment = {
                "left": WD_ALIGN_PARAGRAPH.LEFT, "right": WD_ALIGN_PARAGRAPH.RIGHT,
                "center": WD_ALIGN_PARAGRAPH.CENTER,
            }[side]  # fmt: skip
            field_ = OxmlElement("w:fldSimple")
            field_.set(qn("w:instr"), "PAGE")
            run = OxmlElement("w:r")
            text = OxmlElement("w:t")
            text.text = "1"
            run.append(text)
            field_.append(run)
            paragraph._p.append(field_)
            continue
        part = section.header if prop == "header_text" else section.footer
        part.is_linked_to_previous = False
        plain = [p for p in part.paragraphs if p._p.find(qn("w:fldSimple")) is None]
        if plain:
            plain[0].text = str(value or "")
            written = plain[0]
        elif value:
            written = part.paragraphs[0].insert_paragraph_before(str(value))
        else:
            continue
        if _ARABIC_TEXT.search(str(value or "")):
            # Arabic: right to left, starting at the right edge (2026-11-09: the header
            # of an Arabic report sat on the left).
            from docx.enum.text import WD_ALIGN_PARAGRAPH

            p_pr = written._p.get_or_add_pPr()
            if p_pr.find(qn("w:bidi")) is None:
                p_pr.append(OxmlElement("w:bidi"))
            for run in written.runs:
                r_pr = run._r.get_or_add_rPr()
                if r_pr.find(qn("w:rtl")) is None:
                    r_pr.append(OxmlElement("w:rtl"))
            written.alignment = WD_ALIGN_PARAGRAPH.LEFT  # with bidi: the start, on the right
    return True


_ARABIC_TEXT = re.compile(r"[\u0600-\u06ff]")
