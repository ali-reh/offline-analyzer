"""Generating a template from what the user describes (TF34).

"Generate me a proposal template for an FYP project": the model asks a few questions
when the request is short (each with a default, so "just make it" works), then drafts
the template as a structure -- headings, a line under each, fields and tables -- never
as a file. Code cleans the structure (unique keys the field reader will find again,
tables of two or more columns keyed by their label, list keys without a trailing
number), and templates/docx_builder.py writes the DOCX.

The draft is shown before anything is saved: its outline and the fields the reader
finds in it, which must be the fields the structure declares. "We are three
students", "remove the budget", "make it in Arabic" refine it: the model gets the
current structure and the request and returns the new one. Saving goes through
TemplateService.add, so a generated template gets a version, a hash, its fields and a
profile exactly like an uploaded one; until then nothing is in the library.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import (
    FieldKind,
    StructureField,
    StructureSection,
    StructureStyle,
    StructureTable,
    Template,
    TemplateStructure,
)
from offline_analyzer.core.ports import LanguageModel, TemplateFieldReader
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.services.skills import Skills
from offline_analyzer.services.template_drafts import DraftStore, KeptDraft
from offline_analyzer.services.template_service import TemplateService
from offline_analyzer.templates.docx_builder import MARGINS
from offline_analyzer.templates.docx_edit import Edits, NewField, edit_template
from offline_analyzer.templates.docx_fit import STEPS, tighten, top_margin_cm

logger = logging.getLogger(__name__)

#: Fewer words than this and no answers yet: ask before drafting.
SHORT_REQUEST = 14
_KINDS = ("text", "paragraph", "date", "list")


@dataclass(frozen=True)
class Question:
    question: str
    default: str


#: What is asked when the model asks nothing: what changes a template's structure.
ASK_FIRST = (
    Question("How many people does it name (students, signatories, attendees)?", "one"),
    Question("Which sections must it have, or leave out?", "the usual ones"),
    Question("Which language?", "English"),
)


@dataclass
class Draft:
    """A generated template not yet in the library."""

    request: str
    structure: TemplateStructure | None = None
    questions: list[Question] = field(default_factory=list)
    #: The DOCX built from the structure, in a scratch folder.
    path: Path | None = None
    #: What the field reader finds in it, and how that differs from the structure.
    found: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    outline: str = ""
    #: What fitting it to its page limit did ("fits on 1 page: narrow margins ..."),
    #: or why it could not; "" with no limit.
    fit: str = ""
    #: Who it is while it is worked on: the name of its kept folder (DraftStore).
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    #: The conversation about it, as the designer lists it.
    history: list[str] = field(default_factory=list)
    #: The library template it changes, when it is one; saved as its next version.
    template_id: str | None = None
    #: What a change to a template that came as a file did ("added LinkedIn").
    said: str = ""
    #: A template that came as a file: the most pages it may take, and the share of the
    #: last page kept free (a designed one keeps these in its style).
    limit: int | None = None
    room: float = 0.0


def _key(text: str) -> str:
    words = re.sub(r"[^\w]+", "_", str(text).casefold()).strip("_")
    return words or "field"


def _schema() -> dict[str, Any]:
    field_ = {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "label": {"type": "string"},
            "kind": {"type": "string", "enum": list(_KINDS)},
            "required": {"type": "boolean"},
        },
        "required": ["key", "label", "kind"],
    }
    table = {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "label": {"type": "string"},
            "columns": {"type": "array", "items": {"type": "string"}},
            "rows": {"type": "integer"},
        },
        "required": ["label", "columns"],
    }
    return {
        "type": "object",
        "properties": {
            "questions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"question": {"type": "string"}, "default": {"type": "string"}},
                    "required": ["question", "default"],
                },
            },
            "structure": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "category": {"type": "string"},
                    "language": {"type": "string"},
                    "right_to_left": {"type": "boolean"},
                    "title_fields": {"type": "array", "items": field_},
                    "sections": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "heading": {"type": "string"},
                                "instruction": {"type": "string"},
                                "fields": {"type": "array", "items": field_},
                                "tables": {"type": "array", "items": table},
                            },
                            "required": ["heading"],
                        },
                    },
                    "header_field": {"type": "string"},
                    "style": {
                        "type": "object",
                        "properties": {
                            "heading_color": {"type": "string"},
                            "text_color": {"type": "string"},
                            "table_header_color": {"type": "string"},
                            "font": {"type": "string"},
                            "font_size": {"type": "integer"},
                            "margins": {"type": "string", "enum": list(MARGINS)},
                            "spacing": {"type": "string", "enum": list(SPACINGS)},
                            "pages": {"type": "integer"},
                        },
                    },
                    "page_numbers": {"type": "boolean"},
                },
            },
        },
        "required": ["questions"],
    }


def clean(
    raw: dict[str, Any],
    key_of: Callable[[str], str] | None = None,
    *,
    counted: bool = True,
) -> TemplateStructure:
    """The model's structure, made into one the builder writes and the reader finds
    again exactly: unique keys, tables of two or more columns keyed by their label,
    list keys without a trailing number, a header field that is declared. `key_of`
    is the field reader's own way of making a key from text (docx_fields.slug)."""
    slug = key_of or _key
    taken: set[str] = set()

    def unique(key: str) -> str:
        key = slug(key) or "field"
        while key in taken:
            key += "_x"
        taken.add(key)
        return key

    def fields(items: Any) -> list[StructureField]:
        out = []
        for item in items or []:
            if not isinstance(item, dict) or not str(item.get("label", "")).strip():
                continue
            kind = str(item.get("kind")) if item.get("kind") in _KINDS else "text"
            key = slug(str(item.get("key") or item["label"])) or "field"
            if kind == "list":
                key = re.sub(r"_?\d+$", "", key) or "items"
            out.append(
                StructureField(
                    key=unique(key),
                    label=" ".join(str(item["label"]).split()),
                    kind=FieldKind(kind),
                    required=bool(item.get("required", True)),
                )
            )
        return out

    def tables(items: Any) -> tuple[list[StructureTable], list[StructureField]]:
        made, as_lists = [], []
        for item in items or []:
            if not isinstance(item, dict) or not str(item.get("label", "")).strip():
                continue
            label = " ".join(str(item["label"]).split())
            columns = [
                " ".join(str(c).split()) for c in item.get("columns") or [] if str(c).strip()
            ]
            if len(columns) < 2:  # one column is a list, not a table
                as_lists += fields([{"key": label, "label": label, "kind": "list"}])
                continue
            # More than one drawn row only when the user gave a number ("we are three
            # students"): qwen3:14b drew 5-row tables for a request that gave none.
            rows = item.get("rows") if counted else 1
            made.append(
                StructureTable(
                    key=unique(slug(label)),
                    label=label,
                    columns=list(dict.fromkeys(columns)),
                    rows=rows if isinstance(rows, int) and 1 <= rows <= 20 else 1,
                )
            )
        return made, as_lists

    title_fields = fields(raw.get("title_fields"))
    sections = []
    for item in raw.get("sections") or []:
        if not isinstance(item, dict) or not str(item.get("heading", "")).strip():
            continue
        made, as_lists = tables(item.get("tables"))
        sections.append(
            StructureSection(
                heading=" ".join(str(item["heading"]).split()),
                instruction=" ".join(str(item.get("instruction") or "").split()),
                fields=fields(item.get("fields")) + as_lists,
                tables=made,
            )
        )
    language = str(raw.get("language") or "en").casefold()[:5]
    structure = TemplateStructure(
        title=" ".join(str(raw.get("title") or "Template").split()),
        category=" ".join(str(raw.get("category") or "").split()),
        language=language,
        right_to_left=bool(raw.get("right_to_left")) or language in ("ar", "fa", "he", "ur"),
        title_fields=title_fields,
        sections=sections,
        page_numbers=raw.get("page_numbers") is not False,
    )
    structure.style = _style(raw.get("style"), structure.style)
    header = slug(str(raw.get("header_field"))) if raw.get("header_field") else None
    if header in structure.declared():
        structure.header_field = header
    return structure


class TemplateGenerator:
    def __init__(
        self,
        model: LanguageModel,
        templates: TemplateService,
        reader: TemplateFieldReader,
        builder: Any,
        *,
        max_tokens: int = 6144,
        think: bool = False,
        converter: Any = None,
        renderer: Any = None,
        skills: Skills | None = None,
        drafts: DraftStore | None = None,
    ) -> None:
        """`converter` and `renderer` (the PDF export's and the preview's) draw a
        draft's real pages; without them the dialog shows its own drawing only, and a
        page limit cannot be checked. `skills`: the Office know-how the model is given
        (Skills.office(); the app's own when not given)."""
        self.skills = skills if skills is not None else Skills.office()
        #: Where drafts are kept between sessions; None keeps nothing (tests).
        self.drafts = drafts
        self._converter = converter
        self._renderer = renderer
        self._model = model
        self._templates = templates
        self._reader = reader
        self._builder = builder
        self._max_tokens = max_tokens
        self._think = think
        self._scratch = Path(tempfile.mkdtemp(prefix="oa-template-draft-"))

    def draft(self, request: str, answers: str | None = None) -> Draft:
        """A first draft, or the questions to ask first when the request is short.
        `answers` ("we are three, no budget" or "just make it") skips the questions."""
        if not request.strip():
            raise ValueError("Describe the template you need")
        short = len(request.split()) < SHORT_REQUEST and answers is None
        task = f"The user asks for: {request.strip()}\n" + (
            "This request is short: return `questions` and no structure."
            if short
            else f"Their answers to your questions: {answers or 'none'}. "
            "Use a sensible default for anything not answered. Draft the structure "
            "now and return no questions."
        )
        reply = self._ask(task, request)
        questions = [
            Question(str(q.get("question", "")).strip(), str(q.get("default", "")).strip())
            for q in reply.get("questions") or []
            if isinstance(q, dict) and str(q.get("question", "")).strip()
        ]
        if short:
            # A short request is asked about first, never guessed: qwen3:14b sometimes
            # drafted straight away, so code holds it to that.
            return Draft(request=request.strip(), questions=questions[:4] or list(ASK_FIRST))
        structure = reply.get("structure")
        if not isinstance(structure, dict) or not structure.get("sections"):
            raise ValueError("The model did not draft a template; try describing it again")
        said = f"{request} {answers or ''}"
        return self._built(
            request.strip(), clean(structure, self._builder.key_of, counted=_counts(said))
        )

    def refine(self, draft: Draft, request: str) -> Draft:
        """The draft changed as asked; everything the request does not name stays.
        A template that came as a file (no structure) is changed in place."""
        if draft.structure is None and draft.template_id is not None and draft.path:
            return self._carried(draft, self._edited(draft, request))
        if draft.structure is None:
            raise ValueError("There is no draft to change yet")
        task = (
            "Here is the current template structure:\n"
            + draft.structure.model_dump_json(indent=1)
            + f"\n\nChange it as the user asks, and only that: {request.strip()}\n"
            "Keep every other section, field, key and wording exactly as it is. "
            "Return the whole new structure and no questions."
        )
        reply = self._ask(task, f"{draft.request} {request}")
        structure = reply.get("structure")
        if not isinstance(structure, dict) or not structure.get("sections"):
            raise ValueError("The model did not return a changed template; try again")
        kept = {t.key: t.rows for s in draft.structure.sections for t in s.tables}
        # What the model leaves out of the style stays as it was: "make the headings
        # blue" must not undo the page limit of a CV fitted to one page.
        said = structure.get("style")
        structure["style"] = {
            **draft.structure.style.model_dump(),
            **(said if isinstance(said, dict) else {}),
        }
        refined = clean(structure, self._builder.key_of, counted=_counts(request))
        # The look is read from the words too: qwen3:14b gave "make the headings dark
        # red and use Arial" back with the colours and font unchanged.
        refined.style = style_from_request(request, refined.style)
        if not _counts(request):  # rows the user set before stay as they were
            for section in refined.sections:
                for table in section.tables:
                    table.rows = kept.get(table.key, 1)
        return self._carried(draft, self._built(draft.request, refined))

    # --- kept between sessions, and the library's templates changed ----------------

    def keep(self, draft: Draft) -> None:
        """Keep `draft` as it is now, to come back to (the designer calls it after
        every change)."""
        if self.drafts is not None:
            self.drafts.save(draft)

    def kept(self) -> list[KeptDraft]:
        return self.drafts.listed() if self.drafts is not None else []

    def resume(self, draft_id: str) -> Draft:
        """A kept draft, to go on with. KeyError when there is none of that id."""
        if self.drafts is None:
            raise KeyError(draft_id)
        record = self.drafts.load(draft_id)
        path = self._new_path()
        shutil.copyfile(record["path"], path)  # worked on in the scratch, kept on save
        return Draft(
            request=str(record.get("request") or ""),
            structure=record["structure"],
            path=path,
            found=list(record.get("found") or []),
            missing=list(record.get("missing") or []),
            extra=list(record.get("extra") or []),
            outline=str(record.get("outline") or ""),
            fit=str(record.get("fit") or ""),
            id=draft_id,
            history=list(record.get("history") or []),
            template_id=record.get("template_id"),
            limit=record.get("limit"),
            room=float(record.get("room") or 0.0),
        )

    def discard(self, draft_id: str) -> None:
        if self.drafts is not None:
            self.drafts.delete(draft_id)

    def modify(self, template_id: str) -> Draft:
        """A library template, opened to be changed by asking: from the structure
        the designer built it from when it has one (rebuilt as it was), else its
        file, changed in place. Saved, it becomes the template's next version."""
        template = self._templates.get(template_id)
        version = max(template.versions, key=lambda v: v.number)
        source = self._templates.file(version)
        structure = self._templates.structure_of(version)
        if structure is not None:
            draft = self._built(f"Changes to {template.name}", structure)
        else:
            path = self._new_path()
            shutil.copyfile(source, path)
            draft = self._read_back(f"Changes to {template.name}", path)
        draft.template_id = template.id
        draft.history = [
            f"Assistant: {template.name} is open, with {len(draft.found)} places to fill. "
            "Tell me what to add, remove or change."
        ]
        return draft

    def _edited(self, draft: Draft, request: str) -> Draft:
        """A template that came as a file, changed in place: the model says which
        fields to add, remove or rename (it never rewrites the file), and
        docx_edit makes those changes, keeping the template's look; a length asked
        for ("make it one page") is fitted in code (docx_fit). The model's changes are
        taken only of the kinds the request asks for: asked for one page, qwen3:14b
        added six sections to Ali's CV, and it stayed two pages."""
        assert draft.path is not None
        layout = _layout_from_request(request)
        said_limit, said_room = layout.get("pages", draft.limit), layout.get("room", draft.room)
        limit = said_limit if isinstance(said_limit, int) else None
        room = float(said_room) if isinstance(said_room, int | float) else 0.0
        asks = {kind for kind, words in _ASKING.items() if words.search(request)}
        if not asks and "pages" not in layout:
            raise ValueError(
                "Say which field to add, remove or rename, or how many pages it should take"
            )
        path, said = draft.path, []
        if asks:
            path, report = self._edit_fields(draft, request, asks)
            said += report
        if limit is not None:
            path, fit = self._fit_file(path, limit, room)
            said.append(fit)
        changed = self._read_back(draft.request, path)
        changed.limit, changed.room = limit, room
        changed.said = "; ".join(said) or "nothing changed"
        return changed

    def _edit_fields(self, draft: Draft, request: str, asks: set[str]) -> tuple[Path, list[str]]:
        assert draft.path is not None
        fields = self._reader.read(draft.path)
        listed = "\n".join(f"- {f.key} -- {f.label} -- {f.kind.value}" for f in fields)
        prompt = render(
            "template_edit",
            fields=listed or "- (none)",
            outline=draft.outline[:4000],
            request=request.strip(),
        )
        reply: dict[str, Any] = {}
        for _attempt in range(2):
            raw = self._model.chat(
                single_turn(prompt),
                json_schema=_EDIT_SCHEMA,
                max_tokens=2048,
                temperature=0.0,
                think=self._think,
            )
            try:
                reply = json.loads(raw)
                break
            except ValueError:
                continue
        edits = Edits(
            add=[
                NewField(
                    str(item.get("label", "")),
                    FieldKind(item["kind"]) if item.get("kind") in _KINDS else FieldKind.TEXT,
                    str(item.get("after", "")),
                )
                for item in reply.get("add") or []
                if isinstance(item, dict) and str(item.get("label", "")).strip()
            ]
            if "add" in asks
            else [],
            remove=[str(k) for k in reply.get("remove") or [] if isinstance(k, str)]
            if "remove" in asks
            else [],
            rename=[
                (str(item.get("key", "")), str(item.get("label", "")))
                for item in reply.get("rename") or []
                if isinstance(item, dict)
            ]
            if "rename" in asks
            else [],
        )
        if not (edits.add or edits.remove or edits.rename):
            return draft.path, ["no field changed: say which to add, remove or rename"]
        path = self._new_path()
        report = edit_template(draft.path, path, fields, edits)
        return path, report.done + report.skipped

    def _fit_file(self, path: Path, limit: int, room: float) -> tuple[Path, str]:
        """The file within `limit` pages by its real pages: docx_fit's steps, one at a
        time, until it fits -- never a word left out."""
        pages_word = "page" if limit == 1 else "pages"
        if not self.can_draw_pages():
            return path, (
                f"set to {limit} {pages_word}, but the pages cannot be counted without "
                "LibreOffice (Settings & health)"
            )
        done: list[str] = []
        steps = iter(STEPS)
        while True:
            pages, filled = self.measure(path, None, top_cm=top_margin_cm(path))
            if pages < limit or (pages == limit and filled <= 1 - room):
                return path, (
                    f"fits on {limit} {pages_word}" + (f": {_said(done)}" if done else " as it is")
                )
            for step, words in steps:
                tighter = self._new_path()
                if tighten(path, tighter, step):
                    path = tighter
                    done.append(words)
                    break
            else:
                if pages <= limit:
                    return path, (
                        f"fits on {limit} {pages_word} ({_said(done) or 'as it is'}) and is "
                        f"{filled:.0%} full, so the {room:.0%} kept free for new content does "
                        "not fit: shorten something to make room"
                    )
                return path, (
                    f"still {pages} pages at the tightest look ({_said(done) or 'as it is'}): "
                    f"shorten or remove something, or allow {pages} pages"
                )

    def _read_back(self, request: str, path: Path) -> Draft:
        return Draft(
            request=request,
            path=path,
            found=[f.key for f in self._reader.read(path)],
            outline=self._reader.outline(path),
        )

    @staticmethod
    def _carried(before: Draft, after: Draft) -> Draft:
        """`after`, still the same draft: its id, its conversation and the template it
        changes come along."""
        after.id, after.history, after.template_id = before.id, before.history, before.template_id
        if after.structure is None and after.limit is None:
            after.limit, after.room = before.limit, before.room
        return after

    def can_draw_pages(self) -> bool:
        return (
            self._converter is not None
            and self._renderer is not None
            and not self._converter.unavailable()
        )

    def pages(self, draft: Draft) -> list[Path]:
        """The draft's pages as images, exactly as Word would print them."""
        if draft.path is None or not self.can_draw_pages():
            return []
        folder = draft.path.with_suffix("")
        folder.mkdir(parents=True, exist_ok=True)
        pdf = folder / "pages.pdf"
        self._converter.to_pdf(draft.path, pdf)
        return [page.image for page in self._renderer.render(pdf, folder, [])]

    def extract(self, draft: Draft, folder: Path) -> Path:
        """The draft as a clean, empty copy to send to people, without saving it to
        the library (TemplateService.extract_file)."""
        if draft.structure is None or draft.path is None:
            raise ValueError("There is no draft to extract")
        return self._templates.extract_file(draft.path, draft.structure.title, folder)

    def save(self, draft: Draft, name: str | None = None, category: str | None = None) -> Template:
        """Put the draft in the library, like an upload -- or, when it changes a
        library template, as that template's next version (projects keep the
        version they were started on). The structure is kept beside the file, so
        the model can change it again later; the kept draft is done with."""
        if draft.path is None or (draft.structure is None and draft.template_id is None):
            raise ValueError("There is no draft to save")
        title = draft.structure.title if draft.structure is not None else "Template"
        named = self._scratch / f"{_file_name(name or title)}.docx"
        named.write_bytes(draft.path.read_bytes())
        if draft.template_id is not None:
            version = self._templates.add_version(draft.template_id, named)
            template = self._templates.get(draft.template_id)
        else:
            added = self._templates.add(
                named,
                name=name or title,
                category=category or (draft.structure.category if draft.structure else None),
            )
            template = added.template
            version = max(self._templates.get(template.id).versions, key=lambda v: v.number)
        if draft.structure is not None:
            self._templates.keep_structure(version, draft.structure)
        self.discard(draft.id)
        return template

    def _built(self, request: str, structure: TemplateStructure) -> Draft:
        path = self._builder.build(structure, self._new_path())
        fit = ""
        if structure.style.pages:
            structure, path, fit = self._fitted(structure, path)
        found = [f.key for f in self._reader.read(path)]
        declared = structure.declared()
        return Draft(
            request=request,
            structure=structure,
            path=path,
            found=found,
            missing=[k for k in declared if k not in found],
            extra=[k for k in found if k not in declared],
            outline=self._reader.outline(path),
            fit=fit,
        )

    def _new_path(self) -> Path:
        return self._scratch / f"draft-{len(list(self._scratch.iterdir()))}.docx"

    def _fitted(
        self, structure: TemplateStructure, path: Path
    ) -> tuple[TemplateStructure, Path, str]:
        """The template within its page limit, by its real pages (LibreOffice): the
        spacing tightened, then the margins, then the text a point at a time down to
        MIN_FIT_SIZE -- never a word of it left out. With `room`, that share of the
        last page stays free for what is written in later. The model cannot do this:
        it cannot see pages (asked for "one page", qwen3:14b gave the CV back as it
        was, and the change list said "nothing visible changed")."""
        style = structure.style
        limit = style.pages or 1
        pages_word = "page" if limit == 1 else "pages"
        if not self.can_draw_pages():
            return (
                structure,
                path,
                (
                    f"set to {limit} {pages_word}, but the pages cannot be counted without "
                    "LibreOffice (Settings & health)"
                ),
            )
        start = style
        while True:
            pages, filled = self.measure(path, structure.style)
            if pages < limit or (pages == limit and filled <= 1 - style.room):
                done = _layout_said(start, structure.style)
                return (
                    structure,
                    path,
                    (f"fits on {limit} {pages_word}" + (f": {done}" if done else " as it is")),
                )
            tighter = _tighter(structure.style)
            if tighter is None:
                done = _layout_said(start, structure.style) or "as it is"
                if pages <= limit:  # it fits; the room asked for does not
                    said = (
                        f"fits on {limit} {pages_word} ({done}) and is {filled:.0%} "
                        f"full, so the {style.room:.0%} kept free for new content does "
                        "not fit: shorten something to make room"
                    )
                else:
                    said = (
                        f"still {pages} pages at the tightest look ({done}): "
                        f"shorten or remove something, or allow {pages} pages"
                    )
                return structure, path, said
            structure = structure.model_copy(update={"style": tighter})
            path = self._builder.build(structure, self._new_path())

    def measure(
        self, path: Path, style: StructureStyle | None, *, top_cm: float | None = None
    ) -> tuple[int, float]:
        """How many pages the DOCX prints on, and how full its last page is (0 to 1,
        of the space between the margins; the header and footer do not count). The
        margin is the style's, or `top_cm` for a template that came as a file."""
        import pymupdf

        pdf = path.with_suffix(".pdf")
        self._converter.to_pdf(path, pdf)
        open_document: Any = pymupdf.open
        with open_document(str(pdf)) as document:
            pages = document.page_count
            last = document[pages - 1]
            height = last.rect.height
            margin = (
                top_cm if top_cm is not None else MARGINS[style.margins if style else "normal"][0]
            )
            edge = margin * POINTS_PER_CM
            bottoms = [
                block[3]
                for block in last.get_text("blocks")
                if block[3] > edge
                and str(block[4]).strip()
                # the footer's page number is no content, wherever the margin puts it
                and not str(block[4]).strip().isdigit()
            ]
        filled = (max(bottoms, default=edge) - edge) / max(height - 2 * edge, 1)
        return pages, max(0.0, min(filled, 1.0))

    def _ask(self, task: str, request: str) -> dict[str, Any]:
        prompt = render("template_generate", task=task, skills=self._know_how(request))
        for _attempt in range(2):
            raw = self._model.chat(
                single_turn(prompt),
                json_schema=_schema(),
                max_tokens=self._max_tokens,
                temperature=0.0,
                think=self._think,
            )
            try:
                reply = json.loads(raw)
            except ValueError:
                logger.info("Template draft reply was not JSON; asking again")
                continue
            if isinstance(reply, dict):
                return reply
        raise ValueError("The model's answer could not be read; try again")

    def _know_how(self, request: str) -> str:
        """The Office skills for this request: Word's ways, always, and those of the
        kind of template it names (a CV, a letter ...) when it names one."""
        word = self.skills.get("word")
        kind = self.skills.pick(request, deck=False)
        parts = [s for s in (word, kind if kind is not word else None) if s is not None]
        return "\n\n".join(f"### {s.title}\n{s.rules}" for s in parts)


_EDIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "remove": {"type": "array", "items": {"type": "string"}},
        "add": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "kind": {"type": "string", "enum": list(_KINDS)},
                    "after": {"type": "string"},
                },
                "required": ["label", "kind", "after"],
            },
        },
        "rename": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"key": {"type": "string"}, "label": {"type": "string"}},
                "required": ["key", "label"],
            },
        },
    },
    "required": ["remove", "add", "rename"],
}

#: What a request asks to do with a template's fields; anything else (a length, "without
#: losing any content") is not a field to add or remove.
_ASKING = {
    "add": re.compile(
        r"\b(add|adding|include|insert|append|put in|replace|swap|another field|new field)\b"
        r"|\u0636\u064a\u0641|\u0632\u064a\u062f|\u0623\u0636\u0641|\u0627\u0636\u0641",
        re.IGNORECASE,
    ),
    "remove": re.compile(
        r"\b(remove|delete|drop|take out|take off|get rid of|replace|swap)\b"
        r"|\bdon'?t (?:need|want)\b|\bno longer need\b"
        r"|\u0627\u062d\u0630\u0641|\u0634\u064a\u0644|\u0627\u0645\u0633\u062d",
        re.IGNORECASE,
    ),
    "rename": re.compile(r"\b(rename|call it|call the|relabel|change the label)\b", re.I),
}


def _said(steps: list[str]) -> str:
    """The fit's steps, the text's only once: "tighter spacing, text 2 pt smaller"."""
    kept = [s for s in steps if "smaller" not in s]
    smaller = [s for s in steps if "smaller" in s]
    return ", ".join(kept + smaller[-1:])


#: The spacings a template can have, as docx_builder draws them (MARGINS: its margins).
SPACINGS = ("roomy", "normal", "compact")
POINTS_PER_CM = 72 / 2.54
#: Text is not made smaller than this to fit a page.
MIN_FIT_SIZE = 10


def _tighter(style: StructureStyle) -> StructureStyle | None:
    """The next step to fewer pages, or None at the tightest: spacing, margins, size."""
    if style.spacing != "compact":
        return style.model_copy(update={"spacing": "compact"})
    if style.margins == "normal":
        return style.model_copy(update={"margins": "moderate"})
    if style.margins == "moderate":
        return style.model_copy(update={"margins": "narrow"})
    if style.font_size > MIN_FIT_SIZE:
        return style.model_copy(update={"font_size": style.font_size - 1})
    return None


def _layout_said(before: StructureStyle, after: StructureStyle) -> str:
    said = []
    if after.spacing != before.spacing:
        said.append(f"{after.spacing} spacing")
    if after.margins != before.margins:
        said.append(f"{after.margins} margins")
    if after.font_size != before.font_size:
        said.append(f"text {after.font_size} pt")
    return ", ".join(said)


#: A page limit in so many words: "one page", "a single page", "2 pages", Arabic too.
_PAGE_WORDS = {"one": 1, "single": 1, "1": 1, "two": 2, "2": 2, "three": 3, "3": 3}
_PAGES = re.compile(r"\b(one|single|1|two|2|three|3)[\s-]*pages?\b", re.IGNORECASE)
_ARABIC_PAGES = (("صفحة واحدة", 1), ("صفحة وحدة", 1), ("صفحتين", 2), ("صفحتان", 2))
_NO_LIMIT = re.compile(r"\b(no page limit|any number of pages|as many pages)\b", re.I)
#: "consider the space for new content", "leave room to add more".
_ROOM = re.compile(
    r"\b(?:space|room)\b[^.]{0,30}\b(?:new|more|add|adding|later|grow)\b"
    r"|\bleave (?:some )?(?:space|room)\b",
    re.IGNORECASE,
)
_COMPACT = re.compile(r"\b(compact|tighter|denser|less space)\b", re.IGNORECASE)
_ROOMY = re.compile(r"\b(roomier|airier|spacious|more white space|more space between)\b", re.I)
_NARROW = re.compile(r"\b(narrow|smaller|thin)\s+margins?\b", re.IGNORECASE)
_WIDE = re.compile(r"\b(wider|bigger|normal|standard)\s+margins?\b", re.IGNORECASE)


_ADDING_PAGE = re.compile(r"\b(add|adding|insert|another|extra|new|more)\s*$", re.IGNORECASE)
#: Words before the length wanted, not the length it has: "make it a single page".
_TO_LENGTH = re.compile(
    r"\b(make|fit|keep|bring|get|turn|cut|shrink|reduce|limit|squeeze|into|to|on|in)\b"
    r"(?:\s+(?:it|the\s+\w+|this|a|an|just|only|on|in|to|into))*\s*$",
    re.IGNORECASE,
)


def _page_limit(request: str) -> int | None:
    """The length asked for: "the cv is now 2 pages, make it a single page" is one
    page -- the length after "make it", "fit it on", "keep to"; else the fewest named."""
    found = [
        (m, _PAGE_WORDS[m.group(1).casefold()])
        for m in _PAGES.finditer(request)
        if not _ADDING_PAGE.search(request[: m.start()])  # "add one page of references"
    ]
    if not found:
        return None
    wanted = [pages for m, pages in found if _TO_LENGTH.search(request[: m.start()])]
    return wanted[-1] if wanted else min(pages for _, pages in found)


def _layout_from_request(request: str) -> dict[str, object]:
    """The page layout a request asks for in so many words."""
    changes: dict[str, object] = {}
    if _NO_LIMIT.search(request):
        changes["pages"] = None
    elif (limit := _page_limit(request)) is not None:
        changes["pages"] = limit
    else:
        for words, pages in _ARABIC_PAGES:
            if words in request:
                changes["pages"] = pages
                break
    if _ROOM.search(request):
        changes["room"] = 0.25
    if _COMPACT.search(request):
        changes["spacing"] = "compact"
    elif _ROOMY.search(request):
        changes["spacing"] = "roomy"
    if _NARROW.search(request):
        changes["margins"] = "narrow"
    elif _WIDE.search(request):
        changes["margins"] = "normal"
    return changes


#: A digit (any script) or a number word, English or Arabic.
_NUMBER = re.compile(
    r"\d|\b(two|three|four|five|six|seven|eight|nine|ten)\b"
    r"|\u0627\u062b\u0646\u0627\u0646|\u062b\u0644\u0627\u062b",
    re.IGNORECASE,
)


#: Colors a person names, and the #RRGGBB the model may not give for them.
COLOR_NAMES = {
    "black": "#000000", "white": "#FFFFFF", "gray": "#7F7F7F", "grey": "#7F7F7F",
    "red": "#C00000", "dark red": "#7F0000", "green": "#2E7D32", "dark green": "#1B5E20",
    "blue": "#2F5597", "dark blue": "#1F3864", "light blue": "#DEEAF6", "navy": "#1F3864",
    "orange": "#ED7D31", "yellow": "#FFC000", "purple": "#7030A0", "pink": "#E91E63",
    "brown": "#843C0C", "teal": "#00796B", "gold": "#BF9000",
}  # fmt: skip
#: Fonts every Windows machine has, so the document looks the same on any of them.
FONTS = ("Calibri", "Arial", "Times New Roman", "Cambria", "Georgia", "Segoe UI", "Tahoma",
         "Verdana", "Garamond", "Book Antiqua")  # fmt: skip
_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def color(value: object, fallback: str) -> str:
    """#RRGGBB from what the model gave: a hex color or a color's name."""
    text = str(value or "").strip().casefold()
    if match := _HEX.match(text):
        return "#" + match.group(1).upper()
    return COLOR_NAMES.get(text, fallback)


def _style(raw: object, before: StructureStyle) -> StructureStyle:
    if not isinstance(raw, dict):
        return before
    font = str(raw.get("font") or before.font).strip()
    size = raw.get("font_size")
    pages = raw.get("pages", before.pages)
    room = raw.get("room", before.room)
    margins, spacing = raw.get("margins"), raw.get("spacing")
    return StructureStyle(
        heading_color=color(raw.get("heading_color"), before.heading_color),
        text_color=color(raw.get("text_color"), before.text_color),
        table_header_color=color(raw.get("table_header_color"), before.table_header_color),
        font=next((f for f in FONTS if f.casefold() == font.casefold()), before.font),
        font_size=size if isinstance(size, int) and 8 <= size <= 16 else before.font_size,
        margins=margins if margins in MARGINS else before.margins,
        spacing=spacing if spacing in SPACINGS else before.spacing,
        pages=pages if isinstance(pages, int) and 1 <= pages <= 50 else None,
        room=float(room) if isinstance(room, int | float) and 0 <= room <= 0.5 else 0.0,
    )


_SIZE = re.compile(r"(?:size|font size)\s*(\d{1,2})|(\d{1,2})\s*(?:pt|points?)\b", re.I)
#: Which part of the look a colour is for, by the words near it.
_PARTS = (
    ("table_header_color", ("table header", "header row", "table", "column header")),
    ("text_color", ("text", "body", "writing", "words")),
    ("heading_color", ("heading", "title", "headline", "section")),
)


def style_from_request(request: str, style: StructureStyle) -> StructureStyle:
    """The look a request asks for in so many words: "make the headings dark red",
    "use Arial", "table header light blue", "bigger text", "font size 12". What it
    does not mention stays as it is."""
    text = request.casefold()
    changes: dict[str, object] = _layout_from_request(request)
    font = next((f for f in FONTS if f.casefold() in text), None)
    if font:
        changes["font"] = font
    if size := _SIZE.search(text):
        number = int(size.group(1) or size.group(2))
        if 8 <= number <= 16:
            changes["font_size"] = number
    elif re.search(r"\b(bigger|larger)\b", text):
        changes["font_size"] = min(style.font_size + 1, 16)
    elif re.search(r"\bsmaller\b", text):
        changes["font_size"] = max(style.font_size - 1, 8)
    # Each colour named, for the part named nearest before it (headings if none).
    names = sorted(COLOR_NAMES, key=len, reverse=True)
    found = re.finditer(
        r"#[0-9a-f]{6}\b|\b(?:" + "|".join(re.escape(n) for n in names) + r")\b", text
    )
    taken: list[tuple[int, int]] = []
    for match in found:
        if any(start <= match.start() < end for start, end in taken):
            continue  # "dark blue" already, not "blue" inside it
        taken.append((match.start(), match.end()))
        before = text[: match.start()]
        part = max(
            _PARTS,
            key=lambda entry: max((before.rfind(word) for word in entry[1]), default=-1),
        )
        if all(before.rfind(word) < 0 for word in part[1]):
            part = _PARTS[2]
        changes[part[0]] = color(match.group(0), getattr(style, part[0]))
    return style.model_copy(update=changes) if changes else style


def _counts(text: str) -> bool:
    """Whether the user said how many: a digit or a number word -- not a length:
    "the cv is now 2 pages, make it one page" sets no table's rows (it took the
    model's 4, 3 and 3 rows and made the CV longer)."""
    for words, _pages in _ARABIC_PAGES:
        text = text.replace(words, " ")
    return bool(_NUMBER.search(_PAGES.sub(" ", text)))


def _file_name(text: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", text).strip(" .")[:80]
    return " ".join(cleaned.split()) or "Template"
