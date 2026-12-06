"""The person's house style (Ali, 2026-11-03): one look given to every document the
app makes, before it reaches them -- set once in Settings (1A), applied to each Word
file the app writes and so to its PDF (1B), and to any Word file they hand it (1C).

The style is kept as a small JSON file in the data folder, beside the documents it
styles, with the documents it is turned off for. It can be described in a sentence:
the template model reads it ("navy headings, Arial 11, narrow margins"); without a
model, the words for fonts, sizes, colours, page size and margins are read by rule.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import HouseStyle
from offline_analyzer.core.ports import DocumentConverter, LanguageModel
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.services.template_generation import COLOR_NAMES, FONTS, color
from offline_analyzer.templates.house_styler import apply_house_style

logger = logging.getLogger(__name__)

#: Where the style lives, in the data folder.
FILE_NAME = "house_style.json"

#: "size 12", "12 pt", and Arabic "بحجم 12" (حجم: size).
_SIZE = re.compile(r"(?:size|font size|text size|حجم)\s*(\d{1,2})|\b(\d{1,2})\s*(?:pt|points?)\b")
_FONT_AND_SIZE = re.compile(
    r"\b(" + "|".join(re.escape(f) for f in FONTS) + r")\s+(\d{1,2})\b", re.I
)
#: The colours a person names, light and dark ones too: "light grey" is not "grey".
COLORS = {
    **COLOR_NAMES,
    "light grey": "#D9D9D9", "light gray": "#D9D9D9", "dark grey": "#404040",
    "dark gray": "#404040", "light green": "#E2EFDA", "light yellow": "#FFF2CC",
    "light orange": "#FBE5D6", "light purple": "#E4DFEC", "light red": "#F8CBAD",
    "light pink": "#FCE4EC", "dark orange": "#C55A11", "dark purple": "#3F1F5C",
}  # fmt: skip
#: "navy headings", "headings in dark red", "table header light blue", "text grey".
_COLOR_FOR = {
    # The table's first: "light blue table header" is the table's, not the headings'.
    "table_header_color": ("table",),
    # "make the headers black": in a sentence about colour, headers are the headings.
    "heading_color": ("heading", "title", "header"),
    "text_color": ("text", "body"),
}


class HouseStyles:
    def __init__(
        self,
        data_folder: Callable[[], Path],
        model: LanguageModel | None = None,
        converter: DocumentConverter | None = None,
        *,
        max_tokens: int = 1024,
    ) -> None:
        """`data_folder` is asked on each call: Settings can switch libraries.
        `converter` makes the PDF of a restyled file (1C) when it can."""
        self._data_folder = data_folder
        self._model = model
        self._converter = converter
        self._max_tokens = max_tokens

    # --- the style ------------------------------------------------------------------

    def get(self) -> HouseStyle:
        saved = self._read().get("style")
        try:
            return HouseStyle.model_validate(saved) if saved else HouseStyle()
        except ValueError:
            logger.warning("The saved house style could not be read; using the default")
            return HouseStyle()

    def save(self, style: HouseStyle) -> HouseStyle:
        kept = self._read()
        kept["style"] = json.loads(style.model_dump_json())
        self._write(kept)
        return style

    def on_for(self, project_id: str) -> bool:
        """Whether a document gets the house style; on unless turned off for it."""
        return project_id not in set(self._read().get("off_for") or [])

    def set_for(self, project_id: str, on: bool) -> None:
        kept = self._read()
        off = set(kept.get("off_for") or [])
        (off.discard if on else off.add)(project_id)
        kept["off_for"] = sorted(off)
        self._write(kept)

    # --- applying it (1B, 1C) -------------------------------------------------------

    def apply(self, path: Path, project_id: str | None = None) -> bool:
        """Style a Word file the app has just made, in place: when the style is on,
        and on for `project_id`. A PDF (a filled form) is left as it is. Never stops
        the document being made: a file it cannot style is kept unstyled."""
        style = self.get()
        if path.suffix.lower() != ".docx" or not style.enabled:
            return False
        if project_id is not None and not self.on_for(project_id):
            return False
        try:
            apply_house_style(path, style)
        except Exception:
            logger.exception("Could not give %s the house style; kept as it was", path.name)
            return False
        return True

    def put_on(self, path: Path) -> bool:
        """The house style on a Word file now, in place, because the person asked for it
        ("convert it into my house style") -- on or not for every document made. A file
        it cannot style is left as it was."""
        if path.suffix.lower() != ".docx":
            return False
        try:
            apply_house_style(path, self.get())
        except Exception:
            logger.exception("Could not give %s the house style; kept as it was", path.name)
            return False
        return True

    def restyle(self, source: Path, folder: Path | None = None) -> list[Path]:
        """A Word file the person gives, copied as "<name> (styled).docx" in `folder`
        (its own folder by default) with the house style, and as a PDF too when this
        machine can make one. The file given is only read."""
        if source.suffix.lower() != ".docx":
            raise ValueError("Only a Word file (.docx) can be restyled")
        target = _free(folder or source.parent, f"{source.stem} (styled)", ".docx")
        shutil.copyfile(source, target)
        apply_house_style(target, self.get())
        made = [target]
        if self._converter is not None and self._converter.unavailable() is None:
            pdf = _free(target.parent, target.stem, ".pdf")
            try:
                self._converter.to_pdf(target, pdf)
                made.append(pdf)
            except Exception:
                logger.exception("No PDF of %s", target.name)
        return made

    def can_make_pdf(self) -> bool:
        return self._converter is not None and self._converter.unavailable() is None

    # --- described in a sentence (1A) ------------------------------------------------

    def describe(self, request: str) -> HouseStyle:
        """The style changed as `request` says, not saved: read by the model when
        there is one, by rule otherwise (and when the model fails)."""
        current = self.get()
        if self._model is not None:
            try:
                return self._by_model(request, current)
            except Exception:
                logger.exception("The model could not read the style; reading it by rule")
        return style_by_rule(request, current)

    def _by_model(self, request: str, current: HouseStyle) -> HouseStyle:
        assert self._model is not None
        shown = current.model_dump(exclude={"enabled", "logo"})
        prompt = render(
            "house_style",
            request=request,
            current=json.dumps(shown, indent=1),
            fonts=", ".join(FONTS),
        )
        raw = self._model.chat(
            [{"role": "user", "content": prompt}],
            json_schema=_SCHEMA,
            max_tokens=self._max_tokens,
            think=False,
        )
        said = json.loads(raw)
        if not isinstance(said, dict):
            raise ValueError("not an object")
        merged: dict[str, Any] = current.model_dump()
        for key in shown:
            if key in said:
                merged[key] = said[key]
        for key in ("heading_color", "text_color", "table_header_color"):
            named = str(merged[key] or "").strip().casefold()
            merged[key] = COLORS.get(named) or color(merged[key], getattr(current, key))
        if merged["font"] not in FONTS:
            merged["font"] = current.font
        if merged["heading_font"] and merged["heading_font"] not in FONTS:
            merged["heading_font"] = current.heading_font
        merged["font_size"] = min(16, max(8, int(merged["font_size"] or current.font_size)))
        # What the person said in so many words wins over the model's reading.
        return style_by_rule(request, HouseStyle.model_validate(merged))

    # --- the file ------------------------------------------------------------------

    def _path(self) -> Path:
        return self._data_folder() / FILE_NAME

    def _read(self) -> dict[str, Any]:
        try:
            kept = json.loads(self._path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return kept if isinstance(kept, dict) else {}

    def _write(self, kept: dict[str, Any]) -> None:
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(kept, indent=1, ensure_ascii=False), encoding="utf-8")


def style_by_rule(request: str, style: HouseStyle) -> HouseStyle:
    """The style words in `request` read without a model: a font, a size, a colour
    for the headings / text / table header, A4 or Letter, the margins, page
    numbers. What it does not mention stays."""
    return style.model_copy(update=rule_changes(request))


#: What a document's look can be changed in, by asking (templates/word_look.py).
LOOK_FIELDS = (
    "font", "heading_font", "body_font", "font_size", "heading_size", "title_size",
    "size_delta", "heading_size_delta", "title_size_delta", "heading_color", "text_color",
    "table_header_color", "align", "heading_align", "title_align", "line_spacing",
    "line_spacing_delta", "paragraph_spacing_delta", "margins", "margins_cm", "page_size",
    "orientation", "heading_bold", "heading_italic", "body_bold", "body_italic",
    "title_bold", "title_italic",
)  # fmt: skip


def look_changes(request: str) -> dict[str, Any]:
    """What `request` changes of a document's look ("make the headers black and the
    font Times New Roman"): only what it says, nothing else."""
    return look_of(request)


def look_of(request: str, outline: list[str] | None = None) -> dict[str, Any]:
    """Everything `request` asks of a Word file's look, in English or Arabic -- fonts,
    sizes, colours, alignment, spacing, margins, the page, bold and italic -- as
    templates/word_look.py takes it. One grammar with the builder's: its rules read the
    request (Arabic said again in their English, builder/look_words.py), the part a
    colour is for (the table's header, the text) read here too.

    `outline`: the file's own section headings (word_look.outline), so "the Terms
    section" and "the second section" are its own: their look under "sections"; one
    it does not have under "missing_sections". Without it, a section is kept by the
    name said."""
    from offline_analyzer.builder import look_words, rules

    english = look_words.in_english(request) or request
    said = rule_changes(english)
    # Read against the file's own sections; with none known yet, a section is kept as
    # said ("second") and read against the file's once it is open.
    reading = rules.read(request, _outline_state(outline or []))
    ops = [op for op in reading.ops if op.op != "format"]
    # The page size is the rules' to read ("the cover letter template" is no Letter
    # page); so is the font when they read one ("headings in Georgia": the headings');
    # a colour said of a section or a table is theirs, not the headings'.
    scoped = any(_section_scope(op) or (op.scope or "") == "table" for op in ops)
    taken = [] if scoped else ["heading_color", "text_color", "table_header_color"]
    if not scoped and not any(op.op == "set_font" for op in ops):
        taken.append("font")
    look: dict[str, Any] = {k: said[k] for k in taken if k in said}
    if "margins" in said:
        look["margins"] = said["margins"]
    for op in ops:
        _from_op(op, look, said, outline)
    # Word's own formatting -- a page break, Heading 1, underline, page numbers ...
    # (templates/word_format.py), kept as rules.
    from offline_analyzer.templates import word_format

    formats = [rule for op in reading.ops if op.op == "format" for rule in op.rules or []]
    if formats:
        look["formats"] = word_format.from_model({"rules": formats}, outline or [])
        if not look["formats"] and not outline:
            look["formats"] = word_format.merged([], formats)  # read against the file later
        if not look["formats"]:
            del look["formats"]
    if reading.missing:
        look.setdefault("missing_sections", []).extend(reading.missing)
    return look


def _outline_state(outline: list[str]) -> Any:
    """A document of just these section headings: what the rules read a Word file's
    sections from ("the second section" is its second)."""
    from offline_analyzer.builder.state import DocState

    sections = [{"id": f"s{n}", "title": title, "kind": "text"} for n, title in enumerate(outline)]
    return DocState.model_validate(
        {"doc_type": "document", "name": "document", "role": "document", "sections": sections}
    )


def _section_scope(op: Any) -> str | None:
    """The section an operation is for, when it is one: "Terms", "the الشروط section"."""
    scope = (op.scope or "").strip()
    if op.section:
        return str(op.section)
    if not scope or scope.casefold() in ("all", "body", "text", "headings", "title", "table"):
        return None
    return scope


#: The builder's operations on the look; any other asks for the words changed.
_LOOK_OPS = frozenset(
    {"set_font", "set_size", "set_emphasis", "set_spacing", "set_margins", "set_page",
     "set_align", "set_accent", "set_columns", "set_bullets", "set_dividers"}
)  # fmt: skip


def asks_words(request: str) -> bool:
    """Whether `request` asks for more than the look -- words added, removed, written
    ("make the headings black and add a skills section"). "make the table header grey"
    asks only the look, though "table" is a word of the document's."""
    from offline_analyzer.builder import library, look_words, rules

    reading = rules.read(request, library.load("report"))
    if reading.special is not None:
        return False
    if any(op.op not in _LOOK_OPS for op in reading.ops):
        return True
    if look_words.has_arabic(request) and look_words.asks_content(request):
        return True
    return any(not look_of(clause) for clause in reading.unknown)


#: Colours by their hex, to say them by name.
_COLOUR_WORDS = {
    "#000000": ("black", "أسود"), "#FFFFFF": ("white", "أبيض"), "#7F7F7F": ("grey", "رمادي"),
    "#D9D9D9": ("light grey", "رمادي فاتح"), "#404040": ("dark grey", "رمادي داكن"),
    "#C00000": ("red", "أحمر"), "#7F0000": ("dark red", "أحمر داكن"),
    "#2F5597": ("blue", "أزرق"), "#1F3864": ("dark blue", "أزرق داكن"),
    "#DEEAF6": ("light blue", "أزرق فاتح"), "#2E7D32": ("green", "أخضر"),
    "#ED7D31": ("orange", "برتقالي"), "#7030A0": ("purple", "بنفسجي"),
}  # fmt: skip
_EMPHASIS_WORDS = {
    ("bold", True): ("bold", "عريض"), ("bold", False): ("not bold", "غير عريض"),
    ("italic", True): ("italic", "مائل"), ("italic", False): ("not italic", "غير مائل"),
}  # fmt: skip
_ALIGN_WORDS = {"left": ("left", "إلى اليسار"), "right": ("right", "إلى اليمين"),
                "center": ("centred", "في الوسط"), "justify": ("justified", "مضبوط")}  # fmt: skip


def look_said(look: dict[str, Any], arabic: bool = False) -> str:
    """What a look change did, in a few words: "headings black, font Arial, margins 2
    cm"; in Arabic when the person asked in Arabic."""
    at = 1 if arabic else 0

    def colour_name(value: str) -> str:
        return _COLOUR_WORDS.get(str(value).upper(), (value, value))[at]

    def step(delta: float) -> str:
        bigger = float(delta) > 0
        return ("a step bigger", "أكبر")[at] if bigger else ("a step smaller", "أصغر")[at]

    parts: list[str] = []
    if look.get("formats"):
        from offline_analyzer.templates import word_format

        parts += [word_format.describe(rule) for rule in look["formats"]]
    labels = {
        "font": ("font {}", "الخط {}"), "heading_font": ("headings font {}", "خط العناوين {}"),
        "body_font": ("text font {}", "خط النص {}"), "font_size": ("text {} pt", "حجم النص {}"),
        "heading_size": ("headings {} pt", "حجم العناوين {}"),
        "title_size": ("title {} pt", "حجم العنوان {}"),
        "line_spacing": ("line spacing {}", "تباعد الأسطر {}"),
        "page_size": ("{} page", "ورق {}"),
    }  # fmt: skip
    for key, value in look.items():
        if key in labels:
            shown = f"{float(value):g}" if isinstance(value, int | float) else value
            parts.append(labels[key][at].format(shown))
        elif key == "heading_color":
            parts.append(("headings {}", "لون العناوين {}")[at].format(colour_name(value)))
        elif key == "text_color":
            parts.append(("text {}", "لون النص {}")[at].format(colour_name(value)))
        elif key == "table_header_color":
            parts.append(("table header {}", "لون رأس الجدول {}")[at].format(colour_name(value)))
        elif key == "size_delta":
            parts.append(("text {}", "النص {}")[at].format(step(value)))
        elif key == "heading_size_delta" and "size_delta" not in look:
            parts.append(("headings {}", "العناوين {}")[at].format(step(value)))
        elif key == "title_size_delta" and "size_delta" not in look:
            parts.append(("title {}", "العنوان {}")[at].format(step(value)))
        elif key in ("align", "heading_align", "title_align"):
            what = {"align": ("text", "النص"), "heading_align": ("headings", "العناوين"),
                    "title_align": ("title", "العنوان")}[key][at]  # fmt: skip
            parts.append(f"{what} {_ALIGN_WORDS.get(value, (value, value))[at]}")
        elif key in ("line_spacing_delta", "paragraph_spacing_delta"):
            wider = float(value) > 0
            words = ("more spacing", "مسافات أوسع") if wider else ("tighter spacing", "مسافات أضيق")
            if words[at] not in parts:
                parts.append(words[at])
        elif key == "margins":
            parts.append(("{} margins", "هوامش {}")[at].format(value))
        elif key == "margins_cm":
            for side, cm in value.items():
                cm = f"{float(cm):g}"
                parts.append(("margins {} cm", "الهوامش {} سم")[at].format(cm) if side == "all"
                             else f"{side} margin {cm} cm")  # fmt: skip
        elif key == "orientation":
            parts.append(value if not arabic else ("أفقي" if value == "landscape" else "عمودي"))
        elif key.endswith(("_bold", "_italic")):
            who = {"heading": ("headings", "العناوين"), "title": ("title", "العنوان"),
                   "body": ("text", "النص")}[key.split("_")[0]][at]  # fmt: skip
            kind = key.split("_")[1]
            word = _EMPHASIS_WORDS[(kind, bool(value))][at]
            parts.append(f"{who} {word}")
        elif key == "sections":
            for name, sub in value.items():
                inner = look_said(sub, arabic).split(": ", 1)[-1].rstrip(".")
                parts.append(f"قسم {name}: {inner}" if arabic else f"the {name} section: {inner}")
    joined = ("، " if arabic else ", ").join(parts)
    if not parts:
        return ""
    return f"غيّرت المظهر: {joined}." if arabic else f"Changed the look: {joined}."


def _said_name(scope: str) -> str:
    """ "terms section" -> "terms": the name as said."""
    return re.sub(r"^(?:the|my)\s+|\s+section$", "", scope.strip(), flags=re.IGNORECASE)


def _outline_title(scope: str, outline: list[str] | None) -> str | None:
    """The heading of the file's own section `scope` names; the name itself when the
    file is not known yet (the chat reading a request); None when the file has none."""
    if outline is None:
        return _said_name(scope)
    from offline_analyzer.builder.state import find_section

    index = find_section(_outline_state(outline), scope)
    return outline[index] if index is not None else None


def _section_look(op: Any, sub: dict[str, Any]) -> None:
    """An operation on one section, as the look of its text."""
    from offline_analyzer.builder.ops import colour as named_colour

    if op.op == "set_emphasis":
        if op.bold is not None:
            sub["body_bold"] = op.bold
        if op.italic is not None:
            sub["body_italic"] = op.italic
    elif op.op == "set_accent":
        sub["text_color"] = named_colour(op.color) or "#000000"
    elif op.op == "set_font" and op.family:
        sub["font"] = op.family
    elif op.op == "set_size" and op.size:
        sub["font_size"] = op.size
    elif op.op == "set_size" and op.delta:
        sub["size_delta"] = op.delta
    elif op.op == "set_align" and op.align:
        sub["align"] = op.align


def _from_op(
    op: Any, look: dict[str, Any], said: dict[str, Any], outline: list[str] | None = None
) -> None:
    """One of the builder's operations, as the Word look it asks for."""
    from offline_analyzer.builder.ops import colour as named_colour

    scope = (op.scope or "all").casefold()
    if op.op == "set_accent" and scope == "table":
        # The lighter shades of the house palette behind a table's headings.
        look["table_header_color"] = said.get("table_header_color") or named_colour(op.color)
        return
    section = _section_scope(op)
    if section is not None:
        # "make the Terms section bold", «اجعل قسم الشروط عريضا»: that section only.
        title = _outline_title(section, outline)
        if title is None:
            look.setdefault("missing_sections", []).append(_said_name(section))
            return
        _section_look(op, look.setdefault("sections", {}).setdefault(title, {}))
        return
    part = "heading" if scope == "headings" else "title" if scope == "title" else "body"
    if op.op == "set_font" and op.family:
        key = {"heading": "heading_font", "title": "heading_font"}.get(part, "font")
        look[key if scope != "body" else "body_font"] = op.family
    elif op.op == "set_size" and op.size:
        look[{"heading": "heading_size", "title": "title_size"}.get(part, "font_size")] = op.size
    elif op.op == "set_size" and op.delta:
        if scope == "all":  # "bigger text": everything a step bigger
            for key in ("size_delta", "heading_size_delta", "title_size_delta"):
                look[key] = op.delta
        else:
            step = {"heading": "heading_size_delta", "title": "title_size_delta"}.get(part)
            look[step or "size_delta"] = op.delta
    elif op.op == "set_emphasis":
        prefix = {"heading": "heading", "title": "title"}.get(part, "body")
        if op.bold is not None:
            look[f"{prefix}_bold"] = op.bold
        if op.italic is not None:
            look[f"{prefix}_italic"] = op.italic
    elif op.op == "set_align" and op.align:
        look[{"heading": "heading_align", "title": "title_align"}.get(part, "align")] = op.align
    elif op.op == "set_spacing":
        if op.what == "line" and op.value:
            look["line_spacing"] = op.value
        elif op.what == "line" and op.delta:
            look["line_spacing_delta"] = op.delta
        elif op.what == "paragraph" and op.delta:
            look["paragraph_spacing_delta"] = op.delta
    elif op.op == "set_margins" and op.value:
        look.pop("margins", None)
        look.setdefault("margins_cm", {})[op.side or "all"] = op.value
    elif op.op == "set_page":
        if op.page_size in ("A4", "Letter"):
            look["page_size"] = op.page_size
        if op.orientation in ("portrait", "landscape"):
            look["orientation"] = op.orientation
    elif op.op == "set_accent":
        if "table_header_color" in said and "heading_color" not in said:
            return  # "the table header light grey": the table's, read above
        hexed = named_colour(op.color) or "#000000"  # black is no accent there
        key = "text_color" if scope in ("body", "text") else "heading_color"
        look.setdefault(key, hexed)


def rule_changes(request: str) -> dict[str, Any]:
    """The style words in `request`, as the fields they change."""
    text = request.casefold()
    changes: dict[str, Any] = {}
    if pair := _FONT_AND_SIZE.search(request):
        changes["font"] = next(f for f in FONTS if f.casefold() == pair.group(1).casefold())
        if 8 <= int(pair.group(2)) <= 16:
            changes["font_size"] = int(pair.group(2))
    elif font := next((f for f in FONTS if f.casefold() in text), None):
        changes["font"] = font
    if size := _SIZE.search(text):
        number = int(size.group(1) or size.group(2))
        if 8 <= number <= 16:
            changes["font_size"] = number
    names = sorted(COLORS, key=len, reverse=True)  # "dark blue" before "blue"
    for part in re.split(r"[,;.]| and ", text):
        named = next((n for n in names if re.search(rf"\b{re.escape(n)}\b", part)), None)
        if named is None:
            continue
        for key, words in _COLOR_FOR.items():
            if any(w in part for w in words):
                changes[key] = COLORS[named]
                break
    if re.search(r"\ba4\b", text):
        changes["page_size"] = "A4"
    elif re.search(r"\bletter\b", text):
        changes["page_size"] = "Letter"
    for margin in ("narrow", "wide", "normal"):
        if re.search(rf"\b{margin}\b[^,;.]*\bmargins?\b|\bmargins?\b[^,;.]*\b{margin}\b", text):
            changes["margins"] = margin
    if re.search(r"\bno page numbers?\b|\bwithout page numbers?\b", text):
        changes["page_numbers"] = False
    elif re.search(r"\bpage numbers?\b", text):
        changes["page_numbers"] = True
    if re.search(r"\blogo\b[^,;.]*\bleft\b|\bleft\b[^,;.]*\blogo\b", text):
        changes["logo_position"] = "left"
    elif re.search(r"\blogo\b[^,;.]*\bright\b|\bright\b[^,;.]*\blogo\b", text):
        changes["logo_position"] = "right"
    return changes


def _free(folder: Path, stem: str, suffix: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{stem}{suffix}"
    number = 2
    while target.exists():
        target = folder / f"{stem} ({number}){suffix}"
        number += 1
    return target


_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "font": {"type": "string"},
        "font_size": {"type": "integer"},
        "heading_font": {"type": "string"},
        "heading_color": {"type": "string"},
        "text_color": {"type": "string"},
        "table_header_color": {"type": "string"},
        "page_size": {"type": "string", "enum": ["A4", "Letter"]},
        "margins": {"type": "string", "enum": ["normal", "narrow", "wide"]},
        "header_text": {"type": "string"},
        "footer_text": {"type": "string"},
        "page_numbers": {"type": "boolean"},
        "logo_position": {"type": "string", "enum": ["left", "right"]},
    },
    "required": [
        "font",
        "font_size",
        "heading_font",
        "heading_color",
        "text_color",
        "table_header_color",
        "page_size",
        "margins",
        "header_text",
        "footer_text",
        "page_numbers",
        "logo_position",
    ],
}
