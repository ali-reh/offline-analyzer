"""Requests read into operations by rule, without the model.

Most edits are said the same few ways -- "make it one page", "font Times New Roman",
"a bit bigger", "tighter spacing", "move skills above experience", "undo". Read by rule
they are exact, instant and the same every time; only what no rule reads goes to the
model (builder/model.py), which a small local model does less reliably.

A request is cut into clauses where a new action starts ("make the font Arial and
remove the hobbies section" is two; "add Python and SQL to skills" is one). Each clause
is read on its own; `Reading.unknown` keeps the ones no rule read. Misspelt keywords
("fnt", "biger", "spacng") are put right first, against the words the rules know.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from offline_analyzer.builder import arabic_edits, header_words, look_words
from offline_analyzer.builder.ops import COLORS, Op
from offline_analyzer.builder.state import DocState, find_section
from offline_analyzer.templates import word_format

#: Fonts a request can name, written as they are installed.
FONTS = [
    "Times New Roman", "Arial", "Calibri", "Cambria", "Georgia", "Garamond", "Helvetica",
    "Verdana", "Tahoma", "Segoe UI", "Aptos", "Roboto", "Open Sans", "Lato", "Book Antiqua",
    "Palatino Linotype", "Century Gothic", "Courier New", "Trebuchet MS", "Arial Narrow",
    "Montserrat", "Source Sans Pro", "Noto Sans", "Noto Naskh Arabic", "Traditional Arabic",
    "Simplified Arabic", "Sakkal Majalla", "Amiri", "Dubai", "Candara", "Constantia",
    "Corbel", "Franklin Gothic", "Gill Sans", "Lucida Sans", "Bahnschrift", "Inter",
]  # fmt: skip
_FONT_KINDS = {
    "serif": "Georgia",
    "sans serif": "Arial",
    "sans-serif": "Arial",
    "monospace": "Courier New",
    "mono": "Courier New",
    "typewriter": "Courier New",
}
_NUMBERS = {
    "one": 1, "single": 1, "a": 1, "an": 1, "1": 1, "two": 2, "2": 2, "double": 2,
    "three": 3, "3": 3, "four": 4, "4": 4, "five": 5, "5": 5,
}  # fmt: skip

#: Words that start an action: where a request is cut into clauses.
_VERBS = (
    "make|set|change|use|add|remove|delete|drop|move|put|place|rename|call|increase|decrease|"
    "reduce|switch|turn|fit|center|centre|align|justify|bold|italicize|undo|redo|tighten|"
    "shrink|enlarge|shorten|insert|replace|give|apply|bring|get|keep|cut|swap|translate|"
    "rewrite|reword|write|show|hide|convert|narrow|widen|increase"
)
_SPLIT = re.compile(
    rf"\s*(?:;|\.\s+|,\s*(?:and\s+)?(?:then\s+)?|\s+and\s+(?:then\s+)?|\s+then\s+)"
    rf"(?=(?:please\s+)?(?:also\s+)?(?:{_VERBS})\b)"
    r"|\s*(?:,\s*|\s+)and\s+(?=(?:the|my)\s+(?:font|margins?|spacing|line spacing|headings?|"
    r"headers|size|font size|bullets?|colou?rs?|accent|name|title|text|body text|page|lines?|"
    r"dividers?)\b)"
    # "font Georgia, font size 11, tighter spacing, margins 1.5 cm": a list of settings
    r"|\s*,\s*(?:and\s+)?(?=(?:the\s+|my\s+)?(?:font|font size|size|margins?|spacing|tighter|"
    r"looser|line spacing|line height|bullets?|dashes|columns?|two columns|one column|"
    r"colou?rs?|accent|page|landscape|portrait|a4|letter size|title|headings?|name|"
    r"dividers?|lines?|single spacing|double spacing|narrow|wide)\b)",
    re.IGNORECASE,
)

#: The words the rules match on, for putting misspellings right.
_VOCABULARY = sorted(
    {
        "make",
        "font",
        "fonts",
        "size",
        "bigger",
        "smaller",
        "larger",
        "spacing",
        "space",
        "margin",
        "margins",
        "page",
        "pages",
        "column",
        "columns",
        "landscape",
        "portrait",
        "heading",
        "headings",
        "header",
        "headers",
        "title",
        "bold",
        "italic",
        "center",
        "centre",
        "justify",
        "align",
        "bullets",
        "bullet",
        "dashes",
        "numbered",
        "divider",
        "dividers",
        "lines",
        "colour",
        "color",
        "accent",
        "remove",
        "delete",
        "section",
        "rename",
        "move",
        "above",
        "below",
        "before",
        "after",
        "bottom",
        "single",
        "double",
        "tighter",
        "compact",
        "narrow",
        "narrower",
        "wider",
        "slightly",
        "little",
        "skills",
        "experience",
        "education",
        "summary",
        "languages",
        "undo",
        "redo",
        "change",
        "changes",
        "times",
        "roman",
        "arial",
        "calibri",
        "georgia",
        "garamond",
        "verdana",
        "increase",
        "decrease",
        "reduce",
        "shorten",
        "everything",
        "letter",
        "spaced",
        "sidebar",
        "arrow",
        "arrows",
        "square",
        "squares",
        "circle",
        "circles",
        "check",
        "checks",
        "dash",
        "tick",
        "ticks",
        "round",
        "number",
        "numbers",
        "serif",
        "orange",
        "purple",
        "green",
        "brown",
        "maroon",
        "burgundy",
        "point",
        "points",
        "inline",
        "breathing",
        "stand",
        "names",
        "orientation",
        "uppercase",
        "capitals",
    }
)
#: Ordinary words never "corrected" into a keyword.
_COMMON = frozenset(
    [
        "shorter",
        "longer",
        "punchy",
        "punchier",
        "formal",
        "casual",
        "concise",
        "detailed",
        "clearer",
        "stronger",
        "simpler",
        "friendly",
        "polite",
        "confident",
        "persuasive",
        "sound",
        "reword",
        "rephrase",
        "polish",
        "about",
        "above",
        "added",
        "after",
        "again",
        "against",
        "along",
        "areas",
        "basic",
        "below",
        "better",
        "between",
        "bigger",
        "black",
        "bring",
        "cannot",
        "change",
        "clean",
        "clear",
        "could",
        "cover",
        "cross",
        "dates",
        "delete",
        "doing",
        "every",
        "first",
        "fixed",
        "great",
        "house",
        "items",
        "large",
        "later",
        "least",
        "light",
        "lines",
        "looks",
        "lower",
        "maybe",
        "might",
        "moved",
        "needs",
        "never",
        "other",
        "paper",
        "parts",
        "place",
        "plain",
        "point",
        "print",
        "quite",
        "right",
        "short",
        "since",
        "small",
        "space",
        "spaced",
        "state",
        "still",
        "style",
        "taken",
        "their",
        "there",
        "these",
        "thing",
        "those",
        "three",
        "today",
        "under",
        "until",
        "using",
        "value",
        "which",
        "while",
        "white",
        "whole",
        "words",
        "would",
        "write",
        "years",
        "shape",
        "share",
        "sheet",
        "shown",
        "sides",
        "sized",
        "skill",
        "slide",
        "spare",
        "stage",
        "start",
        "story",
        "table",
        "tight",
        "title",
        "titles",
        "total",
        "touch",
        "tweak",
        "where",
        "wider",
        "stand",
        "names",
        "named",
    ]
)
_TYPOS = {
    "fnt": "font", "fon": "font", "foont": "font", "sise": "size", "szie": "size",
    "biger": "bigger", "bgger": "bigger", "smaler": "smaller", "smallr": "smaller",
    "spacng": "spacing", "spcing": "spacing", "paeg": "page", "pag": "page", "pge": "page",
    "onepage": "one page", "1page": "1 page", "margn": "margin", "margins.": "margins",
    "colum": "column", "colums": "columns", "coloumns": "columns", "headins": "headings",
    "hedings": "headings", "headngs": "headings", "boldd": "bold", "centre": "center",
    "u": "you", "pls": "please", "plz": "please", "abit": "a bit", "alittle": "a little",
    "cv's": "cv", "pg": "page", "pgs": "pages", "resumé": "resume", "résumé": "resume",
    "tighther": "tighter",
}  # fmt: skip


@dataclass
class Reading:
    ops: list[Op] = field(default_factory=list)
    #: Clauses no rule read: for the model.
    unknown: list[str] = field(default_factory=list)
    #: "undo", "redo", "changes" (what did you change), "rewrite": done by the builder.
    special: str | None = None
    #: undo: how many.
    steps: int = 1
    #: Sections a request named that the document does not have ("a page break after
    #: the appendix"): said so, nothing done.
    missing: list[str] = field(default_factory=list)


def normalised(text: str, known: set[str] | None = None) -> str:
    """`text` lower-cased with its misspelt keywords put right; words the document uses
    (`known`) are left as they are."""
    words = re.findall(r"\w+|[^\w\s]|\s+", text.casefold())
    fixed = []
    for word in words:
        if word in _TYPOS:
            fixed.append(_TYPOS[word])
            continue
        if (
            word.isalpha()
            and len(word) >= 5
            and word not in _VOCABULARY
            and word not in _COMMON
            and not (known and word in known)
        ):
            if any(
                word.startswith(known_word) for known_word in _VOCABULARY if len(known_word) >= 4
            ):
                fixed.append(word)  # "changed", "spaced", "headers": a known word, inflected
                continue
            close = difflib.get_close_matches(word, _VOCABULARY, n=1, cutoff=0.84)
            right = close[0] if close else word
            if right.rstrip("s") == word.rstrip("s") or right.removesuffix(
                "ed"
            ) == word.removesuffix("ed"):
                right = word  # "name" / "names", "space" / "spaced": not a typo
            fixed.append(right)
            continue
        fixed.append(word)
    return "".join(fixed)


#: Arabic: a new action after «و» or a comma -- «حط الاسم بالنص وكبّر خطه», «شيل أرقام
#: الصفحات، وحط ترويسة» (the night run, 2026-11-09: read as one).
_AR_VERBS = (
    "حط|حطلي|ضع|ضيف|ضيفلي|أضف|اضف|كبر|كبّر|صغر|صغّر|شيل|احذف|امسح|خلي|خليه|اجعل|غير|غيّر|"
    "بدل|بدّل|استبدل|زيد|زود|وسط|وسّط|ترجم|ترجمه|ترجمها|اكتب|سطر|سطّر"
)
_AR_SPLIT = re.compile(
    rf"\s*[،,؛;]\s*(?:و\s*)?(?=(?:{_AR_VERBS})(?!\w))|\s+و\s*(?=(?:{_AR_VERBS})(?!\w))"
)


def clauses(request: str) -> list[str]:
    parts = [p.strip(" .,;،؛") for p in _SPLIT.split(request.strip())]
    parts = [piece for part in parts for piece in _AR_SPLIT.split(part)]
    return [p.strip(" .,;،؛") for p in parts if p and p.strip(" .,;،؛")]


def read(request: str, state: DocState) -> Reading:
    reading = Reading()
    # «وكبّر خطه» after «الاسم»: the name's font (the night run, 2026-11-09).
    text = arabic_edits.resolved(request.strip())
    lower = normalised(text, _doc_words(state))
    special = _special(lower)
    if special is not None:
        reading.special, reading.steps = special
        return reading
    whole = header_words.ops(text, state)
    if whole:
        # "change the name and put ali darwish", "the email elena.martinez...... make it
        # x@y.com": one thing said, read whole before it is cut at "and" or the dots.
        reading.ops.extend(whole)
        return reading
    titles = [s.title for s in state.sections if s.title]
    previous: tuple[str, str] | None = None
    for said in clauses(text):
        # Said in Arabic the way the rules read it in English («شيل أرقام الصفحات» ->
        # "remove the page numbers"; the night run, 2026-11-09).
        clause = arabic_edits.in_english(said)
        # Formatting the rules below do not know -- a page break, Heading 1, underline,
        # a section's spacing, page numbers (Ali, 2026-11-09: "every possible edit in
        # word"): read first, so "a page break after budget" is no page size.
        own = _own_words(clause, state)
        if own:
            reading.ops.extend(own)
            previous = None
            continue
        formatted = word_format.read_clause(clause, titles, previous)
        previous = formatted.last if formatted.rules else None
        if formatted.rules:
            reading.ops.append(Op(op="format", rules=formatted.rules))
            continue
        if formatted.missing:
            reading.missing.extend(formatted.missing)
            continue
        ops = read_clause(clause, state)
        # An Arabic request about the look, read in the rules' English as well:
        # «اجعل العناوين سوداء» was the model's to guess (2026-11-06).
        english = look_words.in_english(clause)
        looked = [o for c in clauses(english) for o in read_clause(c, state)] if english else []
        seen = {(o.op, o.scope, o.what, o.side) for o in ops}
        ops = ops + [o for o in looked if (o.op, o.scope, o.what, o.side) not in seen]
        if ops:
            reading.ops.extend(ops)
        if not ops or (looked and look_words.asks_content(clause)):
            reading.unknown.append(clause)  # the words it asks for: the model's
    if any(o.op == "fit_pages" for o in reading.ops):
        # "too long, shorten to 1 page": the complaint is the fit, said twice.
        reading.unknown = [u for u in reading.unknown if not _ABOUT_LENGTH.search(normalised(u))]
    return reading


#: "make it fill the page", "no empty space", "use the whole page": larger, to fill it.
_FILL_PAGE = re.compile(
    r"\bfill(?:s|ing)?\s+(?:up\s+)?(?:the\s+|a\s+|its\s+|one\s+)?(?:whole\s+|entire\s+|full\s+)?page"
    r"|\bno\s+(?:empty|blank|white)\s+spaces?\b|\b(?:use|cover)\s+the\s+(?:whole|entire|full)\s+page"
    r"|\buntil\s+it\s+fills\b|(?<!\w)(?:يملأ|تملأ|املأ)\s+(?:ال)?صفح[ةه]",
    re.IGNORECASE,
)
#: "remove the "Beirut" line", "delete the line that says Beirut", "remove the beirut line".
_REMOVE_LINE = re.compile(
    r"^(?:please\s+)?(?:remove|delete|drop|take\s+out|cut)\s+(?:the\s+)?"
    r"(?:line\s+(?:that\s+says|saying|reading|with)\s+[\"'\u201c\u2018]?(?P<said>[^\"'\u201d\u2019]+?)[\"'\u201d\u2019]?"
    r"|[\"'\u201c\u2018](?P<quoted>[^\"'\u201d\u2019]+)[\"'\u201d\u2019]\s*(?:line)?"
    r"|(?P<bare>[\w ,.'-]{2,40}?)\s+line)\s*$",
    re.IGNORECASE,
)
#: "CCE not CS", "computer and communication engineering, not computer science",
#: "it's Jnah not Hamra", "Hamra instead of Jnah", "not CS but CCE".
_CORRECTION = re.compile(
    r"^(?:(?:no|nope)[,.!]?\s+)?(?:(?:it'?s|its|it\s+is|i\s+(?:studied|study|have|did|am))\s+)?"
    r"(?P<new>[^,;\n]{1,80}?),?\s+(?:not|instead\s+of|rather\s+than)\s+(?P<old>[^,;\n]{1,80}?)[.!]?$"
    r"|^not\s+(?P<old2>[^,;\n]{1,80}?),?\s+(?:but\s+)?(?P<new2>[^,;\n]{1,80}?)[.!]?$"
    r"|^(?P<old3>[^,;\n]{1,80}?)\s+(?:becomes|should\s+be|should\s+say|->|=>|\u2192)\s+"
    r"(?P<new3>[^,;\n]{1,80}?)[.!]?$",
    re.IGNORECASE,
)
#: What "X not Y" may never be: "make it bold not italic" is the rules' own business.
_NOT_A_CORRECTION = re.compile(
    r"^(?:make|set|change|use|put|add|remove|keep|turn)\b|\b(?:bold|italic|font|size|colou?r|"
    r"spacing|margin|page|section|heading)\b",
    re.IGNORECASE,
)
_SMALL_WORDS = frozenset({"and", "of", "the", "for", "in", "on", "at", "to", "a", "an", "or"})


_CHART_WORD = re.compile(
    r"\b(?:charts?|graphs?|diagrams?|plots?|visuali[sz]ations?)\b"
    r"|(?<!\w)(?:رسم[اه]?|رسوم[اه]?|رسومات|مخطط(?:ا|ات)?)(?!\w)",  # noqa: RUF001
    re.IGNORECASE,
)
_CHART_TYPES = re.compile(
    r"\b(bar|bars|column|columns|pie|pi|donut|doughnut|line)\b"
    r"|(?<!\w)(أعمدة|اعمدة|شريطي[اةه]?|دائري[اةه]?|خطي[اةه]?)(?!\w)",
    re.IGNORECASE,
)
_CHART_NAMES = {"bars": "bar", "columns": "column", "pi": "pie", "donut": "doughnut"}


_ARABIC_CHART_TYPES = {
    "أعمدة": "bar",
    "اعمدة": "bar",
    "شريطي": "bar",
    "دائري": "pie",
    "خطي": "line",
}


def chart_ops(text: str) -> list[Op]:
    """ "add bar charts and pie graphs", "add charts", «أضف رسوما بيانية دائرية», "remove
    the charts": the charts asked for, of the document's tables."""
    if not _CHART_WORD.search(text):
        return []
    if re.search(
        r"\b(?:remove|delete|drop|take\s+out)\b|(?<!\w)(?:احذف|أزل|ازل)(?!\w)", text, re.IGNORECASE
    ):
        kinds = [m.group(0).casefold() for m in _CHART_TYPES.finditer(text)]
        return [Op(op="remove_chart", kind=k) for k in kinds] or [Op(op="remove_chart")]
    kinds = []
    for found in _CHART_TYPES.finditer(text):
        word = found.group(0)
        stem = word.rstrip("اةه") if not word.isascii() else word.casefold()
        kinds.append(_ARABIC_CHART_TYPES.get(stem, _CHART_NAMES.get(stem, stem)))
    if not kinds:
        kinds = ["bar", "pie"]  # "add charts and graphs": a bar of the numbers, a pie of shares
    return [Op(op="add_chart", kind=k) for k in dict.fromkeys(kinds)]


#: A new look asked of the document itself, not said in passing ("... so I can change the
#: design in Word" is no request for one).
_ASKS_A_LOOK = re.compile(
    r"^(?:please\s+)?(?:give|make|use|try|apply|change|restyle|redesign|re-style|re-design|put|new|"
    r"different|another|other|fresh|i\s+want|i'?d\s+like|can\s+you|could\s+you|ستايل|تصميم|ألوان|الوان|غير|اعط"
    r"|غيّر|بدل|بدّل|خليه|خليها|خلي|اجعله|اجعلها|اعطيه)\b",
    re.IGNORECASE,
)
_LOOKS = [("navy", "Georgia"), ("teal", "Calibri"), ("burgundy", "Cambria"),
          ("dark green", "Garamond"), ("purple", "Calibri"), ("gold", "Georgia")]  # fmt: skip


def _next_look(state: DocState) -> list[Op]:
    """The look after the one the document has: another accent colour, another font for
    its headings (Ali, 2026-11-09: "different colors and new styling" was answered in words)."""
    now = (state.typography.accent or "").upper()
    names = [COLORS[c].upper() for c, _ in _LOOKS]
    at = names.index(now) + 1 if now in names else 0
    colour, font = _LOOKS[at % len(_LOOKS)]
    return [
        Op(op="set_accent", color=colour),
        Op(op="set_font", scope="headings", family=font),
    ]


def _own_words(clause: str, state: DocState) -> list[Op]:
    """What only these rules read, before any other: filling the page, one line taken
    out by its words, and a correction "X, not Y" (Ali, 2026-11-09)."""
    text = clause.strip()
    charts = chart_ops(text)
    if charts:
        return charts
    person = header_words.ops(text, state)
    if person:
        # "change the name and put ali darwish", "email x@y.com": the person's own name or
        # detail, where it is written -- never a heading renamed (Ali, 2026-11-09).
        return person
    if (
        look_words.NEW_LOOK.search(text)
        and _ASKS_A_LOOK.match(text)
        and not re.search(rf"\b(?:{'|'.join(re.escape(c) for c in COLORS)})\b", text, re.IGNORECASE)
    ):
        # "give it a new style", "different colors": the next accent and heading font.
        return _next_look(state)
    if _FILL_PAGE.search(text):
        return [Op(op="fill_page")]
    line = _REMOVE_LINE.match(text)
    if line:
        said = (line.group("said") or line.group("quoted") or line.group("bare") or "").strip()
        if said and not re.fullmatch(
            r"(?:the\s+)?(?:first|last|top|bottom|divider|dividing|heading|header|section|"
            r"horizontal|under\w*|bottom border|separator|empty|blank)",
            said,
            re.IGNORECASE,
        ):
            return [Op(op="remove_line", match=said)]
    found = _CORRECTION.match(text)
    if found and not _NOT_A_CORRECTION.search(text):
        new = (found.group("new") or found.group("new2") or found.group("new3") or "").strip(
            " .\"'"
        )
        old = (found.group("old") or found.group("old2") or found.group("old3") or "").strip(
            " .\"'"
        )
        where = _said_in_document(old, state)
        if new and not where and _says_exactly(new, state):
            # Made already ("CCE not CS" after it was): said, nothing changed.
            return [Op(op="note", text=f"It already says {_says_exactly(new, state)!r}")]
        if new and where:
            return [Op(op="replace_text", find=where, replace=_cased_like(new, where))]
        short = "".join(w[0] for w in new.split() if w.casefold() not in _SMALL_WORDS).upper()
        if new and not where and len(new.split()) > 1 and len(short) >= 2:
            # "computer and communication engineering, not computer science" when it
            # already says "CCE": the short form put in full.
            from offline_analyzer.builder.ops import found_as

            written = found_as(state, short)
            if written and written.isupper():
                return [Op(op="replace_text", find=written, replace=_cased_like(new, "Title Case"))]
    return []


def _said_in_document(words: str, state: DocState) -> str | None:
    """`words` as the document writes them ("computer science" -> "Computer Science",
    "cs" -> "Computer Science", "computer sciebnce" -> "Computer Science")."""
    from offline_analyzer.builder.ops import found_as

    return found_as(state, words) if len(words) >= 2 else None


def _says_exactly(words: str, state: DocState) -> str | None:
    """`words` in the document as they are (any case), never words like them."""
    if len(words.strip()) < 2:
        return None
    pattern = re.compile(rf"(?<!\w){re.escape(words.strip())}(?!\w)", re.IGNORECASE)
    for text in state.texts():
        found = pattern.search(text)
        if found:
            return found.group(0)
    return None


def _cased_like(new: str, old: str) -> str:
    """The new words in the case of the ones they replace: Title Case for Title Case; a
    short form in capitals ("cce" for "Computer Science" is CCE)."""
    if old.isupper() and len(old) > 1:
        return new.upper()
    if len(new.split()) == 1 and new.isalpha() and len(new) <= 5 and len(old.split()) > 1:
        return new.upper()
    words = old.split()
    if words and all(w[:1].isupper() for w in words if w.casefold() not in _SMALL_WORDS):
        return " ".join(
            w if (n and w.casefold() in _SMALL_WORDS) or w.isupper() else w[:1].upper() + w[1:]
            for n, w in enumerate(new.split())
        )
    return new


_ABOUT_LENGTH = re.compile(
    r"^(?:it'?s |this is |that'?s |the (?:cv|document|resume) is )?(?:way |far |a bit |too |very "
    r"|so )*"
    r"(?:too )?(?:long|lengthy|big)\b|^(?:make it |a bit )?shorter$|^(?:please )?(?:shorten|trim"
    r"|cut) it$"
)


def _doc_words(state: DocState) -> set[str]:
    return {w for t in state.texts() for w in re.findall(r"\w+", t.casefold())}


_UNDO = re.compile(
    r"^(?:please\s+)?(?:undo|revert|go back|roll back|take (?:that|it) back|cancel (?:that"
    r"|the last change)|"
    r"put it back|restore (?:the )?(?:previous|last) (?:version|one)|تراجع|ارجع)\b(?P<rest>.*)$"
)
_REDO = re.compile(r"^(?:please\s+)?(?:redo|do it again|put (?:that|it) back again|إعادة)\b")
_CHANGES = re.compile(
    r"\b(?:what (?:did you|have you|was|got|has been|were) (?:just )?(?:change|changed|edit|edited"
    r"|do|done|modif\w*)"
    r"|what changed|what's changed|show (?:me )?(?:the |all )?(?:changes|history|edits)"
    r"|list (?:the |all )?(?:changes|edits)"
    r"|change ?log|what did you just do|ما الذي (?:غيرت|تغير))"
)
_REWRITE = re.compile(
    r"^(?:please\s+)?(?:rewrite|regenerate|redo|recreate) (?:the |this |it |my )?(?:whole |entire "
    r"|full )?(?:document|cv|resume|letter|thing|it|everything)\b(?! .*\b(?:section|summary"
    r"|paragraph)\b)"
)


def _special(lower: str) -> tuple[str, int] | None:
    found = _UNDO.match(lower.strip())
    if found:
        rest = found.group("rest")
        steps = re.search(r"(\d+|two|three|four|five)\s+(?:changes|steps|edits|times)", rest)
        count = (
            _NUMBERS.get(
                steps.group(1), int(steps.group(1)) if steps and steps.group(1).isdigit() else 1
            )
            if steps
            else 1
        )
        if re.search(r"\b(?:all|everything|every change)\b", rest):
            count = 999
        return "undo", count
    if _REDO.match(lower.strip()):
        return "redo", 1
    if _CHANGES.search(lower):
        return "changes", 1
    if _REWRITE.match(lower.strip()):
        return "rewrite", 1
    return None


# --- one clause ------------------------------------------------------------------------


def read_clause(clause: str, state: DocState) -> list[Op]:
    lower = normalised(clause, _doc_words(state))
    lower = re.sub(
        r"^(?:please|can you|could you|would you|i want (?:you )?to|i'd like (?:you )?to"
        r"|i need (?:you )?to|kindly|also|now)\s+",
        "",
        lower,
    )
    lower = re.sub(r"^(?:please|also|now)\s+", "", lower).strip(" .!?")
    for rule in _RULES:
        ops = rule(lower, clause, state)
        if ops:
            return ops
    return []


_PAGES = re.compile(
    r"(?:\b(?:on|to|in|into|within|onto|as|at most|max(?:imum)?|no more than|under|only|just)\s+)?"
    r"\b(?P<n>one|single|two|three|four|five|a|1|2|3|4|5)\s*-?\s*(?:full\s+)?pages?\b"
)
_FIT_VERBS = re.compile(
    r"\b(?:fit|make|keep|get|shorten|reduce|cut|bring|squeeze|condense|trim|limit|compress|"
    r"turn|need|want|should|must|too long|it's|its|be|onto|on|to)\b"
)
_ARABIC_PAGES = {"صفحة واحدة": 1, "صفحه واحده": 1, "صفحتين": 2, "صفحتان": 2, "ثلاث صفحات": 3}


def _fit(lower: str, clause: str, state: DocState) -> list[Op]:
    for words, n in _ARABIC_PAGES.items():
        if words in clause:
            return [Op(op="fit_pages", pages=n)]
    if re.search(r"\bone[- ]pager\b", lower):
        return [Op(op="fit_pages", pages=1)]
    if re.search(
        r"\b(?:page (?:size|break|number|numbers|border|margin|colou?r)|a4|letter size)\b", lower
    ):
        return []
    kind = re.search(
        r"\b(one|two|three|single|1|2|3)[- ]page\s+(?:cv|resume|résumé|letter|cover letter|report"
        r"|document|doc|proposal|memo|brochure|flyer|summary|profile)s?\b",
        lower,
    )
    if kind is not None:
        # "create me a one page cv with a lot of content": a document of that many pages.
        word = kind.group(1)
        return [Op(op="fit_pages", pages=1 if word == "single" else _NUMBERS[word])]
    found = _PAGES.search(lower)
    short = len(lower.split()) <= 6 and not re.search(r"\b(?:add|insert|new|blank|extra)\b", lower)
    if found is None or not (_FIT_VERBS.search(lower) or short):
        return []
    if re.search(r"\b(?:add|insert|new)\b", lower) and "page" in lower and "fit" not in lower:
        return []
    return [Op(op="fit_pages", pages=_NUMBERS[found.group("n")])]


def _page(lower: str, clause: str, state: DocState) -> list[Op]:
    ops: list[Op] = []
    if re.search(r"\ba4\b", lower):
        ops.append(Op(op="set_page", page_size="A4"))
    elif re.search(
        r"\b(?:us\s+)?letter\s*(?:size|paper|page|format)\b|\bto (?:us )?letter\b"
        r"|\bletter-sized?\b",
        lower,
    ):
        ops.append(Op(op="set_page", page_size="Letter"))
    if re.search(r"\blandscape\b|\bhorizontal (?:page|orientation)\b|أفقي", clause.casefold()):
        ops.append(Op(op="set_page", orientation="landscape"))
    elif re.search(r"\bportrait\b|\bvertical (?:page|orientation)\b|عمودي", clause.casefold()):
        ops.append(Op(op="set_page", orientation="portrait"))
    return ops


def _columns(lower: str, clause: str, state: DocState) -> list[Op]:
    side = re.search(
        r"\b(?:move|put|place|show)\s+(?:the\s+|my\s+)?(.+?)(?:\s+section)?\s+(?:in|into|to"
        r"|on)\s+(?:the\s+)?(?:side ?bar|side column|left column|right column|narrow column)\b",
        lower,
    )
    if side and find_section(state, side.group(1)) is not None:
        ops = [Op(op="set_section_column", section=side.group(1), column="side")]
        if state.layout.columns == 1:
            ops.insert(0, Op(op="set_columns", columns=2))
        return ops
    main = re.search(
        r"\b(?:move|put|place)\s+(?:the\s+|my\s+)?(.+?)(?:\s+section)?\s+(?:in|into|to"
        r"|on)\s+(?:the\s+)?(?:main|wide|big) column\b",
        lower,
    )
    if main and find_section(state, main.group(1)) is not None:
        return [Op(op="set_section_column", section=main.group(1), column="main")]
    if re.search(
        r"\b(?:two|2|double)[- ]?colu?mns?\b|\bsplit (?:it )?into two\b|\bsidebar\b|عمودين",
        lower + " " + clause,
    ):
        if re.search(
            r"\b(?:remove|no|without|get rid of)\b.*\b(?:side ?bar|two columns?)\b", lower
        ):
            return [Op(op="set_columns", columns=1)]
        return [Op(op="set_columns", columns=2)]
    if re.search(r"\b(?:one|1|single)[- ]?colu?mns?\b|عمود واحد", lower + " " + clause):
        return [Op(op="set_columns", columns=1)]
    return []


def _cm(value: str, unit: str | None) -> float:
    number = float(value)
    unit = (unit or "cm").strip().casefold()
    if unit in ("mm",):
        return number / 10
    if unit in ("in", "inch", "inches", '"'):
        return number * 2.54
    return number


def _margins(lower: str, clause: str, state: DocState) -> list[Op]:
    if not re.search(r"\bmargins?\b|\bmarges?\b|\bm[aá]rgenes\b|هوامش|الهامش", lower + clause):
        return []
    side = "all"
    for word, name in (
        ("left", "left"),
        ("right", "right"),
        ("top", "top"),
        ("bottom", "bottom"),
        ("side", "sides"),
    ):
        if re.search(rf"\b{word}\b", lower):
            side = name
            break
    # The number said with "margins", not the first in the sentence ("size 11, margins 2").
    found = re.search(
        r"margins?\D{0,20}?(\d+(?:\.\d+)?)\s*(cm|mm|in|inch|inches|\")?", lower
    ) or re.search(r"(\d+(?:\.\d+)?)\s*(cm|mm|in|inch|inches|\")?\s*margins?", lower)
    if found is None and not re.search(r"\d", lower):
        found = None
    elif found is None:
        found = re.search(r"(\d+(?:\.\d+)?)\s*(cm|mm|in|inch|inches|\")?", lower)
    if found:
        return [Op(op="set_margins", side=side, value=_cm(found.group(1), found.group(2)))]
    if re.search(r"\b(?:no|zero|minimal|minimum)\s+margins?\b", lower):
        return [Op(op="set_margins", side=side, value=1.0)]
    if re.search(r"\bnarrow\b", lower) and not re.search(r"\bnarrower\b", lower):
        return [Op(op="set_margins", side=side, value=1.27)]
    if re.search(r"\bnormal\b|\bstandard\b|\bdefault\b", lower):
        return [Op(op="set_margins", side=side, value=2.54)]
    if re.search(r"\bwide\b(?!r)", lower):
        return [Op(op="set_margins", side=side, value=3.0)]
    if re.search(
        r"\b(?:smaller|narrower|reduce|decrease|less|tighter|thinner|shrink)\b"
        r"|\btoo (?:big|wide|large)\b"
        r"|\btrop grand",
        lower + " " + clause.casefold(),
    ):
        return [Op(op="set_margins", side=side, delta=-_amount(lower, 0.5))]
    if re.search(r"\b(?:bigger|larger|wider|increase|more|wider|thicker)\b", lower):
        return [Op(op="set_margins", side=side, delta=_amount(lower, 0.5))]
    return []


def _amount(lower: str, base: float) -> float:
    if re.search(r"\b(?:a (?:bit|tad|touch)|slightly|a little|a little bit|somewhat|bit)\b", lower):
        return base / 2
    if re.search(r"\b(?:much|a lot|way|significantly|considerably|really|very|far)\b", lower):
        return base * 2
    return base


_SCOPE_WORDS = (
    (
        r"\b(?:section )?(?:headings?|headers|section headers?|section titles?|subtitles?"
        r"|titles of (?:the )?sections)\b|العناوين",
        "headings",
    ),
    (
        r"\b(?:my name|the name|name|main title|document title|the title|title|the header|top)\b"
        r"|الاسم",
        "title",
    ),
    (r"\b(?:body|body text|paragraphs?|normal text|content)\b|النص", "body"),
)


def _scope_of(lower: str, state: DocState) -> str:
    """ "headings" | "title" | "body" | a section's title | "all"."""
    ordinal = re.search(
        r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last"
        r"|1st|2nd|3rd|4th|5th|6th|7th|8th|9th|10th)\s+section\b",
        lower,
    )
    if ordinal and state.sections:
        # "make the second section bold": that section, not the whole text (it was).
        index = _ORDINALS[ordinal.group(1)]
        if index < len(state.sections) or index == -1:
            return state.sections[index].title or state.sections[index].id
        return f"{ordinal.group(1)} section"  # none such: said so, not done to all
    section = re.search(r"\b(?:in |of |for )?(?:the |my )?([\w ]+?) section\b", lower)
    if section and find_section(state, section.group(1)) is not None:
        found = state.section(section.group(1))
        return found.title if found is not None else "all"
    named = _NAMED_SECTION.search(lower)
    if named and not set(named.group(1).split()) & _NOT_A_SECTION_NAME:
        # "make the Terms section bold": that one -- and with none called that, said so,
        # not done to the whole text as it was.
        if find_section(state, named.group(1)) is not None:
            found = state.section(named.group(1))
            if found is not None:
                return found.title
        return f"{named.group(1)} section"
    for pattern, scope in _SCOPE_WORDS:
        if re.search(pattern, lower):
            if scope == "headings" and re.search(
                r"\b(?:text|font) (?:and|&) (?:the )?headings?\b|\beverything\b", lower
            ):
                return "all"
            return scope
    for section_state in state.sections:
        title = section_state.title.casefold()
        if title and re.search(rf"\b{re.escape(title)}\b", lower):
            return section_state.title
    return "all"


#: "the Terms section", "my الشروط section": a section by its name.
_NAMED_SECTION = re.compile(
    r"\b(?:the|my|our|this)\s+([^\W\d_][\w'-]*(?:\s+[^\W\d_][\w'-]*){0,3}?)\s+section\b"
    r"(?!\s+(?:headings?|titles?|names?|headers?|breaks?))"
)
#: Words that are not a section's name: "the whole section", "make the section ...".
_NOT_A_SECTION_NAME = frozenset(
    {"whole", "entire", "each", "every", "all", "new", "next", "same", "other", "make", "this",
     "that", "a", "an", "one", "another", "previous", "following", "current"}
)  # fmt: skip
#: "the second section" -> index 1; "the last section" -> -1.
_ORDINALS = {
    "first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3,
    "fifth": 4, "5th": 4, "sixth": 5, "6th": 5, "seventh": 6, "7th": 6, "eighth": 7,
    "8th": 7, "ninth": 8, "9th": 8, "tenth": 9, "10th": 9, "last": -1,
}  # fmt: skip


#: Font names that are also places, names or words.
_AMBIGUOUS_FONTS = frozenset(
    {"Dubai", "Inter", "Amiri", "Lato", "Montserrat", "Roboto", "Aptos", "Candara", "Constantia",
     "Corbel", "Bahnschrift", "Georgia", "Verdana", "Franklin Gothic"}
)  # fmt: skip


def _font(lower: str, clause: str, state: DocState) -> list[Op]:
    family = None
    for name in sorted(FONTS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name.casefold())}\b", lower):
            family = name
            break
    if family is None:
        alias = re.search(r"\b(times|tnr|helvetica neue|segoe)\b", lower)
        if alias and re.search(r"\bfont|typeface|\buse\b|\bin\b", lower):
            family = {
                "times": "Times New Roman",
                "tnr": "Times New Roman",
                "helvetica neue": "Helvetica",
                "segoe": "Segoe UI",
            }[alias.group(1)]
    if family is None:
        for word, name in sorted(_FONT_KINDS.items(), key=lambda kv: -len(kv[0])):
            if re.search(rf"\b{re.escape(word)}\b\s*(?:font|typeface)?", lower) and re.search(
                r"\bfont|typeface|\buse\b", lower
            ):
                family = name
                break
    if family is None:
        return []
    if family in _AMBIGUOUS_FONTS and not re.search(
        r"\b(?:font|fonts|typeface|type ?face|letters|writing|text|headings?|body|use)\b|خط",
        lower + clause,
    ):
        return []  # "change Beirut to Dubai": a city, not the Dubai font
    ops = [Op(op="set_font", family=family, scope=_scope_of(lower, state))]
    # "font Times New Roman 11", "use Book Antiqua 12": the size after a long name too,
    # or a number right after it (both were lost).
    after = re.search(
        re.escape(family.casefold()) + r"\s+(\d{1,2}(?:\.\d)?)\b(?!\s*(?:cm|mm|%|pages?|columns?))",
        lower,
    )
    if after and 6 <= float(after.group(1)) <= 72:
        size = Op(op="set_size", scope=_scope_of(lower, state), size=float(after.group(1)))
        return [*ops, size]
    unnamed = re.sub(re.escape(family.casefold()), " ", lower)
    return ops + _size(unnamed, clause, state, font_said=True)


def _size(lower: str, clause: str, state: DocState, *, font_said: bool = False) -> list[Op]:
    if re.search(
        r"\bmargins?\b|\bpages?\b|\bcolumns?\b|\bspacing\b|\bline height\b", lower
    ) and not re.search(r"\bfont\b|\bpt\b|\bpoints?\b", lower):
        return []
    scope = _scope_of(lower, state)
    absolute = re.search(
        r"(?:size|font|text|body|to|at|of|headings?|title|name)\D{0,12}?\b(\d{1,2}(?:\.\d)?)\s*(?:pt|points?|px)?\b|\b(\d{1,2}(?:\.\d)?)\s*(?:pt|points?)\b",
        lower,
    )
    if absolute and (re.search(r"\b(?:size|font|points?)\b|\d\s*pt\b|\bpt\b", lower) or font_said):
        value = float(absolute.group(1) or absolute.group(2))
        if 6 <= value <= 72:
            return [Op(op="set_size", scope=scope, size=value)]
    bigger = re.search(
        r"\b(?:bigger|larger|increase|enlarge|grow|bump(?:ed)? up|raise|more readable"
        r"|easier to read)\b|أكبر|كبر",
        lower + " " + clause,
    )
    smaller = re.search(
        r"\b(?:smaller|decrease|reduce|shrink|tinier|bump(?:ed)? down|lower)\b|أصغر|صغر",
        lower + " " + clause,
    )
    sized = re.search(
        r"\b(?:font|text|size|letters|writing|type|words|headings?|title|name)\b|خط",
        lower + " " + clause,
    )
    if not sized or not (bigger or smaller) or (font_said and not sized):
        return []
    step = _amount(lower, 1.0)
    if scope == "title":
        step *= 2
    return [Op(op="set_size", scope=scope, delta=step if bigger and not smaller else -step)]


def _stand_out(lower: str, clause: str, state: DocState) -> list[Op]:
    if re.search(
        r"\b(?:make|let)\s+(?:my |the )?(?:name|title)\s+(?:stand out|pop|more visible|prominent"
        r"|more prominent|bolder|stronger)\b|\bemphasi[sz]e (?:my |the )?(?:name|title)\b|\b(?:name"
        r"|title) (?:should )?stand out\b",
        lower,
    ):
        return [
            Op(op="set_size", scope="title", delta=4),
            Op(op="set_emphasis", scope="title", bold=True),
        ]
    return []


def _emphasis(lower: str, clause: str, state: DocState) -> list[Op]:
    bold = re.search(r"\b(?:un-?bold|not bold|no bold|remove (?:the )?bold)\b", lower)
    bolded = re.search(r"\bbold\b", lower)
    italic_off = re.search(
        r"\b(?:not italic|no italics?|remove (?:the )?italics?|un-?italici[sz]e)\b", lower
    )
    italic = re.search(r"\bitalic(?:s|ize|ise)?\b", lower)
    upper = re.search(r"\b(?:upper ?case|all caps|capitals|capitali[sz]ed?|caps)\b", lower)
    lowercase = re.search(
        r"\b(?:lower ?case|sentence case|normal case|not (?:in )?(?:all )?caps|no caps)\b", lower
    )
    if not (bold or bolded or italic or italic_off or upper or lowercase):
        return []
    if re.search(r"\b(?:add|insert)\b.*\bsection\b", lower):
        return []
    scope = _scope_of(lower, state)
    op = Op(op="set_emphasis", scope=scope)
    if bold:
        op.bold = False
    elif bolded:
        op.bold = True
    if italic_off:
        op.italic = False
    elif italic:
        op.italic = True
    if lowercase:
        op.upper = False
    elif upper:
        op.upper = True
        if scope == "all":
            op.scope = "headings"
    return [op]


def _spacing(lower: str, clause: str, state: DocState) -> list[Op]:
    line_value = re.search(
        r"\b(?:line (?:spacing|height)|spacing)\D{0,10}(\d(?:\.\d+)?)\b"
        r"|\b(\d(?:\.\d+)?)\s*(?:line spacing|spacing|line height)\b",
        lower,
    )
    if line_value:
        value = float(line_value.group(1) or line_value.group(2))
        if 0.8 <= value <= 3:
            return [Op(op="set_spacing", what="line", value=value)]
    if re.search(r"\bdouble[- ]spac(?:ed|ing)\b", lower):
        return [Op(op="set_spacing", what="line", value=2.0)]
    if re.search(r"\bsingle[- ]spac(?:ed|ing)\b", lower):
        return [Op(op="set_spacing", what="line", value=1.0)]
    if re.search(r"\b(?:one and a half|1\.5)[- ]spac", lower):
        return [Op(op="set_spacing", what="line", value=1.5)]
    compact = re.search(
        r"\bmore compact\b|\bcompact\b|\bcondensed?\b(?! (?:the )?wording)|\bdenser\b|\btighter\b"
        r"|\btighten\b|\bless (?:white ?)?space\b|\bless spacing\b|\bless gaps?\b|\b(?:reduce"
        r"|decrease|cut|shrink|minimi[sz]e)\b.{0,20}\b(?:spacing|space|gaps?|white ?space)\b"
        r"|\bsmaller (?:spacing|gaps?)\b",
        lower,
    )
    airy = re.search(
        r"\bcramped\b|\bcrowded\b|\bsquashed\b|\btoo (?:dense|tight)\b"
        r"|\bmore (?:white ?)?space\b|\bmore spacing\b|\bmore breathing room\b|\bairier\b"
        r"|\bmore air\b|\bspread (?:it )?out\b|\bless cramped\b|\bmore room\b|\b(?:increase|add"
        r"|bigger|larger|more)\b.{0,20}\b(?:spacing|space|gaps?)\b|\bloosen\b|\blooser\b",
        lower,
    )
    if not (compact or airy):
        return []
    if compact and re.search(r"\bless cramped\b", lower):
        compact = None
    sign = -1.0 if compact else 1.0
    amount = _amount(lower, 1.0)
    if re.search(r"\bline", lower):
        return [Op(op="set_spacing", what="line", delta=sign * 0.1 * amount)]
    if re.search(r"\bsections?\b", lower):
        return [Op(op="set_spacing", what="section", delta=sign * 4 * amount)]
    if re.search(r"\bparagraphs?\b|\bbullets?\b|\bitems?\b|\blines between\b", lower):
        return [Op(op="set_spacing", what="paragraph", delta=sign * 2 * amount)]
    ops = [
        Op(op="set_spacing", what="line", delta=sign * 0.07 * amount),
        Op(op="set_spacing", what="paragraph", delta=sign * 2 * amount),
        Op(op="set_spacing", what="section", delta=sign * 4 * amount),
    ]
    if re.search(r"\bmore compact\b|\bcompact\b", lower) and sign < 0:
        ops.append(Op(op="set_margins", side="all", delta=-0.3 * amount))
    return ops


def _align(lower: str, clause: str, state: DocState) -> list[Op]:
    found = re.search(
        r"\b(?:cent(?:er|re)(?:ed)?|in the (?:middle|center))\b|\b(?:align|aligned"
        r"|alignment)\b.{0,30}\b(left|right|center|centre|middle)\b|\b(left"
        r"|right)[- ]align(?:ed)?\b|\bjustif(?:y|ied)\b|\b(?:to|on) the (left|right)\b|توسيط"
        r"|محاذاة",
        lower,
    )
    if not found:
        return []
    if re.search(r"\bjustif", lower):
        align = "justify"
    elif re.search(r"\bcent(?:er|re)|middle|توسيط", lower):
        align = "center"
    elif re.search(r"\bright\b", lower):
        align = "right"
    elif re.search(r"\bleft\b", lower):
        align = "left"
    else:
        return []
    scope = _scope_of(lower, state)
    if scope == "all" and align == "center" and re.search(r"\b(?:header|top)\b", lower):
        scope = "title"
    return [Op(op="set_align", scope=scope, align=align)]


#: How words are asked to change: "more punchy", "shorter", "more formal".
_WORDING = re.compile(
    r"\b(?:more|less)\s+(?:punchy|formal|casual|professional|concise|detailed|confident|friendly|"
    r"persuasive|impressive|direct|clear|polite|engaging|specific|modern|simple)\b"
    r"|\b(?:punchier|shorter|longer|clearer|stronger|crisper|tighter wording|simpler|"
    r"better written|catchier)\b|\bsound\s+(?:more|less|better)\b"
)


_TO_ARABIC = re.compile(
    r"\b(?:in|into|to)\s+arabic\b|\barabic\s+version\b|"
    r"\b(?:make|turn|write)\s+it\s+arabic\b",
    re.IGNORECASE,
)
_TO_ENGLISH = re.compile(
    r"\b(?:in|into|to)\s+english\b|\benglish\s+version\b|\b(?:make|turn|write)\s+it\s+english\b",
    re.IGNORECASE,
)
_ARABIC_TRANSLATE = re.compile(r"بالعربي|بالعربية|باللغة العربية|ترجم|عرّب|عرب(?:ها|ه)")  # noqa: RUF001
_ARABIC_TO_ENGLISH = re.compile(
    r"(?<!\w)(?:بال|لل|إلى\s+ال|الى\s+ال)(?:ا|إ)ن(?:ج|ك)ليزي(?:ة|ه)?"  # noqa: RUF001
    r"|(?:باللغة|للغة|إلى\s+اللغة|الى\s+اللغة)\s+(?:ال)?(?:ا|إ)ن(?:ج|ك)ليزي"  # noqa: RUF001
    r"|ترجم\S*\s+(?:\S+\s+){0,3}(?:ال)?(?:ا|إ)ن(?:ج|ك)ليزي"  # noqa: RUF001
)


def _translate(lower: str, clause: str, state: DocState) -> list[Op]:
    """ "fill it in arabic", "translate it", "make it arabic", "بالعربي": the whole
    document in Arabic (or back in English) -- every piece, not a few replacements."""
    if _ARABIC_TO_ENGLISH.search(clause) or _TO_ENGLISH.search(lower):
        return (
            []
            if state.language == "en" and not _has_arabic(state)
            else [Op(op="translate", instruction="en")]
        )
    if _ARABIC_TRANSLATE.search(clause) or _TO_ARABIC.search(lower):
        return [Op(op="translate", instruction="ar")]
    if (
        _NAMES_ARABIC.search(lower + " " + clause)
        and not _NOT_THE_LANGUAGE.search(lower)
        and not _ARABIC_FONT.search(lower + " " + clause)
    ):
        # "make it full arabic", "all in arabic", "arabic please": the document's language
        return [Op(op="translate", instruction="ar")]
    if (
        _NAMES_ENGLISH.search(lower)
        and not _NOT_THE_LANGUAGE.search(lower)
        and (state.language == "ar" or _has_arabic(state))
    ):
        return [Op(op="translate", instruction="en")]
    if re.search(r"\btranslate\b", lower) and not re.search(
        r"\b(?:french|spanish|german|italian|turkish|russian|chinese)\b", lower
    ):
        # "translate it": into the other one
        return [Op(op="translate", instruction="en" if state.language == "ar" else "ar")]
    return []


_NAMES_ARABIC = re.compile(r"\barabic\b|\barab\b|عربي|العربية|عربية")
_NAMES_ENGLISH = re.compile(r"\benglish\b|انجليزي|إنجليزي|الانجليزية|الإنجليزية")
#: A font with "Arabic" in its name -- "font Traditional Arabic" -- is a font, not a
#: request to translate.
_ARABIC_FONT = re.compile(
    r"\b(?:traditional|simplified)\s+arabic\b|\barabic\s+typesetting\b"
    r"|(?:خط|الخط)\s+(?:ال)?عربي(?:ة|ه)?\s+(?:ال)?(?:تقليدي|مبسط)"  # noqa: RUF001
)
#: Arabic as something in the document, not its language: "add Arabic to languages",
#: "I speak Arabic", "an arabic proposal for ..." (a new one).
_NOT_THE_LANGUAGE = re.compile(
    r"\b(?:add|speak|speaks|spoken|languages?|skills?|native|fluent|remove|delete|drop|"
    r"mother tongue)\b|\b(?:arabic|english)\s+(?:proposal|report|letter|cv|resume|memo|"
    r"document|template|invoice|certificate|article|essay)\b.*\b(?:for|about|on)\b"
    r"|(?<!\w)(?:أضف|اضف|ضيف|زيد|زد|احذف|شيل|امسح|أتكلم|اتكلم|بتكلم|أجيد|اجيد|اللغات|لغات|"
    r"المهارات|مهارات)(?!\w)"
)


def _has_arabic(state: DocState) -> bool:
    return any(re.search(r"[\u0600-\u06ff]", t) for t in state.texts())


def _reword(lower: str, clause: str, state: DocState) -> list[Op]:
    """ "make the summary more punchy", "rewrite the summary", "reword my profile":
    the section's words, rewritten (by the model, its facts checked)."""
    found = re.search(
        r"\b(?:rewrite|reword|rephrase|improve|polish|redo|shorten|lengthen|expand|tighten up|"
        r"punch up)\s+(?:the\s+|my\s+)?(.+?)(?:\s+section)?(?:\s+(?:to|so|and|in|as|with)\b.*)?$",
        lower,
    )
    if found and find_section(state, _section_name(found.group(1))) is not None:
        return [Op(op="rewrite_section", section=_section_name(found.group(1)), instruction=clause)]
    found = re.search(
        r"\b(?:make|let)\s+(?:the\s+|my\s+)?(.+?)(?:\s+section)?\s+(?:a (?:bit|little)\s+)?(.*)$",
        lower,
    )
    if (
        found
        and _WORDING.search(found.group(2))
        and find_section(state, _section_name(found.group(1))) is not None
    ):
        return [Op(op="rewrite_section", section=_section_name(found.group(1)), instruction=clause)]
    return []


def _inline(lower: str, clause: str, state: DocState) -> list[Op]:
    found = re.search(
        r"\b(?:put|show|list|make|write|keep|display)\s+(?:the\s+|my\s+)?(.+?)\s+(?:on|in)\s+"
        r"(?:one|a single|1|the same)\s+line\b|\b(?:make|show|put)\s+(?:the\s+|my\s+)?(.+?)\s+"
        r"(?:inline|comma[- ]separated)\b",
        lower,
    )
    if found:
        name = found.group(1) or found.group(2)
        if find_section(state, name) is not None:
            return [Op(op="set_inline", section=name, on=True)]
    found = re.search(
        r"\b(?:put|show|list|make)\s+(?:the\s+|my\s+)?(.+?)\s+(?:as (?:a )?(?:bullet(?:ed)? )?list"
        r"|one per line|as bullets|vertically)\b",
        lower,
    )
    if found and find_section(state, found.group(1)) is not None:
        return [Op(op="set_inline", section=found.group(1), on=False)]
    return []


def _bullets(lower: str, clause: str, state: DocState) -> list[Op]:
    if not re.search(
        r"\bbullets?\b|\bbullet points?\b|\blists?\b|\bpoints\b|\bnumbered\b|\bnumbering\b", lower
    ):
        return []
    if re.search(r"\b(?:no|remove (?:the )?|without)\s*bullets?\b", lower):
        return [Op(op="set_bullets", bullet="none")]
    if re.search(r"\bnumber(?:ed|s|ing)?\b", lower):
        return [Op(op="set_bullets", bullet="number")]
    for word in (
        "dash",
        "hyphen",
        "square",
        "circle",
        "hollow",
        "arrow",
        "check",
        "tick",
        "dot",
        "round",
        "disc",
    ):
        if re.search(rf"\b{word}(?:es|s|ed)?\b", lower):
            return [Op(op="set_bullets", bullet=word)]
    return []


def _dividers(lower: str, clause: str, state: DocState) -> list[Op]:
    lines = r"(?:lines?|dividers?|rules?|separators?|horizontal lines?|underlines?|borders?)"
    if re.search(
        rf"\b(?:remove|delete|no|without|get rid of|drop|hide)\b.{{0,25}}\b{lines}\b", lower
    ):
        return [Op(op="set_dividers", on=False)]
    if re.search(
        rf"\b(?:add|put|use|show|draw|insert|include|want)\b.{{0,25}}\b{lines}\b", lower
    ) and re.search(r"\b(?:sections?|headings?|between|under|below|divide|separate)\b", lower):
        return [Op(op="set_dividers", on=True)]
    return []


def _accent(lower: str, clause: str, state: DocState) -> list[Op]:
    if re.search(
        r"\b(?:remove|no|without|drop)\s+(?:the\s+|all\s+)?(?:colou?rs?|accent)\b"
        r"|\bblack and white\b|\bmonochrome\b|\bno colou?r\b|\bplain black\b|\bunstyled\b"
        r"|\bgr[ae]yscale\b",
        lower,
    ):
        return [Op(op="set_accent", color=None)]
    named = None
    for word in sorted(COLORS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(word)}\b", lower):
            named = word
            break
    hexed = re.search(r"#[0-9a-f]{6}\b", lower)
    if named is None and hexed is None:
        if re.search(
            r"\b(?:add|use|give it|with|put|bring|need|want)\b.{0,15}\b(?:some |a (?:bit|touch) of "
            r"|a little )?colou?r\b|\bmore colou?rful\b|\ba bit colou?rful\b|\baccent colou?r\b",
            lower,
        ):
            return [Op(op="set_accent", color="navy")]
        return []
    if not re.search(
        r"\b(?:colou?r|colou?red|accent|make|turn|change|set|in|headings?|title|name|use|keep"
        r"|stay|all|tables?|header|section)\b",
        lower,
    ):
        return []
    if (
        re.search(r"\bfont\b", lower)
        and not re.search(r"\bcolou?r\b|\baccent\b", lower)
        and named is None
    ):
        return []
    said = hexed.group(0) if hexed else named
    if re.search(r"\btables?\b|\bheader rows?\b", lower):
        # "table header light grey": behind the tables' rows of headings.
        return [Op(op="set_accent", scope="table", color=said)]
    scope = _scope_of(lower, state)
    if scope not in ("all", "headings", "title", "body") and re.search(r"\bsection\b", lower):
        # "make the Terms section red": that section, not every heading (it was).
        return [Op(op="set_accent", scope=scope, color=said)]
    if re.search(r"\b(?:text|body|paragraphs?|writing|words)\b", lower) and not re.search(
        r"\b(?:headings?|headers?|titles?|name|accent)\b", lower
    ):
        # "text color grey", "make the body text dark grey": the text, not the headings.
        return [Op(op="set_accent", scope="body", color=said)]
    return [Op(op="set_accent", color=said)]


def _section_name(raw: str) -> str:
    name = re.sub(r"^(?:the|my|a|an)\s+", "", raw.strip(" '\"."))
    name = re.sub(r"\s+(?:section|part|block|heading|list)$", "", name)
    return name.strip(" '\".")


def _sections(lower: str, clause: str, state: DocState) -> list[Op]:
    original = re.sub(
        r"^(?:please|can you|could you|also|now)\s+", "", clause.strip(" .!?"), flags=re.IGNORECASE
    )
    # rename
    found = re.search(
        r"\b(?:rename|retitle|call)\s+(?:the\s+)?(.+?)(?:\s+section|\s+heading)?\s+(?:to|as|into)\s+(.+)$",
        original,
        re.IGNORECASE,
    ) or re.search(
        r"\bchange\s+(?:the\s+)?(.+?)\s+(?:section\s+)?(?:title|heading|name)\s+to\s+(.+)$",
        original,
        re.IGNORECASE,
    )
    found = found or re.search(
        r"\b(?:call|name)\s+(?:the\s+)?(.+?)\s+section\s+[\"']?(.+?)[\"']?$",
        original,
        re.IGNORECASE,
    )
    if (
        found
        and _section_name(found.group(1)).casefold()
        not in ("job", "my job", "document", "main", "my")
        and find_section(state, _section_name(found.group(1))) is not None
    ):
        return [
            Op(
                op="rename_section",
                section=_section_name(found.group(1)),
                title=found.group(2).strip(" '\"."),
            )
        ]
    # move
    found = re.search(
        r"\b(?:move|put|place|bring|shift)\s+(?:the\s+|my\s+)?(.+?)(?:\s+section)?\s+(to the top"
        r"|to the bottom|at the top|at the bottom|first|last|to the end|to the start"
        r"|to the beginning|above|before|below|after|under|on top of|ahead of)\s*(?:the\s+"
        r"|my\s+)?(.*?)(?:\s+section)?$",
        lower,
    )
    if found and find_section(state, _section_name(found.group(1))) is not None:
        where = found.group(2)
        target = _section_name(found.group(3)) if found.group(3) else None
        position = (
            "top" if where in ("to the top", "at the top", "first", "to the start",
                               "to the beginning")
            else "bottom" if where in ("to the bottom", "at the bottom", "last", "to the end")
            else "before" if where in ("above", "before", "on top of", "ahead of")
            else "after"
        )  # fmt: skip
        if position in ("before", "after") and (not target or find_section(state, target) is None):
            return []
        return [
            Op(
                op="move_section",
                section=_section_name(found.group(1)),
                position=position,
                target=target,
            )
        ]
    # "remove my first job": an entry, by its place
    found = re.search(
        r"\b(?:remove|delete|drop|take out|get rid of)\s+(?:my|the)\s+"
        r"(first|second|third|last|latest|most recent|current|earliest|oldest|newest)\s+"
        r"(job|position|role|work|internship|entry|"
        r"degree|school|diploma|education)\b",
        lower,
    )
    if found:
        which, what = found.group(1), found.group(2)
        section = (
            "education" if what in ("degree", "school", "diploma", "education") else "experience"
        )
        listed = state.section(section)
        if listed is not None and listed.entries:
            # Listed newest first: "my first job" is the earliest -- the last listed.
            index = {
                "first": -1, "earliest": -1, "oldest": -1, "second": 2, "third": 3,
                "last": 1, "latest": 1, "most recent": 1, "current": 1, "newest": 1,
            }[which]  # fmt: skip
            if which == "second" and len(listed.entries) == 2:
                index = 1  # of two, the second-earliest is the newer
            return [Op(op="remove_entry", section=listed.id, index=index)]
    # remove an item from a section
    found = re.search(
        r"\b(?:remove|delete|drop|take out|take off|get rid of|cut)\s+(.+?)\s+from\s+(?:the\s+"
        r"|my\s+)?(.+?)(?:\s+section|\s+list)?$",
        original,
        re.IGNORECASE,
    )
    if found and find_section(state, _section_name(found.group(2))) is not None:
        return [
            Op(
                op="remove_item",
                section=_section_name(found.group(2)),
                match=found.group(1).strip(" '\""),
            )
        ]
    # remove a section
    found = re.search(
        r"\b(?:remove|delete|drop|take out|get rid of|cut|hide)\s+(?:the\s+|my\s+)?(?:whole\s+"
        r"|entire\s+)?(.+?)(?:\s+section|\s+part)?$",
        lower,
    )
    if found:
        name = _section_name(found.group(1))
        said_section = bool(re.search(r"\b(?:section|part)\s*$", found.group(0)))
        if find_section(state, name, strict=not said_section) is not None and not re.search(
            r"\b(?:bold|italic|colou?r|lines?|dividers?|bullets?|spacing|margins?)\b", name
        ):
            return [Op(op="remove_section", section=name)]
    arabic = re.search(r"احذف (?:قسم )?(\S+)", clause)
    if arabic and find_section(state, arabic.group(1)) is not None:
        return [Op(op="remove_section", section=arabic.group(1))]
    # add items to a section
    found = re.search(
        r"\badd\s+(.+?)\s+(?:to|in|into|under|on)\s+(?:the\s+|my\s+)?(.+?)(?:\s+section|\s+list)?$",
        original,
        re.IGNORECASE,
    )
    if (
        found
        and find_section(state, _section_name(found.group(2)), strict=True) is not None
        and not re.search(r"\bsection\b", found.group(1), re.IGNORECASE)
        and not re.fullmatch(
            r"(?:a |an |another |one more )?(?:line|sentence|paragraph|bullet|point|note|"
            r"something|bit|word|phrase)s?(?: about .*)?",
            found.group(1).strip(),
            re.IGNORECASE,
        )
    ):
        items = [
            i.strip(" '\".")
            for i in re.split(r",\s*(?:and\s+)?|\s+and\s+", found.group(1))
            if i.strip(" '\".")
        ]
        return [Op(op="add_item", section=_section_name(found.group(2)), items=items)]
    # add a section
    found = re.search(
        r"\badd\s+(?:a\s+|an\s+|another\s+|new\s+)*(?:section\s+(?:called|named|titled|for|about"
        r"|on)\s+[\"']?(.+?)[\"']?|[\"']?(.+?)[\"']?\s+section)(?:\s+(above|before|below|after"
        r"|at the top|at the bottom|at the end)\s*(?:the\s+)?(.*?)(?:\s+section)?)?$",
        original,
        re.IGNORECASE,
    )
    if found:
        title = (found.group(1) or found.group(2) or "").strip()
        title = re.sub(r"^(?:a|an|new)\s+", "", title, flags=re.IGNORECASE)
        if title and len(title) <= 40:
            where = (found.group(3) or "").casefold()
            target = _section_name(found.group(4) or "") or None
            position = (
                "top" if where == "at the top"
                else "before" if where in ("above", "before") and target
                else "after" if where in ("below", "after") and target
                else "bottom"
            )  # fmt: skip
            return [
                Op(
                    op="add_section",
                    title=title[:1].upper() + title[1:],
                    position=position,
                    target=target if position in ("before", "after") else None,
                )
            ]
    return []


def _words(lower: str, clause: str, state: DocState) -> list[Op]:
    original = clause.strip(" .!?")
    # "my phone number is ...", "the date is ..." -- a placeholder left to fill
    contact = _contact_change(original, state)
    if contact:
        return contact
    bracket = _bracket_filled(original, state)
    if bracket:
        return bracket
    for name in _unfilled(state):
        label = name.split(".")[-1].replace("_", " ")
        found = re.search(
            rf"\b(?:my |the |his |her |our )?{re.escape(label)}"
            r"(?: number| address)? (?:is|=|:|should be|will be|to)\s+(.+)$",
            original,
            re.IGNORECASE,
        )
        if found:
            return [Op(op="set_field", field=name, text=found.group(1).strip(" '\""))]
    found = re.search(
        r"\b(?:change|replace|switch|correct|update)\s+[\"']?(.+?)[\"']?\s+(?:to|with|into|by|for)\s+[\"']?(.+?)[\"']?$",
        original,
        re.IGNORECASE,
    )
    if found:
        old, new = found.group(1).strip(), found.group(2).strip()
        old = re.sub(r"^(?:the (?:word|name|text|date|phrase)\s+)", "", old, flags=re.IGNORECASE)
        # As the document writes it: "change cs to cce" is "Computer Science" there.
        written = _said_in_document(old, state) or (old if _in_document(state, old) else None)
        if not written and _says_exactly(new, state):
            return [Op(op="note", text=f"It already says {_says_exactly(new, state)!r}")]
        if written and not re.search(
            r"\b(?:font|size|colou?r|margins?|spacing|page|columns?|title|heading|section)\b",
            old,
            re.IGNORECASE,
        ):
            replace = new if written == old else _cased_like(new, written)
            if written != old and written.casefold() == old.casefold() and new.islower():
                replace = _cased_like(new, written)  # "computer science" written "Computer Science"
            return [Op(op="replace_text", find=written, replace=replace)]
    found = re.search(
        r"\b(?:change|set|rename|make)\s+(?:my |the )?(?:name|title|document title"
        r"|main title)\s+(?:to|as|into)\s+[\"']?(.+?)[\"']?$",
        original,
        re.IGNORECASE,
    )
    if found:
        return [Op(op="set_header", part="title", text=found.group(1).strip())]
    found = re.search(
        r"\b(?:change|set|make)\s+(?:my |the )?(?:headline|subtitle|tagline|job title)\s+"
        r"(?:(?:at the top|in the header|on top|under (?:my|the) name)\s+)?(?:to|as"
        r"|into)\s+[\"']?(.+?)[\"']?$",
        original,
        re.IGNORECASE,
    )
    if found:
        return [Op(op="set_header", part="subtitle", text=found.group(1).strip())]
    return []


#: What people call a contact field, and how its value looks.
_CONTACTS = {
    "links": (
        r"linked ?in|github|website|portfolio|site|links?",
        r"\S*(?:linkedin|github|www\.|https?://)\S*",
    ),
    "phone": (
        r"phone(?: number)?|mobile(?: number)?|cell(?: number)?|number",
        r"\+?\d[\d\s().-]{6,}\d",
    ),
    "email": (r"e-?mail(?: address)?|mail", r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
}


def _bracket_filled(said: str, state: DocState) -> list[Op]:
    """ "the date is 12 May 2026", "التاريخ هو 12 أيار": a [Date] / [التاريخ] left in a
    drafted document, filled."""
    gaps = {
        m.group(1).strip(): m.group(0)
        for t in state.texts()
        for m in re.finditer(r"\[([^\[\]\n]{1,60})\]", t)
    }
    for label, gap in gaps.items():
        found = re.search(
            rf"\b(?:the |my |our )?{re.escape(label)}\s+"
            r"(?:is|will be|should be|=|:|هو|هي|سيكون)\s+(.+)$"
            rf"|(?<!\w)(?:ال)?{re.escape(label)}\s*(?:هو|هي|:)\s*(.+)$",
            said,
            re.IGNORECASE,
        )
        if found:
            value = (found.group(1) or found.group(2) or "").strip(" .'\"")
            if value:
                return [Op(op="replace_text", find=gap, replace=value)]
    return []


def _contact_change(said: str, state: DocState) -> list[Op]:
    """ "my phone number changed to ...", "my linkedin is ...": the field filled when it is
    empty, the old value replaced when it is not."""
    for field_name, (words, looks) in _CONTACTS.items():
        found = re.search(
            rf"\b(?:my |the |his |her )?(?:{words})\s+"
            r"(?:is now|is|changed to|has changed to|should be|=|:)\s+(\S.*)$",
            said,
            re.IGNORECASE,
        )
        if not found:
            continue
        value = found.group(1).strip(" '\".")
        if not re.fullmatch(looks, value):
            continue
        if field_name in _unfilled(state):
            return [Op(op="set_field", field=field_name, text=value)]
        for text in state.texts():
            old = re.search(looks, text)
            if old and old.group(0) != value:
                return [Op(op="replace_text", find=old.group(0), replace=value)]
    return []


def _unfilled(state: DocState) -> list[str]:
    from offline_analyzer.builder.ops import unfilled

    return list(dict.fromkeys(unfilled(state)))


def _in_document(state: DocState, text: str) -> bool:
    wanted = text.casefold().strip()
    return bool(wanted) and any(wanted in t.casefold() for t in state.texts())


#: In order: the first rule that reads a clause wins.
_RULES = [
    _fit,
    _translate,
    _reword,
    _stand_out,
    _columns,
    _sections,
    _margins,
    _page,
    _font,
    _spacing,
    _size,
    _inline,
    _bullets,
    _dividers,
    _emphasis,
    _align,
    _accent,
    _words,
]


def special(request: str) -> tuple[str, int] | None:
    """("undo" | "redo" | "changes" | "rewrite", how many) for those requests; None
    for any other."""
    return _special(normalised(request).strip())


def pages_asked(request: str) -> int | None:
    """The page count a request asks to fit on ("make it one page" -> 1); None when it
    asks for none."""
    for clause in clauses(request):
        ops = _fit(normalised(clause), clause, DocState())
        if ops:
            return ops[0].pages
    return None
