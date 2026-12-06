"""The document builder: what the chat calls to create, fill and change documents.

- `create_template("a CV template")`: the library's CV, plain and ready to fill (a kind
  the library does not have is designed by the model with TEMPLATE_CREATION).
- `make_document("a cv for Lina Haddad, data analyst ...")`: that template filled from
  the request and any documents given (TEMPLATE_FILLING), values checked against them.
- `fill(template, sources)`: a template filled -- a new document; the template stays.
- `edit(path, "make it one page")`: the request read into operations (rules first, the
  model for the rest), applied to the state, the file drawn again **in place**, the
  change checked and logged. "undo", "redo" and "what did you change?" work on the log.

One document is one file and one id, whatever is asked of it. The states before each
edit are kept beside it for undo; the person only ever sees the current one.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from offline_analyzer.builder import header_words, library, render, rules, store, tidy
from offline_analyzer.builder.arabic import in_arabic, mostly_arabic
from offline_analyzer.builder.fill import Sources, checked, fields_of, filled
from offline_analyzer.builder.fit import FitReport, fill_page, fit
from offline_analyzer.builder.measure import PageCounter
from offline_analyzer.builder.model import ARTICLE, BadReply, BuilderModel
from offline_analyzer.builder.ops import Op, apply_ops, unfilled
from offline_analyzer.builder.state import (
    PLACEHOLDER,
    DocState,
    OutputFormat,
    Section,
    Table,
    get_text,
    set_text,
    slug,
    walk_texts,
)
from offline_analyzer.core.ports import LanguageModel

logger = logging.getLogger(__name__)

Style = str  # "plain" | "styled" | "house"
#: The most of the sources sent in one extraction call; longer ones are read in parts.
SOURCE_BUDGET = 12000
_FORMATS = ("docx", "pdf", "md", "html", "txt")


@dataclass
class Result:
    path: Path
    state: DocState
    #: What to tell the person.
    reply: str
    done: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    #: The request was unclear: what to ask (nothing was changed).
    question: str = ""
    pages: int | None = None
    fit: FitReport | None = None
    changed: bool = True


#: What the chat puts before changes said in turn ("CCE not CS", then the address),
#: each after "\n---\n" (services/assistant._told_to_open).
MANY_CHANGES = "Make these changes:\n"


class BuilderError(ValueError):
    """Something the builder cannot do; the message is for the person."""


class DocumentBuilder:
    def __init__(
        self,
        model: LanguageModel | None,
        *,
        counter: PageCounter | None = None,
        converter: Any = None,
        house: Callable[[], dict[str, Any] | None] | None = None,
        think: bool = False,
    ) -> None:
        """`counter` measures pages (LibreOffice, else an estimate); `converter` makes
        PDFs; `house` gives the person's house style as typography fields."""
        self._model = BuilderModel(model, think=think) if model is not None else None
        self._counter = counter
        self._converter = converter
        self._house = house

    @property
    def model(self) -> BuilderModel | None:
        return self._model

    # --- what a request is ------------------------------------------------------------

    @staticmethod
    def handles(path: Path) -> bool:
        """`path` is a document the builder made (it keeps its state)."""
        return store.is_built(path)

    @staticmethod
    def reads_as_change(path: Path, message: str) -> bool:
        """`message`, said with `path` open, is a change to it (or "undo", "what did you
        change?"): its rules read it, it fills a template, or it says something about
        the person ("I also worked at Zain", "my phone is ..."). A question about
        something else is not."""
        record = store.load(path)
        if record is None:
            return False
        text = message.strip()
        reading = rules.read(text, record.state)
        if reading.special is not None:
            return True
        if reading.ops and not reading.unknown:
            return True
        asked = text.endswith("?") or bool(_QUESTION.match(text))
        if record.state.role == "template" and _FILLS.search(text) and not asked:
            return True
        if asked:
            return False
        return bool(_STATEMENT.search(text) or _EDIT_VERB.match(text))

    @staticmethod
    def is_sample(request: str) -> bool:
        """Whether a request asks for a made-up example ("a cv with fake content")."""
        return _SAMPLE.search(_asked(request)) is not None

    @staticmethod
    def wants_own_details(request: str) -> bool:
        """ "a cv with random content but my own info": made up, but the name and contact
        details are the person's -- to ask for."""
        return bool(_SAMPLE.search(_asked(request)) and _OWN_INFO.search(_asked(request)))

    @staticmethod
    def kind_for(request: str) -> str | None:
        return library.pick(request)

    @staticmethod
    def wants_template(request: str) -> bool:
        return bool(
            re.search(
                r"\btemplates?\b|\bblank\b|\bforms?\b|\bقالب\b|نموذج|استمار[ةه]|\bplaceholders?\b",  # noqa: RUF001
                _asked(request),
                re.IGNORECASE,
            )
        )

    # --- making ---------------------------------------------------------------------------

    def template_for(self, request: str, *, customize: bool = True) -> DocState:
        """The template a request asks for: the library's, changed as the request says
        ("with a publications section", "in two columns"), or one the model designs.
        `customize` False: the request is a document's facts ("a cv for Lina ... in
        Beirut"), not wishes for the template's look."""
        key = library.pick(_asked(request))
        arabic = bool(mostly_arabic([_asked(request)]) or _IN_ARABIC.search(_asked(request)))
        if key is not None and customize and self._model is not None and _asks_more(key, request):
            # "قالب مقترح بحثي لطالب ماجستير", "board minutes template for a joint stock
            # company": not the library's general one -- designed for what was asked, the
            # library's as the shape (Ali, 2026-11-06 evaluation: a master's research
            # proposal got a business proposal's budget and team).
            try:
                return self._model.design(request, example=None, arabic=arabic)
            except (BadReply, ValueError) as exc:
                logger.info("Designed template not usable (%s); the library's instead", exc)
        if key is None and self._model is not None:
            try:
                key = self._model.choose_template(request)
            except BadReply:
                key = None
        if key is not None:
            template = library.load(key, arabic=arabic)
            wishes = _extra_wishes(request) if customize else []
            for wish in wishes:
                template = self._changed(template, wish).state
            return template
        if self._model is None:
            raise BuilderError(
                "That kind of template needs the assistant's model to design it. The ones I "
                "have ready: " + ", ".join(library.TITLES.values()) + "."
            )
        try:
            return self._model.design(request, example=_closest(request), arabic=arabic)
        except (BadReply, ValueError) as exc:
            raise BuilderError(
                f"The model's template could not be used ({exc}); try again."
            ) from exc

    def create_template(
        self, request: str, folder: Path, fmt: str = "docx", style: Style = "plain"
    ) -> Result:
        template = self.template_for(request)
        template.role = "template"
        if (
            mostly_arabic([_asked(request)]) or _IN_ARABIC.search(_asked(request))
        ) and template.language != "ar":
            in_arabic(template)  # asked in Arabic, or for Arabic: an Arabic template
        if template.language == "ar":
            _script_only(template)  # a designed one: Cyrillic letters in an Arabic label
        _styled(template, style, self._house)
        template.format = _format(fmt)
        fields = len(template.placeholders())
        if template.language == "ar":
            from offline_analyzer.builder.arabic import WORDS

            # "قالب مقترح بحثي": an Arabic template has an Arabic name, and so its file.
            kind = re.sub(r"\s*\(.*\)$|\s+template$", "", template.name, flags=re.IGNORECASE)
            kind = WORDS.get(kind, kind)
            name = kind if re.match(r"(?:قالب|نموذج|استمار[ةه])(?!\w)", kind) else f"قالب {kind}"
            reply = (
                f"هذا {name}: فيه {fields} حقلًا لتعبئتها، كل حقل بين قوسين مزدوجين {{{{ }}}}. "
                "قل «املأه بـ ...» أو اطلب أي تعديل."
            )
        else:
            name = (
                template.name
                if template.name.casefold().endswith("template")
                else f"{template.name} template"
            )
            reply = (
                f"Here is the {name}: {fields} fields to fill, shown as {{{{like_this}}}}. "
                'Say "fill it with ..." or change anything by asking.'
            )
        template.name = name
        path = _free(folder, name, template.format)
        record = store.Record(template)
        record.logged(request, [f"Created the template {name!r} ({fields} fields)"])
        return self._saved(path, record, reply)

    def make_document(
        self,
        request: str,
        folder: Path,
        fmt: str = "docx",
        style: Style = "plain",
        sources: Sequence[tuple[str, str]] = (),
        *,
        use_template: Path | str | None = None,
    ) -> Result:
        """The document a request asks for, written from the request and `sources` --
        in `use_template` when the person chose one (a library key or a template made
        here)."""
        if self._model is None:
            raise BuilderError(
                "Writing a document needs the assistant's model, which is not available."
            )
        arabic = bool(mostly_arabic([_asked(request)]) or _IN_ARABIC.search(_asked(request)))
        if use_template is not None:
            chosen = self.chosen(use_template, arabic=arabic)
            document = self._filled(chosen, [("Request", request), *sources])
            _greeting_kept(document)
            document.format = _format(fmt)
            document.id = DocState().id
            path = _free(folder, document.name, document.format)
            record = store.Record(document)
            record.logged(request, [f"Drafted {document.name!r} in the chosen template"])
            return self._saved(path, record, _made_reply(document))
        own = bool(_SAMPLE.search(_asked(request)) and _OWN_INFO.search(_asked(request)))
        if _SAMPLE.search(_asked(request)):
            # "make me a cv filled with fake content so i can make one like it": notes about
            # a made-up person written first, then the document made from them as from real
            # ones -- its own layout, every field filled (Ali, 2026-11-09: an empty CV came
            # back, then one with [Name] and [email] in it).
            try:
                notes = self._model.sample_notes(_asked(request), arabic=arabic, unnamed=own)
            except BadReply as exc:
                raise BuilderError(f"The sample could not be written ({exc}); try again.") from exc
            sources = [("Sample notes (made up)", notes), *sources]
            if library.pick(_asked(request)) not in FILLED_KINDS:
                return self._drafted(request, folder, fmt, style, sources, arabic, invented=True)
        if library.pick(_asked(request)) not in FILLED_KINDS:
            return self._drafted(request, folder, fmt, style, sources, arabic)
        template = self.template_for(request, customize=False)
        if template.language != "ar" and arabic:
            in_arabic(template)  # "arabic proposal for ...": the document in Arabic
        _styled(template, style, self._house)
        given = [("Request", request), *sources]
        document = self._filled(template, given)
        if own:
            # "a cv with random content but my own info": the content made up, the person's
            # name and details left for them -- asked next, never someone else's (Ali,
            # 2026-11-09: it came back as Elena Martinez's).
            _person_left_out(document, template)
        _greeting_kept(document)
        _thanks_kept(document, _asked(request))
        document.format = _format(fmt)
        fitted = ""
        asked_pages = rules.pages_asked(request.split("\n\n")[0])
        if asked_pages:
            # "a one page cv with a lot of content": everything given, on one page --
            # measured, tightened a step at a time, nothing left out (Ali, 2026-11-09).
            document.page_target = asked_pages
            if self._counter is not None:
                condense = self._condenser() if self._model is not None else None
                document, report = fit(document, asked_pages, self._counter, condense)
                fitted = " " + report.summary()
        path = _free(folder, document.name, document.format)
        record = store.Record(document)
        record.logged(request, [f"Made {document.name!r} from the {template.name} template"])
        reply = _made_reply(document)
        if own:
            reply = (
                f"Here is a {library.TITLES.get(document.doc_type, 'document')} with made-up "
                "content in every part; your own name and contact details are left for you -- "
                "answer the questions below, or type them."
            )
        elif _SAMPLE.search(_asked(request)):
            who = document.header.title or "a made-up person"
            reply = (
                f"Here is a sample {library.TITLES.get(document.doc_type, 'document')}, for a "
                f"made-up person ({who}): every part filled, so you can see how one looks. "
                "Change anything by asking."
            )
        return self._saved(path, record, reply + fitted)

    def chosen(self, template: Path | str, *, arabic: bool) -> DocState:
        """A template the person chose -- a library key, or a template made here -- as a
        fresh copy, in Arabic when the document is."""
        if isinstance(template, Path):
            record = store.load(template)
            if record is None:
                raise BuilderError(f"{template.name} is not a template I made.")
            state = record.state.model_copy(deep=True)
        else:
            state = library.load(template, arabic=arabic)
        if arabic and state.language != "ar":
            in_arabic(state)
        if state.language == "ar":
            _script_only(state)
        state.role = "template"
        return state

    def preview(self, template: Path | str, folder: Path, *, arabic: bool, name: str = "") -> Path:
        """A template as it is shown when picked: its layout, each blank labelled
        («[اسم الجهة]», "[organization]"), nothing written in it. Drawn into `folder`; not
        a document of the chat's (no state kept beside it)."""
        from offline_analyzer.builder.arabic import field_in_arabic

        state = self.chosen(template, arabic=arabic)

        def label(found: re.Match[str]) -> str:
            key = found.group(1).split(".")[-1]
            if state.language == "ar":
                said = field_in_arabic(key)
                return f"[{said}]" if re.search(r"[\u0600-\u06ff]", said) else "[…]"
            return f"[{key.replace('_', ' ')}]"

        def walk(value: Any) -> Any:
            if isinstance(value, str):
                return PLACEHOLDER.sub(label, value)
            if isinstance(value, list):
                return [walk(v) for v in value]
            if isinstance(value, dict):
                return {k: v if k == "hints" else walk(v) for k, v in value.items()}
            return value

        shown = DocState.model_validate(walk(state.model_dump(mode="python")))
        key = template.stem if isinstance(template, Path) else template
        folder.mkdir(parents=True, exist_ok=True)
        # Named as the person sees it -- «نموذج محضر اجتماع», not "meeting_notes.ar".
        shown_as = (
            (f"نموذج {name}" if state.language == "ar" else f"{name} template") if name else key
        )
        path = folder / f"{_file_name(shown_as)}.docx"
        render.write(shown, path)
        return path

    def writes_long(self, template: Path | str) -> bool:
        """A template whose document is mostly writing -- a proposal, a report, an
        article: written by the long writer in its sections and look, not filled."""
        kind = template if isinstance(template, str) else ""
        if isinstance(template, Path):
            record = store.load(template)
            kind = record.state.doc_type if record is not None else ""
        return kind in LONG_KINDS

    def long_document(
        self,
        request: str,
        folder: Path,
        fmt: str = "docx",
        style: Style = "styled",
        sources: Sequence[tuple[str, str]] = (),
        *,
        template: Path | str | None = None,
    ) -> Result:
        """A long document (long_doc): outlined, written section by section, put together
        with contents, numbered sections, tables with real charts, a header and page
        numbers, measured and deepened to the pages asked, reviewed -- and said as it is
        (Ali, 2026-11-09: "documents of more than 10 pages ... 80-90% pro")."""
        from offline_analyzer.builder import long_doc

        if self._model is None:
            raise BuilderError(
                "Writing a document needs the assistant's model, which is not available."
            )
        asked = _asked(request)
        arabic = bool(mostly_arabic([asked]) or _IN_ARABIC.search(asked))
        structure: list[str] = []
        if template is not None:
            # The chosen template's look and its sections, in its order (Ali, 2026-11-10).
            base = self.chosen(template, arabic=arabic)
            structure = [
                s.title.strip()
                for s in base.sections
                if s.title.strip() and s.kind != "signature" and not PLACEHOLDER.search(s.title)
            ]
            # The length said with the details («10 صفحات»), else the kind's usual length.
            told = " ".join(text for name, text in sources if name == "What they told me")
            pages = (
                long_doc.pages_wanted(request)
                or (long_doc.pages_wanted(told) if told else None)
                or TEMPLATE_PAGES.get(base.doc_type, 6)
            )
        else:
            pages = long_doc.pages_wanted(request) or (
                3 if long_doc.CHART_WORDS.search(asked) else 6
            )
            base = library.load("report")
            if arabic:
                in_arabic(base)
            if style == "plain" and not re.search(
                r"\bplain\b|بسيط|عادي|بدون\s+تنسيق", asked, re.IGNORECASE
            ):
                style = "styled"  # a long report is designed unless plain is asked for
            _styled(base, style, self._house)
        t = base.typography
        t.body_size = max(t.body_size, 11.0)
        t.line_height = max(t.line_height, 1.4)
        t.paragraph_spacing = max(t.paragraph_spacing, 8.0)
        t.section_spacing = max(t.section_spacing, 16.0)
        if arabic:
            t.align = "justify"
        notes = "\n\n".join(f"[{name}]\n{text}" for name, text in sources if text and text.strip())
        allowed = set(re.findall(r"[A-Za-z][A-Za-z'\-]{2,}", asked))
        try:
            written = long_doc.LongWriter(self._model, self._counter).write(
                base,
                request,
                arabic=arabic,
                pages=pages,
                sources=notes,
                allowed_latin=allowed,
                structure=structure,
            )
        except BadReply as exc:
            raise BuilderError(
                f"تعذّرت كتابة المستند ({exc})؛ جرّب مرة أخرى."
                if arabic
                else f"The document could not be written ({exc}); try again."
            ) from exc
        state = written.state
        state.format = _format(fmt)
        state.page_target = None
        path = _free(folder, state.name, state.format)
        record = store.Record(state)
        record.logged(
            request, [f"Written section by section ({written.words} words)", *written.done]
        )
        measured = f"{written.pages} " if written.pages is not None else ""
        if arabic:
            got = (
                counted_ar(written.pages, "صفحة", "صفحتان", "صفحات")
                if written.pages is not None
                else "صفحات"
            )
            reply = (
                f"كتبتُ «{state.name}»: {got} (المطلوب {pages})، "
                f"{counted_ar(written.words, 'كلمة', 'كلمتان', 'كلمات')}، "
                f"{counted_ar(written.tables, 'جدول', 'جدولان', 'جداول')} و"
                f"{counted_ar(written.charts, 'رسم بياني', 'رسمان بيانيان', 'رسوم بيانية')}، "
                "بفهرس وترويسة وأرقام صفحات."
            )
            if written.problems:
                reply += " لم يكتمل: " + "؛ ".join(written.problems) + "."
        else:
            reply = (
                f"Wrote \u201c{state.name}\u201d: {measured}pages ({pages} asked), "
                f"{written.words} words, {written.tables} tables and {written.charts} charts, "
                "with contents, a header and page numbers."
            )
            if written.problems:
                reply += " Not done: " + "; ".join(written.problems) + "."
        return self._saved(path, record, reply)

    def overview(
        self,
        documents: str,
        request: str,
        folder: Path,
        fmt: str = "docx",
        style: Style = "plain",
    ) -> Result:
        """The library's documents asked about, explained one section each -- kind and
        language, summary, key points -- built from what the app wrote when it read them,
        so nothing is drafted and nothing invented; the summaries put in the request's
        language by the model (Ali, 2026-11-09: "a Word document in Arabic explaining all
        my documents" came back as a template of [brackets]). `documents`: JSON rows of
        title, category, language, short, key_points (services.library_notes)."""
        rows = [r for r in json.loads(documents) if isinstance(r, dict) and r.get("title")]
        if not rows:
            raise BuilderError("There are no documents in the library to explain.")
        asked = _asked(request)
        arabic = bool(mostly_arabic([asked]) or _IN_ARABIC.search(asked))
        words = dict(_OVERVIEW_AR if arabic else _OVERVIEW_EN)
        # "a table of all my documents: name, type, language": that table, no
        # summaries to translate (2026-11-09: 17 pages and 10 minutes for it) -- named and
        # said as a table, not as the documents explained.
        table_only = bool(_TABLE_ONLY.search(asked)) and not _EXPLAINED.search(asked)
        if table_only:
            words.update(_TABLE_AR if arabic else _TABLE_EN)
        counts = Counter(str(r.get("category") or "Other") for r in rows)
        state = library.load("report")
        state.role, state.doc_type, state.fill, state.hints = "document", "report", None, {}
        state.name = state.header.title = words["name"]
        state.header.subtitle = (
            f"{_counted_ar(len(rows), 'مستند واحد', 'مستندان', 'مستندات', 'مستندًا')} في "
            f"{_counted_ar(len(counts), 'تصنيف واحد', 'تصنيفين', 'تصنيفات', 'تصنيفًا')}"
            if arabic
            else words["subtitle"].format(n=len(rows), k=len(counts))
        )
        state.header.details = []
        sections = [
            Section(
                id="about",
                title=words["about_title"],
                kind="text",
                paragraphs=[words["about"].format(n=len(rows))],
            ),
            Section(
                id="by_category",
                title=words["by_category"],
                kind="table",
                table=Table(
                    columns=[words["category"], words["count"]],
                    rows=[[_kind_said(c, arabic), str(n)] for c, n in counts.most_common()],
                ),
            ),
            Section(
                id="contents",
                title=words["contents"],
                kind="table",
                table=Table(
                    columns=["#", words["document"], words["category"], words["language"]],
                    rows=[
                        [
                            str(n),
                            str(r["title"]),
                            _kind_said(str(r.get("category") or "Other"), arabic),
                            _language_said(str(r.get("language") or ""), arabic),
                        ]
                        for n, r in enumerate(rows, 1)
                    ],
                ),
            ),
        ]
        unread: list[str] = []
        for n, row in enumerate([] if table_only else rows, 1):
            paragraphs = [
                f"**{words['category']}:** "
                f"{_kind_said(str(row.get('category') or 'Other'), arabic)} \u00b7 "
                f"**{words['language']}:** {_language_said(str(row.get('language') or ''), arabic)}"
            ]
            short = str(row.get("short") or "").strip()
            if short:
                paragraphs.append(short)
            else:
                paragraphs.append(words["no_summary"])
                unread.append(str(row["title"]))
            points = [str(p).strip() for p in row.get("key_points") or [] if str(p).strip()]
            if points:
                paragraphs.append(f"**{words['key_points']}:**")
                paragraphs.extend(points)
            sections.append(
                Section(
                    id=f"doc{n}", title=f"{n}. {row['title']}", kind="text", paragraphs=paragraphs
                )
            )
        state.sections = sections
        translated = self._in_language(state, "ar" if arabic else "en")
        for section in state.sections:
            if not section.id.startswith("doc"):
                continue
            label = f"**{words['key_points']}:**"
            if label in section.paragraphs:
                at = section.paragraphs.index(label)
                section.paragraphs[at + 1 :] = ["\u2022 " + p for p in section.paragraphs[at + 1 :]]
        if arabic:
            in_arabic(state)
        _styled(state, style, self._house)
        state.format = _format(fmt)
        path = _free(folder, state.name, state.format)
        record = store.Record(state)
        record.logged(request, [f"Made from the summaries of {len(rows)} documents"])
        if table_only:
            many = _counted_ar(len(rows), "مستند واحد", "مستندان", "مستندات", "مستندًا")
            reply = (
                f"هذا {state.name}: {many}، لكلّ منها اسمه وتصنيفه ولغته، كما سجّلها البرنامج."
                if arabic
                else f"Here is the {state.name}: {len(rows)} documents, each with its name, "
                "category and language, as the app recorded them."
            )
        elif arabic:
            reply = (
                f"هذا {state.name}: {len(rows)} مستندًا، لكل منها تصنيفه ولغته وملخصه وأهم "
                "نقاطه، من الملخصات التي كتبها البرنامج عند قراءتها -- لا شيء مختلق."
            )
            if unread:
                reply += " لم يُلخَّص بعد: " + "، ".join(unread) + "."
        else:
            reply = (
                f"Here is {state.name}: {len(rows)} documents, each with its category, "
                "language, summary and key points, from the summaries the app wrote when it "
                "read them -- nothing made up."
            )
            if unread:
                reply += " Not summarised yet: " + ", ".join(unread) + "."
        if translated is False:
            reply += (
                " (لم تُترجم الملخصات: النموذج غير متاح.)"
                if arabic
                else " (The summaries were not translated: no model.)"
            )
        return self._saved(path, record, reply)

    def _in_language(self, state: DocState, language: str) -> bool:
        """The summaries and key points of an overview put in `language` (the headings,
        names and tables stay as they are). False when there is no model to do it."""
        places = [
            (s, i)
            for s, section in enumerate(state.sections)
            if section.id.startswith("doc")
            for i, text in enumerate(section.paragraphs)
            if i > 0 and not text.startswith("**") and _not_in(text, language)
        ]
        if not places:
            return True
        if self._model is None:
            return False
        holder = state.model_copy(deep=True)
        holder.name = ""
        holder.header.title, holder.header.subtitle, holder.header.details = "", "", []
        holder.sections = [
            Section(
                id="pieces",
                kind="text",
                paragraphs=[state.sections[s].paragraphs[i] for s, i in places],
            )
        ]
        done, _ = self._model.translate(holder, language)
        for (s, i), text in zip(places, done.sections[0].paragraphs, strict=False):
            state.sections[s].paragraphs[i] = text
        return True

    def _drafted(
        self,
        request: str,
        folder: Path,
        fmt: str,
        style: Style,
        sources: Sequence[tuple[str, str]],
        arabic: bool,
        *,
        invented: bool = False,
    ) -> Result:
        """A proposal, a report, a letter about something: written whole by the model,
        tailored to the request (Ali, 2026-11-06: "i need such level of experience");
        what it was not told -- who, when, where, how much -- left in [brackets]."""
        assert self._model is not None
        notes = "\n\n".join(f"{name}:\n{text.strip()}" for name, text in sources if text.strip())
        brief = request if not notes else f"{request}\n\nNotes to use:\n{notes[:SOURCE_BUDGET]}"
        try:
            document = self._model.draft(brief, arabic=arabic)
        except BadReply as exc:
            raise BuilderError(
                f"The model's document could not be used ({exc}); try again."
            ) from exc
        if arabic:
            in_arabic(document)
        given = request + "\n" + notes
        if invented:
            pass  # a made-up example: its figures are the point, none taken out
        elif ARTICLE.search(request):
            # An article's facts are general knowledge, kept; what it must not have is
            # an empty byline or a list of sources to fill (Ali, 2026-11-06 evaluation).
            _no_empty_extras(document)
        else:
            _no_invented_numbers(document, given)
        _script_only(document)
        _styled(document, style, self._house)
        document.format = _format(fmt)
        document.doc_type = library.pick(request) or document.doc_type
        document.name = (document.header.title or document.name or "Document")[:80]
        path = _free(folder, document.name, document.format)
        record = store.Record(document)
        record.logged(request, [f"Drafted {document.name!r}"])
        return self._saved(path, record, _drafted_reply(document))

    def fill(
        self,
        template: Path | str,
        sources: Sequence[tuple[str, str]],
        folder: Path,
        fmt: str | None = None,
    ) -> Result:
        """A new document from a template (a built file, or a library key) filled from
        `sources`; the template is not changed."""
        if self._model is None:
            raise BuilderError(
                "Filling a template needs the assistant's model, which is not available."
            )
        if isinstance(template, Path):
            record = store.load(template)
            if record is None:
                raise BuilderError(f"{template.name} is not a template I made.")
            base = record.state
        else:
            # Details in Arabic: the Arabic template, not the English one converted
            # (an English «References» heading was left in, 2026-11-10).
            arabic = mostly_arabic([text for _, text in sources])
            base = library.load(template, arabic=arabic)
        if base.role != "template" and not base.placeholders():
            raise BuilderError(
                "That document has no fields left to fill. Ask me to change it instead."
            )
        base = base.model_copy(deep=True)
        base.role = "template"
        document = self._filled(base, list(sources))
        document.format = _format(fmt or base.format)
        document.id = DocState().id
        path = _free(folder, document.name, document.format)
        record = store.Record(document)
        record.logged("fill", [f"Filled from {', '.join(n for n, _ in sources) or 'the request'}"])
        return self._saved(path, record, _made_reply(document))

    def _section_drafted(
        self, state: DocState, request: str, reading: rules.Reading
    ) -> tuple[DocState, list[str]] | None:
        """ "add religions", "add a section about the economy", or an answer from the chat
        to put in -- in a document the model wrote: the section drafted by the model as the
        rest was, cleaned like the rest (Ali, 2026-11-09: it asked "What information about
        religions should be added?", and the answer put in by hand came with Chinese in it
        and Markdown in one paragraph)."""
        if self._model is None or state.role != "document" or state.doc_type in FILLED_KINDS:
            return None
        source = ""
        if request.startswith(ADD_AS_SECTION):
            head, _, source = request[len(ADD_AS_SECTION) :].partition("\n")
            topic = head.strip(" :()") or "the text below"
        else:
            if reading.ops or reading.special or reading.missing:
                return None  # read as something else, or about a part that is not there
            found = _ADD_TOPIC.match(request.strip())
            if found is None:
                return None
            # The Arabic is caught as topic_ar (2026-11-09: «ضيف قسم عن ...» failed on None).
            topic = (found.group("topic") or found.group("topic_ar") or "").strip(" .:")
            if not topic:
                return None
        arabic = state.language == "ar"
        try:
            raw = self._model.draft_section(
                state, f"add a section about {topic}", source, arabic=arabic
            )
            section = Section.model_validate({**raw, "id": ""})
        except (BadReply, ValueError) as exc:
            logger.info("The section could not be drafted: %s", exc)
            return None
        new = state.model_copy(deep=True)
        section.id = _free_id(new, slug(section.title) or "section")
        _plain_markdown(section)
        if section.is_empty():
            return None
        conclusion = next(
            (
                n
                for n, s in enumerate(new.sections)
                if re.search(r"conclusion|خاتمة|الخلاصة", s.title, re.I)
            ),
            None,
        )
        at = conclusion if conclusion is not None else len(new.sections)
        parts = [section]
        if section.table is not None and section.table.rows and section.kind != "table":
            # Text with a table of figures: the text, then its table -- a list section draws
            # no table.
            figures = Section(
                id=_free_id(new, section.id + "-table"),
                title=section.title,
                kind="table",
                table=section.table,
                hide_title=True,
            )
            section.table = None
            parts = [section, figures] if not section.is_empty() else [figures]
        same = next((x for x in new.sections if x.title.strip() == section.title.strip()), None)
        if same is not None and same.kind == section.kind and section.kind in ("text", "list"):
            # Asked again ("add religions", then the chat's answer added): one section.
            same.paragraphs += section.paragraphs
            same.items += section.items
            parts = parts[1:]
            at = new.sections.index(same) + 1
        for offset, part in enumerate(parts):
            new.sections.insert(at + offset, part)
        _script_only(new)
        return new, [f"Added the section {section.title!r}"]

    def _table_for_section(
        self, record: store.Record, request: str
    ) -> tuple[DocState, list[str]] | None:
        """ "make graphs and table for it" after a section was added ("it": that section),
        "a table of the religions section": a table of the figures it gives (only those,
        each checked against its words), under it, and the charts asked for, of that table
        (Ali, 2026-11-09: "Nothing changed", the charts tried on the other tables)."""
        found = _TABLE_FOR.search(request)
        if found is None or self._model is None:
            return None
        state = record.state
        named = (found.group("name") or "").strip()
        section = state.section(named) if named else _last_added(record)
        if section is None or section.kind == "table":
            return None
        index = state.sections.index(section)
        following = state.sections[index + 1] if index + 1 < len(state.sections) else None
        new = state.model_copy(deep=True)
        done: list[str] = []
        if following is not None and following.kind == "table" and following.title == section.title:
            table_section = new.sections[index + 1]  # its table is there: the charts only
        else:
            try:
                raw = self._model.tabulate(section, arabic=state.language == "ar")
            except BadReply as exc:
                logger.info("No table of the section's figures: %s", exc)
                return None
            said = " ".join([*section.paragraphs, *section.items])
            numbers = set(re.findall(r"\d+(?:[.,]\d+)?", said))
            rows = [
                [str(c).strip() for c in row]
                for row in raw.get("rows") or []
                if isinstance(row, list)
                and row
                # A figure the section does not give is no row of its table.
                and all(
                    n in numbers for c in row[1:] for n in re.findall(r"\d+(?:[.,]\d+)?", str(c))
                )
                and any(re.search(r"\d", str(c)) for c in row[1:])
            ]
            columns = [str(c).strip() for c in raw.get("columns") or [] if str(c).strip()]
            if len(rows) < 2 or len(columns) < 2:
                return None
            table_section = Section.model_validate(
                {
                    "id": _free_id(new, (section.id or "section") + "-table"),
                    "title": section.title,
                    "kind": "table",
                    "hide_title": True,
                    "table": {"columns": columns, "rows": rows},
                }
            )
            new.sections.insert(index + 1, table_section)
            done.append(f"A table of the figures in {section.title!r} ({len(rows)} rows)")
        if rules._CHART_WORD.search(request):
            from offline_analyzer.builder.ops import chart_column
            from offline_analyzer.builder.state import TableChart

            kinds = [o.kind for o in rules.chart_ops(request) if o.op == "add_chart"] or [
                "bar",
                "pie",
            ]
            from offline_analyzer.builder.ops import shares_overflow

            for kind in kinds:
                column = chart_column(table_section, kind or "bar")
                if kind in ("pie", "doughnut") and column is not None:
                    total = shares_overflow(table_section, column)
                    if total:
                        done.append(f"no pie chart: its shares add up to {total:g}%, not one whole")
                        continue
                if column is not None and not any(c.type == kind for c in table_section.charts):
                    table_section.charts.append(
                        TableChart.model_validate(
                            {"type": kind, "title": section.title, "column": column}
                        )
                    )
                    done.append(f"a {kind} chart of it")
        if not done:
            return None
        return new, done

    def fill_missing(
        self,
        path: Path,
        sources: Sequence[tuple[str, str]],
        *,
        said: str = "Filled from the files sent",
    ) -> Result:
        """The fields a document still has empty, filled from `sources` (a CV attached to
        the chat), the rest left as it is."""
        record = self._record(path)
        state = record.state
        if self._model is None or not state.placeholders():
            return Result(path, state, "Nothing to fill.", changed=False)
        template = state.model_copy(deep=True)
        try:
            document = self._filled(template, list(sources))
        except BuilderError as exc:
            return Result(path, state, str(exc), changed=False)
        document.role = "document"
        filled_now = [n for n in state.placeholders() if n not in document.placeholders()]
        if not filled_now:
            return Result(
                path, state, "The files sent have none of what is still empty.", changed=False
            )
        return self._replaced(
            path, record, said.casefold(), document,
            [f"{said}: {', '.join(_said_field(n) for n in filled_now)}"],
        )  # fmt: skip

    def _filled(self, template: DocState, sources: list[tuple[str, str]]) -> DocState:
        assert self._model is not None
        fields = fields_of(template)
        text = "\n\n".join(
            f"### {name}\n{body.strip()}" for name, body in sources if body and body.strip()
        )
        if not text.strip():
            raise BuilderError(
                "Give me the details to fill it with: type them, or attach a document."
            )
        values: dict[str, Any] = {}
        for part in _parts(text, SOURCE_BUDGET):
            try:
                found = self._model.extract(template, fields, part)
            except BadReply as exc:
                logger.info("Extraction failed on a part: %s", exc)
                continue
            _merge(values, found)
        result = checked(values, fields, Sources(text))
        result.values = tidy.values(result.values)
        if result.dropped:
            logger.info("Values not in the sources, dropped: %s", result.dropped)
        document = filled(template, result.values, template_name=template.name)
        _read_well(document)
        given = [str(v) for v in result.values.values() if isinstance(v, str)]
        if document.language != "ar" and mostly_arabic(given):
            in_arabic(document)  # the person's details are in Arabic: so is the document
        return document

    # --- changing -------------------------------------------------------------------------

    def edit(self, path: Path, request: str) -> Result:
        """`path` changed as `request` asks, in place."""
        if request.startswith(MANY_CHANGES):
            # What was said in turn in the chat, made now, one after another.
            parts = [p.strip() for p in request[len(MANY_CHANGES) :].split("\n---\n")]
            results = [self.edit(path, part) for part in parts if part]
            if not results:
                return self.edit(path, request[len(MANY_CHANGES) :])
            last = results[-1]
            last.changed = any(r.changed for r in results)
            last.done = [d for r in results for d in r.done]
            last.failed = [f for r in results for f in r.failed]
            last.reply = " ".join(dict.fromkeys(r.reply for r in results if r.reply))
            last.question = "" if last.changed else last.question
            return last
        record = self._record(path)
        reading = rules.read(request, record.state)
        if reading.special == "undo":
            return self.undo(path, reading.steps)
        if reading.special == "redo":
            return self.redo(path)
        if reading.special == "changes":
            return Result(path, record.state, self.changes(path), changed=False)
        if reading.special == "rewrite":
            return self._rewrite(path, record, request)
        pasted = _pasted_letter(record.state, request)
        if pasted is not None:
            # A whole letter pasted in ("put this response into it ..."): it is the
            # letter now, mapped onto its parts in code -- the sender at the top, the
            # recipient, the body, the name under the sign-off (Ali, 2026-11-09).
            return self._replaced(path, record, request, pasted)
        whole = header_words.missing_domain(request, record.state)
        if whole is not None:
            return Result(path, record.state, whole, changed=False)
        details = _details_given(record.state, request)
        if details:
            return self._replaced(path, record, request, details[0], details[1])
        if _TIDY_ASKED.search(request) and not _A_NEW_VALUE.search(request):
            tidied = _tidied(record.state)
            if tidied[1]:
                return self._replaced(path, record, request, tidied[0], tidied[1])
            return Result(
                path, record.state, "Names, titles and places are already tidy.", changed=False
            )
        if _FILL_SAMPLE.search(request) and record.state.placeholders() and self._model is not None:
            # "fill random content": the empty parts written for the person it is about, made
            # up, around what is there (2026-11-09: it asked what kind of content first).
            state = record.state
            known = "; ".join(
                t
                for t in [state.header.title, state.header.subtitle, *state.header.details]
                if t and "{{" not in t
            )
            try:
                notes = self._model.sample_notes(
                    f"{library.TITLES.get(state.doc_type, 'document')} filled with made-up content",
                    arabic=state.language == "ar",
                    about=known,
                )
            except BadReply as exc:
                return Result(
                    path, state, f"The content could not be written ({exc}).", changed=False
                )
            filled_in = self.fill_missing(
                path,
                [("Their details", known), ("Sample notes (made up)", notes)],
                said="Filled with made-up content",
            )
            if filled_in.changed:
                filled_in.reply = (
                    "Done: the empty parts filled with made-up content, around your details."
                )
            return filled_in
        role = _FOR_A_ROLE.search(request) or _ROLE_CHANGED.search(request)
        if (
            role
            and not _NOT_A_ROLE.search(role.group("role"))
            and record.state.doc_type in ("cv", "cv_two_column")
            and self._model is not None
        ):
            return self._retargeted(path, record, request, role.group("role"))
        tabled = self._table_for_section(record, request)
        if tabled is not None:
            if tabled[0].model_dump() == record.state.model_dump():
                said = "; ".join(tabled[1])
                return Result(
                    path, record.state, f"It is already like that: {said}.", changed=False
                )
            return self._replaced(path, record, request, tabled[0], tabled[1])
        drafted = self._section_drafted(record.state, request, reading)
        if drafted is not None:
            return self._replaced(path, record, request, drafted[0], drafted[1])
        if reading.missing and not reading.ops and not reading.unknown:
            # "a page break after the appendix" with no Appendix: said, nothing done.
            titles = [s.title for s in record.state.sections if s.title]
            arabic = record.state.language == "ar"
            listed = ("، " if arabic else ", ").join(titles[:12])
            reply = (
                f"لا يوجد قسم باسم «{reading.missing[0]}». الأقسام: {listed}."
                if arabic
                else f"There is no “{reading.missing[0]}” section. Its sections: {listed}."
            )
            return Result(path, record.state, reply, [], [], reply, changed=False)
        outcome = self._changed(record.state, request, reading=reading, log=record.log)
        if not outcome.done:
            reply = outcome.question or _nothing_reply(outcome.failed, self._model is not None)
            return Result(
                path, record.state, reply, [], outcome.failed, outcome.question, changed=False
            )
        before = record.state
        if outcome.state.model_dump(exclude={"page_target"}) == before.model_dump(
            exclude={"page_target"}
        ):
            # "make it one page" when it is one page, "use Calibri" when it is: said, and
            # nothing logged or kept for undo.
            said = "; ".join(line.rstrip(". ") for line in outcome.done)
            return Result(
                path,
                before,
                f"It is already like that: {said}." if said else "Nothing to change.",
                [],
                outcome.failed,
                changed=False,
                fit=outcome.fit,
            )
        lost = lost_content(before, outcome.state, outcome.ops)
        if lost:
            return Result(
                path,
                before,
                "I did not make that change: it would have removed "
                + "; ".join(lost[:3])
                + ", which you did not ask to remove. Say exactly what to cut.",
                [],
                lost,
                changed=False,
            )
        record.push(before)
        record.state = outcome.state
        record.logged(request, outcome.done)
        result = self._saved(path, record, "")
        result.done, result.failed, result.fit = outcome.done, outcome.failed, outcome.fit
        result.reply = _edit_reply(result, record.state)
        return result

    def _replaced(
        self,
        path: Path,
        record: store.Record,
        request: str,
        state: DocState,
        done: list[str] | None = None,
    ) -> Result:
        before = record.state
        record.push(before)
        record.state = state
        lines = done or ["Your text put in, part by part"]
        record.logged(request, lines)
        result = self._saved(path, record, "")
        result.done = lines
        left = [p for p in state.placeholders()] if state.role == "document" else []
        result.reply = (
            "Done: "
            + "; ".join(lines)
            + "."
            + (f" Still empty: {', '.join(_said_field(n) for n in left)}." if left else "")
        )
        return result

    @dataclass
    class _Outcome:
        state: DocState
        done: list[str]
        failed: list[str]
        ops: list[Op]
        question: str = ""
        fit: FitReport | None = None

    def _changed(
        self,
        state: DocState,
        request: str,
        *,
        reading: rules.Reading | None = None,
        log: Sequence[Any] = (),
    ) -> DocumentBuilder._Outcome:
        reading = reading or rules.read(request, state)
        ops = list(reading.ops)
        question = ""
        failed: list[str] = []
        if reading.unknown:
            if self._model is not None:
                asked = (
                    request
                    if not reading.ops
                    else "; ".join(reading.unknown)
                    # The whole message with it, for what "it" / «ـه» points to once the
                    # message is cut at «و» (the other parts are already done).
                    + f"\n(Said as part of: “{request.strip()}” -- the rest is done already.)"
                )
                recent = [f"{c.n}. {c.request}: {'; '.join(c.done)}" for c in log][-6:]
                try:
                    more, question, dropped = self._model.edit_ops(state, asked, recent)
                    more, unasked = _asked_only(more, request)
                    failed.extend(unasked)
                    ops.extend(_one_translation(more))
                    failed.extend(f"not understood: {d}" for d in dropped)
                except BadReply as exc:
                    failed.append(f"the model's answer could not be read ({exc})")
            else:
                failed.extend(f"I can't do this without the model: {u!r}" for u in reading.unknown)
        applied = apply_ops(state, ops)
        current, done = applied.state, list(applied.done)
        failed.extend(applied.failed)
        report: FitReport | None = None
        for meta in applied.meta:
            if meta.op == "fit_pages" and meta.pages:
                if self._counter is None:
                    failed.append("pages cannot be counted on this computer")
                    continue
                condense = self._condenser() if self._model is not None else None
                current, report = fit(current, meta.pages, self._counter, condense)
                done.append(report.summary())
            elif meta.op == "fill_page":
                if self._counter is None:
                    failed.append("pages cannot be counted on this computer")
                    continue
                current, line = fill_page(current, self._counter)
                done.append(line)
            elif meta.op == "condense" and self._model is not None:
                try:
                    current, lines = self._model.condense(
                        current, current.page_target or 1, only=meta.section
                    )
                except BadReply as exc:
                    failed.append(f"shortening failed ({exc})")
                    continue
                done.append(
                    f"Shortened {len(lines)} part(s), every fact kept"
                    if lines
                    else "Nothing could be shortened without losing a fact"
                )
            elif meta.op == "translate":
                if self._model is None:
                    failed.append("translating needs the assistant's model")
                    continue
                language = "ar" if (meta.instruction or "ar") == "ar" else "en"
                try:
                    current, count = self._model.translate(current, language)
                except BadReply as exc:
                    failed.append(f"translating failed ({exc})")
                    continue
                _in_language(current, language)
                done.append(
                    f"Translated into {'Arabic' if language == 'ar' else 'English'} "
                    f"({count} part{'s' if count != 1 else ''})"
                )
            elif meta.op == "rewrite_section":
                if self._model is None:
                    failed.append("rewording needs the assistant's model")
                    continue
                try:
                    current, lines = self._model.rewrite_section(
                        current, meta.section or "", meta.instruction or request
                    )
                except BadReply as exc:
                    failed.append(f"rewording failed ({exc})")
                    continue
                section = current.section(meta.section or "")
                name = section.title if section is not None else meta.section
                if lines:
                    done.append(
                        f"{name} reworded ({len(lines)} part{'s' if len(lines) != 1 else ''})"
                    )
                else:
                    failed.append(
                        f"{name}: the new wording added facts you did not give, so I kept it"
                        if self._model.last_problem == "facts"
                        else f"{name}: no shorter wording kept every fact, so I kept it"
                        if self._model.last_problem == "longer"
                        else f"{name}: the model gave no new wording"
                    )
            elif meta.op == "undo":
                failed.append('say "undo" on its own to undo')
        return DocumentBuilder._Outcome(current, done, failed, ops, question, report)

    def _condenser(self) -> Callable[[DocState, int], tuple[DocState, list[str]]]:
        model = self._model
        assert model is not None

        def condense(state: DocState, target: int) -> tuple[DocState, list[str]]:
            try:
                return model.condense(state, target)
            except BadReply:
                return state, []

        return condense

    def _retargeted(self, path: Path, record: store.Record, request: str, role: str) -> Result:
        """A CV made for another job (Ali, 2026-11-09: "change the content to a software
        engineer's content" swapped "Data Analyst" for "Software Engineer" word by word and
        left "healthcare" and "technology and technology"). A made-up sample: written again
        for that job, made up as before, the person's name and details kept. A real CV: its
        facts kept, the headline and summary written for that job."""
        assert self._model is not None
        state = record.state
        role = tidy.title(role.strip())
        made_up = any(
            _SAMPLE.search(_asked(change.request)) or _FILL_SAMPLE.search(change.request)
            for change in record.log
        )
        if not made_up:
            return self._rewrite(
                path,
                record,
                f"{request}\n\nWrite the headline and the summary for a {role} role. Keep every "
                "fact (jobs, dates, schools, figures) as it is; invent nothing.",
            )
        header = state.header
        known = "; ".join(t for t in [header.title, *header.details] if t.strip() and "{{" not in t)
        try:
            notes = self._model.sample_notes(
                f"a CV for a {role}, filled with made-up content",
                arabic=state.language == "ar",
                about=f"{known}; job title: {role}" if known else f"job title: {role}",
            )
        except BadReply as exc:
            return Result(path, state, f"It could not be rewritten ({exc}).", changed=False)
        template = _source_of(state)
        new = self._filled(template, [("Their details", known), ("Sample notes (made up)", notes)])
        # The person as they are: their name and details, a line they left out kept out.
        new.header.title, new.header.details = header.title, list(header.details)
        new.typography, new.layout, new.id, new.format, new.name = (
            state.typography,
            state.layout,
            state.id,
            state.format,
            state.name,
        )
        new.page_target, new.formats = state.page_target, state.formats
        record.push(state)
        record.state = new
        record.logged(request, [f"Written again for a {role}"])
        return self._saved(
            path,
            record,
            f"Written again for a {role}: summary, jobs, projects and skills (made up, as "
            'before); your name and contact details kept. Say "undo" to go back.',
        )

    def _rewrite(self, path: Path, record: store.Record, request: str) -> Result:
        """Asked outright to rewrite the whole document: written again by the model from
        the same template and facts."""
        if self._model is None:
            raise BuilderError("Rewriting needs the assistant's model, which is not available.")
        state = record.state
        if state.source_template:
            template = _source_of(state)
            source = render.plain_text(render.drawn(state))
            new = self._filled(template, [("The document now", source), ("Request", request)])
            new.typography, new.layout, new.id, new.format = (
                state.typography,
                state.layout,
                state.id,
                state.format,
            )
        else:
            outcome = self._changed(state, "condense", log=record.log)
            new = outcome.state
        record.push(state)
        record.state = new
        record.logged(request, ["Rewritten from the same facts"])
        return self._saved(
            path,
            record,
            'Rewritten from the same facts, in the same layout. Say "undo" to go back.',
        )

    def restyle(self, path: Path, style: Style = "house") -> Result:
        """The document in the house style (or "styled" / "plain"), in place."""
        record = self._record(path)
        before = record.state
        after = before.model_copy(deep=True)
        if style == "plain":
            after.typography.accent = None
        else:
            _styled(after, style, self._house)
        if after.typography == before.typography:
            return Result(path, before, "It already has that look.", changed=False)
        record.push(before)
        record.state = after
        what = {"house": "Your house style put on", "styled": "Styled", "plain": "Plain"}.get(
            style, style
        )
        record.logged(f"in {style} style", [what])
        return self._saved(path, record, f'{what}. Say "undo" to go back.')

    def undo(self, path: Path, steps: int = 1) -> Result:
        record = self._record(path)
        if not record.history:
            return Result(path, record.state, "There is nothing to undo.", changed=False)
        undone = []
        for _ in range(min(steps, len(record.history))):
            record.redo.append(record.state)
            record.state = record.history.pop()
            last = next((c for c in reversed(record.log) if not c.request.startswith("undo")), None)
            undone.append(last.request if last else "the last change")
        record.logged(f"undo {len(undone)}", [f"Undid: {u}" for u in undone])
        return self._saved(path, record, "Undone: " + "; ".join(f"“{u}”" for u in undone) + ".")

    def redo(self, path: Path) -> Result:
        record = self._record(path)
        if not record.redo:
            return Result(path, record.state, "There is nothing to redo.", changed=False)
        record.history.append(record.state)
        record.state = record.redo.pop()
        record.logged("redo", ["Redid the last undone change"])
        return self._saved(path, record, "Redone.")

    def changes(self, path: Path, last: int = 8) -> str:
        record = self._record(path)
        made = [c for c in record.log if c.done]
        arabic = record.state.language == "ar"
        if len(made) <= 1:
            return (
                "لم يتغيّر شيء منذ إنشائه."
                if arabic
                else "Nothing has been changed since it was made."
            )
        if arabic:
            # Each change by the person's own words: the notes are technical English
            # ("Accent colour none -> #1F3864"; the night run, 2026-11-09).
            said = [f"{n}. «{c.request.strip()}»" for n, c in enumerate(made[1:][-last:], 1)]
            return "التغييرات حتى الآن، الأحدث في الآخر:\n" + "\n".join(said)
        lines = [f"{c.n}. “{c.request}”: {'; '.join(c.done)}" for c in made[1:][-last:]]
        return "The changes so far, newest last:\n" + "\n".join(lines)

    def convert(self, path: Path, fmt: str) -> Result:
        """The same document in another format -- still one file: `CV.docx` becomes
        `CV.pdf`, with the same id and history."""
        record = self._record(path)
        wanted = _format(fmt)
        if path.suffix.lower().lstrip(".") == wanted:
            return Result(path, record.state, f"It is already a .{wanted} file.", changed=False)
        new = path.with_suffix(f".{wanted}")
        if new.exists():
            new = _free(path.parent, path.stem, wanted)
        record.state.format = wanted
        record.logged(f"as {wanted}", [f"Format {path.suffix.lstrip('.')} -> {wanted}"])
        render.write(record.state, new, converter=self._converter)
        store.move(path, new)
        store.save(new, record)
        path.unlink(missing_ok=True)
        return Result(new, record.state, f"It is a .{wanted} file now (the same document).")

    def export(self, path: Path, fmt: str, folder: Path) -> Path:
        """A copy for the person to keep elsewhere (Download, Save as): the document
        itself is not changed and no second document is made."""
        record = self._record(path)
        wanted = _format(fmt)
        target = _free(folder, path.stem, wanted)
        render.write(record.state, target, converter=self._converter)
        return target

    def state(self, path: Path) -> DocState:
        return self._record(path).state

    # --- the file ---------------------------------------------------------------------------

    def _record(self, path: Path) -> store.Record:
        record = store.load(path)
        if record is None:
            raise BuilderError(f"{path.name} was not made here, so I cannot change it this way.")
        return record

    def _saved(self, path: Path, record: store.Record, reply: str) -> Result:
        """Drawn in place, kept, then read back to check the change landed."""
        render.write(record.state, path, converter=self._converter)
        store.save(path, record)
        problems = verify(path, record.state)
        if problems:
            logger.warning("Saved %s but: %s", path.name, problems)
        pages = None
        if self._counter is not None and path.suffix.lower() in (".docx", ".pdf"):
            try:
                pages = self._counter.pages(record.state)
            except (RuntimeError, OSError) as exc:
                logger.info("Pages not counted: %s", exc)
        return Result(path, record.state, reply, pages=pages, failed=problems)


# --- checks -------------------------------------------------------------------------------------


def verify(path: Path, state: DocState) -> list[str]:
    """What is wrong with the saved document: its state read back is not the one meant,
    or the file does not show the settings (a Word file's fonts and sizes)."""
    problems: list[str] = []
    kept = store.load(path)
    if kept is None or kept.state.model_dump() != state.model_dump():
        problems.append("the saved state is not the one meant")
    if not path.is_file() or path.stat().st_size == 0:
        return [*problems, "the file was not written"]
    if path.suffix.lower() == ".docx":
        from docx import Document

        document = Document(str(path))
        normal = document.styles["Normal"]
        if normal.font.name != state.typography.body_font:
            problems.append(f"body font is {normal.font.name}, not {state.typography.body_font}")
        size = normal.font.size.pt if normal.font.size is not None else None
        if size is None or abs(size - state.typography.body_size) > 0.01:
            problems.append(f"body size is {size}, not {state.typography.body_size}")
        section = document.sections[0]
        left = section.left_margin
        if left is None or abs(left.cm - state.layout.margin_left) > 0.02:
            problems.append("the left margin is not the one set")
    return problems


def _one_translation(ops: list[Op]) -> list[Op]:
    """The model translating with replacements -- three or more of them into another
    script -- is a translation of the whole document, done as one."""
    into_arabic = [
        o for o in ops if o.op == "replace_text" and re.search(r"[\u0600-\u06ff]", o.replace or "")
    ]
    into_english = [
        o
        for o in ops
        if o.op == "replace_text"
        and re.search(r"[\u0600-\u06ff]", o.find or "")
        and not re.search(r"[\u0600-\u06ff]", o.replace or "")
    ]
    for found, language in ((into_arabic, "ar"), (into_english, "en")):
        if len(found) >= 3:
            rest = [o for o in ops if o not in found]
            return [*rest, Op(op="translate", instruction=language)]
    return ops


def lost_content(before: DocState, after: DocState, ops: Sequence[Op]) -> list[str]:
    """Sections or entries gone that no operation asked to remove -- a model's change
    that drops what it was not asked to."""
    removing = {o.op for o in ops} & {
        "remove_section",
        "remove_entry",
        "remove_item",
        "set_text",
        "replace_text",
        "condense",
        "set_field",
        "update_entry",
        "translate",  # Arabic is shorter than the English it says
        "rewrite_section",
    }
    lost: list[str] = []
    kept_ids = {s.id for s in after.sections}
    kept_titles = {s.title.casefold() for s in after.sections}
    if "remove_section" not in removing:
        for section in before.sections:
            if section.id not in kept_ids and section.title.casefold() not in kept_titles:
                lost.append(f"the {section.title or section.id} section")
    if not removing:
        words_before = sum(len(t) for t in before.texts())
        words_after = sum(len(t) for t in after.texts())
        if words_before and words_after < words_before * 0.7:
            lost.append("about a third of the text")
    return lost


# --- helpers ---------------------------------------------------------------------------------


def _format(fmt: str | None) -> OutputFormat:
    wanted = (fmt or "docx").lower().lstrip(".")
    wanted = {"word": "docx", "doc": "docx", "markdown": "md", "text": "txt", "htm": "html"}.get(
        wanted, wanted
    )
    if wanted not in _FORMATS:
        raise BuilderError(f"I can make Word, PDF, Markdown, HTML or text files, not .{wanted}.")
    return wanted  # type: ignore[return-value]


def _file_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")
    return cleaned[:80] or "Document"


def _free(folder: Path, name: str, fmt: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    base = _file_name(name)
    path = folder / f"{base}.{fmt}"
    n = 2
    while path.exists() or store.is_built(path):
        path = folder / f"{base} ({n}).{fmt}"
        n += 1
    return path


def _styled(
    state: DocState, style: Style, house: Callable[[], dict[str, Any] | None] | None
) -> None:
    """Plain is the default: black, no colour. Styled adds one quiet accent colour and
    lines under the headings; the house style puts on the person's fonts, colour, page
    size and margins."""
    t = state.typography
    if style == "styled":
        t.accent = t.accent or "#1F3864"
        t.dividers = True
    elif style == "house" and house is not None:
        given = house() or {}
        for key, value in given.items():
            if key in type(t).model_fields and value is not None:
                setattr(t, key, value)
            elif key in type(state.layout).model_fields and value is not None:
                setattr(state.layout, key, value)


def house_typography(style: Any) -> dict[str, Any]:
    """The house style (Settings) as the builder's settings."""
    margins = {"normal": 2.54, "narrow": 1.27, "wide": 3.0}.get(str(getattr(style, "margins", "")))
    found: dict[str, Any] = {
        "body_font": style.font,
        "heading_font": style.heading_font or None,
        "body_size": float(style.font_size),
        "accent": style.heading_color if str(style.heading_color).upper() != "#000000" else None,
        "page_size": style.page_size,
    }
    if margins is not None:
        found.update(
            margin_top=margins, margin_bottom=margins, margin_left=margins, margin_right=margins
        )
    return found


#: "in Arabic", "بالعربي": the template asked for in Arabic, whatever the request's language.
#: Arabic as the document's language: "in Arabic", "an Arabic proposal", "the Arabic
#: version" -- not a language someone speaks ("Languages: Arabic, English, French" made
#: an English CV Arabic, 2026-11-09).
_IN_ARABIC = re.compile(
    r"\b(?:in|into|to)\s+arabic\b|^\s*(?:an?\s+)?arabic\s+(?!speakers?\b|language\b)\w+"
    r"|\b(?:an?|the|my|its)\s+arabic\s+(?!speakers?\b|language\b|and\b|or\b)\w+"
    r"|\barabic\s+(?:cv|resume|version|document|doc|report|proposal|letter|invoice|memo"
    r"|certificate|copy|translation|one)\b"
    r"|بالعربي|بالعربية|باللغة العربية|(?<!\w)عربي(?:ة)?(?!\w)",
    re.I,
)
_QUESTION = re.compile(
    r"^(?:what|what's|who|when|where|why|how|which|is|are|was|were|does|did|do you|can you "
    r"(?:explain|tell)|could you (?:explain|tell)|should|would)\b",
    re.IGNORECASE,
)
#: "I also worked at ...", "my phone is ...": facts about the person, for their document.
_STATEMENT = re.compile(
    r"^(?:also,?\s+)?(?:i|i'm|i've|i am|i have|my|our|we|she|he|her|his)\b"
    r"|\bmy\s+\w+\s+(?:is|are)\b",
    re.IGNORECASE,
)
_EDIT_VERB = re.compile(
    r"^(?:please\s+)?(?:add|remove|delete|drop|change|replace|rename|move|put|make|set|use|"
    r"rewrite|reword|shorten|fix|correct|update|insert|swap|switch|turn|fit|keep|fill)\b",
    re.IGNORECASE,
)
_FILLS = re.compile(
    r"\bfill\b|\bcomplete\b|\bpopulate\b|\bmy (?:name|details|info)\b|\bhere (?:are|is) "
    r"(?:my|the)\b|\buse (?:it|this|the template) (?:for|with)\b|املأ|عبئ",
    re.IGNORECASE,
)
_WISH_WORDS = re.compile(
    r"\b(?:create|make|build|design|generate|give me|i need|i want|prepare|draft|write|a|an|the"
    r"|me|my|for me|please|"
    r"template|templates|blank|form|cv|resume|curriculum vitae|cover letter|letter|invoice|report"
    r"|memo|minutes|"
    r"meeting notes|proposal|project proposal|certificate|internship report|document|word|docx|pdf"
    r"|file|simple|clean|"
    r"modern|plain|unstyled|professional|nice|good|one|of|to|fill|ready|that|i can|can|use"
    r"|with placeholders)\b",
    re.IGNORECASE,
)


#: Wishes about the look, not a section to add: "with narrow margins".
_LOOK_WISH = re.compile(
    r"\b(?:lines?|dividers?|colou?rs?|columns?|bullets?|dashes|margins?|fonts?|spacing|size|"
    r"landscape|portrait|a4|letter size|pt|points?|bold|italic|centered|compact|serif|"
    r"arial|calibri|georgia|times new roman|garamond|verdana|cambria|navy|blue|black)\b",
    re.IGNORECASE,
)


def _extra_wishes(request: str) -> list[str]:
    """What a request asks of the template beyond its kind, one wish each: "a cv
    template with a publications section in Georgia font" -> ["add publications
    section", "Georgia font"]; none when it asks nothing more."""
    text = re.sub(
        r"\b(?:us\s+)?letter[- ]sized?(?:\s+paper)?\b|\bletter paper\b|\bus letter\b",
        " LETTERSIZE ",
        request,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\btimes new roman\b", " TIMESNEWROMAN ", text, flags=re.IGNORECASE)
    rest = _WISH_WORDS.sub(" ", text)
    rest = rest.replace("LETTERSIZE", "letter size").replace("TIMESNEWROMAN", "Times New Roman")
    rest = re.sub(r"[^\w\s:,'#.-]", " ", rest)
    rest = re.sub(r"\s+", " ", rest).strip(" ,.-")
    if len(rest) < 4:
        return []
    wishes: list[str] = []
    for part in re.split(
        r"\s*(?:,|;|\band\b|(?=\bwith(?:out)?\b)|(?=\bin\b)|(?=\busing\b)|(?=\bon\b))\s*", rest
    ):
        part = part.strip(" ,.-")
        if len(part) < 3:
            continue
        look = _LOOK_WISH.search(part) is not None
        if re.match(r"(?:with|having|including|plus)\b", part, re.IGNORECASE):
            part = re.sub(r"^\w+\s+(?:a |an )?", "" if look else "add ", part, flags=re.IGNORECASE)
        part = re.sub(r"^without\s+(?:a |an |the )?", "remove ", part, flags=re.IGNORECASE)
        part = re.sub(r"^(?:in|using|on)\s+(?:a |an )?", "", part, flags=re.IGNORECASE)
        if (
            not look
            and not re.match(r"(?:add|remove)\b", part, re.IGNORECASE)
            and re.fullmatch(r"(?:a |an )?[\w' -]+ section", part, re.IGNORECASE)
        ):
            part = f"add {part}"  # "... and a references section"
        if re.match(r"add\s+(?!.*\bsection\b)(.+)$", part, re.IGNORECASE) and not look:
            part = f"{part} section"
        if look or re.search(r"\b(?:add|remove|section|sidebar)\b", part, re.IGNORECASE):
            wishes.append(part)
    return wishes


#: Words that say only "a template of this kind", its look or its language: "a short
#: cv template in arabic", "قالب سيرة ذاتية مختصرة بالعربي".
_JUST_THE_KIND = re.compile(
    r"\b(?:a|an|the|new|blank|empty|simple|short|basic|standard|modern|classic|clean|nice|"
    r"good|professional|formal|official|one[- ]page|template|form|in|arabic|english|please|"
    r"me|us|for|make|create|give|design|write|generate|prepare|draft|i|need|want|would|like|"
    r"can|could|you|my|own|with|of|to|and)\b"
    r"|(?<!\w)(?:قالب|قالبا|نموذج|نموذجا|استمار[ةه]|بسيط[ةه]?|مختصر[ةه]?|قصير[ةه]?|"
    r"رسمي[ةه]?|جديد[ةه]?|فارغ[ةه]?|فاضي[ةه]?|احترافي[ةه]?|حديث[ةه]?|بالعربي[ةه]?|عربي[ةه]?|"
    r"باللغ[ةه]|العربي[ةه]|الانجليزي[ةه]|الإنجليزي[ةه]|لي|اعمل|صمم|أريد|اريد|بدي|ابغى|عايز|"
    r"من|فضلك|لو|سمحت|مع|عن|لـ|ل|و|في|الى|إلى|على)(?!\w)",
    re.IGNORECASE,
)


def _asks_more(key: str, request: str) -> bool:
    """A request for a template of `key`'s kind that says more than the kind: "a
    research proposal for a master's student", "board minutes for a joint stock
    company", "minutes with the agenda". Not "a short cv template in arabic", and not
    wishes the library's template takes ("a cv template with a publications section")."""
    if _extra_wishes(request):
        return False
    rest = re.sub(dict(library._TRIGGERS)[key], " ", request, flags=re.IGNORECASE)
    rest = _JUST_THE_KIND.sub(" ", rest)
    content = [w for w in re.findall(r"[^\W\d_]{3,}", rest)]
    return len(content) >= 2


def _closest(request: str) -> str:
    text = request.casefold()
    if re.search(r"agreement|contract|lease|policy|terms", text):
        return "letter"
    if re.search(r"plan|schedule|budget|application|form|checklist", text):
        return "project_proposal"
    return "report"


def _parts(text: str, budget: int) -> list[str]:
    if len(text) <= budget:
        return [text]
    parts, current = [], ""
    for block in re.split(r"\n\s*\n", text):
        if len(current) + len(block) > budget and current:
            parts.append(current)
            current = ""
        while len(block) > budget:
            parts.append(block[:budget])
            block = block[budget:]
        current = f"{current}\n\n{block}" if current else block
    if current:
        parts.append(current)
    return parts


def _merge(values: dict[str, Any], found: dict[str, Any]) -> None:
    """Values from one part of the sources added to those from the parts before: a
    single value is kept from the first part that gives it; lists are joined."""
    for key, value in found.items():
        if isinstance(value, list):
            seen = values.setdefault(key, [])
            if isinstance(seen, list):
                for item in value:
                    if item not in seen:
                        seen.append(item)
        elif value not in (None, "") and values.get(key) in (None, ""):
            values[key] = value


#: Kinds made by copying the person's facts into a template; every other document is
#: drafted whole.
FILLED_KINDS = frozenset(
    {
        "cv",
        "cv_two_column",
        "cover_letter",
        "invoice",
        "certificate",
        "meeting_notes",
        "internship_report",
    }
)
_BRACKET = re.compile(r"\[[^\[\]\n]{1,60}\]")


def _no_invented_numbers(document: DocState, given: str) -> None:
    """A number the request did not give -- a year, an amount, a count -- becomes a
    bracket to fill; one-digit numbers (Session 1, the 3 themes) stay."""
    known = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", given)}
    gap = "[\u2026]"

    def unknown(found: re.Match[str]) -> str:
        number = found.group("n").replace(",", "").rstrip(".")
        if number in known or (len(number) == 1 and not found.group(1) and not found.group(3)):
            return found.group(0)
        return gap

    for owner, name, index in list(walk_texts(document)):
        text = get_text(owner, name, index)
        changed = re.sub(r"([$€£]\s?)?(?<![\w\[])(?P<n>\d[\d,]*(?:\.\d+)?)(\s?%)?", unknown, text)
        if changed != text:
            set_text(owner, name, index, changed)


#: A text that is only blanks to fill: "[اسم الكاتب]", "[التاريخ] | [المصدر]".
_ONLY_BLANKS = re.compile(r"^[\s|,،:.\-\u2013\u2014]*(?:\[[^\]]*\][\s|,،:.\-\u2013\u2014]*)+$")
#: The title of a list of sources: "References", "المراجع", "المصادر".
_SOURCES_TITLE = re.compile(r"\b(?:references|sources|bibliography)\b|المراجع|المصادر", re.I)


def _no_empty_extras(document: DocState) -> None:
    """An article without an author line, a date line or a list of sources left as
    blanks to fill: "[اسم الكاتب]", "المراجع: [المصدر]"."""
    header = document.header
    header.details = [d for d in header.details if not _ONLY_BLANKS.match(d)]
    if _ONLY_BLANKS.match(header.subtitle or "x"):
        header.subtitle = ""
    kept = []
    for section in document.sections:
        texts = [t for t in section.texts()[1:] if t.strip()]  # the title aside
        if texts and all(_ONLY_BLANKS.match(t) for t in texts):
            continue  # a section of blanks only
        if _SOURCES_TITLE.search(section.title or "") and any("[" in t for t in texts):
            continue  # sources the article cannot name
        kept.append(section)
    document.sections = kept or document.sections


def _script_only(document: DocState) -> None:
    """A document in its own script: the model now and then writes Israel in Hebrew
    letters, or a few words in Chinese."""
    from offline_analyzer.builder.model import FOREIGN_SCRIPT

    for owner, name, index in list(walk_texts(document)):
        text = get_text(owner, name, index)
        if document.language == "ar":
            text = text.replace("ישראל", "إسرائيل")
        clean = re.sub(r"\s{2,}", " ", FOREIGN_SCRIPT.sub("", text)).strip()
        if clean != get_text(owner, name, index):
            set_text(owner, name, index, clean)
    if document.language != "ar":
        return
    for owner, name, index in list(walk_texts(document)):
        text = get_text(owner, name, index)
        clean = text.replace(
            "\u05d9\u05e9\u05e8\u05d0\u05dc", "\u0625\u0633\u0631\u0627\u0626\u064a\u0644"
        )
        clean = re.sub(r"[\u0590-\u05ff]+", "", clean)
        if clean != text:
            set_text(owner, name, index, clean)
    for section in document.sections:
        # An English word slipped into an Arabic heading ("al-themes / sessions").
        if re.search(r"[\u0600-\u06ff]", section.title) and re.search(r"[A-Za-z]", section.title):
            # "objectives and-Priorities priorities" in Arabic: the English word out, the
            # "and" kept and glued to the next word; a bracket left with only the
            # article -> nothing.
            title = re.sub(
                r"(\u0648?)(?:\u0627\u0644)?[A-Za-z][A-Za-z'-]*\s*", r"\1", section.title
            )
            title = re.sub(r"(?<![^\s(\[])\u0648?\u0627\u0644(?![^\s)\]])", "", title)
            title = re.sub(r"\(\s*\)|\[\s*\]", "", title)
            title = re.sub(r"\s{2,}", " ", title)
            title = re.sub(r"^\s*[/|\-\u2013]\s*|\s*[/|\-\u2013]\s*$", "", title).strip()
            section.title = title or section.title
    for owner, name, index in list(walk_texts(document)):
        # "{{organization_name}}, المنظمة": the Arabic comma in Arabic text.
        text = get_text(owner, name, index)
        if re.search(r"[\u0600-\u06ff]", PLACEHOLDER.sub("", text)):
            clean = re.sub(r"(?<=\S),(?=\s)", "\u060c", text)
            if clean != text:
                set_text(owner, name, index, clean)


def _drafted_reply(document: DocState) -> str:
    gaps = list(dict.fromkeys(m.group(0) for t in document.texts() for m in _BRACKET.finditer(t)))
    if document.language == "ar":
        text = f"هذا «{document.name}»."
        if gaps:
            text += (
                " ما بين [أقواس] هو ما لم تذكره لي: "
                + "، ".join(gaps[:6])
                + ("..." if len(gaps) > 6 else "")
                + ". أخبرني به («التاريخ هو ...») وسأضعه، أو اطلب أي تعديل."
            )
        return text
    text = f"Here is {document.name}."
    if gaps:
        text += (
            " The parts in [brackets] are what you did not tell me: "
            + ", ".join(gaps[:6])
            + ("..." if len(gaps) > 6 else "")
            + ". Tell me them (\u201cthe date is ...\u201d) and I'll put them in, or change "
            "anything by asking."
        )
    return text


def _made_reply(document: DocState) -> str:
    missing = document.fill.missing if document.fill else []
    left = [m.replace("_", " ") for m in missing]
    if document.language == "ar":
        from offline_analyzer.builder.arabic import field_in_arabic

        left = [field_in_arabic(m) for m in missing]
        text = f"هذا «{document.name}»."
        if left:
            text += (
                " لم أجد هذه فيما أعطيتني فتركتها (لم أخترع شيئًا): "
                + "، ".join(left[:8])
                + ("..." if len(left) > 8 else "")
                + ". أخبرني بأي منها وسأضيفه."
            )
        return text
    text = f"Here is {document.name}."
    if left:
        text += (
            " Not in what you gave, so left out (nothing was made up): "
            + ", ".join(left[:8])
            + ("..." if len(left) > 8 else "")
            + ". Tell me any of them and I'll add it."
        )
    return text


def _in_language(state: DocState, language: str) -> None:
    """The document's direction and fixed words after a translation."""
    if language == "ar":
        in_arabic(state)
        _script_only(state)
        return
    state.language = "en"
    t = state.typography
    t.align = "left" if t.align == "right" else t.align
    t.title_align = "left" if t.title_align == "right" else t.title_align


def _short(line: str, most: int = 90) -> str:
    """`line` cut to `most` characters at a word, never mid-word or after an open bracket
    ("... (1…" was said, 2026-11-09)."""
    line = line.rstrip(". ")
    if len(line) <= most:
        return line
    cut = line[: most - 1].rsplit(" ", 1)[0].rstrip(" ,;:([{'\"-")
    return cut + "\u2026"


def _edit_reply(result: Result, state: DocState) -> str:
    """What was done, briefly: at most three changes said, the rest counted (Ali,
    2026-11-06: the card listed every operation)."""
    # "{{phone}} = '+961 ...'" said as "phone set to '+961 ...'" (2026-11-09: the
    # placeholder's braces were shown to the person).
    lines = [
        _short(
            re.sub(r"\{\{(\w+)\}\} = ", lambda m: m.group(1).replace("_", " ") + " set to ", line)
        )
        for line in result.done[:3]
    ]
    text = "Done: " + "; ".join(lines)
    if len(result.done) > 3:
        text += f"; and {len(result.done) - 3} more change{'s' if len(result.done) > 4 else ''}"
    text += "."
    if result.pages is not None and result.fit is None:
        text += f" It is {result.pages} page{'s' if result.pages != 1 else ''}."
        if state.page_target and result.pages > state.page_target:
            text += (
                f' (You asked for {state.page_target}; say "fit it on {state.page_target} '
                f'page{"s" if state.page_target != 1 else ""}" again.)'
            )
    if result.failed:
        text += (
            f" {len(result.failed)} part{'s' if len(result.failed) != 1 else ''} could not be "
            "changed; say \u201cwhat did you change?\u201d to see what was."
        )
    if state.role == "document" and unfilled(state) and state.fill and state.fill.missing:
        text += (
            " Still missing: "
            + ", ".join(m.replace("_", " ") for m in state.fill.missing[:6])
            + "."
        )
    return text


def _nothing_reply(failed: list[str], has_model: bool) -> str:
    if failed:
        # Said for a person: no operation names ("add_chart: ..."), each reason once.
        reasons = list(dict.fromkeys(re.sub(r"^[a-z_]+:\s*", "", f) for f in failed))
        if all(" -- " in r for r in reasons):
            # A refusal with its reason ("the shares add up to 175% -- a pie would show
            # them wrong"): said as a choice made, not as a request misunderstood.
            return "I did not do that: " + "; ".join(reasons[:3]) + "."
        return (
            "I could not make that change: "
            + "; ".join(reasons[:3])
            + ". Can you say it another way?"
        )
    if not has_model:
        return (
            "I can change the layout without the model (fonts, sizes, spacing, margins, pages, "
            "columns, sections); for that change I need the assistant's model."
        )
    return (
        "I'm not sure what to change. Say what should be different -- a section, the wording, "
        "the font, the length."
    )


# --- a letter pasted in, details given --------------------------------------------------------

_LETTER_KINDS = frozenset({"cover_letter", "letter"})
_SALUTATION = re.compile(r"^(?:dear|to whom|hello|hi|greetings|عزيزي|السيد|السيدة|حضرة)\b", re.I)
_SIGN_OFF = re.compile(
    r"^(?:sincerely|yours sincerely|yours faithfully|yours truly|best regards|kind regards|"
    r"warm regards|regards|respectfully|best wishes|with thanks|thank you|مع التحية|وتفضلوا"
    r"|مع خالص التحيات|مع الشكر)\b[^\w]*$",
    re.I,
)
_DATE_LINE = re.compile(
    r"^(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}"
    r"|(?:\d{1,2}\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}?,?\s*\d{4}"
    r"|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4})$",
    re.I,
)
_LEAD_IN = re.compile(
    r"^(?:please\s+)?(?:put|use|place|paste|insert|set)\s+(?:this|that|the|my)?\s*"
    r"(?:response|text|answer|letter|version|content)?\s*(?:into|in|as|on)?\s*(?:it|the\s+\w+(?:\s+\w+)?)?"
    r"\s*:?\s*$|^(?:for\s+)?this\s+(?:answer|response)$|^(?:here\s+(?:it\s+)?is|this\s+is\s+it)\b.*$",
    re.I,
)


def _pasted_letter(state: DocState, request: str) -> DocState | None:
    """A whole letter pasted into the request, with or without "put this into it": the
    letter it now is, its lines read in order -- the sender's name and details, the date,
    the recipient, "Dear ...", the body, the sign-off and the name under it. None when the
    document is no letter or the request is no whole letter."""
    if state.doc_type not in _LETTER_KINDS:
        return None
    lines = [" ".join(line.split()) for line in request.splitlines()]
    lines = [line.strip("* ") for line in lines if line.strip(" -*")]
    # "[Your Name]", "[City, State, ZIP Code]": blanks the chat wrote, not their words.
    lines = [line for line in lines if not re.fullmatch(r"\[[^\]]{1,60}\]", line)]
    while lines and _LEAD_IN.match(lines[0]):
        lines = lines[1:]
    while lines and _LEAD_IN.match(lines[-1]):
        lines = lines[:-1]
    salutation = next((n for n, line in enumerate(lines) if _SALUTATION.match(line)), None)
    sign_off = next(
        (n for n, line in enumerate(lines) if _SIGN_OFF.match(line) and (salutation or 0) < n), None
    )
    if salutation is None or sign_off is None or sign_off - salutation < 2:
        return None
    top, body = lines[:salutation], lines[salutation + 1 : sign_off]
    signer = lines[sign_off + 1 : sign_off + 3]
    date_at = next((n for n, line in enumerate(top) if _DATE_LINE.match(line)), None)
    if date_at is not None:
        sender, date, recipient = top[:date_at], top[date_at], top[date_at + 1 :]
    else:
        sender = top[: _contact_end(top)]
        date, recipient = "", top[len(sender) :]
    new = state.model_copy(deep=True)
    if sender and len(sender) == 1 and sender[0].casefold() in ("hiring manager",):
        recipient, sender = [*sender, *recipient], []
    if sender:
        new.header.title = sender[0]
        new.header.subtitle = ""
        new.header.details = sender[1:]
    elif signer:
        new.header.title = signer[0]
    by_id = {s.id: s for s in new.sections}
    recipient_section = by_id.get("recipient") or next(
        (s for s in new.sections if "recipient" in s.title.casefold()), None
    )
    letter_section = by_id.get("letter") or next(
        (s for s in new.sections if s.kind == "text" and s is not recipient_section), None
    )
    if letter_section is None:
        return None
    if recipient_section is not None:
        recipient_section.paragraphs = [p for p in [date, *recipient] if p]
    signature = next((s for s in new.sections if s.kind == "signature"), None)
    closing = [lines[sign_off]] + ([] if signature is not None else signer)
    letter_section.paragraphs = [lines[salutation], *body, *closing]
    if signature is not None:
        signature.signers = signer or [new.header.title]
    new.role = "document"
    if new.fill is not None:
        new.fill.missing = []
    return new


def _contact_end(lines: list[str]) -> int:
    """How many lines at the top are the sender's: the name, then lines with an address,
    an email or a phone number."""
    if not lines:
        return 0
    n = 1
    while n < len(lines) and re.search(
        r"@|\d{5,}|\+\d|,\s*\w+$|\b(?:street|st\.|road|lebanon|beirut)\b", lines[n], re.I
    ):
        n += 1
    return n


_DETAIL_LINE = re.compile(r"^\s*[-•*]?\s*(?P<label>[^:\n]{2,40}):\s*(?P<value>.+?)\s*$")


def _details_given(state: DocState, request: str) -> tuple[DocState, list[str]] | None:
    """ "My details:\n- Full name: Ali Darwish\n- Email: ..." -- the fields still empty in a
    document, filled with what was said for each, in code."""
    if state.role != "document" or not re.match(
        r"^\s*(?:my\s+)?(?:details|answers|info(?:rmation)?)\s*:", request, re.I
    ):
        return None
    empty = state.placeholders()
    if not empty:
        return None
    from offline_analyzer.builder.arabic import field_in_arabic

    by_label = {_said_field(name).casefold(): name for name in empty}
    by_label.update({name.casefold(): name for name in empty})
    # The details box in Arabic names them in Arabic: «رقم الفاتورة: INV-1» (2026-11-10).
    by_label.update({field_in_arabic(name.split(".")[-1]).casefold(): name for name in empty})
    values: dict[str, str] = {}
    for line in request.splitlines()[1:]:
        found = _DETAIL_LINE.match(line)
        if not found:
            continue
        value = found.group("value").strip()
        name = by_label.get(found.group("label").strip().casefold())
        if name and value and value.casefold() not in ("(skipped)", "skip", "لا إجابة"):
            tidied = tidy.value_for(name, value)
            if tidied:
                values[name] = tidied
            else:
                values[name] = ""  # "no links": that line left out
    if not values:
        return None
    from offline_analyzer.builder.fill import filled

    new = filled(state, values, template_name=state.fill.template if state.fill else "")
    _read_well(new)
    left_out = {"{{" + k + "}}" for k, v in values.items() if not v}
    new.header.details = [d for d in new.header.details if d.strip() not in left_out]
    return new, [f"{_said_field(k)}: {v or 'left out'}" for k, v in values.items()]


def _said_field(name: str) -> str:
    """ "full_name" -> "Full name": a field's name as a person says it."""
    words = name.split(".")[-1].replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def _greeting_kept(document: DocState) -> None:
    """A letter with no name to greet: "Dear Hiring Manager," (a cover letter) or "Dear
    Sir or Madam," -- not a letter with no greeting at all (Ali, 2026-11-09)."""
    if document.doc_type not in _LETTER_KINDS:
        return
    for section in document.sections:
        for n, paragraph in enumerate(section.paragraphs):
            if re.fullmatch(r"\s*Dear\s+\{\{\s*recipient_name\s*\}\},?\s*", paragraph):
                greeted = (
                    "Hiring Manager" if document.doc_type == "cover_letter" else "Sir or Madam"
                )
                section.paragraphs[n] = f"Dear {greeted},"


_LAYOUT_WORDS = re.compile(
    r"\b(?:columns?|side|sidebar|layout|two|2|left|right)\b|(?<!\w)(?:عمود|عمودين|جانب)",
    re.IGNORECASE,
)


def _asked_only(ops: list[Op], request: str) -> tuple[list[Op], list[str]]:
    """The model's operations, but none that changes the page's layout unasked: asked
    for charts, it put five sections in a side column and the page in two (Ali,
    2026-11-09: "it ruined the word doc")."""
    kept, dropped = [], []
    for op in ops:
        if op.op in ("set_columns", "set_section_column") and not _LAYOUT_WORDS.search(request):
            dropped.append(f"not done: {op.op} (the layout was not asked to change)")
            continue
        if op.op in ("add_chart", "remove_chart") and not rules._CHART_WORD.search(request):
            # "add it to the doc": three charts tried, none asked for (2026-11-09).
            dropped.append(f"not done: {op.op} (no chart was asked for)")
            continue
        kept.append(op)
    return kept, dropped


#: What the chat puts before an answer to add as a section (services/assistant).
ADD_AS_SECTION = "Add this as a new section"
#: "add religions", "add a section about the economy", «أضف قسماً عن الأديان».
_ADD_TOPIC = re.compile(
    r"^(?:please\s+)?(?:add|include|write|insert)\s+(?:a\s+|an\s+)?(?:new\s+)?"
    r"(?:(?:section|part|chapter|paragraph)\s+)?(?:(?:about|on|for|covering|of)\s+)?"
    r"(?P<topic>(?!(?:a|an|the|it|this|that|page|line|table|chart|graph)\b)[^\n]{3,200})$"
    r"|^(?:(?:أضف|اضف|ضيف|أدرج|اكتب)\s*(?:لي\s+)?(?:قسم[اً]*|فقر[ةه]|جزء[اً]*)?"
    r"|(?:زيد|زود|حط)\s*(?:لي\s+)?(?:قسم[اً]*|فقر[ةه]|جزء[اً]*))\s*(?:عن|حول)?\s*"
    r"(?P<topic_ar>[^\n]{2,200})$",
    re.IGNORECASE,
)


def _free_id(state: DocState, wanted: str) -> str:
    taken = {s.id for s in state.sections}
    found, n = wanted, 2
    while found in taken:
        found, n = f"{wanted}-{n}", n + 1
    return found


def _plain_markdown(section: Section) -> None:
    """Markdown the model wrote into a section, as plain text: no ** or #, a paragraph a
    block, "- item" lines as "• item" (a text section) or as items (a list)."""

    def plain(text: str) -> str:
        text = re.sub(r"\*\*|__|`", "", text)
        return re.sub(r"^#+\s*", "", text.strip())

    if section.kind == "list":
        items: list[str] = []
        for item in section.items:
            for line in item.splitlines():
                line = re.sub(r"^\s*[-*\u2022]\s+", "", line)
                if line.strip():
                    items.append(plain(line))
        section.items = items
        return
    paragraphs: list[str] = []
    for paragraph in section.paragraphs:
        for block in re.split(r"\n\s*\n", paragraph):
            for line in block.splitlines():
                line = re.sub(r"^\s*[-*]\s+", "\u2022 ", line)
                if line.strip():
                    paragraphs.append(plain(line))
    section.paragraphs = paragraphs
    section.title = plain(section.title)


#: "make graphs and table for it", "a table of the religions section", "chart it".
_TABLE_FOR = re.compile(
    r"\b(?:table|chart|graph|diagram)s?\b.*?\b(?:for|of|from|about|in)\s+"
    r"(?:it|this|that|this\s+section|the\s+new\s+section|the\s+(?P<name>[\w\s'-]{2,60}?)\s+section)\b"
    r"|^(?:please\s+)?(?:chart|tabulate|graph)\s+(?:it|this|that)\b"
    r"|(?:جدول|رسم|رسوم|مخطط)\S*\s+(?:له|لها|لهذا\s+القسم|عنه|عنها)",
    re.IGNORECASE,
)


def _last_added(record: store.Record) -> Section | None:
    """The section the last changes added: what "it" is in "a table for it"."""
    for change in reversed(record.log[-4:]):
        for line in change.done:
            found = re.match(r"Added the section '(.+)'", line)
            if found:
                return record.state.section(found.group(1))
    return None


def _asked(request: str) -> str:
    """The request itself, without the notes after it (a CV's "Languages: Arabic (native)"
    is not "in Arabic": 2026-11-09, a CV made with Arabic headings)."""
    return request.split("\n\n", 1)[0]


#: "fake content", "sample cv", "random information", "dummy data", «بيانات وهمية».
_SAMPLE = re.compile(
    r"\b(?:fake|sample|example|dummy|random|made[- ]up|fictional|fictitious|placeholder|demo"
    r"|filler|lorem)\s+(?:content|info(?:rmation)?|data|details|text|person|name|cv|resume"
    r"|letter|document|one)s?\b"
    r"|\b(?:with|using)\s+(?:fake|random|sample|dummy|made[- ]up)\b"
    r"|\bfill(?:ed)?\s+(?:it\s+)?with\s+(?:fake|random|sample|dummy)\b"
    r"|(?<!\w)[وبل]?(?:بيانات|معلومات|محتوى)\s+(?:وهمي[ةه]?|عشوائي[ةه]?|تجريبي[ةه]?)(?!\w)",
    re.IGNORECASE,
)


#: "fix the proper names", "capitalize the name", "fix the errors on top", "tidy the header".
#: Not a correction with the new value in it ("correct the name to Lina Haddad").
_TIDY_ASKED = re.compile(
    r"\bproper\s+(?:names?|nouns?|case)\b"
    r"|\b(?:technology|tech|tool|software|framework)\s+names\b"
    r"|\bcapitali[sz]\w*(?:\W+\w+){0,4}?\W+(?:names?|job|title|headline|address|location|city"
    r"|details|top|header|properly|correctly)\b"
    r"|\b(?:names?|job\s+title|headline|address|location)\b(?:\W+\w+){0,4}?\W+capitali[sz]\w*"
    r"|\b(?:fix|correct|tidy)\b(?:\W+\w+){0,4}?\W+(?:errors?|mistakes?|typos?)\s+(?:on|at|in)\s+"
    r"(?:the\s+)?(?:top|header)\b"
    r"|\b(?:address|location|header|details)\b(?:\W+\w+){0,4}?\W+(?:looks?\s+)?(?:prettier|nicer"
    r"|neater|cleaner|tidier)\b",
    re.IGNORECASE,
)
#: "... to Lina Haddad", "... to '12 Main St'": the value said, a correction, not a tidy.
_A_NEW_VALUE = re.compile(r"\b(?:to|into|as|with)\s+[\"'\u201c\u2018]?[A-Z0-9]")
#: "fill random content", "fill it with fake info", "add some made-up details".
_FILL_SAMPLE = re.compile(
    r"\b(?:fill|complete|populate)\b(?:\W+\w+){0,5}?\W+(?:random|fake|sample|dummy|made[- ]up"
    r"|placeholder|example)\b"
    r"|\b(?:random|fake|sample|dummy|made[- ]up)\s+(?:content|info(?:rmation)?|data|details"
    r"|stuff|text|entries)\b",
    re.IGNORECASE,
)


def asks_to_tidy_or_fill(text: str) -> bool:
    """ "fix the proper names", "make the address look prettier", "fill random content":
    something to do to the document open, with no value said."""
    return bool(
        (_TIDY_ASKED.search(text) and not _A_NEW_VALUE.search(text)) or _FILL_SAMPLE.search(text)
    )


def _tidied(state: DocState) -> tuple[DocState, list[str]]:
    """The header and the entries' names, titles and places as a document writes them."""
    new = state.model_copy(deep=True)
    done: list[str] = []
    header = new.header

    def change(where: str, old: str, now: str) -> str:
        if now != old:
            done.append(f"{where}: {old!r} -> {now!r}")
        return now

    if header.title and "{{" not in header.title:
        header.title = change("name", header.title, tidy.person(header.title))
    if header.subtitle and "{{" not in header.subtitle:
        header.subtitle = change("title", header.subtitle, tidy.title(header.subtitle))
    details = []
    for detail in header.details:
        if tidy.NOTHING.fullmatch(detail.strip()):
            done.append(f"removed {detail!r}")
            continue
        if "@" in detail or re.search(r"\d{5,}|https?:|www\.|\.com", detail):
            details.append(detail.strip().casefold() if "@" in detail else detail)
        else:
            details.append(change("place", detail, tidy.place(detail)))
    header.details = details
    for owner, name, index in list(walk_texts(new)):
        text = get_text(owner, name, index)
        if "{{" in text or "@" in text:
            continue
        written = tidy.proper_words(text)
        if written != text:
            set_text(owner, name, index, written)
            done.append(f"{_short(text, 40)!r} -> {_short(written, 40)!r}")
    for section in new.sections:
        for entry in section.entries:
            if entry.title and "{{" not in entry.title:
                entry.title = change("title", entry.title, tidy.title(entry.title))
            if entry.location and "{{" not in entry.location:
                entry.location = change("place", entry.location, tidy.place(entry.location))
    return new, done


#: "but my own info", "with my details", "my name and email": the person's own, asked for.
_OWN_INFO = re.compile(
    r"\b(?:my|mine)\s+(?:own\s+)?(?:info(?:rmation)?|details|data|name|contacts?|contact\s+"
    r"(?:info|details)|personal\s+(?:info|details|data))\b|\babout\s+me\b"
    r"|(?<!\w)[وبل]?(?:معلوماتي|بياناتي|اسمي)(?!\w)",
    re.IGNORECASE,
)
#: "change the content to a software engineer's content", "make it a cv for a nurse",
#: "turn it into a project manager's cv", "rewrite it for a data scientist role".
_FOR_A_ROLE = re.compile(
    r"\b(?:change|make|turn|switch|rewrite|redo|convert|adapt|tailor)\s+(?:the\s+|all\s+(?:the\s+)?"
    r"|its\s+|my\s+|this\s+)?(?:content|contents|cv|resume|it|everything|whole\s+(?:cv|thing))\s+"
    r"(?:(?:in)?to|for|about|as)\s+(?:be\s+)?(?:about\s+|for\s+)?(?:a|an)\s+"
    r"(?P<role>[a-z][\w/&+ -]{2,40}?)(?:(?:'s|s'|\u2019s)(?:\s+(?:content|cv|resume|one|profile"
    r"|background))?|\s+(?:content|cv|resume|profile|role|position|job|background))\s*[.!]?$",
    re.IGNORECASE,
)
#: "change the role into a software engineer", "switch my career to data science".
_ROLE_CHANGED = re.compile(
    r"\b(?:change|switch|make|turn|set)\s+(?:the\s+|my\s+|his\s+|her\s+)?(?:role|profession"
    r"|career|job|position|field|focus|specialty)\s+(?:in)?to\s+(?:be\s+)?(?:an?\s+)?"
    r"(?P<role>[a-z][\w/&+ -]{2,40}?)\s*[.!]?$",
    re.IGNORECASE,
)
#: Not a job: "make it a two page cv", "turn it into a table", "make it a modern one".
_NOT_A_ROLE = re.compile(
    r"\b(?:pages?|columns?|table|list|chart|graph|pdf|word|docx|short|long|one|two|three|"
    r"styled|plain|modern|simple|new|better|nicer|clean|arabic|english|french|different|"
    r"bigger|smaller|formal|professional)\b",
    re.IGNORECASE,
)


def _person_left_out(document: DocState, template: DocState) -> None:
    """The name and details under it put back as the template's empty fields, and the
    made-up name taken out wherever else it is (the sign-off)."""
    made_up = document.header.title
    document.header.title = template.header.title
    document.header.details = list(template.header.details)
    if made_up and "{{" not in made_up and "{{" in template.header.title:
        # Only a line that is the name (the sign-off): the model may have put a job title
        # where the name goes, and "Data Analyst" is in the headline and the jobs too
        # (2026-11-09: "{{full_name}} with 8 years of experience").
        for owner, name, index in list(walk_texts(document)):
            text = get_text(owner, name, index)
            if text.strip() == made_up.strip():
                set_text(owner, name, index, template.header.title)
        document.name = re.sub(rf"\s*[-\u2013]\s*{re.escape(made_up)}", "", document.name)
    empty = re.findall(
        r"\{\{\s*([\w.]+)\s*\}\}", " ".join([document.header.title, *document.header.details])
    )
    if document.fill is not None:
        document.fill.missing = list(dict.fromkeys([*empty, *document.fill.missing]))


def _read_well(document: DocState) -> None:
    """The words around the values put in, made to read (tidy.after_fill); a title that
    says its first words twice -- "Certificate of" + "Certificate of Appreciation",
    «شهادة» + «شهادة تقدير» -- says them once."""
    title = document.header.title
    if title and "{{" not in title:
        document.header.title = re.sub(
            r"^((?:\S+\s+){0,2}?\S+)\s+\1(?=\s|$)", r"\1", title, flags=re.IGNORECASE
        )
    for owner, name, index in list(walk_texts(document)):
        text = get_text(owner, name, index)
        written = tidy.after_fill(text)
        if written != text:
            set_text(owner, name, index, written)


#: "... and thank him", "thank her for her work", «واشكره».
_THANK_THEM = re.compile(
    r"\bthank\s+(?:him|her|them|the\s+\w+)\b|(?<!\w)(?:اشكره|اشكرها|اشكرهم|واشكره|واشكرها)(?!\w)",
    re.IGNORECASE,
)


def _thanks_kept(document: DocState, request: str) -> None:
    """A certificate asked to thank its person ("... and thank him") says it (2026-11-09:
    the model wrote what it was for and left the thanks out)."""
    if document.doc_type != "certificate" or not _THANK_THEM.search(request):
        return
    section = document.section("achievement")
    if section is None or not section.paragraphs:
        return
    line = section.paragraphs[0]
    if "{{" in line or re.search(r"\bthank|شكر", line, re.IGNORECASE):
        return
    thanks = (
        "شكرًا لك على تفانيك وعملك الجاد."
        if document.language == "ar"
        else "Thank you for your dedication and hard work."
    )
    section.paragraphs[0] = f"{line.rstrip()} {thanks}"


#: The overview's own words (DocumentBuilder.overview).
_OVERVIEW_EN = {
    "name": "Documents overview",
    "subtitle": "{n} documents in {k} categories",
    "about_title": "About this document",
    "about": (
        "This document explains each of your {n} documents: its kind and language, its "
        "summary, and its key names, dates and figures -- from the summaries the app wrote "
        "when it read them."
    ),
    "by_category": "Documents by category",
    "contents": "List of documents",
    "category": "Category",
    "count": "Documents",
    "document": "Document",
    "language": "Language",
    "key_points": "Key points",
    "no_summary": "Not summarised yet: open it to read it.",
}
_TABLE_EN = {
    "name": "Table of documents",
    "about": "Each of your {n} documents with its category and language, as the app recorded them.",
}
_TABLE_AR = {
    "name": "جدول المستندات",
    "about": "مستنداتك الـ{n}، لكلّ منها تصنيفه ولغته كما سجّلها البرنامج.",
}
_OVERVIEW_AR = {
    "name": "شرح المستندات",
    "subtitle": "{n} مستندًا في {k} تصنيفات",
    "about_title": "عن هذا المستند",
    "about": (
        "يشرح هذا المستند كل واحد من مستنداتك الـ{n}: نوعه ولغته، ملخصه، وأهم ما فيه من "
        "أسماء وتواريخ وأرقام -- من الملخصات التي كتبها البرنامج عند قراءتها."
    ),
    "by_category": "المستندات حسب التصنيف",
    "contents": "قائمة المستندات",
    "category": "التصنيف",
    "count": "عدد المستندات",
    "document": "المستند",
    "language": "اللغة",
    "key_points": "أهم النقاط",
    "no_summary": "لم يُلخَّص بعد: افتحه لقراءته.",
}
_KINDS_AR = {
    "Contract": "عقد",
    "Invoice": "فاتورة",
    "Policy": "سياسة",
    "Receipt": "إيصال",
    "Other": "أخرى",
    "Report": "تقرير",
    "Certificate": "شهادة",
    "Letter": "رسالة",
    "Identity document": "وثيقة هوية",
}
_LANGUAGES = {
    "en": ("English", "الإنجليزية"),
    "ar": ("Arabic", "العربية"),
    "fr": ("French", "الفرنسية"),
}


def _kind_said(category: str, arabic: bool) -> str:
    return _KINDS_AR.get(category, category) if arabic else category


def _language_said(code: str, arabic: bool) -> str:
    names = _LANGUAGES.get(code.casefold())
    if names is None:
        return code
    return names[1] if arabic else names[0]


def _not_in(text: str, language: str) -> bool:
    """`text` is not written in `language` yet ("ar": mostly Latin letters; "en": any
    Arabic in it)."""
    if language == "ar":
        return not mostly_arabic([text])
    return bool(re.search(r"[\u0600-\u06ff]", text))


def _counted_ar(n: int, one: str, two: str, few: str, many: str) -> str:
    """A count said as Arabic counts: one, two, 3-10 (plural), 11 and over (singular)."""
    if n == 1:
        return one
    if n == 2:
        return two
    return f"{n} {few if 3 <= n <= 10 else many}"


#: A table asked for ("a table of my documents", «جدول بكل مستنداتي»).
_TABLE_ONLY = re.compile(r"\btables?\b|(?<!\w)[وبل]?(?:جدول|جداول)(?!\w)", re.IGNORECASE)
#: An explanation asked for besides ("explain", «يشرح», «ملخص»).
_EXPLAINED = re.compile(
    r"\b(?:explain\w*|summar\w*|describ\w*|detail\w*)\b"
    r"|(?<!\w)[وبلي]?(?:شرح|يشرح|اشرح|بيشرح|ملخص|تلخيص|لخص|وصف|تفصيل|بالتفصيل)\w*",
    re.IGNORECASE,
)


#: Kinds whose document is mostly writing: a template of them chosen in the sidebar is
#: written by the long writer, in its sections and look (Ali, 2026-11-10).
LONG_KINDS = frozenset(
    {
        "project_proposal",
        "research_proposal",
        "grant_proposal",
        "report",
        "internship_report",
        "article",
        "academic_article",
        "blog_article",
    }
)
#: Their length when none is asked.
TEMPLATE_PAGES = {"article": 3, "blog_article": 2, "academic_article": 6}


def _source_of(state: DocState) -> DocState:
    """The library template a document was made from, in its language: «project_proposal.ar»
    named the kind with its Arabic file and crashed a rewrite (2026-11-10)."""
    key = (state.source_template or state.doc_type).removesuffix(".ar")
    return library.load(key, arabic=state.language == "ar")


def counted_ar(n: int, one: str, two: str, few: str) -> str:
    """A count as Arabic says it: «صفحة واحدة», «صفحتان», «3 صفحات», «12 صفحة»."""
    if n == 0:
        return f"0 {few}"
    if n == 1:
        return (
            f"{one} واحد"
            if one.endswith(("ي", "ل", "م")) and not one.endswith("ة")
            else f"{one} واحدة"
        )
    if n == 2:
        return two
    if 3 <= n % 100 <= 10:
        return f"{n} {few}"
    return f"{n} {one}"
