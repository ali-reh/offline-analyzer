"""A document handed back in the chat (Ali, 2026-11-04: "resend the documents in chat
... pdf, word and powerpoint"): a library document, or one written from a template,
saved as a copy where the person keeps files -- as it is, or as a PDF.

The library's file and a project's own versions are only ever read: what is handed
over is a copy, under a name that never overwrites a file already there. A document
written from a template is handed over as its latest generated version, and only once
it is approved (the approve -> generate -> download order the app keeps); a project
that is ready but not approved can be approved and generated here, when the person
says so with a click.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from offline_analyzer.authoring.render import page_images, render, to_pdf
from offline_analyzer.authoring.spec import DocumentSpec
from offline_analyzer.builder import library as builder_library
from offline_analyzer.builder import rules as builder_rules
from offline_analyzer.builder.look_words import has_arabic
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.core.models import (
    AnswerTable,
    Document,
    DocumentStatus,
    ExtractedPage,
    FileType,
    ProjectStatus,
    RewriteLevel,
)
from offline_analyzer.core.ports import DocumentConverter, DocumentRepository
from offline_analyzer.services.assistant import (
    AnswerFormat,
    DocumentStyle,
    MakeFormat,
    SendFormat,
    style_said,
)
from offline_analyzer.services.correlation import CorrelationService
from offline_analyzer.services.document_editor import DocumentEditor, Edited, change
from offline_analyzer.services.document_maker import DocumentMaker
from offline_analyzer.services.file_formats import (
    docx_markdown,
    docx_tables,
    markdown_tables,
    pages_markdown,
    spec_markdown,
    with_title,
    write_markdown,
    write_tables,
)
from offline_analyzer.services.house_style import (
    LOOK_FIELDS,
    asks_words,
    look_of,
    look_said,
)
from offline_analyzer.services.project_service import ProjectService
from offline_analyzer.services.rewrite_service import RewriteService
from offline_analyzer.services.table_sheet import write_table
from offline_analyzer.templates.house_styler import apply_look
from offline_analyzer.templates.markdown_docx import write_docx
from offline_analyzer.templates.word_look import outline as word_outline

FileFormat = SendFormat
MadeFormat = MakeFormat
#: Formats written from a document's words (through Markdown).
_TEXT_FORMATS = ("md", "txt", "html")
#: Each format's own suffixes: a file already in the format asked for is copied.
_SUFFIXES: dict[str, tuple[str, ...]] = {
    "pdf": (".pdf",),
    "docx": (".docx",),
    "md": (".md", ".markdown"),
    "txt": (".txt",),
    "html": (".html", ".htm"),
    "xlsx": (".xlsx",),
    "csv": (".csv",),
    "pptx": (".pptx",),
}
#: Between what to make and the notes it is made from.
_NOTES = chr(10) * 2 + "Notes:" + chr(10)
#: Characters of a document given to the model to make slides from.
_SLIDES_SOURCE = 12_000
#: Pages of a made document shown in the chat.
PREVIEW_PAGES = 4
logger = logging.getLogger(__name__)


@dataclass
class MadeFile:
    """A document made from a request, and its first pages as pictures."""

    path: Path
    pages: list[Path] = field(default_factory=list)
    #: What the document found, in a sentence or two, to say in the chat.
    summary: str = ""
    #: The file this one is (the same document in another format): Artifacts keeps one
    #: entry, moved to the new file. None: a new document, or the same file.
    replaces: Path | None = None


#: What LibreOffice turns into a PDF: Word, PowerPoint, Excel, OpenDocument, text.
CONVERTIBLE = frozenset(
    {".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".odt", ".odp", ".ods", ".rtf", ".txt"}
)


@dataclass(frozen=True)
class ProjectFile:
    """Where a document written from a template stands, for handing it over."""

    name: str
    #: "current": approved, its latest version is what was approved -- it can go.
    #: "ready": everything filled, not approved yet -- approving makes the file.
    #: "open": fields still to fill.
    state: Literal["current", "ready", "open"]
    #: The name of its latest generated version ("Draft 2"), if any.
    latest: str | None = None
    #: The fields still to fill, for "open".
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rewritten:
    """A document rewritten into a clean structure, as the Word file handed over."""

    path: Path
    #: Sentences the model wrote that the document does not say: left out, and named.
    left_out: tuple[str, ...] = ()


class FileDelivery:
    def __init__(
        self,
        documents: DocumentRepository,
        projects: ProjectService | None,
        converter: DocumentConverter | None,
        *,
        rewriter: RewriteService | None = None,
        styler: Callable[[Path], object] | None = None,
        maker: DocumentMaker | None = None,
        correlation: CorrelationService | None = None,
        editor: DocumentEditor | None = None,
        house_styler: Callable[[Path], object] | None = None,
        builder: DocumentBuilder | None = None,
    ) -> None:
        """`rewriter`: restructures a document with the model (None: no model, no
        rewriting); `styler`: gives a Word file the person's house style; `maker`:
        writes a new document from a request (None: no model, no making)."""
        self._documents = documents
        self._projects = projects
        self._converter = converter
        self._rewriter = rewriter
        self._styler = styler
        self._maker = maker
        self._correlation = correlation
        self._editor = editor
        #: The house style put on a Word file because the person asked for it (on or not
        #: for every document made): HouseStyles.put_on.
        self._house_styler = house_styler
        #: Templates, and documents shaped like one (a CV, a letter, an invoice): made,
        #: filled and changed in place from one structured state (builder/).
        self._builder = builder

    @property
    def builder(self) -> DocumentBuilder | None:
        return self._builder

    def _long(self, brief: str) -> bool:
        """A long document asked for (4+ pages, or "large" / «مفصل»), not a short form
        (a CV, a letter ...), with a builder that has a model."""
        from offline_analyzer.builder import long_doc

        builder = self._builder
        if builder is None or builder.model is None or builder.wants_template(brief):
            return False
        asked = brief.split("\n\n")[0]
        if builder_library.pick(asked) in long_doc.SHORT_KINDS:
            return False
        # Long, or with charts: the builder draws real Word charts, right to left -- the
        # maker's became tables in the plain look (2026-11-09).
        from_library = "(from the documents named, in the library)" in brief
        # Or from what the chat found before it was asked for (assistant.FROM_THIS_CHAT;
        # Ali, 2026-11-10).
        from_chat = "(from this chat:" in brief
        if (from_library or from_chat) and _REPORTED.search(asked):
            # A report or a comparison written from the library's documents: the long
            # writer, its tables checked against them (the night run, 2026-11-09).
            return True
        return bool(long_doc.pages_wanted(asked)) or bool(long_doc.CHART_WORDS.search(asked))

    def builds(self, brief: str) -> bool:
        """`brief` is made by the builder: a template of any kind, and -- with a model --
        any document but slides and what asks for charts, which the maker draws (Ali,
        2026-11-06: the maker filled a vague proposal with a $120,000 project nobody
        asked for). Without a model, the kinds the library has."""
        if self._builder is None:
            return False
        if self._builder.wants_template(brief):
            return True
        if self._builder.model is None:
            return builder_library.pick(brief) in BUILT_KINDS
        return not _CHARTED.search(brief)

    @property
    def converter(self) -> DocumentConverter | None:
        """What makes PDFs here (LibreOffice), for the panel that shows a file."""
        return self._converter

    @property
    def can_rewrite(self) -> bool:
        return self._rewriter is not None

    @property
    def can_make(self) -> bool:
        """Documents can be made here: by the model, or -- templates from the library --
        by the builder without one."""
        return self._maker is not None or self._builder is not None

    @property
    def can_edit(self) -> bool:
        return self._editor is not None

    def kinds(self) -> list[tuple[str, str, bool]]:
        """(name, title, is a deck) of each kind of document it can make: the skills."""
        if self._maker is None:
            return []
        return [(s.name, s.title, s.deck) for s in self._maker.skills]

    def missing_fields(self, path: Path) -> list[tuple[str, str]]:
        """(field, hint) of what a document the builder made still has no value for --
        its name at the top, its email ... -- to ask the person for."""
        builder = self._builder
        if builder is None or not builder.handles(path):
            return []
        state = builder.state(path)
        if state.role != "document":
            return []
        return [(name, state.hints.get(name, "")) for name in state.placeholders()]

    def questions_for(self, request: str) -> list[Any]:
        """What to ask before making what `request` asks for (services/interview.py):
        the model's questions about it, else what its kind of document needs."""
        from offline_analyzer.services import interview

        builder = self._builder
        model = builder.model if builder is not None else None
        kind = builder.kind_for(request) if builder is not None else None
        return interview.questions_for(request, model, kind, arabic=interview.is_arabic(request))

    def plan_for(self, brief: str) -> tuple[str, MadeFormat]:
        """The kind of document `brief` names ("" when it names none) and the format
        it asks for, as the maker reads them: what the chat card shows first."""
        if self._maker is None:
            return "", "docx"
        skill, chosen, _ = self._maker.skill_for(brief)
        return (skill.name if skill is not None else ""), chosen

    def make(
        self,
        brief: str,
        folder: Path,
        file_format: MadeFormat,
        skill: str | None = None,
        style: DocumentStyle = "styled",
        sources: tuple[Path, ...] = (),
        template: Path | str | None = None,
    ) -> MadeFile:
        """A new document written from `brief` -- a deck, a Word file or a PDF -- in
        `folder`, named after its title, with pictures of its first pages to show in
        the chat. `skill` is the kind of document chosen on the card; `style` how it
        looks, as the person chose before it was made (DocumentStyle). Templates, CVs,
        letters, invoices and the like are made by the builder (builds)."""
        if template is not None and self._builder is not None and file_format != "pptx":
            # A template chosen in the sidebar, the questions answered: written in it -- a
            # proposal, a report, an article by the long writer, the rest filled. What they
            # answered is a source: its figures are the facts (Ali, 2026-11-10).
            chosen_by = self._builder
            fmt = file_format if file_format in ("docx", "pdf", "md", "html", "txt") else "docx"
            given = [(p.name, self._words_of(p)) for p in sources if p.is_file()]
            told = re.search(r"\n\nWhat they told me:\n(.*?)(?:\n\nNotes:|\Z)", brief, re.S)
            if told:
                given.append(("What they told me", told.group(1).strip()))
            notes = brief.split("\n\nNotes:", 1)
            if len(notes) == 2:
                given.append(("Notes", notes[1]))
            if chosen_by.writes_long(template):
                result = chosen_by.long_document(
                    brief, folder, fmt, style, given, template=template
                )
            else:
                result = chosen_by.make_document(
                    brief, folder, fmt, style, given, use_template=template
                )
            return MadeFile(result.path, self._pages(result.path), result.reply)
        if file_format != "pptx" and self._long(brief):
            # Long documents, any with charts too: written section by section by the
            # builder (long_doc) -- one reply of the maker came out at three pages.
            builder = self._builder
            assert builder is not None
            fmt = file_format if file_format in ("docx", "pdf", "md", "html", "txt") else "docx"
            given = [(p.name, self._words_of(p)) for p in sources if p.is_file()]
            notes = brief.split("\n\nNotes:", 1)
            if len(notes) == 2:
                given.append(("Notes", notes[1]))
            result = builder.long_document(brief, folder, fmt, style, given)
            return MadeFile(result.path, self._pages(result.path), result.reply)
        if file_format != "pptx" and self.builds(brief):
            return self._built(brief, folder, file_format, style, sources)
        if self._maker is None:
            raise ValueError("Making a document needs the assistant's model")
        drawn: Literal["pptx", "docx", "pdf"] = (
            "docx" if file_format in _TEXT_FORMATS else file_format  # type: ignore[assignment]
        )
        made = self._maker.make(brief, format=drawn, skill=skill or None)
        title = made.spec.title or "Document"
        path = free_path(folder / f"{_file_name(title)}.{file_format}")
        return self._drawn(dated(made.spec, brief), path, style)

    def templates(
        self, made: Sequence[Path] = (), *, arabic: bool = False
    ) -> list[tuple[str, str]]:
        """(source, title) of the templates to pick from: the builder's library
        ("library:cv", "CV / resume (one column)"), then those of `made` that are templates
        made in the chat (their path, their name)."""
        builder = self._builder
        if builder is None:
            return []
        known = set(builder_library.names())
        titles = builder_library.TITLES_AR if arabic else builder_library.TITLES
        listed = [(f"library:{k}", t) for k, t in titles.items() if k in known]
        for path in made:
            if self.is_template(path):
                listed.append((str(path), path.stem))
        return listed

    def preview(self, template: Path | str, *, arabic: bool, name: str = "") -> Path:
        """A template picked, drawn to be shown beside the chat (DocumentBuilder.preview),
        in the temporary folder: it is not one of the chat's documents."""
        import tempfile

        builder = self._builder
        if builder is None:
            raise ValueError("Templates need the document builder")
        folder = Path(tempfile.gettempdir()) / "offline-analyzer-template-previews"
        return builder.preview(template, folder, arabic=arabic, name=name)

    def is_template(self, path: Path) -> bool:
        """`path` is a template the builder made (its fields left to fill)."""
        builder = self._builder
        try:
            return (
                builder is not None
                and path.is_file()
                and builder.handles(path)
                and builder.state(path).role == "template"
            )
        except Exception:
            return False

    def overview(
        self,
        documents: str,
        brief: str,
        folder: Path,
        file_format: MadeFormat,
        style: DocumentStyle = "plain",
    ) -> MadeFile:
        """A document explaining the library's documents (services.library_notes), made
        by the builder from their summaries."""
        builder = self._builder
        if builder is None:
            raise ValueError("Making a document needs the assistant's model")
        fmt = file_format if file_format in ("docx", "pdf", "md", "html", "txt") else "docx"
        result = builder.overview(documents, brief, folder, fmt, style)
        return MadeFile(result.path, self._pages(result.path), result.reply)

    def _built(
        self,
        brief: str,
        folder: Path,
        file_format: str,
        style: DocumentStyle,
        sources: tuple[Path, ...] = (),
    ) -> MadeFile:
        builder = self._builder
        assert builder is not None
        fmt = file_format if file_format in ("docx", "pdf", "md", "html", "txt") else "docx"
        if builder.wants_template(brief):
            result = builder.create_template(brief, folder, fmt, style)
        else:
            given = [(p.name, self._words_of(p)) for p in sources if p.is_file()]
            result = builder.make_document(brief, folder, fmt, style, given)
        return MadeFile(result.path, self._pages(result.path), result.reply)

    def _drawn(
        self,
        spec: DocumentSpec,
        path: Path,
        style: DocumentStyle = "styled",
        look: dict[str, Any] | None = None,
    ) -> MadeFile:
        """`spec` written at `path` in its suffix's format and `style`, and kept beside
        it with its style, so the document can be changed by asking (revise) as often
        as the person likes and keep its look.

        Plain: Word's own simple look -- the words, headings, lists and tables, no
        design (a deck has no plain form, so it is drawn in the plainest theme). House:
        the design, then the person's house style on a Word file (and on the Word file a
        PDF is made from). `look` -- the fonts and colours the person asked for -- is put
        on after, and kept with it too."""
        look = dict(look or {})
        file_format = path.suffix.lstrip(".").lower()
        if file_format in _TEXT_FORMATS:
            write_markdown(spec_markdown(spec), path, file_format, title=spec.title or path.stem)
            _keep(path, spec, style, look)
            return MadeFile(path)
        if look and file_format == "pdf":
            # The look goes on the Word file the PDF is made from.
            if (reason := self.pdf_unavailable()) is not None or self._converter is None:
                raise ValueError(f"A PDF cannot be made on this computer. {reason or ''}".strip())
            scratch = Path(tempfile.mkdtemp(prefix="oa-look-"))
            word = scratch / f"{path.stem}.docx"
            self._drawn(spec.model_copy(update={"format": "docx"}), word, style)
            apply_look(word, look)
            self._converter.to_pdf(word, path)
            _keep(path, spec.model_copy(update={"format": "pdf"}), style, look)
            return MadeFile(path, self._pages(path))
        drawn = (
            spec if spec.format == file_format else spec.model_copy(update={"format": file_format})
        )
        if style == "plain" and file_format in ("docx", "pdf"):
            self._plain(drawn, path)
        elif style == "plain":
            render(
                drawn.model_copy(update={"theme": PLAINEST}),
                path.with_suffix(""),
                converter=self._converter,
            )
        elif style == "house" and file_format in ("docx", "pdf") and self._house_style:
            self._house(drawn, path)
        else:
            render(drawn, path.with_suffix(""), converter=self._converter)
        apply_look(path, look)
        _keep(path, drawn, style, look)
        return MadeFile(path, self._pages(path))

    def _plain(self, spec: DocumentSpec, path: Path) -> None:
        """Word's own look: the document's Markdown written with Word's styles (a PDF
        made from that)."""
        if path.suffix.lower() == ".docx":
            write_markdown(spec_markdown(spec), path, "docx", title=None)
            return
        if (reason := self.pdf_unavailable()) is not None or self._converter is None:
            raise ValueError(f"A PDF cannot be made on this computer. {reason or ''}".strip())
        scratch = Path(tempfile.mkdtemp(prefix="oa-plain-"))
        word = write_markdown(
            spec_markdown(spec), scratch / f"{path.stem}.docx", "docx", title=None
        )
        self._converter.to_pdf(word, path)

    def _house(self, spec: DocumentSpec, path: Path) -> None:
        """The design engine's document, then the house style on its Word file."""
        styler = self._house_style
        assert styler is not None
        if path.suffix.lower() == ".docx":
            render(spec, path.with_suffix(""), converter=self._converter)
            styler(path)
            return
        if (reason := self.pdf_unavailable()) is not None or self._converter is None:
            raise ValueError(f"A PDF cannot be made on this computer. {reason or ''}".strip())
        scratch = Path(tempfile.mkdtemp(prefix="oa-house-"))
        word = scratch / f"{path.stem}.docx"
        render(
            spec.model_copy(update={"format": "docx"}),
            word.with_suffix(""),
            converter=self._converter,
        )
        styler(word)
        self._converter.to_pdf(word, path)

    @property
    def _house_style(self) -> Callable[[Path], object] | None:
        """What puts the house style on when the person chose it: on request, else as
        every document gets it."""
        return self._house_styler or self._styler

    def restyle_artifact(self, path: Path, folder: Path) -> MadeFile:
        """A file the chat made (or one from this computer) in the house style. A file
        the chat made is changed in place -- the same document ("undo" puts it back): a
        built document gets the house fonts and colour in its own settings, one the
        model made is drawn again from its spec. A Word file from this computer is
        theirs: it is copied, and the copy styled."""
        styler = self._house_style
        if styler is None:
            raise ValueError("No house style is set up here: Settings, House style.")
        if not path.is_file():
            raise FileNotFoundError(f"{path.name} is not there any more.")
        suffix = path.suffix.lower()
        folder.mkdir(parents=True, exist_ok=True)
        if self._builder is not None and self._builder.handles(path):
            result = self._builder.restyle(path, "house")
            return MadeFile(result.path, self._pages(result.path), result.reply)
        spec = kept_spec(path)
        if spec is not None and suffix in (".docx", ".pdf"):
            _remember(path, spec, kept_style(path), kept_look(path), "in my house style")
            return self._drawn(spec, path, "house", kept_look(path))
        if suffix != ".docx":
            raise ValueError(
                f"Only Word documents take your house style, and {path.name} is not one."
            )
        # Their own file is not changed: a styled copy, named for what it is.
        target = free_path(folder / f"{_file_name(path.stem)} (house style).docx")
        shutil.copyfile(path, target)
        styler(target)
        return MadeFile(target, self._pages(target))

    def revise(
        self, path: Path, request: str, folder: Path, sources: tuple[Path, ...] = ()
    ) -> MadeFile | Edited:
        """A file the chat made, changed as `request` asks -- in place: "make the title
        blue", "make it one page", "add a paragraph about the meeting", "undo". One
        document stays one file (Ali, 2026-11-05: no versions or copies when modifying);
        the states before are kept beside it for "undo". A built document (a template, a
        CV) is changed by the builder; a document the model made, from its own spec; any
        other Word file has its look changed in code (look_file) and its words in a copy
        (edit_file)."""
        if self._builder is not None and self._builder.handles(path):
            return self._rebuilt(path, request, sources)
        spec = kept_spec(path)
        if spec is None or self._maker is None:
            if path.suffix.lower() == ".docx":
                return self._word_file(path, request, folder)
            return self.edit_file(path, request, folder)
        special = builder_rules.special(request)
        if special is not None:
            return self._maker_special(path, special)
        from offline_analyzer.builder.look_words import NEW_LOOK

        if NEW_LOOK.search(request) and not _names_a_look(request):
            # "give this a new style", "different colors": the next of the design's themes,
            # its colours with it -- no model asked (Ali, 2026-11-09: answered in words).
            from offline_analyzer.authoring.themes import THEMES

            names = list(THEMES)
            now = spec.theme if spec.theme in names else names[-1]
            theme = names[(names.index(now) + 1) % len(names)]
            look = {
                k: v
                for k, v in kept_look(path).items()
                if not k.endswith(("color", "colour")) and k != "formats"
            }
            _remember(path, spec, kept_style(path), kept_look(path), request)
            made = self._drawn(spec.model_copy(update={"theme": theme}), path, "styled", look)
            made.summary = f"A new look: the {theme} theme."
            return made
        pages = builder_rules.pages_asked(request)
        if pages is not None:
            return self._maker_fit(path, spec, pages, request)
        # The look it was made in, unless the change asks for another ("make it plain");
        # the fonts and colours asked for so far, and now -- put on in code: the spec has
        # no field for "black headings" or "Times New Roman", and a model asked for them
        # changed nothing (Ali, 2026-11-05).
        said = style_said(request.casefold())
        style = said or kept_style(path)
        # Against the drawn file's own headings: "a page break after the budget".
        changes = look_of(request, word_outline(path) if path.suffix.lower() == ".docx" else None)
        kept = kept_look(path)
        look = {} if said == "plain" and not changes else {**kept, **changes}
        if kept.get("formats") and changes.get("formats"):
            from offline_analyzer.templates.word_format import merged

            look["formats"] = merged(kept["formats"], changes["formats"])
        # Only the look asked for, or only "make it plain": no words to rewrite.
        # "make the table header grey" asks only the look, though "table" is a word of the
        # document's: with a look asked, the rules say whether words are asked too.
        words = asks_words(request) if changes else bool(_CONTENT_CHANGE.search(request))
        changed = spec if (changes or said) and not words else None
        if changed is None:
            changed = kept_cover(self._maker.revise(spec, request).spec, spec, request)
            lost = _lost_blocks(spec, changed, request)
            if lost:
                return Edited(
                    None,
                    question=(
                        f"That change would have removed {lost} parts of the document you did "
                        "not ask to remove, so I left it as it was. Say exactly what to cut or "
                        "change."
                    ),
                )
        _remember(path, spec, kept_style(path), kept_look(path), request)
        made = self._drawn(changed, path, style, look)
        made.summary = _said_done(spec, changed, look, kept_look_before=None)
        return made

    def _word_file(self, path: Path, request: str, folder: Path) -> MadeFile | Edited:
        """A Word file neither the builder nor the maker made -- a template or document
        of the person's, one attached, one made before: "make the headers black", «وسّط
        العنوان», "undo". The look is changed in code, its words and fields as they are
        (Ali, 2026-11-06: "i want to be able to edit template and document styling by
        prompts"); words asked for too are changed in a copy, which then gets the look."""
        special = builder_rules.special(request)
        if special is not None and _snapshots(path):
            return self._word_special(path, special)
        if special is not None and special[0] in ("undo", "redo", "changes"):
            return Edited(
                None, question="Nothing has been changed here yet, so there is nothing to undo."
            )
        # The file's own sections: "the Terms section", "the second section" are its own.
        outline = word_outline(path)
        look = look_of(request, outline)
        missing = look.pop("missing_sections", None)
        if missing and not look:
            arabic = has_arabic(request)
            listed = ("، " if arabic else ", ").join(outline[:12])
            return Edited(
                None,
                question=(
                    f"لا يوجد قسم باسم «{missing[0]}» في {path.name}. أقسامه: {listed}."
                    if arabic and outline
                    else f"{path.name} has no section called “{missing[0]}”."
                    + (f" Its sections: {listed}." if outline else " It has no headings.")
                ),
            )
        if not look:
            return self.edit_file(path, request, folder)
        if asks_words(request):
            edited = self.edit_file(path, request, folder)
            if edited.path is not None and edited.path.suffix.lower() == ".docx":
                apply_look(edited.path, look)
                edited.changes = [*edited.changes, look_said(look, has_arabic(request))]
            return edited
        return self.look_file(path, look, folder, request)

    def look_file(
        self,
        path: Path,
        look: dict[str, Any],
        folder: Path,
        request: str = "",
        name: str | None = None,
    ) -> MadeFile:
        """`look` put on a Word file. One the chat keeps (in `folder`) is changed in place,
        the state before kept for "undo"; a file of the person's own -- from the library,
        their templates or this computer -- is copied into `folder` first, and the copy
        changed: theirs is never touched. `name`: what to call the copy (a template's
        file is "v3.docx" in the library; its copy is "CV (styled).docx")."""
        if not path.is_file():
            raise FileNotFoundError(f"{path.name} is not there any more.")
        if path.suffix.lower() != ".docx":
            raise ValueError(f"Only Word files can be restyled here, and {path.name} is not one.")
        if request:
            # Read again against the file's own sections ("the second section" of it).
            look = {
                k: v
                for k, v in (look_of(request, word_outline(path)) or look).items()
                if k != "missing_sections"
            }
        target = path
        if not _inside(path, folder):
            folder.mkdir(parents=True, exist_ok=True)
            target = free_path(folder / f"{_file_name(name or path.stem)} (styled).docx")
            shutil.copyfile(path, target)
        _snapshot(target, request or "a new look")
        apply_look(target, look)
        return MadeFile(target, self._pages(target), look_said(look, has_arabic(request)))

    def _word_special(self, path: Path, special: tuple[str, int]) -> MadeFile | Edited:
        """ "undo", "what did you change?" on a Word file whose look was changed here."""
        what, steps = special
        kept = _snapshots(path)
        if what == "changes":
            lines = [f"{n}. “{s['request']}”" for n, s in enumerate(kept[-8:], 1)]
            return Edited(None, question="The changes so far, newest last:\n" + "\n".join(lines))
        if what != "undo":
            return Edited(None, question="Say what to change and I will change it.")
        for _ in range(min(steps, len(kept)) - 1):
            _drop_snapshot(path, kept.pop())
        last = kept.pop()
        before = path.parent / _SPECS / last["file"]
        shutil.copyfile(before, path)
        _drop_snapshot(path, last)
        return MadeFile(path, self._pages(path), f"Undone: “{last['request']}”.")

    def _rebuilt(self, path: Path, request: str, sources: tuple[Path, ...]) -> MadeFile | Edited:
        """A built document changed, filled or converted by the builder."""
        builder = self._builder
        assert builder is not None
        state = builder.state(path)
        given = [(p.name, self._words_of(p)) for p in sources if p.is_file()]
        if state.role == "template" and _FILLS.search(request):
            result = builder.fill(path, [("Request", request), *given], path.parent)
            return MadeFile(result.path, self._pages(result.path), result.reply)
        if given and state.role == "document":
            # "fill my personal details as shown in the cv": from the files sent with it.
            notes = "\n\n".join(f"{name}:\n{text}" for name, text in given if text.strip())
            filled_in = (
                builder.fill_missing(path, [("Request", request), *given])
                if state.placeholders()
                else None
            )
            if filled_in is not None and filled_in.changed:
                result = filled_in
            else:
                result = builder.edit(path, f"{request}\n\nFrom these notes:\n{notes[:4000]}")
        else:
            result = builder.edit(path, request)
        if not result.changed:
            return Edited(None, question=result.reply)
        reply = result.reply
        if has_arabic(request) and not asks_words(request) and (look := look_of(request)):
            # Asked in Arabic, answered in Arabic: «غيّرت المظهر: الهوامش 1.27 سم.», not
            # "Done: Margins 2 -> 1.27 cm." (2026-11-06 styling evaluation).
            reply = look_said(look, arabic=True) or reply
        return MadeFile(result.path, self._pages(result.path), reply)

    def _maker_special(self, path: Path, special: tuple[str, int]) -> MadeFile | Edited:
        """ "undo", "redo", "what did you change?" on a document the maker made."""
        what, steps = special
        if what == "changes":
            log = _log(path)
            if not log:
                return Edited(None, question="Nothing has been changed since it was made.")
            lines = [f"{n}. \u201c{c['request']}\u201d" for n, c in enumerate(log[-8:], 1)]
            return Edited(None, question="The changes so far, newest last:\n" + "\n".join(lines))
        if what == "undo":
            history = _history(path)
            if not history:
                return Edited(None, question="There is nothing to undo.")
            for _ in range(min(steps, len(history)) - 1):
                history.pop()
            before = history.pop()
            _save_history(path, history)
            spec = DocumentSpec.model_validate(before["spec"])
            made = self._drawn(spec, path, before["style"], before["look"])
            log = _log(path)
            undone = log.pop()["request"] if log else "the last change"
            _save_log(path, log)
            made.summary = f"Undone: \u201c{undone}\u201d."
            return made
        return Edited(None, question="Say what to change and I will change it.")

    def _maker_fit(
        self, path: Path, spec: DocumentSpec, pages: int, request: str
    ) -> MadeFile | Edited:
        """A document the maker made, fitted on `pages` pages by its font size, measured
        each step; nothing deleted."""
        if self._converter is None:
            return Edited(
                None, question="Pages cannot be counted on this computer (LibreOffice is not here)."
            )
        style, look = kept_style(path), kept_look(path)
        before = self._count(path)
        if before <= pages:
            return Edited(
                None, question=f"It already fits: {before} page{'s' if before != 1 else ''}."
            )
        _remember(path, spec, style, look, request)
        size = float(look.get("font_size") or 10.5)
        count = before
        while count > pages and size > 9.0:
            size = max(9.0, size - 0.5)
            look = {**look, "font_size": size}
            self._drawn(spec, path, style, look)
            count = self._count(path)
        made = MadeFile(path, self._pages(path))
        if count <= pages:
            made.summary = (
                f"Now {count} page{'s' if count != 1 else ''} (was {before}): "
                f"body text {size:g} pt."
            )
        else:
            made.summary = (
                f"At the smallest readable size it is still {count} pages (was {before}); nothing "
                "was removed. Say which sections to cut or shorten."
            )
        return made

    def _count(self, path: Path) -> int:
        if path.suffix.lower() == ".pdf":
            from offline_analyzer.builder.measure import pdf_pages

            return pdf_pages(path)
        with tempfile.TemporaryDirectory(prefix="oa-count-") as work:
            pdf = Path(work) / f"{path.stem}.pdf"
            assert self._converter is not None
            self._converter.to_pdf(path, pdf)
            from offline_analyzer.builder.measure import pdf_pages

            return pdf_pages(pdf)

    @property
    def can_relate(self) -> bool:
        return self._correlation is not None

    def relate(self, document_ids: list[str], folder: Path, title: str) -> MadeFile:
        """The documents read together, as a Word report in `folder`: which belong
        together, who and what they share, which figures they state alike and which
        they contradict."""
        if self._correlation is None:
            raise ValueError("Reading documents together is not available here")
        result = self._correlation.analyse(document_ids)
        spec = self._correlation.report(result, title=title)
        path = free_path(folder / f"{_file_name(title)}.docx")
        render(spec, path.with_suffix(""), converter=self._converter)
        conflicts = result.conflicts()
        said = [
            f"{len(result.members)} documents in {len(result.groups)} group"
            f"{'' if len(result.groups) == 1 else 's'}; "
            f"{len(result.entities)} names appear in two or more."
        ]
        if conflicts:
            said.append(
                "Figures that disagree: "
                + "; ".join(
                    f"{c.about} ({' vs '.join(x.value for x in c.claims[:3])})"
                    for c in conflicts[:3]
                )
                + "."
            )
        return MadeFile(path, self._pages(path), " ".join(said))

    def _pages(self, path: Path) -> list[Path]:
        """The first pages as pictures; none without a PDF converter."""
        if self._converter is None or self._converter.unavailable() is not None:
            return []
        try:
            scratch = Path(tempfile.mkdtemp(prefix="oa-made-"))
            pdf = (
                path if path.suffix == ".pdf" else to_pdf(path, scratch, converter=self._converter)
            )
            return page_images(pdf, scratch / "pages", dpi=45, limit=PREVIEW_PAGES)
        except Exception:  # pictures are a courtesy; the file is made either way
            logger.info("Could not draw the pages of %s", path.name, exc_info=True)
            return []

    def pdf_unavailable(self) -> str | None:
        """Why a PDF cannot be made on this machine; None when it can."""
        if self._converter is None:
            return "This build has no PDF converter."
        return self._converter.unavailable()

    def document(self, document_id: str, folder: Path, file_format: FileFormat | None) -> Path:
        """A copy of a library document in `folder`: as it is, or as any of the
        formats -- PDF, Word, Markdown, text, a web page, its tables as Excel or CSV,
        slides made from it. The document itself is only read."""
        document = self._documents.get(document_id)
        if document is None:
            raise LookupError("That document is no longer in the library.")
        source = Path(document.path)
        name = _title(document.title, source)
        if not source.is_file():
            raise FileNotFoundError(f"{name} is not at {source} any more.")
        suffix = source.suffix.lower()
        folder.mkdir(parents=True, exist_ok=True)
        if file_format is not None and suffix in _SUFFIXES[file_format]:
            file_format = None  # already that: a copy
        if file_format in _TEXT_FORMATS or (file_format == "docx" and suffix != ".doc"):
            target = free_path(folder / f"{_file_name(name)}.{file_format}")
            markdown = with_title(self.markdown(document_id), name)
            return write_markdown(markdown, target, str(file_format), title=name)
        if file_format in ("xlsx", "csv"):
            tables = self._tables(document_id, source)
            if not tables:
                raise ValueError(
                    f"{name} has no tables to put in a spreadsheet. Ask for it as Word, PDF "
                    "or text instead."
                )
            target = free_path(folder / f"{_file_name(name)}.{file_format}")
            return write_tables(tables, target, str(file_format))
        if file_format == "pptx":
            return self._slides_of(document_id, name, folder)
        if file_format == "pdf" and suffix != ".pdf":
            if suffix not in CONVERTIBLE:
                raise ValueError(
                    f"{name} is a {suffix} file: it can be sent as it is, not as a PDF."
                )
            if (reason := self.pdf_unavailable()) is not None or self._converter is None:
                raise ValueError(f"A PDF cannot be made on this computer. {reason or ''}".strip())
            target = free_path(folder / f"{_file_name(name)}.pdf")
            self._converter.to_pdf(source, target)
            return target
        target = free_path(folder / f"{_file_name(name)}{source.suffix}")
        shutil.copyfile(source, target)
        return target

    def documents(
        self, document_ids: list[str], folder: Path, file_format: FileFormat | None
    ) -> list[Path]:
        """Several library documents, each as `document` hands it over."""
        return [self.document(document_id, folder, file_format) for document_id in document_ids]

    def markdown(self, document_id: str) -> str:
        """A library document's words as Markdown: a Word file read with its headings,
        lists and tables; anything else from its extracted pages."""
        document = self._documents.get(document_id)
        if document is None:
            raise LookupError("That document is no longer in the library.")
        source = Path(document.path)
        suffix = source.suffix.lower()
        if suffix == ".docx" and source.is_file():
            return docx_markdown(source)
        if suffix in (".md", ".markdown", ".txt") and source.is_file():
            return source.read_text(encoding="utf-8", errors="replace")
        text = pages_markdown(self._documents.get_pages(document_id))
        if not text.strip():
            raise ValueError(f"{document.title or source.name} has no text that can be read.")
        return text

    def _tables(self, document_id: str, source: Path) -> list[list[list[str]]]:
        suffix = source.suffix.lower()
        if suffix == ".docx":
            return docx_tables(source)
        if suffix in (".xlsx", ".csv"):
            return _sheet_tables(source)
        return markdown_tables(self.markdown(document_id))

    def _slides_of(self, document_id: str, name: str, folder: Path) -> Path:
        """Slides made from a document: the model writes the deck from its words."""
        if self._maker is None:
            raise ValueError("Slides can only be made from a document with the assistant's model.")
        words = self.markdown(document_id)[:_SLIDES_SOURCE]
        brief = f"A presentation of the document {name}, from what it says.\n\nNotes:\n{words}"
        return self.make(brief, folder, "pptx").path

    def answer(self, text: str, title: str, folder: Path, file_format: AnswerFormat) -> Path:
        """An answer from the chat, as a file of its own named `title`: "give me 7 facts
        about Lebanon in a Word file". Markdown as it was written; the rest made from
        it, with no title of its own on the page (Ali, 2026-11-05: "i dont need a
        title")."""
        folder.mkdir(parents=True, exist_ok=True)
        name = _file_name(" ".join(title.split())[:60]) or "Answer"
        target = free_path(folder / f"{name}.{file_format}")
        if file_format == "pdf":
            if (reason := self.pdf_unavailable()) is not None or self._converter is None:
                raise ValueError(f"A PDF cannot be made on this computer. {reason or ''}".strip())
            scratch = Path(tempfile.mkdtemp(prefix="oa-answer-"))
            word = write_markdown(text, scratch / f"{name}.docx", "docx", title=None)
            self._converter.to_pdf(word, target)
            return target
        return write_markdown(
            text, target, file_format, title=None if file_format == "docx" else title
        )

    def table(
        self, table: AnswerTable, title: str, folder: Path, *, right_to_left: bool = False
    ) -> Path:
        """A list answer from the chat as a spreadsheet of its own named `title`: every
        row of it, where the page shows the table ten rows at a time."""
        folder.mkdir(parents=True, exist_ok=True)
        name = _file_name(" ".join(title.split())[:60]) or "List"
        return write_table(table, free_path(folder / f"{name}.xlsx"), right_to_left=right_to_left)

    def edit(
        self, document_id: str, request: str, folder: Path, file_format: FileFormat | None
    ) -> Edited:
        """A changed copy of a library document, as `request` asks, in `folder`; the
        document itself is not changed. A Word file stays a Word file with its own look;
        anything else comes back as Word unless another format is asked for."""
        if self._editor is None:
            raise ValueError(
                "Changing a document needs the assistant's model, which is not available."
            )
        document = self._documents.get(document_id)
        if document is None:
            raise LookupError("That document is no longer in the library.")
        source = Path(document.path)
        name = _title(document.title, source)
        suffix = source.suffix.lower()
        own = {".md": "md", ".markdown": "md", ".txt": "txt"}.get(suffix, "docx")
        wanted = file_format if file_format in ("docx", "md", "txt", "html", "pdf") else own
        folder.mkdir(parents=True, exist_ok=True)
        target = free_path(folder / f"{_file_name(name)} (changed).{wanted}")
        if wanted == "docx" and suffix == ".docx":
            return change(self._editor, self._documents, document, request, target)
        scratch = Path(tempfile.mkdtemp(prefix="oa-edit-"))
        edited = change(self._editor, self._documents, document, request, scratch / "changed.md")
        if edited.path is None:
            return edited
        markdown = edited.path.read_text(encoding="utf-8")
        if wanted == "pdf":
            if (reason := self.pdf_unavailable()) is not None or self._converter is None:
                raise ValueError(f"A PDF cannot be made on this computer. {reason or ''}".strip())
            word = write_markdown(markdown, scratch / "changed.docx", "docx", title=name)
            self._converter.to_pdf(word, target)
        else:
            write_markdown(markdown, target, wanted, title=name)
        edited.path = target
        return edited

    def rewrite(self, document_id: str, folder: Path, level: RewriteLevel) -> Rewritten:
        """A library document rewritten into a clean structure -- headings and
        paragraphs, or sections with numbered clauses -- as a new Word file in
        `folder`. The document itself is not changed, and nothing it does not say is
        kept (RewriteService drops it and names it)."""
        if self._rewriter is None:
            raise ValueError("Rewriting needs the assistant's model, which is not available.")
        document = self._documents.get(document_id)
        if document is None:
            raise LookupError("That document is no longer in the library.")
        report = self._rewriter.rewrite(document, level)
        if report.rewrite is None:
            raise ValueError("The rewrite came back empty; the document was not changed.")
        name = _title(document.title, Path(document.path))
        target = free_path(folder / f"{_file_name(name)} (rewritten).docx")
        write_docx(report.rewrite.structured_text, target, title=name)
        if self._styler is not None:
            self._styler(target)
        return Rewritten(target, tuple(report.invented))

    def edit_file(self, path: Path, request: str, folder: Path) -> Edited:
        """A changed copy of a file the chat made (an artifact), as `request` asks: a
        Word file changed in a copy of itself, Markdown and text as they are, a PDF as
        Word. The file itself is not changed."""
        if self._editor is None:
            raise ValueError("Changing a file needs the assistant's model, which is not available.")
        if not path.is_file():
            raise FileNotFoundError(f"{path.name} is not there any more.")
        suffix = path.suffix.lower()
        own = {".md": "md", ".markdown": "md", ".txt": "txt"}.get(suffix, "docx")
        folder.mkdir(parents=True, exist_ok=True)
        target = free_path(folder / f"{_file_name(path.stem)} (changed).{own}")
        document = _as_document(path)
        pages = cast(DocumentRepository, _FilePages(path))
        if own == "docx" and suffix == ".docx":
            return change(self._editor, pages, document, request, target)
        scratch = Path(tempfile.mkdtemp(prefix="oa-edit-"))
        edited = change(self._editor, pages, document, request, scratch / "changed.md")
        if edited.path is None:
            return edited
        write_markdown(edited.path.read_text(encoding="utf-8"), target, own, title=None)
        edited.path = target
        return edited

    def restyle_file(self, path: Path, folder: Path) -> Path:
        """A copy of a Word file in the person's house style."""
        if path.suffix.lower() != ".docx":
            raise ValueError("Only Word files can be given your house style.")
        if self._styler is None:
            raise ValueError("No house style is set up here.")
        folder.mkdir(parents=True, exist_ok=True)
        target = free_path(folder / f"{_file_name(path.stem)} (styled).docx")
        shutil.copyfile(path, target)
        self._styler(target)
        return target

    def convert_file(self, path: Path, file_format: FileFormat, folder: Path) -> MadeFile:
        """A file the chat made, in another format: "now as a pdf", "make it a
        presentation". A document the model made is drawn again from its spec; a Word
        file goes to PDF through LibreOffice and to Markdown, text or a web page from
        its words; slides are written from its words by the model."""
        if not path.is_file():
            raise FileNotFoundError(f"{path.name} is not there any more.")
        if (
            self._builder is not None
            and self._builder.handles(path)
            and file_format in ("docx", "pdf", "md", "html", "txt")
        ):
            result = self._builder.convert(path, file_format)
            return MadeFile(result.path, self._pages(result.path), result.reply, replaces=path)
        folder.mkdir(parents=True, exist_ok=True)
        target = free_path(folder / f"{_file_name(path.stem)}.{file_format}")
        spec = kept_spec(path)
        if file_format == "pptx" and (spec is None or not spec.slides):
            words = spec_markdown(spec) if spec is not None else self._words_of(path)
            brief = f"A presentation of {path.stem}, from what it says." + _NOTES + words
            return self.make(brief[: _SLIDES_SOURCE + 200], folder, "pptx")
        if spec is not None and file_format in ("docx", "pdf", "md", "txt", "html"):
            return self._drawn(spec, target)
        if file_format == "pdf":
            if (reason := self.pdf_unavailable()) is not None or self._converter is None:
                raise ValueError(f"A PDF cannot be made on this computer. {reason or ''}".strip())
            self._converter.to_pdf(path, target)
            return MadeFile(target, self._pages(target))
        if file_format in ("docx", "md", "txt", "html"):
            write_markdown(self._words_of(path), target, file_format, title=None)
            return MadeFile(target)
        raise ValueError(f"{path.name} cannot be made into {file_format} here.")

    def _words_of(self, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix == ".docx":
            return docx_markdown(path)
        if suffix in (".md", ".markdown", ".txt"):
            return path.read_text(encoding="utf-8", errors="replace")
        return pages_markdown(_FilePages(path).get_pages(""))

    def project(self, project_id: str) -> ProjectFile:
        projects = self._need_projects()
        project = projects.open(project_id)
        versions = projects.versions(project.id)
        latest = versions[-1].name if versions else None
        if project.status is ProjectStatus.APPROVED and versions:
            return ProjectFile(project.name, "current", latest)
        missing = tuple(projects.open_fields(project))
        state: Literal["ready", "open"] = "open" if missing else "ready"
        return ProjectFile(project.name, state, latest, missing)

    def project_file(
        self,
        project_id: str,
        folder: Path,
        file_format: FileFormat | None,
        *,
        approve: bool = False,
        as_it_was: bool = False,
    ) -> Path:
        """A copy of a document written from a template, in `folder`: its latest
        version, generated first when `approve` (the person's click) and it is not
        current. `as_it_was`: the latest version even though it changed since."""
        projects = self._need_projects()
        state = self.project(project_id)
        if state.state != "current" and not as_it_was:
            if not approve:
                raise ValueError(f"{state.name} is not approved yet.")
            projects.approve(project_id)
            projects.generate(project_id)
        versions = projects.versions(project_id)
        if not versions:
            raise ValueError(f"{state.name} has no file yet.")
        is_form = versions[-1].path.suffix.lower() == ".pdf"
        if not is_form and file_format in (*_TEXT_FORMATS, "xlsx", "csv"):
            scratch = Path(tempfile.mkdtemp(prefix="oa-project-"))
            word = projects.export(project_id, scratch, formats=["docx"])[0].path
            target = free_path(folder / f"{_file_name(word.stem)}.{file_format}")
            if file_format in ("xlsx", "csv"):
                return write_tables(docx_tables(word), target, str(file_format))
            return write_markdown(docx_markdown(word), target, str(file_format), title=word.stem)
        wanted = "pdf" if is_form or file_format == "pdf" else "docx"
        written = projects.export(project_id, folder, formats=[wanted])
        return written[0].path

    def _need_projects(self) -> ProjectService:
        if self._projects is None:
            raise ValueError("Documents written from templates are not available here.")
        return self._projects


def free_path(path: Path) -> Path:
    """`path`, or "name (2).ext", "name (3).ext" ... when it is taken."""
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def _title(title: str | None, source: Path) -> str:
    """A document's name for a file: its title without the extension it may carry
    ("Engagement letter.pdf" is its file's name)."""
    name = title or source.stem
    if source.suffix and name.lower().endswith(source.suffix.lower()):
        name = name[: -len(source.suffix)]
    return name


def _file_name(name: str) -> str:
    """A title made safe as a file name on Windows."""
    cleaned = "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in name).strip(" .")
    return cleaned or "Document"


def _sheet_tables(source: Path) -> list[list[list[str]]]:
    """A spreadsheet's sheets as tables of text."""
    if source.suffix.lower() == ".csv":
        import csv

        with source.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
            return [[list(row) for row in csv.reader(handle)]]
    from openpyxl import load_workbook

    book = load_workbook(str(source), read_only=True, data_only=True)
    return [
        [
            ["" if cell is None else str(cell) for cell in row]
            for row in sheet.iter_rows(values_only=True)
        ]
        for sheet in book.worksheets
    ]


@dataclass
class Preview:
    """A file as the panel beside the chat shows it: its pages as pictures, or its
    text (Markdown, a web page, plain), or a sentence saying why neither."""

    pages: list[Path] = field(default_factory=list)
    text: str = ""
    #: "markdown", "html" or "plain": how `text` is shown.
    text_kind: str = "plain"
    note: str = ""


#: Pages drawn for the panel beside the chat, and how sharp.
PREVIEW_PANEL_PAGES = 30
_PREVIEW_DPI = 80
#: Files drawn as pages through a PDF (LibreOffice for all but a PDF).
_AS_PAGES = frozenset({".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".odt", ".odp"})


def preview(path: Path, converter: DocumentConverter | None) -> Preview:
    """What the panel beside the chat shows of `path` (Ali, 2026-11-05: "show it on
    the right"): a PDF and an office file as their pages, Markdown, a web page or text
    as it reads; a Word file as its words when no PDF can be made here."""
    suffix = path.suffix.lower()
    if not path.is_file():
        return Preview(note=f"{path.name} is not there any more.")
    if suffix in (".md", ".markdown"):
        return Preview(
            text=path.read_text(encoding="utf-8", errors="replace"), text_kind="markdown"
        )
    if suffix in (".html", ".htm"):
        return Preview(text=path.read_text(encoding="utf-8", errors="replace"), text_kind="html")
    if suffix in (".txt", ".csv"):
        return Preview(text=path.read_text(encoding="utf-8-sig", errors="replace"))
    if suffix in _AS_PAGES:
        scratch = Path(tempfile.mkdtemp(prefix="oa-preview-"))
        usable = converter is not None and converter.unavailable() is None
        try:
            if suffix == ".pdf" or usable:
                pdf = path if suffix == ".pdf" else to_pdf(path, scratch, converter=converter)
                pages = page_images(
                    pdf, scratch / "pages", dpi=_PREVIEW_DPI, limit=PREVIEW_PANEL_PAGES
                )
                if pages:
                    return Preview(pages=pages)
        except Exception:  # a preview is a courtesy: the file is there either way
            logger.info("Could not draw %s", path.name, exc_info=True)
        if suffix == ".docx":
            return Preview(text=docx_markdown(path), text_kind="markdown")
    return Preview(
        note=f"{path.name} cannot be shown here. Download it, or open it in its own app."
    )


class _FilePages:
    """A file's pages as the editor reads a library document's: a PDF's words, page by
    page."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def get_pages(self, document_id: str) -> list[ExtractedPage]:
        if self._path.suffix.lower() != ".pdf":
            return []
        import pymupdf

        with pymupdf.open(str(self._path)) as pdf:  # type: ignore[no-untyped-call]
            return [ExtractedPage(number=n, text=page.get_text()) for n, page in enumerate(pdf, 1)]


def _as_document(path: Path) -> Document:
    """A file the chat made, as the editor reads a library document."""
    kinds = {".docx": FileType.DOCX, ".pdf": FileType.PDF}
    return Document(
        path=path,
        sha256=f"chat-file:{path.name}",
        file_type=kinds.get(path.suffix.lower(), FileType.TEXT),
        size_bytes=path.stat().st_size,
        modified_at=datetime.now(UTC),
        title=path.stem,
        status=DocumentStatus.SUMMARIZED,
    )


#: Where a made document's spec is kept beside it: its folder's ".specs".
_SPECS = ".specs"
_VERSION = re.compile(r"^(?P<name>.*?)(?: v(?P<n>\d+))?$")


def keep_spec(path: Path, spec: DocumentSpec) -> None:
    folder = path.parent / _SPECS
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{path.name}.json").write_text(spec.model_dump_json(), encoding="utf-8")


def _keep(
    path: Path, spec: DocumentSpec, style: DocumentStyle, look: dict[str, Any] | None = None
) -> None:
    keep_spec(path, spec)
    (path.parent / _SPECS / f"{path.name}.style").write_text(style, encoding="utf-8")
    (path.parent / _SPECS / f"{path.name}.look.json").write_text(
        json.dumps(look or {}), encoding="utf-8"
    )


def move_made(old: Path, new: Path) -> None:
    """A made file renamed: what is kept beside it -- the builder's state and history,
    the maker's spec, look, history and log -- follows it, so it can still be changed
    by asking (and undone)."""
    from offline_analyzer.builder import store

    store.move(old, new)
    record = store.load(new)
    if record is not None:
        record.state.name = new.stem
        store.save(new, record)
    specs = old.parent / _SPECS
    for kept in specs.glob(f"{glob_escape(old.name)}*") if specs.is_dir() else []:
        rest = kept.name[len(old.name) :]
        target = new.parent / _SPECS / f"{new.name}{rest}"
        target.parent.mkdir(parents=True, exist_ok=True)
        kept.replace(target)


def glob_escape(name: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", name)


def kept_look(path: Path) -> dict[str, Any]:
    """The fonts and colours asked of a made document so far; none when none were."""
    kept = path.parent / _SPECS / f"{path.name}.look.json"
    try:
        said = json.loads(kept.read_text(encoding="utf-8")) if kept.is_file() else {}
    except ValueError:
        return {}
    return {k: v for k, v in said.items() if k in LOOK_FIELDS} if isinstance(said, dict) else {}


def next_version_path(path: Path, folder: Path) -> Path:
    """The next version's place: "Proposal v3" -> "Proposal v4" -- or past the last one
    there ("v5" when a "v4" was made meanwhile), never "v4 (2)"."""
    found = _VERSION.match(path.stem)
    name = found.group("name") if found else path.stem
    number = int(found.group("n")) if found and found.group("n") else 1
    while True:
        number += 1
        target = folder / f"{_file_name(f'{name} v{number}')}{path.suffix}"
        if not target.exists():
            return target


def kept_style(path: Path) -> DocumentStyle:
    """The look a made document was drawn in; styled when none was kept."""
    kept = path.parent / _SPECS / f"{path.name}.style"
    said = kept.read_text(encoding="utf-8").strip() if kept.is_file() else ""
    if said == "plain":
        return "plain"
    if said == "house":
        return "house"
    return "styled"


def kept_spec(path: Path) -> DocumentSpec | None:
    """The spec a made document was drawn from; None for any other file."""
    kept = path.parent / _SPECS / f"{path.name}.json"
    if not kept.is_file():
        return None
    try:
        return DocumentSpec.model_validate_json(kept.read_text(encoding="utf-8"))
    except ValueError:
        return None


def next_version(stem: str) -> str:
    """ "Greeting" -> "Greeting v2", "Greeting v2" -> "Greeting v3"."""
    found = _VERSION.match(stem)
    name = found.group("name") if found else stem
    number = int(found.group("n")) if found and found.group("n") else 1
    return f"{name} v{number + 1}"


#: The cover's fields: kept as they were through a change that does not name them.
_COVER = ("organization", "author", "date", "recipient")


def dated(spec: DocumentSpec, brief: str) -> DocumentSpec:
    """A made document dated today unless its request gave a date: qwen3:14b dated a
    greeting written on 5 November 2026 "10 January 2025"."""
    if not spec.date or spec.date.casefold() in brief.casefold() or spec.language != "en":
        return spec
    today = datetime.now(UTC).astimezone()
    return spec.model_copy(update={"date": f"{today.day} {today.strftime('%B %Y')}"})


def kept_cover(revised: DocumentSpec, before: DocumentSpec, request: str) -> DocumentSpec:
    """The changed document with its cover as it was, unless the request names a new
    organisation, author, date or recipient: changed to "make it blue", qwen3:14b
    added "Your Organization"."""
    asked = request.casefold()
    kept = {
        name: getattr(before, name)
        for name in _COVER
        if getattr(revised, name) != getattr(before, name)
        and not (getattr(revised, name) and getattr(revised, name).casefold() in asked)
    }
    return revised.model_copy(update=kept) if kept else revised


#: The theme a plain deck is drawn in: no deck is plain, this one is the least coloured.
PLAINEST = "graphite"


#: A change to the words, not only the look: "add a line", "change Ali to Sara".
_CONTENT_CHANGE = re.compile(
    r"\b(?:add|insert|remove|delete|drop|cut|write|rewrite|reword|replace|translate|shorten"
    r"|lengthen|expand|summari[sz]e|say|says|mention|include|section|paragraph|sentence|line"
    r"|bullet|slide|table|chart|name|date|tone|formal|shorter|longer)\b",
    re.IGNORECASE,
)


#: Kinds the builder makes as documents, not only as templates: the maker has no skill
#: for the first four, and the rest are shaped by their fields more than their prose.
#: Asks for what only the maker draws: slides, charts, KPI cards, dashboards.
_CHARTED = re.compile(
    r"\b(?:slides?|decks?|presentations?|powerpoint|pptx|charts?|graphs?|kpis?|dashboards?|"
    r"infographics?|plots?)\b|(?<!\w)(?:شرائح|شريحة|عرض تقديمي|رسم بياني|رسوم بيانية)(?!\w)",
    re.IGNORECASE,
)
BUILT_KINDS = frozenset(
    {
        "cv",
        "cv_two_column",
        "cover_letter",
        "certificate",
        "internship_report",
        "letter",
        "memo",
        "invoice",
        "meeting_notes",
    }
)
#: "fill it with ...", "use it for Lina", "my name is ...": a template filled.
_FILLS = re.compile(
    r"\bfill\b|\bcomplete\b|\bpopulate\b|\bmy (?:name|details|info)\b|\bhere (?:are|is) (?:my"
    r"|the)\b|"
    r"\buse (?:it|this|the template) (?:for|with)\b|\bwith (?:my|these|the following) (?:details"
    r"|info|data)\b|املأ|عبئ",
    re.IGNORECASE,
)
_REMOVING = re.compile(
    r"\b(?:remove|delete|drop|cut|shorten|shorter|condense|trim|summari[sz]e|fewer|less|only)\b",
    re.IGNORECASE,
)


def _lost_blocks(before: DocumentSpec, after: DocumentSpec, request: str) -> int:
    """How many blocks or slides the change dropped that the request did not ask to;
    0 when it asked to remove or shorten, or kept them."""
    if _REMOVING.search(request):
        return 0
    old = len(before.blocks) + len(before.slides)
    new = len(after.blocks) + len(after.slides)
    return old - new if new < old * 0.8 and old - new >= 2 else 0


def _said_done(
    before: DocumentSpec, after: DocumentSpec, look: dict[str, Any], kept_look_before: Any
) -> str:
    if before == after and look:
        return "Changed: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in look.items()) + "."
    return ""


def _sidecar(path: Path, what: str) -> Path:
    return path.parent / _SPECS / f"{path.name}.{what}.json"


def _history(path: Path) -> list[dict[str, Any]]:
    kept = _sidecar(path, "history")
    try:
        found = json.loads(kept.read_text(encoding="utf-8")) if kept.is_file() else []
    except ValueError:
        return []
    return found if isinstance(found, list) else []


def _save_history(path: Path, history: list[dict[str, Any]]) -> None:
    kept = _sidecar(path, "history")
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps(history[-30:]), encoding="utf-8")


def _log(path: Path) -> list[dict[str, Any]]:
    kept = _sidecar(path, "log")
    try:
        found = json.loads(kept.read_text(encoding="utf-8")) if kept.is_file() else []
    except ValueError:
        return []
    return found if isinstance(found, list) else []


def _save_log(path: Path, log: list[dict[str, Any]]) -> None:
    kept = _sidecar(path, "log")
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps(log[-60:]), encoding="utf-8")


def _remember(
    path: Path, spec: DocumentSpec, style: str, look: dict[str, Any], request: str
) -> None:
    """The document as it is, kept for "undo", and the change asked, for the log."""
    history = _history(path)
    history.append({"spec": spec.model_dump(mode="json"), "style": style, "look": look})
    _save_history(path, history)
    log = _log(path)
    log.append({"request": request, "at": datetime.now(UTC).isoformat(timespec="seconds")})
    _save_log(path, log)


def _inside(path: Path, folder: Path) -> bool:
    """Whether `path` is one of the chat's own files (in `folder`), not the person's."""
    try:
        path.resolve().relative_to(folder.resolve())
    except ValueError:
        return False
    return True


#: The states of a Word file before each look change, kept for "undo".
_SNAPSHOTS_KEPT = 30


def _snapshots(path: Path) -> list[dict[str, Any]]:
    kept = _sidecar(path, "looks")
    try:
        found = json.loads(kept.read_text(encoding="utf-8")) if kept.is_file() else []
    except ValueError:
        return []
    return (
        [s for s in found if isinstance(s, dict) and s.get("file")]
        if isinstance(found, list)
        else []
    )


def _snapshot(path: Path, request: str) -> None:
    """The Word file as it is now, kept beside it before its look is changed."""
    folder = path.parent / _SPECS
    folder.mkdir(parents=True, exist_ok=True)
    kept = _snapshots(path)
    number = max((int(s.get("n", 0)) for s in kept), default=0) + 1
    name = f"{path.name}.look-{number}.docx"
    shutil.copyfile(path, folder / name)
    kept.append({"n": number, "file": name, "request": request})
    for old in kept[:-_SNAPSHOTS_KEPT]:
        (folder / old["file"]).unlink(missing_ok=True)
    _sidecar(path, "looks").write_text(json.dumps(kept[-_SNAPSHOTS_KEPT:]), encoding="utf-8")


def _drop_snapshot(path: Path, snapshot: dict[str, Any]) -> None:
    (path.parent / _SPECS / snapshot["file"]).unlink(missing_ok=True)
    kept = [s for s in _snapshots(path) if s.get("file") != snapshot["file"]]
    _sidecar(path, "looks").write_text(json.dumps(kept), encoding="utf-8")


def _names_a_look(request: str) -> bool:
    """Whether a request names its look -- a colour or a font -- rather than asking for a
    new one in general ("different colors and new styling")."""
    from offline_analyzer.builder.ops import COLORS
    from offline_analyzer.templates.word_format import _FONT_SAID

    colours = "|".join(re.escape(c) for c in sorted(COLORS, key=len, reverse=True))
    said = request.casefold()
    return bool(re.search(rf"\b(?:{colours})\b", said) or _FONT_SAID.search(said))


#: A report, a study, an analysis or a comparison.
_REPORTED = re.compile(
    r"\b(?:report|study|analy[sz]\w*|compar\w*|review)\b"
    r"|(?<!\w)[وب]?(?:تقرير|دراس[ةه]|تحليل|قارن|مقارن[ةه])",
    re.IGNORECASE,
)
