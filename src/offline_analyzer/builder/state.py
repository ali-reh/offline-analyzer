"""What a built document *is*: one structured state, the single source of truth.

A template and a filled document share the shape: a header (the name or title, a line
under it, the contact details), then sections -- text, a list, repeating entries (jobs,
degrees), label/value pairs, a table, signature lines -- and the settings that decide how
it looks: typography and page layout. Every edit changes this state; the file is drawn
from it, every time, so what the model is shown is always what the document is now.

A template holds `{{placeholders}}` (`{{full_name}}`, `{{experience.title}}`). A section
with `repeat` set is a repeating group: its one entry (or item) is the pattern each
filled value is drawn from.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Role = Literal["template", "document"]
PageSize = Literal["A4", "Letter"]
Orientation = Literal["portrait", "landscape"]
Align = Literal["left", "center", "right", "justify"]
BulletStyle = Literal["disc", "dash", "circle", "square", "arrow", "check", "number", "none"]
SectionKind = Literal["text", "list", "entries", "pairs", "table", "signature"]
Column = Literal["main", "side"]
OutputFormat = Literal["docx", "pdf", "md", "html", "txt"]

#: What a bullet looks like, drawn.
BULLETS: dict[str, str] = {
    "disc": "•",
    "dash": "–",  # noqa: RUF001
    "circle": "◦",
    "square": "▪",
    "arrow": "→",
    "check": "✓",
    "none": "",
}

#: The smallest body size the fit ever goes to: below it a page is hard to read.
MIN_BODY_SIZE = 9.0
#: The smallest and largest sizes any edit may set.
SIZE_RANGE = (6.0, 72.0)
#: Margins, in centimetres.
MARGIN_RANGE = (0.5, 5.0)
LINE_HEIGHT_RANGE = (0.8, 3.0)

#: `{{full_name}}`, `{{experience.title}}` -- and in an Arabic template `{{اسم_المنظمة}}`.
PLACEHOLDER = re.compile(r"\{\{\s*([^\W\d][\w.]*)\s*\}\}")


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)


class Typography(_Model):
    body_font: str = "Calibri"
    #: None: the body font.
    heading_font: str | None = None
    body_size: float = 10.5
    heading_size: float = 12.5
    #: The name on a CV, the title of a letter or report.
    title_size: float = 22.0
    #: Times the font size: 1.0 single, 1.15 Word's default, 2.0 double.
    line_height: float = 1.15
    #: Points after each paragraph, list item and entry line.
    paragraph_spacing: float = 4.0
    #: Points before each section heading.
    section_spacing: float = 12.0
    align: Align = "left"
    title_align: Align = "left"
    heading_bold: bool = True
    heading_italic: bool = False
    heading_upper: bool = False
    body_bold: bool = False
    body_italic: bool = False
    title_bold: bool = True
    bullet: BulletStyle = "disc"
    #: A thin line under each section heading.
    dividers: bool = False
    #: Entries drawn tight, to fit a page: the place on the title's line, short points on
    #: one line after the description ("Python and FastAPI · Used by 12 NGOs").
    compact_entries: bool = False
    #: One colour for the name, the headings and the dividers; None: black (unstyled).
    accent: str | None = None
    #: The body text's colour; None: black ("text color grey", «النص رمادي»).
    text_color: str | None = None
    #: Behind a table's row of headings ("table header light grey"); None: none.
    table_header_color: str | None = None

    @field_validator("accent", "text_color", "table_header_color")
    @classmethod
    def _hex(cls, value: str | None) -> str | None:
        if value is None or not str(value).strip():
            return None
        text = str(value).strip().lstrip("#").upper()
        if not re.fullmatch(r"[0-9A-F]{6}", text):
            raise ValueError(f"not a colour: {value!r}")
        return f"#{text}"

    @property
    def headings(self) -> str:
        return self.heading_font or self.body_font


class Layout(_Model):
    page_size: PageSize = "A4"
    orientation: Orientation = "portrait"
    #: Centimetres.
    margin_top: float = 2.0
    margin_bottom: float = 2.0
    margin_left: float = 2.0
    margin_right: float = 2.0
    columns: Literal[1, 2] = 1
    #: Two columns: the side column's share of the width, and its side.
    side_width: float = 0.33
    side: Literal["left", "right"] = "left"

    def page_cm(self) -> tuple[float, float]:
        """(width, height) of the page in centimetres, turned for landscape."""
        width, height = (21.0, 29.7) if self.page_size == "A4" else (21.59, 27.94)
        return (height, width) if self.orientation == "landscape" else (width, height)

    def text_width_cm(self) -> float:
        return self.page_cm()[0] - self.margin_left - self.margin_right


class SectionStyle(_Model):
    """What one section overrides of the typography; None: as the document."""

    size: float | None = None
    font: str | None = None
    bold: bool | None = None
    italic: bool | None = None
    align: Align | None = None
    #: Points above the section (a certificate's airy lines); None: the usual.
    space_before: float | None = None
    #: The section's text colour ("make the Terms section red"); None: the document's.
    color: str | None = None

    @field_validator("color")
    @classmethod
    def _hex(cls, value: str | None) -> str | None:
        if value is None or not str(value).strip():
            return None
        text = str(value).strip().lstrip("#").upper()
        if not re.fullmatch(r"[0-9A-F]{6}", text):
            raise ValueError(f"not a colour: {value!r}")
        return f"#{text}"


class Entry(_Model):
    """One job, one degree, one project: a line with its dates, a line under it, then
    text and bullets."""

    title: str = ""
    org: str = ""
    location: str = ""
    dates: str = ""
    text: str = ""
    bullets: list[str] = Field(default_factory=list)

    def texts(self) -> list[str]:
        return [self.title, self.org, self.location, self.dates, self.text, *self.bullets]


class Pair(_Model):
    label: str = ""
    value: str = ""


class Table(_Model):
    columns: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    #: The last row is a total: bold, with a line above.
    total_row: bool = False

    @field_validator("rows", mode="before")
    @classmethod
    def _cells(cls, raw: object) -> object:
        if not isinstance(raw, list):
            return raw
        return [
            ["" if c is None else str(c) for c in row] if isinstance(row, list) else [str(row)]
            for row in raw
        ]


ChartKind = Literal["bar", "column", "pie", "doughnut", "line"]


class TableChart(_Model):
    """A chart drawn from the table it belongs to, under it: the first column's words as
    the labels, one column of numbers as the values (Ali, 2026-11-09: "add bar charts and
    pie graphs")."""

    type: ChartKind = "column"
    title: str = ""
    #: The column of numbers, by its index; None: the first that holds numbers (for a
    #: pie, the first of shares in % if there is one).
    column: int | None = None


class Header(_Model):
    """The top of the page: the name or title, a line under it, the details (email,
    phone, city; or "Date: ...", "To: ..."), drawn on one line, separated."""

    title: str = ""
    subtitle: str = ""
    details: list[str] = Field(default_factory=list)


class Section(_Model):
    id: str = ""
    title: str = ""
    kind: SectionKind = "text"
    paragraphs: list[str] = Field(default_factory=list)
    items: list[str] = Field(default_factory=list)
    entries: list[Entry] = Field(default_factory=list)
    pairs: list[Pair] = Field(default_factory=list)
    table: Table | None = None
    #: signature: the people who sign, one line each ("Name, Role").
    signers: list[str] = Field(default_factory=list)
    column: Column = "main"
    style: SectionStyle = Field(default_factory=SectionStyle)
    #: Not drawn: the heading (a letter's body has none).
    hide_title: bool = False
    #: A list drawn on one line, "SQL \u00b7 Python \u00b7 Excel", not one item a line.
    inline: bool = False
    #: A template's repeating group: the name its values come under ("experience").
    repeat: str | None = None
    #: A table's charts, drawn under it from its own numbers.
    charts: list[TableChart] = Field(default_factory=list)

    def texts(self) -> list[str]:
        """Every piece of text in it, the title first."""
        found = [self.title, *self.paragraphs, *self.items, *self.signers]
        for entry in self.entries:
            found.extend(entry.texts())
        for pair in self.pairs:
            found.extend([pair.label, pair.value])
        if self.table is not None:
            found.extend(self.table.columns)
            found.extend(cell for row in self.table.rows for cell in row)
        return found

    def is_empty(self) -> bool:
        return not any(t.strip() for t in self.texts()[1:])


class Change(_Model):
    """One edit in the change log."""

    n: int
    request: str
    #: What was done, one line each ("Body font size 10.5 -> 11.5 pt").
    done: list[str] = Field(default_factory=list)
    at: str = ""


class FillInfo(_Model):
    """Where a filled document came from."""

    template: str = ""
    #: The fields asked for that nothing gave: drawn as nothing, listed here.
    missing: list[str] = Field(default_factory=list)


class DocState(_Model):
    schema_version: int = 1
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    role: Role = "document"
    #: cv, cover_letter, letter, invoice, minutes, report, proposal, certificate, memo,
    #: internship_report, or what the model named it.
    doc_type: str = "document"
    #: The document's name: its file name and its title in Artifacts.
    name: str = ""
    language: Literal["en", "ar"] = "en"
    format: OutputFormat = "docx"
    header: Header = Field(default_factory=Header)
    sections: list[Section] = Field(default_factory=list)
    typography: Typography = Field(default_factory=Typography)
    layout: Layout = Field(default_factory=Layout)
    #: The page count last asked for ("make it one page"); None: never asked.
    page_target: int | None = None
    #: Word formatting kept with the document (templates/word_format.py rules): put on
    #: the Word file after it is drawn -- page breaks, Heading 1's look, underline ...
    formats: list[dict[str, Any]] = Field(default_factory=list)
    #: The library template it started from.
    source_template: str | None = None
    fill: FillInfo | None = None
    #: A template's fields explained for whoever fills it: {"headline": "job title, e.g.
    #: Data Analyst"}. Fields named here as `write:` are written from the facts given
    #: (a summary, a letter's body); all others are copied, never made up.
    hints: dict[str, str] = Field(default_factory=dict)

    @property
    def rtl(self) -> bool:
        return self.language == "ar"

    def texts(self) -> list[str]:
        found = [self.header.title, self.header.subtitle, *self.header.details]
        for section in self.sections:
            found.extend(section.texts())
        return found

    def placeholders(self) -> list[str]:
        """The `{{fields}}` in it, in order of first use, each once."""
        return list(
            dict.fromkeys(m.group(1) for t in self.texts() for m in PLACEHOLDER.finditer(t))
        )

    def section(self, ref: str) -> Section | None:
        """The section `ref` names: its id, its title, or close to it ("work
        experience" -> "Experience")."""
        index = find_section(self, ref)
        return self.sections[index] if index is not None else None

    def with_ids(self) -> DocState:
        """Every section with an id, unique: from its title, else its kind."""
        used: set[str] = set()
        for section in self.sections:
            base = section.id or slug(section.title) or section.kind
            name, n = base, 2
            while name in used:
                name, n = f"{base}_{n}", n + 1
            section.id = name
            used.add(name)
        return self


def slug(text: str) -> str:
    words = re.findall(r"[^\W_]+", text.casefold())
    return "_".join(words)[:40]


#: Words a person uses for a section that the template calls something else.
_SYNONYMS = {
    "experience": ("work", "employment", "jobs", "career", "work history", "professional"),
    "education": ("studies", "degrees", "academic", "schooling", "qualifications"),
    "skills": ("competencies", "abilities", "expertise", "technical", "tools"),
    "summary": ("profile", "about", "objective", "overview", "intro", "introduction"),
    "languages": ("language",),
    "projects": ("project",),
    "certifications": ("certificates", "certification", "licenses", "courses"),
    "contact": ("details", "contact info", "personal"),
    "hobbies": ("interests", "hobby"),
    "references": ("referees", "reference"),
    "volunteering": ("volunteer", "volunteer work"),
    "awards": ("honors", "honours", "achievements"),
}
_ARABIC_NAMES = {
    "الخبرة": "experience",
    "الخبرات": "experience",
    "التعليم": "education",
    "المهارات": "skills",
    "اللغات": "languages",
    "الملخص": "summary",
    "المشاريع": "projects",
    "الشهادات": "certifications",
    "الهوايات": "hobbies",
}


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[^\W_]+", text.casefold()) if len(w) > 1}


def _one_spelling(text: str) -> str:
    """Arabic written one way -- no short vowels or tatweel, one alef, teh marbuta as
    heh, alef maqsura as yeh, without the article; other text as it is, folded."""
    text = re.sub("[\u064b-\u0652\u0670\u0640]", "", text.strip().casefold())
    text = re.sub("[\u0623\u0625\u0622]", "\u0627", text)
    text = text.replace("\u0629", "\u0647").replace("\u0649", "\u064a")
    return re.sub(r"(?<!\w)\u0627\u0644(?=\w)", "", text)


def find_section(state: DocState, ref: str, *, strict: bool = False) -> int | None:
    """The index of the section `ref` names, or None. Exact id or title first, then a
    title that contains it (or it the title), then the usual other names for it.
    `strict`: only an exact id or title, or a usual name said whole ("work history") --
    never "first job" for Experience, or "summary saying I mentor" for Summary."""
    wanted = ref.strip().casefold()
    wanted = re.sub(r"^(?:the|my|a|an)\s+", "", wanted)
    wanted = re.sub(r"\s+(?:section|part|block|area)$", "", wanted).strip()
    if not wanted:
        return None
    for name, meant in _ARABIC_NAMES.items():
        if name in ref:
            wanted = meant
    for n, section in enumerate(state.sections):
        if wanted in (section.id.casefold(), section.title.strip().casefold()):
            return n
    folded = _one_spelling(wanted)
    for n, section in enumerate(state.sections):
        # «الأهداف» is «الاهداف», «الخطة» is «الخطه»: one spelling of Arabic.
        if folded and folded == _one_spelling(section.title):
            return n
    if strict:
        for canonical, others in _SYNONYMS.items():
            if wanted in {canonical, *others} or wanted.rstrip("s") in {canonical, *others}:
                for n, section in enumerate(state.sections):
                    if canonical in _words(section.title) | _words(section.id) | {section.id}:
                        return n
        return None
    for n, section in enumerate(state.sections):
        title = section.title.casefold()
        if title and (wanted in title or title in wanted):
            return n
    asked = _words(wanted)
    for canonical, others in _SYNONYMS.items():
        names = {canonical, *others}
        if wanted in names or asked & {w.rstrip("s") for w in names}:
            for n, section in enumerate(state.sections):
                own = _words(section.title) | _words(section.id)
                if own & {w.rstrip("s") for o in names for w in o.split()}:
                    return n
    for n, section in enumerate(state.sections):
        if asked and asked <= (_words(section.title) | _words(section.id)):
            return n
    return None


def walk_texts(state: DocState) -> Iterator[tuple[object, str, int | None]]:
    """(owner, field, index) for every text field, for code that rewrites them all."""
    yield state.header, "title", None
    yield state.header, "subtitle", None
    for n in range(len(state.header.details)):
        yield state.header, "details", n
    for section in state.sections:
        yield section, "title", None
        for field in ("paragraphs", "items", "signers"):
            for n in range(len(getattr(section, field))):
                yield section, field, n
        for entry in section.entries:
            for field in ("title", "org", "location", "dates", "text"):
                yield entry, field, None
            for n in range(len(entry.bullets)):
                yield entry, "bullets", n
        for pair in section.pairs:
            yield pair, "label", None
            yield pair, "value", None
        if section.table is not None:
            for n in range(len(section.table.columns)):
                yield section.table, "columns", n
            for row in section.table.rows:
                for n in range(len(row)):
                    yield row, "", n


def get_text(owner: object, field: str, index: int | None) -> str:
    if isinstance(owner, list):
        return str(owner[index or 0])
    value = getattr(owner, field)
    return str(value[index]) if index is not None else str(value)


def set_text(owner: object, field: str, index: int | None, text: str) -> None:
    if isinstance(owner, list):
        owner[index or 0] = text
        return
    if index is None:
        setattr(owner, field, text)
        return
    values = list(getattr(owner, field))
    values[index] = text
    setattr(owner, field, values)
