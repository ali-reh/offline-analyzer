"""What a chat message asks for: an answer from the documents, or something to do
(Ali, 2026-11-03: one chat that can answer about documents AND do things).

The chat already answers questions (ChatService). This module decides, for each
message, whether it is one of those or a request to import, organize, export, write
from a template, change a setting and so on, and pulls out the details the window
needs to act: which template, which folder, which format. It does nothing itself:
the window acts on the Plan, and asks for whatever is still missing.

Rules first, the model only when they cannot tell. Most messages are questions, and a
question should reach the chat at once: a model call in front of each one would cost
a second or two every time, and now and then turn "what is the export policy?" into
an export. So the rules read how a message starts. A request starts with what to do
("export ...", "can you export ...", "أريد تصدير ...") and a question with a question
word or an asking verb ("who", "summarize", "ما"). "export" further along is what the
question is about, not a command.

The model is asked only when a message is plainly a request that the rules cannot
place ("could you get the stuff in my downloads into the app?"), or when a detail
needs it: which template "something for my graduation project" means. Everything it
says is checked in code (a template or a category must exist, a folder must be on
disk), and when it fails, the rules' reading stands.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, cast

from offline_analyzer.core.ports import ChatMessage, LanguageModel
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.processing.cleaning import fold_name

logger = logging.getLogger(__name__)


class Intent(StrEnum):
    #: A question, an analysis, a conversation: the existing ChatService answers it.
    ASK = "ask"
    IMPORT = "import"
    #: File the documents into category/year folders, copied or moved.
    ORGANIZE = "organize"
    UNDO_ORGANIZE = "undo_organize"
    #: The library's records as csv, jsonl, txt or sqlite.
    EXPORT = "export"
    #: Start or fill a document from a template: "write a project proposal".
    WRITE_DOCUMENT = "write_document"
    #: A new template made with the model: "make me a template for meeting minutes".
    DESIGN_TEMPLATE = "design_template"
    LIST_TEMPLATES = "list_templates"
    #: A template picked in the sidebar, to fill: never read from words.
    USE_TEMPLATE = "use_template"
    #: A copy of one template's file: "extract the CV template to send".
    EXTRACT_TEMPLATE = "extract_template"
    #: A Word file or PDF form of the person's own, added as a template.
    ADD_TEMPLATE = "add_template"
    #: One template filled once per row of a list.
    FILL_FROM_LIST = "fill_from_list"
    #: A Word file given the house style.
    RESTYLE = "restyle"
    #: The theme or the interface language.
    SETTING = "setting"
    OPEN_DOCUMENT = "open_document"
    #: Show the documents that match, not an answer.
    SEARCH = "search"
    OPEN_SCREEN = "open_screen"
    #: A file handed back in the chat: a library document ("send me the lease") or one
    #: written from a template ("resend it to me", "give me my CV as PDF").
    SEND_FILE = "send_file"
    #: A new document written by the model from what the message says -- slides, or a
    #: report from the notes pasted with it: "make a 10-slide presentation about ...".
    MAKE_DOCUMENT = "make_document"
    #: A set of documents read together: which belong together, who and what they
    #: share, which figures disagree -- "how do my Cedar Logistics documents relate?".
    CORRELATE = "correlate"
    #: One library document rewritten into a clean structure, as a new Word file:
    #: "reorganize the lease into clear sections", "clean up the board minutes".
    REWRITE_DOCUMENT = "rewrite_document"
    #: A library document taken out of the library, after a yes; its file stays where
    #: it is (Ali, 2026-11-05): "delete the lease", "remove the invoice from my library".
    DELETE_DOCUMENT = "delete_document"
    #: A changed copy of a library document, the original untouched (Ali, 2026-11-05):
    #: "change the tenant name to Ali in the lease", "add a section about payment terms
    #: to the lease", "remove the last paragraph from the minutes".
    EDIT_DOCUMENT = "edit_document"
    #: A library document's title changed: "rename the loan offer to Loan 2024".
    RENAME_DOCUMENT = "rename_document"
    #: Not clear what to do: the chat asks, with the likely requests to click
    #: ("do something with the lease" -> open it, send it, summarize it ...).
    CLARIFY = "clarify"
    #: A library document filed under another category: "change the category of the
    #: lease to Contract", "the lease is a contract, not an invoice".
    SET_CATEGORY = "set_category"
    #: Any of the app's own commands, by its name in the menus or Ctrl+K: "check health
    #: again", "show tasks running" (Ali, 2026-11-05: "full access onto actions").
    RUN_COMMAND = "run_command"
    #: A change to the document open in the chat -- the one it made last, or opened
    #: from Artifacts: "make the title blue", "add a paragraph about the meeting"
    #: (Ali, 2026-11-05: "i can modify with the model as much as i want").
    CHANGE_ARTIFACT = "change_artifact"


#: The screens a message can open, by the names the window gives them, and the
#: menu entries that open a part of one (MainWindow.run_command's names).
SCREENS = (
    "documents",
    "search",
    "templates",
    "entities",
    "settings",
    "import",
    "organize",
    "export",
    "overview",
    "needs_review",
    "saved_searches",
    "health",
    "house_style",
    "saved_details",
)
Scope = Literal["all", "category", "selected", "results"]
#: What a file is handed over as (Ali, 2026-11-05: "all kinds of files").
SendFormat = Literal["pdf", "docx", "md", "txt", "html", "xlsx", "csv", "pptx"]
#: What an answer can be handed over as: "give me 7 facts about Lebanon in a Word file".
AnswerFormat = Literal["docx", "pdf", "md", "txt", "html"]
MakeFormat = Literal["pptx", "docx", "pdf", "md", "txt", "html"]
#: How a made document looks (Ali, 2026-11-05: asked before it is made): the design
#: engine's layout, that plus the person's house style, or Word's own plain look.
DocumentStyle = Literal["styled", "house", "plain"]
Format = Literal["csv", "jsonl", "txt", "sqlite"]
_FORMATS: tuple[Format, ...] = ("csv", "jsonl", "txt", "sqlite")
_SCOPES: tuple[Scope, ...] = ("all", "category", "selected", "results")


@dataclass(frozen=True)
class Plan:
    """What a message asks for, and the details found in it. A detail left at its
    default was not said; the window asks for it when it needs it."""

    intent: Intent
    #: The message as typed.
    said: str
    #: WRITE_DOCUMENT / EXTRACT_TEMPLATE / FILL_FROM_LIST, when one template matches.
    template_id: str | None = None
    template_name: str | None = None
    #: Template names to choose from when several match, or none (then all of them).
    options: tuple[str, ...] = ()
    #: WRITE_DOCUMENT: a file attached to the chat to write from ("fill it" after
    #: sending it), added to the templates first; its name is `template_name`.
    template_file: Path | None = None
    #: WRITE_DOCUMENT: what the document is to be about, as typed ("fill it with a
    #: mobile app project about a gym"): a first draft can be written from it.
    brief: str = ""
    #: DESIGN_TEMPLATE: what the template is for, in the user's words.
    description: str = ""
    #: IMPORT: Downloads, Desktop, Documents or a path in the message, when it is on
    #: disk. None: ask where.
    folder: Path | None = None
    #: IMPORT / RESTYLE: files named in the message that are on disk.
    files: tuple[Path, ...] = ()
    #: EXPORT / ORGANIZE: a category of the library the message names.
    category: str | None = None
    #: EXPORT: all, one category, the selected documents or the search results.
    scope: Scope = "all"
    #: EXPORT; None: the window's default (csv).
    format: Format | None = None
    #: EXPORT: "without the full text" -> False.
    with_text: bool = True
    #: ORGANIZE: "move" -> True; copied by default.
    move: bool = False
    #: OPEN_DOCUMENT: the best title match, or None. A document started from a
    #: template ("open my CV") is `project_id`, its name `document_title`.
    document_id: str | None = None
    document_title: str | None = None
    project_id: str | None = None
    #: SEARCH: what to look for. OPEN_DOCUMENT: the document as it was named, so a
    #: name that matched nothing can still be searched for.
    query: str = ""
    #: SETTING: "theme" ("light" | "dark") or "language" ("en" | "ar").
    setting: Literal["theme", "language"] | None = None
    value: str | None = None
    #: OPEN_SCREEN: one of SCREENS.
    screen: str | None = None
    #: SEND_FILE: the format asked for; None: as it is. EDIT_DOCUMENT: what the
    #: changed copy is made as; None: Word, or the document's own kind.
    file_format: SendFormat | None = None
    #: SEND_FILE / DELETE_DOCUMENT / EDIT_DOCUMENT: "the selected document(s)" -- the
    #: ones ticked in Documents or Search, which the window knows.
    selected: bool = False
    #: ASK: the answer handed over as a file too ("... in a Word file").
    answer_as: AnswerFormat | None = None
    #: CLARIFY: what to ask, and the choices offered as (shown, message sent).
    question: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    #: RUN_COMMAND: the command's name, as the menus and Ctrl+K show it.
    command: str = ""
    #: REWRITE_DOCUMENT: "sections" (numbered sections and clauses) when said, else
    #: "tidy" (paragraphs and headings).
    level: Literal["tidy", "sections"] = "tidy"
    #: MAKE_DOCUMENT: what to make it as.
    make_format: MakeFormat | None = None
    #: MAKE_DOCUMENT: styled, in the house style, or plain; None: not said yet, so the
    #: chat asks before it starts.
    style: DocumentStyle | None = None
    #: RESTYLE: the look asked for ("make the headers of my cv template black"), as
    #: templates/word_look.py takes it -- not the house style; {} to open it for changes
    #: ("modify the cv template"). None: the house style.
    look: dict[str, Any] | None = None
    #: CHANGE_ARTIFACT: the document to change when it is not the one open beside the
    #: chat ("make my cv one page" with the proposal open); None: the open one.
    target: Path | None = None
    #: MAKE_DOCUMENT: ask the person a few questions first, then make it ("ask me some
    #: questions and when the answers are final create it").
    interview: bool = False
    #: MAKE_DOCUMENT / WRITE_DOCUMENT: what goes with the request -- what the chat said
    #: about it, the text of the files attached (Ali, 2026-11-09).
    notes: str = ""
    #: MAKE_DOCUMENT about many of the library's documents ("explain all my documents"):
    #: their summaries, for an overview built from them (services.library_notes).
    library: str = ""


_TEMPLATE_INTENTS = frozenset(
    {Intent.WRITE_DOCUMENT, Intent.EXTRACT_TEMPLATE, Intent.FILL_FROM_LIST}
)

#: How a reading ends when it is not an intent: a request the rules cannot place
#: (the model may), or a statement that is no request at all (the chat answers it).
_Unsure = Literal["request", "statement"]


class Assistant:
    """Reads a chat message into a Plan: rules first, the model when they cannot tell."""

    def __init__(
        self,
        model: LanguageModel | None,
        templates: Callable[[], Sequence[tuple[str, str, str | None]]],
        documents: Callable[[], Sequence[tuple[str, str]]],
        categories: Callable[[], Sequence[str]],
        home: Path | None = None,
        *,
        projects: Callable[[], Sequence[tuple[str, str]]] | None = None,
        max_tokens: int = 512,
        commands: Callable[[], Sequence[str]] | None = None,
        reader: bool = False,
    ) -> None:
        """`templates` gives (id, name, category) of the templates that can be used,
        `documents` (id, title) of the library's documents, `categories` the library's
        categories; each is asked on every message, so they are always current.
        `home` holds Downloads, Desktop and Documents; `projects` gives (id, name) of
        the documents started from a template, opened by name like the library's.
        Without a model, the rules alone decide, and a request they cannot place is
        answered as a question."""
        self._model = model
        #: The model reads every message first (services/reader.py), the rules behind it.
        self._reader = reader
        self._templates = templates
        self._documents = documents
        self._projects = projects or (lambda: ())
        self._categories = categories
        self._home = home or Path.home()
        self._max_tokens = max_tokens
        self._commands: Callable[[], Sequence[str]] = commands or (lambda: ())
        #: (open file's name, message) -> the open document's own editor reads the
        #: message as a change to it (the builder: "undo", "tighter spacing").
        self._edits: Callable[[str, str], bool] | None = None
        #: (title, file) of the documents the chats made (Artifacts), newest first:
        #: what "make my cv one page" can mean with another document open.
        self._artifacts: Callable[[], Sequence[tuple[str, Path]]] = lambda: ()

    def set_artifacts(self, artifacts: Callable[[], Sequence[tuple[str, Path]]]) -> None:
        """The documents the chats made, asked when a message may be about one of them
        rather than the one open (Ali, 2026-11-09: "recognize if i wanna work on a
        completely new artifact or edit an existing one, and which one")."""
        self._artifacts = artifacts

    def set_editor(self, edits: Callable[[str, str], bool] | None) -> None:
        """What the document open beside the chat reads as a change to itself, asked
        before the rules here (builder/: its rules know its sections and fields)."""
        self._edits = edits

    def set_commands(self, commands: Callable[[], Sequence[str]]) -> None:
        """The app's commands by name (the window's menus and Ctrl+K), asked on every
        message: what "check health again" can run."""
        self._commands = commands

    def plan(
        self,
        message: str,
        history: Sequence[ChatMessage] = (),
        attached: Sequence[tuple[str, Path]] = (),
        *,
        focus: tuple[str, str] | None = None,
        current: str | None = None,
    ) -> Plan:
        """What `message` asks for (see _plan). `focus` is (id, title) of the document
        the chat is about when it is about one -- "Only <document>", or the one document
        selected: what "this document" means when the conversation names none. A document
        to make takes with it what the chat said about it (Ali, 2026-11-09: his name,
        address and degree, typed in the chat, never reached the cover letter)."""
        plan = self._planned(message, history, attached, focus=focus, current=current)
        if self._reader and self._model is not None:
            if _plain_question(plan, message, attached, current):
                # «من شارك في التحركات بين 2010 و2015؟»: a question, and nothing in it
                # asks for anything else. The model's reading of it took six seconds of
                # every answer, eighteen of the first (Ali's test of the archive,
                # 2026-11-11), and could only say the same.
                logger.info("Assistant: %r is a plain question; not read", message[:80])
            else:
                plan = self._with_reading(plan, message, history, current)
        if plan.intent in (Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT) and not plan.interview:
            plan = _with_conversation(plan, message, history)
            plan = _with_findings(plan, message, history)
        if plan.intent in (
            Intent.MAKE_DOCUMENT,
            Intent.WRITE_DOCUMENT,
        ) and _DETAILS_TO_COME.search(_fold(message)):
            # «بدي حضّر مقترح لمخيم صيفي ... رح عطيك التفاصيل شوي شوي»: the details come
            # first, in the chat -- no questions box either (the reader's "ask me first"
            # opened one, and the proposal was written from its answers) -- and the
            # document when it is asked for (2026-11-10).
            logger.info("Assistant: %r -> ask (the details come first)", message[:80])
            return Plan(Intent.ASK, message)
        if plan.intent is Intent.CHANGE_ARTIFACT and attached and _FROM_FILES.search(message):
            # "fill my personal details as shown in the cv": the CV attached to the chat.
            plan = replace(plan, files=tuple(path for _, path in attached))
        return plan

    def _with_reading(
        self,
        plan: Plan,
        message: str,
        history: Sequence[ChatMessage],
        current: str | None,
    ) -> Plan:
        """The rules' plan beside the model's reading of the message (services/reader.py):
        the reading wins where the rules only guessed (a question by default, a "which
        one?") or chose another kind of thing (the last answer put in a file when a new
        document was asked); the rules keep what they read precisely (a template, a house
        style, an app action). Undo, "what did you change?" and "ask me first" are the
        reading's (Ali, 2026-11-09: the rules misread the messages the model reads)."""
        from offline_analyzer.builder import header_words
        from offline_analyzer.services import reader

        if plan.intent in (Intent.CLARIFY,) and plan.choices and not current:
            return plan  # the rules are asking which document: an answer is needed
        open_name = Path(current).name if current else None
        try:
            library = [title for _, title in self._documents()]
        except Exception:
            library = []
        reading = reader.read(
            self._model,  # type: ignore[arg-type]
            message,
            open_document=open_name,
            last_messages=[{"role": str(m["role"]), "content": str(m["content"])} for m in history],
            library=library,
        )
        if reading is None or reading.intent == "app_action":
            return plan
        logger.info("Reader: %r -> %s (%s)", message[:80], reading.intent, reading.action)
        if reading.intent == "undo":
            return Plan(Intent.CHANGE_ARTIFACT, message, brief="undo")
        if reading.intent == "show_changes":
            return Plan(Intent.CHANGE_ARTIFACT, message, brief="what did you change?")
        if reading.intent == "ask_me_first":
            return Plan(Intent.MAKE_DOCUMENT, message, brief=message.strip(), interview=True)
        guessed = plan.intent in (Intent.ASK, Intent.CLARIFY)
        if reading.intent == "make_document":
            if (
                plan.intent is Intent.CHANGE_ARTIFACT
                and current
                and (
                    message.lstrip().startswith("My details:")
                    or _DETAILS_GIVEN.match(message.strip()) is not None
                    or header_words.said(message) is not None
                )
            ):
                # The details answered for the open document (the box after a CV is made,
                # "my phone is ..."): put in it -- not a new document drafted from them
                # (the night run, 2026-11-09: «سيرة ذاتية» was drafted beside the CV).
                return plan
            # The model's "make a document" overrides the rules only where they were unsure
            # (a question, a "which one?") -- and a change to the open document that names
            # another of the library's («حوّل محضر الاجتماع minutes_en لمحضر رسمي بالعربي»).
            # Sending, converting, rewriting, exporting, restyling, an answer as a file stay
            # the rules' (the request benchmark, 2026-11-09: 34 wrong actions, all of them
            # these made into new documents).
            read_now = _Read.of(_respelled(message))
            body = read_now.body
            names_another = self._mentioned(body) is not None and (
                plan.intent is Intent.CHANGE_ARTIFACT
                # «حوّل محضر الاجتماع minutes_en لمحضر رسمي بالعربي بملف وورد»: a library
                # document made into another -- not the last answer as a file (5-after D2).
                or (plan.intent in (Intent.ASK, Intent.CLARIFY) and _TRANSFORMS.search(body))
            )
            if (
                not (guessed and plan.file_format is None and plan.answer_as is None)
                and not names_another
            ):
                return plan
            if not names_another and not _asks_to_make(read_now):
                # «التقرير رح يروح لمدير الشركة، بدي ياه رسمي»: a detail of the report to
                # come, said before it is asked for -- no word asks for anything to be made
                # (Ali's leases chat, 2026-11-10: an «تقرير داخلي» of [brackets] was made).
                return plan
            if not names_another and (
                (self._mentioned(body) is not None and _A_FORMAT.search(body))
                or _REDOING.search(body)
            ):
                # "pdf version of the kickoff deck", "7awwel el lease la pdf", "the minutes
                # are a mess, restructure them": a library document sent or rewritten -- a
                # new one made of it is the wrong action; the rules' reading kept (the
                # request benchmark with the reader, 2026-11-09).
                return plan
            fmt = {"docx": "docx", "pdf": "pdf", "pptx": "pptx"}.get(reading.format or "")
            return Plan(
                Intent.MAKE_DOCUMENT,
                message,
                brief=message.strip(),
                make_format=fmt,  # type: ignore[arg-type]
            )
        if reading.intent == "change_document" and current:
            if plan.intent in (Intent.CHANGE_ARTIFACT, Intent.RESTYLE) and not guessed:
                return plan
            if _IN_THE_CHAT.search(message):
                # «رتبلي كل هالمعلومات بجدول هون بالشات»: in the chat, not in the open
                # document (Ali's leases chat, 2026-11-10).
                return plan
            brief = message.strip()
            if reading.field == "email" and reading.value and "@" not in reading.value:
                said_before = [str(m["content"]) for m in history if m.get("role") == "user"]
                whole = header_words.address_said(said_before, reading.value)
                if whole:
                    brief = f"change the email to {whole}"
            return Plan(Intent.CHANGE_ARTIFACT, message, brief=brief)
        if (
            reading.intent in ("ask", "write_in_chat")
            and plan.intent
            in (
                Intent.CHANGE_ARTIFACT,
                Intent.MAKE_DOCUMENT,
                Intent.SEND_FILE,
            )
            and not plan.interview
        ):
            return Plan(Intent.ASK, message)
        return plan

    def _planned(
        self,
        message: str,
        history: Sequence[ChatMessage],
        attached: Sequence[tuple[str, Path]],
        *,
        focus: tuple[str, str] | None,
        current: str | None,
    ) -> Plan:
        token = _FOCUS.set(focus)
        try:
            # The answer to "Should I style it, or keep it plain?" first: "plain", said
            # with a document open, is the new one's look, not a change to the open one.
            answered = self._style_answered(
                _Read.of(_respelled(message)), _Around(tuple(history), tuple(attached))
            )
            if answered is not None:
                return replace(answered, said=message)
            # "use my house style on it": a restyle of the open document, made in code,
            # not a change the model writes.
            read = _Read.of(_respelled(message))
            body = read.body
            interviewed = self._interview_answered(read, _Around(tuple(history)))
            if interviewed is not None:
                return replace(interviewed, said=message)
            chosen = self._artifact_chosen(message)
            if chosen is not None:
                return chosen  # "In <document>: ..." -- the answer to "which one?"
            first = _ASK_FIRST.match(body)
            if first and _asks_new_document(_Read.of(body[first.end() :])):
                # "ask me some questions and make me a cover letter for ...": the questions
                # first, in the box under the chat, then made (Ali, 2026-11-09).
                return Plan(
                    Intent.MAKE_DOCUMENT,
                    message,
                    brief=message.strip(),
                    interview=True,
                    make_format=_make_format(_fold(body[first.end() :])),
                )
            undone = self._undo_copy(read, message)
            if undone is not None:
                return undone
            into_file = _answer_into_document(read, message, history)
            if into_file is not None:
                return into_file  # "put it into a word doc": the letter just written
            if current and _what_changed(message):
                # «شو غيّرت؟» with a document open: its real changes, listed -- not an
                # answer from the conversation (the night run: it claimed a page break).
                return Plan(Intent.CHANGE_ARTIFACT, message, brief="what did you change?")
            if _WRITTEN_HERE.search(message) and _IN_THE_CHAT.search(message):
                # «اكتبلي ملخص بالشات», "write it here in the chat": words in the chat,
                # no document, even with one open (the night run, 2026-11-09).
                return Plan(Intent.ASK, message)
            renewed = _a_new_one(read, message, history)
            if renewed is not None:
                return renewed  # "a new one": the document asked for, made new
            if _asks_within(read, message):
                # "this is my cv, i wanna send to COG Developers, make me a cover letter to
                # send them too": made, from the CV sent with it (Ali, 2026-11-09: it was
                # written in the chat with [Your Name] and [Date] in it).
                return Plan(
                    Intent.MAKE_DOCUMENT,
                    message,
                    brief=message.strip(),
                    make_format=_make_format(_fold(message)),
                )
            if not current:
                confirmed = _draft_confirmed(read, history)
                if confirmed is not None:
                    return confirmed
            if current and _asks_new_document(read):
                # "make me a cv ..." with a proposal open: a new document, not a change
                # to it (Ali, 2026-11-09).
                current = None
            if current:
                told = _told_to_open(read, message, history, current)
                if told is not None:
                    logger.info("Assistant: %r -> %s (said of it)", message[:80], told.intent.value)
                    return told
                target = self._which_document(read, message, history, current)
                if target is not None:
                    logger.info(
                        "Assistant: %r -> %s (which document)", message[:80], target.intent.value
                    )
                    return target
            if current and self._edits is not None and self._edits(current, message):
                logger.info("Assistant: %r -> change_artifact (the open document's)", message[:80])
                return Plan(Intent.CHANGE_ARTIFACT, message, brief=message.strip())
            if current and not into_house_style(body):
                # "unstyle it", "remove the styling": the open document, plain (Ali,
                # 2026-11-05: answered in words, it claimed to restyle it).
                asked = "?" in message or _QUESTION.match(body) is not None
                if style_said(body) == "plain" and _NEW_ONE.search(body) is None and not asked:
                    return Plan(Intent.CHANGE_ARTIFACT, message, brief=message.strip())
                changed = self._changes_current(_Read.of(_respelled(message)), message)
                if changed is not None:
                    logger.info("Assistant: %r -> change_artifact", message[:80])
                    return changed
            looked = self._look_asked(_Read.of(_respelled(message)), message, current)
            if looked is not None:
                logger.info("Assistant: %r -> %s (a look)", message[:80], looked.intent.value)
                return looked
            planned = _with_context(self._plan(message, history, attached), message, history)
            if (
                planned.intent is Intent.ASK
                and _asks_new_document(read)
                and not _TO_COPY.search(message)
            ):
                # «أنشئ مستندًا باللغة العربية بعنوان ...» with its list of what it must
                # hold: a document to make, not a question (Ali, 2026-11-09: it was
                # written in the chat, then had to be asked for again as a Word file).
                return Plan(
                    Intent.MAKE_DOCUMENT,
                    message,
                    brief=message.strip(),
                    make_format=_make_format(_fold(message)),
                )
            return planned
        finally:
            _FOCUS.reset(token)

    def _look_asked(self, read: _Read, typed: str, current: str | None) -> Plan | None:
        """A change of look, in any words -- "make the headers black", «اجعل العناوين
        سوداء», "font Arial 12", "undo" -- of the document open beside the chat; or of a
        template or document the request names ("make the headers of my cv template
        black", "change the font of the lease to Arial"); or, with neither, of one to pick
        (Ali, 2026-11-06: "i want to be able to edit template and document styling by
        prompts"). "modify the cv template", with no change said, opens it to change.
        Not a new document with a look ("make a cv with black headings"), the app's own
        settings, the house style, or a question."""
        from offline_analyzer.services.house_style import look_of

        body = read.body
        if (
            not body
            or read.question_mark
            or (_QUESTION.match(body) and not _LOOK_ASKING.match(body))
        ):
            return None
        if into_house_style(body) or _setting(body) is not None or _SWITCH_THEME.match(body):
            return None
        if _HOUSE_STYLE.search(body):
            return None  # "change my house style to Calibri": the house style itself
        if _asks_new_document(read):
            return None
        if _STATES.search(body):
            return None  # "the report is in Arial": said about it, not asked
        look = look_of(_without_colour_names(typed))
        template = self._template_named(read)
        if not look:
            if current and _UNDOING.match(body):
                return Plan(Intent.CHANGE_ARTIFACT, typed, brief=typed.strip())
            if _MODIFYING.match(body) and (template is not None or _A_TEMPLATE_SAID.search(body)):
                # "modify the cv template", "modify a template": open it to change.
                return Plan(
                    Intent.RESTYLE,
                    typed,
                    brief=typed.strip(),
                    template_id=template[0] if template else None,
                    template_name=template[1] if template else None,
                    look={},
                )
            return None
        document = None if template is not None else self._mentioned(body)
        if template is not None:
            return Plan(
                Intent.RESTYLE,
                typed,
                brief=typed.strip(),
                template_id=template[0],
                template_name=template[1],
                look=look,
            )
        if document is not None and not (current and _POINTING.search(body)):
            return Plan(
                Intent.RESTYLE,
                typed,
                brief=typed.strip(),
                document_id=document[0],
                document_title=document[1],
                look=look,
            )
        if current:
            return Plan(Intent.CHANGE_ARTIFACT, typed, brief=typed.strip())
        return Plan(Intent.RESTYLE, typed, brief=typed.strip(), look=look)

    def _template_named(self, read: _Read) -> tuple[str, str] | None:
        """The one library template a request names, with the word "template" (or
        «قالب», «نموذج») said: "my cv template", "the cover letter template"."""
        if not _TEMPLATE_NOUN.search(read.body):
            return None
        matched = _match_templates(_content(read.body), self._templates())
        if len(matched) > 1:
            # "my cv template" with "CV" and "السيرة الذاتية" (of the CV category): the
            # one whose own name is said.
            said = [m for m in matched if re.search(rf"\b{re.escape(_fold(m[1]))}\b", read.body)]
            matched = said or matched
        return matched[0] if len(matched) == 1 else None

    def _plan(
        self,
        message: str,
        history: Sequence[ChatMessage],
        attached: Sequence[tuple[str, Path]],
    ) -> Plan:
        """What `message` asks for. `history` is the conversation before it, oldest
        first: a short follow-up ("as jsonl", "the modern one") completes the request
        before it, "fill it" means the template it was about, and the model reads it
        when it is asked. `attached` gives (name, path) of the files attached to the
        chat, oldest first: "fill it" after sending one is that file."""
        read = _Read.of(_respelled(message))
        around = _Around(tuple(history), tuple(attached))
        picked = (
            self._style_answered(read, around)
            or self._which_answered(read, around)
            or self._picked(read, around)
            or self._confirmed(read, around)
            or self._corrected(read, around)
            or self._about_the_file(read, around)
        )
        if picked is not None:
            logger.info("Assistant: %r -> %s (in context)", message[:80], picked.intent.value)
            # "send me the last response as an .md file" after a reply naming a document:
            # the response, not the document it named.
            return replace(_last_answer(picked, read, around), said=message)
        found = self._sort(read, history)
        if isinstance(found, Intent):
            plan = self._settle(self._build(found, read, _Hint(), around), read, around)
        else:
            plan = self._unsure(found, read, around)
        logger.info("Assistant: %r -> %s", message[:80], plan.intent.value)
        if plan.intent is Intent.MAKE_DOCUMENT:  # the request as typed, not respelled
            plan = replace(plan, brief=message.strip())
        if plan.intent in _MADE and plan.style is None:
            plan = replace(plan, style=style_said(read.body))
        if plan.intent is Intent.ASK and not _QUESTION.match(read.body):
            plan = replace(plan, answer_as=_answer_format(read.body))
        plan = _last_answer(plan, read, around)
        if plan.intent in (Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT) and _INTERVIEW.search(
            read.body
        ):
            # "ask me some questions, and when the answers are final create it": asked
            # first, in the box under the chat, then made.
            plan = replace(plan, intent=Intent.MAKE_DOCUMENT, interview=True, brief=message.strip())
        return replace(plan, said=message)

    # --- which document ------------------------------------------------------------

    def _interview_answered(self, read: _Read, around: _Around) -> Plan | None:
        """The answers to the questions asked before making a document: the request
        asked then, made now with them."""
        history = around.history
        reply = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
        if not reply or _INTERVIEW_ASKED.search(reply) is None:
            return None
        body = read.typed.strip()
        sent = _ANSWERS_SENT.match(body) is not None
        if not body or (read.question_mark and not sent):
            return None
        if not sent and self._rules_only(body, _Around(())).intent is not Intent.ASK:
            return None  # a request of its own: "export my documents"
        asked = next(
            (
                m["content"]
                for m in reversed(history)
                if m["role"] == "user" and m["content"].strip()
            ),
            "",
        )
        if not asked:
            return None
        request = _INTERVIEW.sub("", asked).strip(" ,.;") or asked
        answers = _ANSWERS_SENT.sub("", body).strip()
        return Plan(
            Intent.MAKE_DOCUMENT,
            body,
            brief=f"{request}\n\nWhat they told me:\n{answers}",
            make_format=_make_format(_fold(asked)),
            style=style_said(_fold(asked)),
        )

    def _undo_copy(self, read: _Read, typed: str) -> Plan | None:
        """ "no, not on lease_ar, undo what you did": the changed copy the chat made of
        it, taken away (the document itself was never changed)."""
        body = read.body
        if not re.search(r"\b(?:undo|revert|take\s+(?:it|that)\s+back|remove\s+what)\b", body):
            return None
        for title, path in self._artifacts():
            if not title.endswith("(changed)"):
                continue
            base = title[: -len("(changed)")].strip().casefold()
            if base and re.search(rf"(?<!\w){re.escape(base)}(?!\w)", body):
                return Plan(Intent.CHANGE_ARTIFACT, typed, brief="undo", target=path)
        return None

    def _artifact_chosen(self, typed: str) -> Plan | None:
        """ "In C++ Project Proposal: add a page break after budget" -- the answer to
        "which document?": that document, changed."""
        found = _IN_DOCUMENT.match(typed.strip())
        if found is None:
            return None
        title = found.group("title").strip().casefold()
        for name, path in self._artifacts():
            if name.strip().casefold() == title or path.stem.casefold() == title:
                rest = found.group("rest").strip()
                return Plan(Intent.CHANGE_ARTIFACT, typed, brief=rest, target=path)
        return None

    def _which_document(
        self, read: _Read, typed: str, history: Sequence[ChatMessage], current: str
    ) -> Plan | None:
        """With a document open: a change asked of another of the person's documents
        ("make my cv one page" with the proposal open) -- that one; or, when it cannot be
        told whether the open one, another, or a new document is meant, the model asked,
        and when it cannot tell either, the person (Ali, 2026-11-09)."""
        body = _LEADING_FILLER.sub("", read.body)
        if not body or read.question_mark or _QUESTION.match(body):
            return None
        if not (_REVISING.match(body) or _MODIFYING.match(body)):
            return None
        if _POINTING.search(body) or _UNDOING.match(body):
            return None  # "make it one page", "this", "undo": the open one
        kinds = _kinds_said(body) - _title_words(Path(current).stem)
        if kinds and _MAKES_THE_KIND.match(body):
            # "make the cover letter now" with a form open: a cover letter, made -- not
            # the one another chat made (Ali, 2026-11-09).
            return Plan(Intent.MAKE_DOCUMENT, typed, brief=typed.strip())
        others = [(t, p) for t, p in self._artifacts() if p.name != current and p.is_file()]
        named = _documents_named(body, others, current)
        if len(named) == 1:
            return Plan(Intent.CHANGE_ARTIFACT, typed, brief=typed.strip(), target=named[0][1])
        if len(named) > 1:
            return _which_one(typed, named, current)
        nouns = _kinds_said(body) - _title_words(Path(current).stem)
        if not nouns:
            return None  # nothing said of another kind of document: the open one
        # "make the cv one page" with a proposal open and no CV made: which one?
        guess = self._document_by_model(typed, history, current, others)
        if guess == "open":
            return None
        if guess == "new":
            return Plan(Intent.MAKE_DOCUMENT, typed, brief=typed.strip())
        if guess is not None:
            path = next((p for t, p in others if t == guess), None)
            if path is not None:
                return Plan(Intent.CHANGE_ARTIFACT, typed, brief=typed.strip(), target=path)
        return _which_one(typed, [], current, offer_new=True)

    def _document_by_model(
        self,
        typed: str,
        history: Sequence[ChatMessage],
        current: str,
        others: Sequence[tuple[str, Path]],
    ) -> str | None:
        """The model's reading: "open", "new", another document's title, or None when it
        cannot tell (or there is no model)."""
        if self._model is None:
            return None
        titles = [t for t, _ in others[:12]]
        prompt = (
            f'A document is open beside the chat: "{Path(current).stem}".\n'
            "Other documents made in this chat app: "
            + (", ".join(f'"{t}"' for t in titles) or "(none)")
            + f"\n\nThe conversation so far:\n{_history(history)}\n\n"
            f'The person now writes: "{typed.strip()}"\n\n'
            'Is this a change to the open document ("open"), a request for a new, different '
            'document ("new"), a change to one of the other documents (its title), or can you '
            'not tell ("ask")? Answer {"target": ...}.'
        )
        schema: dict[str, object] = {
            "type": "object",
            "properties": {"target": {"type": "string", "enum": ["open", "new", "ask", *titles]}},
            "required": ["target"],
        }
        try:
            raw = self._model.chat(
                [{"role": "user", "content": prompt}],
                json_schema=schema,
                max_tokens=64,
                temperature=0.0,
                think=False,
            )
            said = json.loads(raw)
        except Exception:  # the model is a help here, never a must
            logger.exception("Telling which document is meant failed; asking instead")
            return None
        target = said.get("target") if isinstance(said, dict) else None
        if not isinstance(target, str) or target == "ask":
            return None
        return target

    # --- deciding -------------------------------------------------------------------

    def _sort(self, read: _Read, history: Sequence[ChatMessage]) -> Intent | _Unsure:
        """The rules' reading: an intent, or how sure they are that it is a request."""
        body = read.body
        if not body:
            return Intent.ASK
        # "can I have a copy of ...": the asking was the politeness, not a question.
        question = _QUESTION.match(body) is not None and not (read.polite and _HAVING.match(body))
        # "Do GymBuddy's documents agree on ...?": a "do" asked with a question mark (the
        # analysis benchmark, 2026-11-10: it was a document to write).
        question = question or (read.question_mark and body.startswith("do "))
        # "fill me in on the meeting", "is there a way to make my own templates?",
        # "reorganize that as a table": a question, a how-to, the last answer reshaped.
        if _ANSWER_ONLY.match(body) or (question and _HOW_TO.match(body)):
            return Intent.ASK
        # «رتّبلي بالتواريخ محطات البرنامج», "put these events in chronological order":
        # what happened when, answered in the chat -- not files organised by date.
        if _in_date_order(body):
            return Intent.ASK
        # "how do my documents relate?" is asked as a question and answered as a report.
        if _correlates(read):
            return Intent.CORRELATE
        if _WHERE.match(body) and _screen(body) is not None:
            return Intent.OPEN_SCREEN  # "where is the templates page?"
        if _WAITING_IN.match(body) or _BARE_SCREEN.fullmatch(body):
            return Intent.OPEN_SCREEN  # "what's waiting in needs review?", "my saved searches"
        if _IF_NOT_MAKE.search(body):
            return Intent.DESIGN_TEMPLATE
        if _WHERE_FILE.match(body) and history:
            return Intent.SEND_FILE
        # "turn my offer letter into a template", "can my CV be one of my templates?":
        # a file of theirs kept as a template, asked or told.
        if _AS_TEMPLATE.search(body):
            return Intent.ADD_TEMPLATE
        if _lists_templates(body, question):
            return Intent.LIST_TEMPLATES
        if question:
            return Intent.ASK
        action = self._action(read, history)
        if action is not None:
            return action
        if _ASKING.match(body) or (read.question_mark and not read.polite):
            return Intent.ASK
        return "request" if read.polite or _DOING.match(body) else "statement"

    def _action(self, read: _Read, history: Sequence[ChatMessage]) -> Intent | None:
        """The action a message starts with, in the order that settles overlaps:
        "export the CV template" is a template's file before it is an export, "make
        it dark" a setting before it is a document to make."""
        body = read.body
        if _setting(body) is not None or _SWITCH_THEME.match(body):
            return Intent.SETTING
        if _undoes(body, history):
            return Intent.UNDO_ORGANIZE
        # "convert it into my house style", "use my house style on it": a restyle -- not
        # the House style command (it said "Done: House style.", Ali 2026-11-05).
        if into_house_style(body):
            return Intent.RESTYLE
        # "change the category of the lease to Contract", "the lease is a contract".
        if self._category_meant(read, history) is not None:
            return Intent.SET_CATEGORY
        # "change language", "switch the theme": which one is asked.
        if _SETTING_ONLY.fullmatch(body):
            return Intent.SETTING
        # "rename the loan offer to ...", "change the title of the invoice to ...".
        if self._rename_meant(read) is not None:
            return Intent.RENAME_DOCUMENT
        # "remove the invoice from my library" -- but "remove the last paragraph from
        # the minutes" is a change to it.
        if self._deletes(read, history):
            return Intent.DELETE_DOCUMENT
        # "do something with the engagement letter": not the Cover letter template --
        # what to do with that document is the model's to read, or asked.
        vague = _NO_ACTION.match(body)
        if vague is not None and self._mentioned(body[vague.end() :]) is not None:
            return None
        if _screen(body) is not None:
            return Intent.OPEN_SCREEN
        if _FROM_LIST.search(body) and (
            _FILLING.match(body)
            or _MERGE.search(body)
            or (_EACH.search(body) and _match_templates(_content(body), self._templates()))
        ):
            return Intent.FILL_FROM_LIST
        if _makes_document(read) or _names_new_document(read):
            return Intent.MAKE_DOCUMENT
        if _designs(read):
            return Intent.DESIGN_TEMPLATE
        if _EXTRACTING.match(body) and _TEMPLATE_NOUN.search(body):
            return Intent.EXTRACT_TEMPLATE
        if self._wants_blank(read):
            return Intent.EXTRACT_TEMPLATE
        if _restyles(body):
            return Intent.RESTYLE
        if _adds_template(body):
            return Intent.ADD_TEMPLATE
        if self._sends(read, history):
            return Intent.SEND_FILE
        if self._rewrite_meant(read) is not None:
            return Intent.REWRITE_DOCUMENT
        # "organize this document's content": one document's own parts, not folders.
        if _organizes_content(body):
            return Intent.REWRITE_DOCUMENT
        if self._edit_meant(read, history) is not None:
            return Intent.EDIT_DOCUMENT
        if _IMPORTING.match(body) or (
            _ADDING.match(body) and (_FILES_NAMED.search(body) or _INTO_APP.search(body))
        ):
            return Intent.IMPORT
        # A step further on: "open my Downloads and take everything in it", "I want to
        # analyze my documents in excel, export them", "make X and fill this template".
        steps = _steps(body)
        if any(_fills(body, start, end) for start, end in steps):
            return Intent.WRITE_DOCUMENT
        if any(_TAKING_ALL.match(body, start) for start, _ in steps[1:]):
            return Intent.IMPORT
        if any(_exports(body[start:end]) for start, end in steps[1:]):
            return Intent.EXPORT
        if _exports(body):
            return Intent.EXPORT
        if _organizes(body):
            return Intent.ORGANIZE
        if _searches(body):
            return Intent.SEARCH
        if _READ_MYSELF.match(_fold(read.typed)) and self._best_document(
            _READ_MYSELF.sub("", _fold(read.typed))
        ):
            return Intent.OPEN_DOCUMENT
        writing = self._writes(read)
        if writing is not None:
            return writing
        if self._named_first(read) or _NEEDS_DOCUMENT.search(body):
            return Intent.WRITE_DOCUMENT
        if _OPENING.match(body):
            # "open ..." means a document even when none matches (the window asks
            # which); "show me ..." only when it names one: "show me the rent clause"
            # is a question, and so is "open questions in the minutes?".
            if self._names_document(read):
                return Intent.OPEN_DOCUMENT
            if _STRICT_OPENING.match(body) and not read.question_mark:
                return Intent.OPEN_DOCUMENT
        # Last: one of the app's own commands, said by its name ("check health again").
        if self._command_meant(read) is not None:
            return Intent.RUN_COMMAND
        return None

    def _named_first(self, read: _Read) -> bool:
        """A message that starts by naming one template: "java proposal for a library
        management system", "the classic cv pls. new job: ...", "my CV needs updating"."""
        body = read.body
        head = re.split(r"\s+(?:for|about|with|on)\s+|[.,:;!]|\s+(?:needs?|pls|please)\b", body)[0]
        words = _content(head)
        if not words or len(words) > _HEAD_WORDS:
            return False
        matched = _match_templates(words, self._templates())
        if len(matched) != 1:
            return False
        name_words = _name_words(matched[0][1])
        return words <= _said(words, name_words | {_stem("cv")})

    def _writes(self, read: _Read) -> Intent | None:
        """WRITE_DOCUMENT for "write a proposal", "fill my CV", "I need a CV"; ASK for
        "write a summary of ...", which the chat writes from the documents."""
        body = read.body
        if _FILLING_IN.match(body):
            return Intent.WRITE_DOCUMENT
        verb = _WRITING.match(body)
        # "I need a CV": a noun after the wanting. Not "I want to analyze my documents":
        # a verb after it is that verb's request.
        if verb is None and read.wants and not (_ASKING.match(body) or _DOING.match(body)):
            verb = _ARTICLE.match(body)
        if verb is None:
            return None
        rest = body[verb.end() :]
        answer = _ANSWER_NOUN.search(rest)
        document = _DOCUMENT_NOUN.search(rest)
        # The kind of document is what is made, near the verb: "write a cover letter",
        # "prepare the quarterly financial report" -- not "make a decision about the
        # contracts".
        # The look and the format do not push the noun away: "create me a plain word
        # document" makes a document as "create me a document" does.
        between = (
            [w for w in _words(rest[: document.start()]) if w not in _LOOK_AND_FORMAT]
            if document
            else []
        )
        if document is not None and len(between) > _NOUN_WITHIN:
            document = None
        if answer is not None and (document is None or answer.start() <= document.start()):
            return Intent.ASK
        templated = _match_templates(_content(rest), self._templates())
        # "create me a word document listing 7 facts about lebanon": no template of
        # theirs is that -- the answer, written and handed over as a Word file (Ali,
        # 2026-11-05: it offered the templates).
        if not templated and _answer_format(body) is not None and _HOLDING.search(rest):
            return Intent.MAKE_DOCUMENT
        if document is not None or templated:
            return Intent.WRITE_DOCUMENT
        return None

    def _unsure(self, found: _Unsure, read: _Read, around: _Around) -> Plan:
        """Neither a question nor a request the rules know: a follow-up to the request
        before it, else the model's reading of a request, else a question."""
        follow = self._follow_up(read, around)
        if follow is not None:
            return follow
        # "do something with the lease", "the loan offer file": what to do with it is
        # asked -- when the model cannot tell either (Ali, 2026-11-05: "if something is
        # not clear for the model let it ask").
        vague = self._vague(read, around.history)
        unclear = vague or Plan(Intent.ASK, read.typed)
        # "write the key dates of the lease to a text file": an answer, as a file -- not
        # the model's to read as an export of the library.
        if vague is None and _answer_format(read.body) is not None:
            return unclear
        # "update me on the lease", "add more detail to your answer": said to the chat
        # about what it says -- measured (2026-11-05), the model asked about both.
        if vague is None and (_TELL_ME.match(read.body) or _YOUR_ANSWER.search(read.body)):
            return unclear
        if found == "request" and self._model is not None:
            hint = self._consult(read, around.history)
            if hint is not None and hint.intent is Intent.CLARIFY:
                asked = _model_question(hint.question, hint.choices)
                if vague is not None and (asked is None or not asked.choices):
                    return vague  # the document's own choices, rather than none
                # Measured (2026-11-05): the model asked about "make it shorter" and
                # "add more detail to your answer" -- the last answer, reworked. Asked
                # only about a document named, or a first message.
                if around.history and self._mentioned(read.body) is None:
                    return unclear
                if asked is not None:
                    logger.info("Assistant: the model asks about %r", read.typed[:80])
                    return replace(asked, said=read.typed)
                return unclear
            if hint is not None and hint.intent is not None:
                if not _plausible(hint.intent, read, around.history):
                    logger.info(
                        "Assistant: the model's %s for %r does not hold",
                        hint.intent,
                        read.typed[:80],
                    )
                    return unclear
                plan = self._build(hint.intent, read, hint, around)
                if (
                    hint.intent in _CHANGES_A_DOCUMENT
                    and plan.document_title
                    and not _named_in(plan.document_title, read.body, around.history)
                ):
                    # Measured (Ali, 2026-11-09): "add jnah to beirut", said of a letter in
                    # the chat, changed lease_ar -- a document nobody named.
                    logger.info(
                        "Assistant: the model's %s names %r, which nobody said",
                        hint.intent,
                        plan.document_title,
                    )
                    return unclear
                logger.info("Assistant: the model read %r as %s", read.typed[:80], hint.intent)
                return plan
        return unclear

    @staticmethod
    def asks_document(message: str) -> bool:
        """Whether `message` asks for a document to be made, anywhere in it -- quick, by
        rule: what decides that a message sent with files goes to the assistant."""
        return _asks_within(_Read.of(_respelled(message)), message)

    def understood(self, message: str, history: Sequence[ChatMessage] = ()) -> Plan:
        """The rules' reading alone, with no model: quick enough for every message typed
        while the chat is asking about a document's fields -- an answer, or a request of
        its own ("export my documents")."""
        return self._rules_only(message, _Around(tuple(history)))

    def _picked(self, read: _Read, around: _Around) -> Plan | None:
        """A choice from what the chat just offered or listed: "the modern one", "fill
        the second one, I'm a nurse now", "open the first one", "the arabic one", "ok
        open it" -- read against the names in the last reply, with what was asked
        before it."""
        history = around.history
        body = read.body
        if not history or len(_words(body)) > _PICK_WORDS or not _PICKING.search(body):
            return None
        reply = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
        asked = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
        offered = self._offered(reply)
        if not offered and _TEMPLATE_NOUN.search(_fold(reply)):
            # "Which template would you like?": any of them can be picked by name.
            offered = [("template", i, n) for i, n, _ in self._templates()]
        choice = _choose(body, offered)
        if choice is None and _IT_ALONE.search(body):
            # "ok open it" after an answer about the lease: the document asked about.
            choice = self._asked_about(asked)
        if choice is None:
            return None
        kind, found_id, name = choice
        earlier = _Around(tuple(history[:-2]), around.attached)
        before = self._rules_only(asked, earlier) if asked else None
        intent = _own_intent(body) or (before.intent if before is not None else Intent.ASK)
        if kind == "template":
            if intent not in _TEMPLATE_INTENTS:
                intent = Intent.WRITE_DOCUMENT
            comma = re.split(r"[,،]\s*", read.typed, maxsplit=1)
            brief = comma[1].strip() if len(comma) == 2 else (before.brief if before else "")
            return Plan(intent, read.typed, template_id=found_id, template_name=name, brief=brief)
        if intent not in (Intent.SEND_FILE, Intent.REWRITE_DOCUMENT, Intent.OPEN_DOCUMENT):
            intent = Intent.OPEN_DOCUMENT
        started = kind == "project"
        return Plan(
            intent,
            read.typed,
            document_id=None if started else found_id,
            project_id=found_id if started else None,
            document_title=name,
            file_format=_file_format(body) if intent is Intent.SEND_FILE else None,
        )

    def _confirmed(self, read: _Read, around: _Around) -> Plan | None:
        """Yes to what the chat offered: "sure go ahead" after "Want me to organize them
        into folders by category?", "إيه يلا" after "بدك صمّملك واحد؟"."""
        history = around.history
        if not history or not _CONFIRMING.fullmatch(_fold(read.typed).strip(" .!?؟,،")):
            return None
        reply = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
        offers = list(_OFFER.finditer(_fold(reply)))
        if not offers:
            return None
        offer = re.split(r"\s+(?:or|او)\s+|[,،]\s*(?:or|او)\s+", offers[-1].group(1))[0]
        if _TEMPLATE_NOUN.search(reply) and not _TEMPLATE_NOUN.search(offer):
            offer += " template"  # "design one" said of a template
        plan = self._rules_only(_split_for_me(offer.replace("لك ", "لي ")), around)
        if plan.intent is Intent.ASK:
            return None
        if plan.intent is Intent.DESIGN_TEMPLATE:
            asked = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
            return replace(plan, description=asked.strip() or plan.description)
        return plan

    def _corrected(self, read: _Read, around: _Around) -> Plan | None:
        """The request before, put right or done again: "actually I wanted them moved, not
        copied", "no, the other one", "do the same for desktop", "now a cover letter for
        each"."""
        history = around.history
        asked = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
        if not asked:
            return None
        body = read.body
        earlier = _Around(tuple(history[:-2]), around.attached)
        before = self._rules_only(asked, earlier)
        if _MOVE_INSTEAD.search(body) and before.intent is Intent.ORGANIZE:
            return replace(before, move=True)
        if _OTHER_ONE.search(body) and before.intent in _TEMPLATE_INTENTS:
            reply = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
            named = {name for _, _, name in self._offered(reply)}
            others = [n for n in before.options if n not in named] if named else []
            if len(others) == 1:
                found = next(i for i, n, _ in self._templates() if n == others[0])
                return replace(before, template_id=found, template_name=others[0], options=())
        same = _SAME_FOR.match(body)
        if same is not None and before.intent is not Intent.ASK:
            return self._same_for(before, read, same.start("what"))
        # "now a cover letter for each" after a list was filled, or a sheet was sent and
        # talked about.
        sheet = any(n.lower().endswith((".xlsx", ".xls", ".csv")) for n, _ in around.attached)
        listed = any(_LIST_WORD.search(_fold(m["content"])) for m in history[-2:])
        if _FOR_EACH_AGAIN.search(body) and (
            before.intent is Intent.FILL_FROM_LIST or sheet or listed
        ):
            plan = self._with_template(
                Plan(Intent.FILL_FROM_LIST, read.typed), read, _Hint(), around
            )
            return plan if plan.template_id else None
        return None

    def _same_for(self, before: Plan, read: _Read, at: int) -> Plan | None:
        """The request before, for something else: "do the same for desktop" after an
        import, "do the same to the lease" after a restyle."""
        what = read.cut(at)
        part = _Read.of(what)
        if before.intent is Intent.IMPORT:
            folder = self._folder(part)
            return replace(before, folder=folder, files=()) if folder else None
        if before.intent in (Intent.EXPORT, Intent.ORGANIZE):
            category = self._category(part.body)
            return replace(before, category=category, scope="category") if category else None
        if before.intent in (
            Intent.RESTYLE,
            Intent.SEND_FILE,
            Intent.REWRITE_DOCUMENT,
            Intent.OPEN_DOCUMENT,
        ):
            found = self._best_document(" ".join(sorted(_content(part.body))))
            if found is None:
                return None
            return replace(before, document_id=found[0], document_title=found[1], files=())
        return None

    def _about_the_file(self, read: _Read, around: _Around) -> Plan | None:
        """Something to do with the file sent to the chat: "put this one with the others"
        (into the library), "save this as a template", "brand this doc", "keep it, I'll
        reuse it"."""
        if not around.attached:
            return None
        body = read.body
        if not (_POINTING.search(body) or _points_at_template(body)):
            return None
        name, path = around.attached[-1]
        if _FILLING_IN.match(body) or _fills(body, 0, len(body)):
            return None  # "fill it ..." is writing, read as it always is
        if _AS_TEMPLATE.search(body) or _adds_template(body) or _KEEP_REUSE.search(body):
            return Plan(Intent.ADD_TEMPLATE, read.typed, template_name=name, template_file=path)
        if _restyles(body) or _HOUSE_STYLE.search(body):
            return Plan(Intent.RESTYLE, read.typed, files=(path,))
        if (_PUTTING.match(body) or _ADDING.match(body)) and _WITH_OTHERS.search(body):
            return Plan(Intent.IMPORT, read.typed, files=(path,))
        return None

    def _object_document(self, read: _Read) -> tuple[str, str, bool] | None:
        """The library document a request is about, its own words apart from the
        request's: "restyle the bank loan offer", "use Rami's employment contract as a
        template for future hires"."""
        body = read.body
        cut = _AS_TEMPLATE.search(body) or _TEMPLATE_NOUN.search(body)
        text = _PURPOSE.sub("", body[: cut.start()] if cut else body)
        words = [
            w
            for w in _words(text)
            if len(w) > 1 and _stem(w) not in _FILLER and _stem(w) not in _STYLE_WORDS
        ]
        found = self._best_document(" ".join(words)) if words else None
        return found if found is not None and not found[2] else None

    def _offered(self, reply: str) -> list[tuple[str, str, str]]:
        """The templates and documents a reply names, in the order it names them, as
        (kind, id, name)."""
        folded = _fold(reply)
        named: list[tuple[int, tuple[str, str, str]]] = []
        candidates = [("template", i, n) for i, n, _ in self._templates()]
        candidates += [("document", i, t) for i, t in self._documents()]
        candidates += [("project", i, n) for i, n in self._projects()]
        for kind, found_id, name in candidates:
            at = folded.find(_fold(name))
            if at >= 0 and name.strip():
                named.append((at, (kind, found_id, name)))
        # "CV (modern)" holds "CV": a name inside a longer one named there is not
        # named on its own.
        kept = [
            (at, item)
            for at, item in named
            if not any(
                len(other[2]) > len(item[2])
                and o_at <= at
                and at + len(item[2]) <= o_at + len(other[2])
                for o_at, other in named
            )
        ]
        return [item for _, item in sorted(kept)]

    def _asked_about(self, asked: str) -> tuple[str, str, str] | None:
        """The one document a question was about: the title sharing most of its words."""
        words = _content(_fold(asked))
        scored = [
            (len(words & _name_words(title)), ("document", i, title))
            for i, title in self._documents()
        ]
        scored = [item for item in scored if item[0]]
        if not scored:
            return None
        top = max(n for n, _ in scored)
        best = [item for n, item in scored if n == top]
        return best[0] if len(best) == 1 else None

    def _follow_up(self, read: _Read, around: _Around) -> Plan | None:
        """A short message that adds a detail to the request just before it: "as
        jsonl" after "export the contracts", "the modern one" after "fill my CV". Read
        as the two together; kept only when it adds something and loses nothing, so
        "thanks" after an export is not a second export."""
        history = around.history
        previous = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
        words = _words(read.body)
        if not previous or not words or len(words) > _FOLLOW_UP_WORDS or read.question_mark:
            return None
        if _QUESTION_WORD.search(read.body):
            return None
        before = self._rules_only(previous, around)
        if before.intent is Intent.ASK:
            return None
        after = self._rules_only(f"{previous.rstrip(' .!?؟')} {read.typed.strip()}", around)
        if after.intent is not before.intent or _loses(before, after):
            return None
        if replace(after, said="") == replace(before, said=""):
            return None
        return replace(after, said=read.typed)

    def _rules_only(self, message: str, around: _Around) -> Plan:
        read = _Read.of(_respelled(message))
        found = self._sort(read, around.history)
        if not isinstance(found, Intent):
            return Plan(Intent.ASK, message)
        return self._build(found, read, _Hint(), around)

    def _settle(self, plan: Plan, read: _Read, around: _Around) -> Plan:
        """A detail the rules could not find, asked of the model when the message
        says more than they understood: a template named in other words ("something
        for my graduation project"), a category in other words ("the leases")."""
        if self._model is None:
            return plan
        # Only when nothing matched: between several that did ("CV" -> two CVs) the
        # person chooses, not the model.
        wants_template = (
            plan.intent in _TEMPLATE_INTENTS
            and plan.template_id is None
            and plan.template_file is None
            and len(plan.options) > 1
            and not _match_templates(_content(read.body), self._templates())
        )
        wants_category = (
            plan.intent in (Intent.EXPORT, Intent.ORGANIZE)
            and plan.category is None
            and plan.scope == "all"
            and bool(self._categories())
        )
        # "write a document", "export everything as csv": nothing left to ask about.
        if not (wants_template or wants_category) or not _content(read.body):
            return plan
        hint = self._consult(read, around.history)
        if hint is None:
            return plan
        if wants_template:
            return self._build(plan.intent, read, _Hint(template=hint.template), around)
        return self._build(plan.intent, read, _Hint(category=hint.category), around)

    # --- the details ----------------------------------------------------------------

    def _build(self, intent: Intent, read: _Read, hint: _Hint, around: _Around) -> Plan:
        """The Plan for `intent`, its details read from the message, and what the
        model said (`hint`) where the message alone did not tell -- each checked."""
        said, body = read.typed, read.body
        if intent in _TEMPLATE_INTENTS:
            folder = self._folder(read) if intent is not Intent.WRITE_DOCUMENT else None
            return self._with_template(Plan(intent, said, folder=folder), read, hint, around)
        if intent is Intent.DESIGN_TEMPLATE:
            # The model's description only when it is the person's words: qwen2.5 gave
            # an English request a prompt example's Arabic one.
            told = hint.description if _said_in(hint.description, body) else ""
            return Plan(
                intent,
                said,
                description=_description(read) or told or said.strip(),
                category=self._category(body),
            )
        if intent is Intent.IMPORT:
            folder = self._folder(read) or self._folder_named(hint.folder)
            return Plan(intent, said, folder=folder, files=self._files(read))
        if intent is Intent.RESTYLE:
            document = self._object_document(read)
            return Plan(
                intent,
                said,
                files=self._files(read),
                document_id=document[0] if document else None,
                document_title=document[1] if document else None,
            )
        if intent is Intent.ADD_TEMPLATE:
            document = self._object_document(read)
            return Plan(
                intent,
                said,
                files=self._files(read),
                folder=self._folder(read),
                document_id=document[0] if document else None,
                document_title=document[1] if document else None,
            )
        if intent is Intent.EXPORT:
            category = self._category(body) or self._known_category(hint.category)
            scope = _scope(body) or ("category" if category else _valid_scope(hint.scope))
            if scope == "category" and category is None:
                scope = "all"
            return Plan(
                intent,
                said,
                category=category,
                scope=scope,
                format=_format(body) or _valid_format(hint.format),
                # Left out only when the message limits it somehow ("not the text",
                # "only the titles"): a model said so of "all my data as Excel".
                with_text=_NO_TEXT.search(body) is None
                and not (hint.with_text is False and _LIMITS.search(body)),
            )
        if intent is Intent.ORGANIZE:
            category = self._category(body) or self._known_category(hint.category)
            # Moved only when the message says so in some way; copying is the default,
            # and a model read "each file goes to its year's folder" as a move.
            moving = _MOVE.search(body) is not None or (
                hint.move and _MOVE_SAID.search(body) is not None
            )
            return Plan(
                intent,
                said,
                category=category,
                scope="category" if category else "all",
                move=moving and not _NOT_MOVING.search(body),
            )
        if intent is Intent.SETTING and _SWITCH_THEME.match(body):
            return Plan(intent, said, setting="theme", value="dark")
        if intent is Intent.SETTING and _SETTING_ONLY.fullmatch(body):
            which: Literal["theme", "language"] = (
                "language" if _LANGUAGE_NOUN.search(body) else "theme"
            )
            return Plan(intent, said, setting=which)
        if intent is Intent.SETTING:
            from_model = _valid_setting(hint.setting, hint.value)
            if from_model and from_model[0] == "language" and not _LANGUAGE.search(body):
                from_model = None  # a language the message never named
            found = _setting(body) or from_model
            if found is None:
                return Plan(intent, said)
            setting, value = found
            return Plan(intent, said, setting=setting, value=value)
        if intent is Intent.OPEN_DOCUMENT:
            reference = _reference(read) or hint.document.strip()
            match = self._best_document(reference) or self._best_document(hint.document)
            if match is not None and match[2]:
                return Plan(
                    intent, said, project_id=match[0], document_title=match[1], query=reference
                )
            return Plan(
                intent,
                said,
                document_id=match[0] if match else None,
                document_title=match[1] if match else None,
                query=reference,
            )
        if intent is Intent.SEARCH:
            # The model's query when it is made of the message's words, else the
            # message itself: the search reads meaning as well as words.
            told = ""
            if hint.intent is not None:
                told = hint.query if _said_in(hint.query, body) else said.strip()
            query = _query(read) or told
            if not query:
                return Plan(Intent.OPEN_SCREEN, said, screen="search")
            return Plan(intent, said, query=query, category=self._category(body))
        if intent is Intent.OPEN_SCREEN:
            screen = _screen(body) or (hint.screen if hint.screen in SCREENS else None)
            return Plan(intent, said, screen=screen) if screen else Plan(Intent.ASK, said)
        if intent is Intent.REWRITE_DOCUMENT:
            target = self._rewrite_meant(read) or self._best_document(hint.document)
            if target is None:  # "organize this document's content"
                pointed = self._pointed(body, around.history) or self._mentioned(body)
                target = (pointed[0], pointed[1], False) if pointed is not None else None
            level: Literal["tidy", "sections"] = "sections" if _SECTIONS.search(body) else "tidy"
            if target is None or target[2]:  # a document written here is rewritten there
                return Plan(intent, said, level=level)
            return Plan(intent, said, document_id=target[0], document_title=target[1], level=level)
        if intent is Intent.SEND_FILE:
            file_format = _file_format(body)
            if _SELECTED.search(body):
                return Plan(intent, said, file_format=file_format, selected=True)
            meant = (
                self._named_before(around.history)
                if _WHERE_FILE.match(body)
                else self._file_meant(read, around.history)
            ) or self._best_document(hint.document)
            if meant is None:
                return Plan(intent, said, file_format=file_format)
            found_id, title, started = meant
            return Plan(
                intent,
                said,
                document_id=None if started else found_id,
                project_id=found_id if started else None,
                document_title=title,
                file_format=file_format,
            )
        if intent is Intent.MAKE_DOCUMENT:
            return Plan(intent, said, brief=said.strip(), make_format=_make_format(body))
        if intent is Intent.DELETE_DOCUMENT:
            if _SELECTED.search(body):
                return Plan(intent, said, selected=True)
            doomed = self._delete_meant(read, around.history) or self._library_document(
                hint.document
            )
            return _on_document(Plan(intent, said), doomed)
        if intent is Intent.EDIT_DOCUMENT:
            edit = self._edit_meant(read, around.history)
            changed = edit[0] if edit else self._library_document(hint.document)
            plan = Plan(intent, said, brief=said.strip(), file_format=_file_format(body))
            if _SELECTED.search(body) and changed is None:
                return replace(plan, selected=True)
            return _on_document(plan, changed)
        if intent is Intent.RENAME_DOCUMENT:
            renamed = self._rename_meant(read)
            if renamed is None:
                return Plan(intent, said)
            return _on_document(Plan(intent, said, value=renamed[1]), renamed[0])
        if intent is Intent.CLARIFY:
            return self._vague(read, around.history) or Plan(Intent.ASK, said)
        if intent is Intent.SET_CATEGORY:
            recategorized = self._category_meant(read, around.history)
            if recategorized is None:
                filed = self._library_document(hint.document)
                under = self._known_category(hint.category)
                return _on_document(Plan(intent, said, category=under), filed)
            return _on_document(Plan(intent, said, category=recategorized[1]), recategorized[0])
        if intent is Intent.RUN_COMMAND:
            command = self._command_meant(read) or self._known_command(hint.command)
            return Plan(intent, said, command=command) if command else Plan(Intent.ASK, said)
        if intent is Intent.CORRELATE:
            return Plan(intent, said, query=_related_topic(read))
        return Plan(intent, said)

    def _with_template(self, plan: Plan, read: _Read, hint: _Hint, around: _Around) -> Plan:
        """The template a message names: one match is chosen; several are offered;
        none offers them all. The model's choice (`hint`) counts when the rules found
        none, or when it is one of theirs.

        To write, a file attached to the chat is a template too, and the words after
        "with" / "about" / "for" are what to write about ("fill it with a mobile app
        project about a gym"). "It", "this", "the template" mean the one the chat is
        about: the file attached last, else the template named last (Ali, 2026-11-04:
        "fill it" after sending a template offered every other template). A message of
        several steps is read step by step: in "make a mobile app for gym and fill
        this template and send it to me", what is made is what to write about, the
        template is the one filled, and sending it is the download at the end."""
        templates = list(self._templates())
        writing = plan.intent is Intent.WRITE_DOCUMENT
        files = around.attached if writing else ()
        named, about = _writing_parts(read) if writing else (read.body, "")
        words = _content(named)
        top, matched = _scored(words, templates)
        file = _best_file(words, files, top)
        pointing = _POINTING.search(named) is not None or _points_at_template(read.body)
        if file is None and not matched and pointing:
            meant = _meant(around.history, templates, files)
            if meant is not None:
                template_id, name, path = meant
                return replace(
                    plan,
                    template_id=template_id,
                    template_name=name,
                    template_file=path,
                    brief=_about(about, name),
                )
        if file is None and not matched and named != read.body:
            # "fill the template for the internship report": the words after "for" name
            # the template, they are not what to write about.
            words = _content(read.body)
            top, matched = _scored(words, templates)
            file = _best_file(words, files, top)
        if file is not None:
            name, path = file
            return replace(plan, template_name=name, template_file=path, brief=_about(about, name))
        if len(matched) == 1:
            name = matched[0][1]
            return replace(
                plan, template_id=matched[0][0], template_name=name, brief=_about(about, name)
            )
        plan = replace(plan, brief=about)
        chosen = [(i, n) for i, n, _ in templates if hint.template and n == hint.template]
        if len(chosen) == 1 and (not matched or chosen[0] in matched):
            return replace(plan, template_id=chosen[0][0], template_name=chosen[0][1])
        offered = matched or [(i, n) for i, n, _ in templates]
        # Asked in English, an Arabic template is left out when an English one of its
        # kind is offered (the Arabic CV beside the two CVs); a different document in
        # Arabic stays. Asked in Arabic, all of them.
        if matched and not _ARABIC.search(read.typed):  # all of them when none was named
            kinds = {i: c for i, _, c in templates}
            english = {kinds.get(i) for i, n in offered if not _ARABIC.search(n)} - {None}
            offered = [
                (i, n) for i, n in offered if not (_ARABIC.search(n) and kinds.get(i) in english)
            ]
        return replace(plan, options=tuple(dict.fromkeys(name for _, name in offered)))

    def _category(self, body: str) -> str | None:
        """The library category the message names, matched as loosely as people
        write it: "the contracts" is Contract, "العقود" too."""
        words = _content(body)
        best: list[str] = []
        best_key = (0, 0.0)
        for category in self._categories():
            own = _content(_fold(category))
            hits = len(own & words)
            if not hits:
                continue
            key = (hits, hits / len(own))
            if key > best_key:
                best, best_key = [category], key
            elif key == best_key:
                best.append(category)
        return best[0] if len(best) == 1 else None

    def _known_category(self, name: str) -> str | None:
        wanted = name.strip().casefold()
        return next((c for c in self._categories() if wanted and c.casefold() == wanted), None)

    def _names_document(self, read: _Read) -> bool:
        return self._best_document(_reference(read)) is not None

    def _wants_blank(self, read: _Read) -> bool:
        """An empty template wanted: "I want the blank cover letter file to send to my
        cousin", "بدي ملف قالب السيرة الذاتية فاضي" -- its own file, not a document."""
        body = read.body
        # "I need a template file for my teammate": the template's own file too.
        own_file = read.wants and _FILE_WORD.search(body) and _TEMPLATE_NOUN.search(body)
        if _FILLING_IN.match(body) or (_BLANK.search(body) is None and not own_file):
            return False
        if not (read.wants or _EXTRACTING.match(body) or _FILE_WORD.search(body)):
            return False
        named = _match_templates(_content(body), self._templates())
        return _TEMPLATE_NOUN.search(body) is not None or bool(named)

    def _rewrite_meant(self, read: _Read) -> tuple[str, str, bool] | None:
        """The one library document a message asks to be rewritten into a clean
        structure: "reorganize the lease into clear sections", "clean up the board
        minutes", "turn the kickoff notes into a proper report". Never several -- "organize
        my documents", "tidy up the contracts" are folders (ORGANIZE)."""
        body = read.body
        verb = (
            _REWRITING.match(body)
            or _CLEAN_VERSION.match(body)
            or (_TURNING.match(body) if _INTO_PROPER.search(body) else None)
            # "organize the lease into proper sections": one document's own parts.
            or (_ORGANIZING_ONE.match(body) if _SECTIONS.search(body) else None)
        )
        if verb is None:
            return None
        # "tidy up invoice 2291, the table is all broken": the document is named first.
        rest = re.split(r",|\s+(?:so|because|since|as)\s+|\s+بس\s+|،", body[verb.end() :])[0]
        if _MANY.search(rest):
            return None
        rest = _INTO_PROPER.sub(" ", rest)
        words = [w for w in _words(rest) if _stem(w) not in _FILLER and w not in _REWRITE_FILLER]
        # "tidy up the contracts" is a category, filed into folders; "the employment
        # contract" names one of them.
        category = self._category(rest)
        if category is not None and {_stem(w) for w in words} <= _content(_fold(category)):
            return None
        found = self._best_document(" ".join(words)) if words else None
        return found if found is not None and not found[2] else None

    def _sends(self, read: _Read, history: Sequence[ChatMessage]) -> bool:
        """Asked to "send me the lease", "give me my CV as PDF", "resend it": a document of
        the library or one written here, handed back as a file. Only when the message
        names one, or points at the one the chat was just about: "give me a summary"
        is an answer, "give me a CV" a document to write."""
        body = read.body
        verb = _file_verb(body)
        if verb is None and read.wants and (_FILE_WORD.search(body) or _file_format(body)):
            verb = _ARTICLE.match(body)  # "I need the Q3 report file", "the lease as html"
        if verb is None and (_FILE_WORD.search(body) or _file_format(body)):
            verb = _GETTING.match(body)  # "can I get the loan offer as a Word document"
        if verb is None:
            verb = _later_send(body)  # "yes this one, wrap it up and send it as Word"
        if (
            verb is None
            and _SELECTED.search(body)
            and _file_format(body)
            and not _DOING.match(body)
        ):
            verb = _EMPTY.match(body)  # "the selected ones as pdf"
        if verb is None:
            return False
        rest = body[verb.end() :]
        # "send me a word document that has the selected document", "... the selected
        # documents as text files" -- but their records as csv, or exported, are data.
        data = _FORMAT.search(rest) is not None and (
            _EXPORTING.match(body) is not None or _format(rest) != "txt"
        )
        if _SELECTED.search(rest) and not (_ANSWER_NOUN.search(rest) or data):
            return True
        # "download everything as csv" is the library's data: an export -- but "the
        # sales report as a txt file" is one document's file.
        exported = _FORMAT.search(rest) is not None and not self._one_document(read, history)
        if _ANSWER_NOUN.search(rest) or _NEW_THING.match(rest) or exported:
            return False
        if self._file_meant(read, history) is not None:
            return True
        if _FILE_FORMAT.search(rest) or _OTHER_FORMAT.search(rest):
            # "give me 7 facts about lebanon in a word file": an answer, as a file.
            return len(_content(_without_formats(rest)) - _SEND_FILLER) < _TOPIC_WORDS
        # "now convert it to pdf" after a document was made: a file, even when which one
        # is not clear -- the card asks, rather than a new document being started.
        return bool(history) and _POINTING.match(rest.strip()) is not None

    def _file_meant(
        self, read: _Read, history: Sequence[ChatMessage]
    ) -> tuple[str, str, bool] | None:
        """The document a message asks to be sent, as (id, title, started from a
        template): the one it names, else -- "send it to me", "the file" -- the one
        the conversation named last."""
        verb = _file_verb(read.body) or _later_send(read.body)
        rest = read.body[verb.end() :] if verb else read.body
        rest = _without_formats(_PURPOSE.sub("", rest))
        words = [
            w
            for w in _words(rest)
            if len(w) > 1 and _stem(w) not in _FILLER and w not in _SEND_FILLER
        ]
        if words:
            return self._best_document(" ".join(words))
        before = self._named_before(history)
        if before is None and _POINTING.search(rest) and (focus := _FOCUS.get()) is not None:
            return focus[0], focus[1], False  # "send this document": the chat's own
        return before

    def _named_before(self, history: Sequence[ChatMessage]) -> tuple[str, str, bool] | None:
        """The document a recent message named in full, newest first; between two in
        one message the longer name, and a document written here before the library's
        ("Shall I write a first draft from Template_InternshipReport_2026.docx ...")."""
        named = [(i, title, False) for i, title in self._documents()]
        named += [(i, name, True) for i, name in self._projects()]
        for message in reversed(history[-_HISTORY_MESSAGES:]):
            said = _name_words(message["content"])
            found = [
                (len(own), started, (i, title, started))
                for i, title, started in named
                if (own := _name_words(title)) and own <= said
            ]
            if found:
                return max(found, key=lambda item: (item[0], item[1]))[2]
        return None

    def _best_document(self, reference: str) -> tuple[str, str, bool] | None:
        """The document `reference` names: the title most like it, or the one holding
        all its words ("the board minutes" -> "Board minutes March 2024"). As (id,
        title, started from a template); on a tie the library's document wins."""
        wanted = _plain(reference)
        if not wanted:
            return None
        words = _content(wanted)
        best: tuple[str, str, bool] | None = None
        best_key = (0.0, 0.0)
        named = [(i, title, False) for i, title in self._documents()]
        named += [(i, name, True) for i, name in self._projects()]
        for document_id, title, started in named:
            plain = _plain(title)
            ratio = difflib.SequenceMatcher(None, wanted, plain).ratio()
            cover = len(words & _content(plain)) / len(words) if words else 0.0
            key = (max(ratio, cover), ratio)
            if key > best_key:
                best, best_key = (document_id, title, started), key
        return best if best_key[0] >= _TITLE_MATCH else None

    def _library_document(self, reference: str) -> tuple[str, str] | None:
        """A document of the library `reference` names (not one written here)."""
        found = self._best_document(reference) if reference.strip() else None
        return (found[0], found[1]) if found is not None and not found[2] else None

    def _mentioned(self, text: str) -> tuple[str, str] | None:
        """The one library document a request names among its other words: the title
        sharing most of them -- "modify the lease and change the tenant name to Ali"
        names "Lease agreement - Sara Khalil"."""
        found = self._asked_about(text)
        return (found[1], found[2]) if found is not None else None

    def _pointed(self, rest: str, history: Sequence[ChatMessage]) -> tuple[str, str] | None:
        """ "it", "this one", "that file": the library document the conversation named
        last."""
        if _POINTING.search(rest) is None:
            return None
        before = self._named_before(history)
        if before is not None and not before[2]:
            return before[0], before[1]
        return _FOCUS.get()

    def _one_document(self, read: _Read, history: Sequence[ChatMessage]) -> bool:
        """Whether a file request names one document, not a part of the library: "the
        sales report as a txt file" is one, "my contracts as csv" is the Contract
        category and "everything as csv" all of it."""
        body = read.body
        if _MANY.search(body) or self._file_meant(read, history) is None:
            return False
        category = self._category(body)
        if category is None:
            return True
        verb = _file_verb(body) or _later_send(body)
        rest = _without_formats(_PURPOSE.sub("", body[verb.end() :] if verb else body))
        return bool(_content(rest) - _SEND_FILLER - _content(_fold(category)))

    def _deletes(self, read: _Read, history: Sequence[ChatMessage]) -> bool:
        """Asked to take a document out of the library: it names one, points at the one
        the chat was about, or means the selected ones."""
        verb = _DELETING.match(read.body)
        if verb is None:
            return False
        rest = read.body[verb.end() :]
        if _TEMPLATE_NOUN.search(rest) or _CHAT_NOUN.search(rest):
            return False  # a template, a chat: not a document of the library
        if _SELECTED.search(rest):
            return True
        return self._delete_meant(read, history) is not None

    def _delete_meant(self, read: _Read, history: Sequence[ChatMessage]) -> tuple[str, str] | None:
        verb = _DELETING.match(read.body)
        if verb is None:
            return None
        rest = read.body[verb.end() :]
        split = _FROM_PLACE.search(rest)
        if split is not None:
            place = rest[split.end() :]
            if not _LIBRARY_PLACE.match(place.strip()):
                return None  # "... from the board minutes": a part of it, a change
            rest = rest[: split.start()]
        if _PART_NOUN.search(rest):
            return None
        words = [w for w in _words(_PURPOSE.sub("", rest)) if _stem(w) not in _FILLER]
        if words:
            return self._library_document(" ".join(words))
        return self._pointed(rest, history) if rest.strip() else self._pointed("it", history)

    def _edit_meant(
        self, read: _Read, history: Sequence[ChatMessage]
    ) -> tuple[tuple[str, str] | None, str] | None:
        """A change asked of a library document, as (the document, what to change):
        "modify the lease and change the tenant name to Ali", "add a section about
        payment terms to the lease", "in the loan offer change the rate to 6%". The
        document is the one named, else the one the conversation is about ("change the
        date in it"); a document written from a template is changed where it was
        written, not here."""
        body = read.body
        if _TELL_ME.match(body):
            return None
        verb = _EDITING.match(body)
        lead = _IN_DOCUMENT_LEAD.match(body) if verb is None else None
        if verb is None and lead is None:
            return None
        if lead is not None:
            found = self._mentioned(lead.group("doc"))
            return (found, read.typed.strip()) if found is not None else None
        assert verb is not None
        rest = body[verb.end() :]
        adding_files = _ADDING_VERB.match(body) is not None and _FILES_NAMED.search(rest)
        if _INTO_APP.search(rest) or _TEMPLATE_NOUN.search(rest) or adding_files:
            return None  # "add these files to the app", "edit the CV template": no change
        if _REPLACING_VERB.match(body):
            place = _IN_PLACE.search(rest)
            found = self._mentioned(rest[place.end() :]) if place is not None else None
            return (found, read.typed.strip()) if found is not None else None
        if _ADDING_VERB.match(body) or _REMOVING_VERB.match(body):
            # Adding or removing needs a place: "... to the lease", "... from the minutes",
            # or a part of the document named: "remove the lease's last clause".
            place = _INTO_PLACE.search(rest) or _FROM_PLACE.search(rest)
            if place is None:
                found = self._mentioned(rest) if _PART_NOUN.search(rest) else None
                return (found, read.typed.strip()) if found is not None else None
            found = self._mentioned(rest[place.end() :]) or self._pointed(
                rest[place.end() :], history
            )
            return (found, read.typed.strip()) if found is not None else None
        found = self._mentioned(rest)
        if found is None:
            found = self._pointed(rest, history)
        if found is None:
            return None
        return found, read.typed.strip()

    def _rename_meant(self, read: _Read) -> tuple[tuple[str, str], str] | None:
        """A document's new title: (the document, the name as typed)."""
        for pattern in _RENAMING:
            found = pattern.match(read.body)
            if found is None:
                continue
            document = self._library_document(found.group("what"))
            if document is None:
                return None
            start, end = found.span("name")
            name = read.cut(start, end).strip().strip(_NAME_QUOTES).strip()
            name = re.sub(r"\s+from\s+now\s+on$", "", name, flags=re.IGNORECASE).strip()
            return (document, name) if name else None
        return None

    def _category_meant(
        self, read: _Read, history: Sequence[ChatMessage]
    ) -> tuple[tuple[str, str] | None, str] | None:
        """A document's new category, as (the document, the category): one of the
        library's, or a new one when the request names it as a category ("move the
        invoice to a Receipts category")."""
        body = read.body
        for pattern, loose in _RECATEGORIZING:
            found = pattern.match(body)
            if found is None:
                continue
            what = found.group("what")
            document = self._library_document(what) or self._mentioned(what)
            if document is None:
                document = self._pointed(what, history)
            named = found.group("cat").strip(" .'\"")
            category = self._known_category(named) or self._category(named)
            if category is None and loose:
                return None  # "the lease is a good deal": no category of theirs
            if category is None:
                start, end = found.span("cat")
                category = read.cut(start, end).strip(" .'\"")
            if document is None and not _POINTING.search(what):
                return None
            return document, category
        return None

    def _command_meant(self, read: _Read) -> str | None:
        """The one command of the app a message names: its words, nearly all of them,
        and little else ("check health again", "show me the tasks running")."""
        body = _CLOSING_WORDS.sub("", read.body).strip()
        said = _content(body)
        if not said:
            return None
        found: list[str] = []
        for name in self._commands():
            plain = _plain(name.replace("…", ""))
            own = _content(plain)
            close = difflib.SequenceMatcher(None, body, plain).ratio() >= _COMMAND_MATCH
            if close or (own and own <= said and len(said - own) <= 1):
                found.append(name)
        return found[0] if len(set(found)) == 1 else None

    def _known_command(self, name: str) -> str | None:
        wanted = name.strip().casefold()
        return next((c for c in self._commands() if wanted and c.casefold() == wanted), None)

    def _changes_current(self, read: _Read, typed: str) -> Plan | None:
        """A message that changes the document open in the chat, rather than asking a
        question or for something new: "make the title blue", "change Ali to Sara",
        "translate it to Arabic", "now as a pdf". One that names another document of
        the library ("send me the lease as pdf") is about that one."""
        body = read.body
        if not body or _QUESTION.match(body) or (read.question_mark and not read.polite):
            return None
        if _asks_new_document(read):
            return None
        if _FORMAT_CHANGE.search(body):
            if self._mentioned(body) is not None and not _POINTING.search(body):
                return None
            return Plan(
                Intent.CHANGE_ARTIFACT, typed, brief=typed.strip(), file_format=_file_format(body)
            )
        if not _REVISING.match(body):
            return None
        # The app's own settings and the library's documents keep their meaning while a
        # document is open: "change the theme to dark", "rename the loan offer to ...".
        if (
            _setting(body) is not None
            or self._rename_meant(read) is not None
            or self._category_meant(read, ()) is not None
            or self._deletes(read, ())
        ):
            return None
        if not (_DOCUMENT_PART.search(body) or _SWAP.search(body) or _PLACE_IN_IT.search(body)):
            return None
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=typed.strip())

    def _vague(self, read: _Read, history: Sequence[ChatMessage]) -> Plan | None:
        """What to ask when a message names a document and no action, or a vague one:
        "do something with the lease", "deal with the invoice", "the loan offer file",
        "fix it" -- what should I do with it, with the likely requests to click."""
        body = read.body
        if read.question_mark:
            return None
        vague = _VAGUE.match(body)
        if vague is not None:
            rest = body[vague.end() :]
            found = self._mentioned(rest) or self._pointed(rest or "it", history)
        else:
            words = _content(_without_formats(body)) - _SEND_FILLER
            found = self._mentioned(body) if words else None
            if found is not None and not words <= _name_words(found[1]) | _BARE_EXTRA:
                found = None  # more than its name: a question or a request about it
        if found is None:
            return None
        return _what_to_do(read.typed, found)

    def changes_open_document(self, message: str) -> bool:
        """Whether `message`, said with a document open, changes it -- by rule only,
        quick enough to ask on the window's thread: "make the headers black", "unstyle
        it", "use my house style on it"."""
        read = _Read.of(_respelled(message))
        body = read.body
        if self._edits is not None and self._edits("", message):
            return True
        if "?" in message or _QUESTION.match(body) is not None:
            return False
        if into_house_style(body) or (style_said(body) == "plain" and not _NEW_ONE.search(body)):
            return True
        return self._changes_current(read, message) is not None

    def _style_answered(self, read: _Read, around: _Around) -> Plan | None:
        """The answer to the chat's "Should I style it, or keep it plain?": the request
        before it, made now -- plain, in the house style, or styled (and a look described,
        "blue and modern", goes with the request)."""
        history = around.history
        reply = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
        if not reply or _STYLE_ASKED.search(_fold(reply)) is None:
            return None
        asked = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
        if not asked.strip():
            return None
        body = read.body
        style = style_said(body)
        if style is None and _YES_STYLED.fullmatch(body.strip(" .!")):
            style = "styled"
        described = style in (None, "styled") and _LOOK_WORDS.search(body) is not None
        if style is None and described and len(_words(body)) <= _LOOK_WORDS_MOST:
            style = "styled"
        if style is None:
            return None  # a request of its own, or a question: read as it is
        brief = asked.strip() + (
            f"\n\nHow it should look: {read.typed.strip()}" if described else ""
        )
        return Plan(
            Intent.MAKE_DOCUMENT,
            read.typed,
            brief=brief,
            make_format=_make_format(_fold(asked)),
            style=style,
        )

    def _which_answered(self, read: _Read, around: _Around) -> Plan | None:
        """The answer to the chat's question: "the politics one" after "Which document
        should I send?" sends it; "change the date to 4 April" after "What should I
        change in the minutes?" changes it."""
        history = around.history
        reply = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
        if not reply or read.question_mark:
            return None
        asked = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
        folded = _fold(reply)
        change = _CHANGE_ASKED.search(folded)
        if change is not None:
            own = self._rules_only(read.typed, _Around(()))
            if own.intent not in (Intent.ASK, Intent.EDIT_DOCUMENT, Intent.CLARIFY):
                return None  # a request of its own: "actually, send it to me"
            found = self._named_before([{"role": "assistant", "content": reply}])
            if found is None or found[2]:
                return None
            return Plan(
                Intent.EDIT_DOCUMENT,
                read.typed,
                document_id=found[0],
                document_title=found[1],
                brief=read.typed.strip(),
            )
        which = _WHICH_ASKED.search(folded)
        if which is None or len(_words(read.body)) > _FOLLOW_UP_WORDS:
            return None
        words = [w for w in _words(read.body) if _stem(w) not in _FILLER]
        found = self._best_document(" ".join(words)) if words else None
        if found is None:
            return None
        intent = _WHICH_INTENT.get(which.group("verb"), Intent.SEND_FILE)
        before = self._rules_only(asked, _Around(tuple(history[:-2]))) if asked else None
        if before is not None and before.intent is intent:
            plan = replace(before, selected=False, said=read.typed)
        else:
            plan = Plan(intent, read.typed, file_format=_file_format(_fold(asked)))
        if found[2]:
            if intent is not Intent.SEND_FILE:
                return None
            return replace(plan, project_id=found[0], document_title=found[1])
        return replace(plan, document_id=found[0], document_title=found[1])

    def _folder(self, read: _Read) -> Path | None:
        """A folder the message names: a path typed in it, else Downloads, Desktop or
        Documents in the home folder. Only one that is on disk."""
        for path in _paths(read.typed):
            if path.is_dir():
                return path
        for pattern, name in _HOME_FOLDERS:
            if pattern.search(read.body):
                folder = self._home / name
                return folder if folder.is_dir() else None
        return None

    def _folder_named(self, said: str) -> Path | None:
        """The model's folder: one of the three home folders by name, or a path on
        disk."""
        if not said.strip():
            return None
        folded = _fold(said)
        for pattern, name in _HOME_FOLDERS:
            if pattern.search(folded) or folded.strip() == name.casefold():
                folder = self._home / name
                return folder if folder.is_dir() else None
        path = Path(said.strip())
        return path if path.is_absolute() and path.is_dir() else None

    def _files(self, read: _Read) -> tuple[Path, ...]:
        """Files the message names that are on disk: full paths, and bare names
        ("report.docx") found in Desktop, Documents or Downloads."""
        found = [path for path in _paths(read.typed) if path.is_file()]
        for name in _bare_names(read.typed):
            for folder in ("Desktop", "Documents", "Downloads"):
                path = self._home / folder / name
                if path.is_file():
                    found.append(path)
                    break
        return tuple(dict.fromkeys(found))

    # --- the model ------------------------------------------------------------------

    def _consult(self, read: _Read, history: Sequence[ChatMessage]) -> _Hint | None:
        """The model's reading of a request, or None when it fails. Nothing in it is
        trusted yet: _build checks each detail."""
        if self._model is None:
            return None
        templates = list(self._templates())
        names = list(dict.fromkeys(name for _, name, _ in templates))
        categories = list(dict.fromkeys(self._categories()))
        commands = list(dict.fromkeys(self._commands()))
        prompt = render(
            "assistant_plan",
            message=read.typed.strip(),
            templates="\n".join(
                f"- {name}" + (f" ({category})" if category else "")
                for _, name, category in templates
            )
            or "(none)",
            categories=", ".join(categories) or "(none)",
            history=_history(history),
            screens=", ".join(f'"{screen}"' for screen in SCREENS),
            commands=", ".join(f'"{name}"' for name in commands) or "(none)",
        )
        try:
            raw = self._model.chat(
                [{"role": "user", "content": prompt}],
                json_schema=_schema(names, categories, commands),
                max_tokens=self._max_tokens,
                temperature=0.0,
                think=False,
            )
            said = json.loads(raw)
        except Exception:  # the model is a help here, never a must
            logger.exception("Reading a request with the model failed; the rules' reading stands")
            return None
        if not isinstance(said, dict):
            return None
        return _Hint.of(said)


# --- reading a message ------------------------------------------------------------------


@dataclass(frozen=True)
class _Text:
    """A message as typed, and folded for matching: lower case, with Arabic letter
    forms and marks folded as the search index folds them (fold_name). `origin`
    maps each folded character back to where it was typed, so a part cut out of the
    folded text -- what to search for, what a template is for -- is handed on as
    the person wrote it."""

    typed: str
    folded: str
    origin: tuple[int, ...]

    @classmethod
    def of(cls, typed: str) -> _Text:
        folded: list[str] = []
        origin: list[int] = []
        for index, char in enumerate(typed):
            piece = _MARKS.get(char)
            for part in fold_name(char).casefold() if piece is None else piece:
                folded.append(part)
                origin.append(index)
        return cls(typed, "".join(folded), tuple(origin))

    def cut(self, start: int, end: int) -> str:
        """What was typed between two places of the folded text."""
        if start >= end or start >= len(self.origin):
            return ""
        return self.typed[self.origin[start] : self.origin[end - 1] + 1].strip()


# --- spelling, before the rules read a message ------------------------------------------
#
# People type fast: "exprot", "orgnize the docs", "inmport downlaods", Lebanese verbs with
# "for me" glued on (رتبلي, صدّرلي), Arabizi ("baddi sadder kel shi csv"). The rules read
# words, so these are put right first -- narrowly: a command word only where a command
# starts, a handful of nouns anywhere, Arabizi only in a message that is Arabizi.

#: The words a request starts with, as they are spelled.
_COMMAND_WORDS_TEXT = """
    export import organize organise design extract restyle rewrite convert download
    delete search open attach upload summarize restructure reorganize generate create
    prepare write fill complete
"""
_COMMAND_WORDS = _COMMAND_WORDS_TEXT.split()
#: Nouns the rules look for anywhere.
_NOUN_WORDS_TEXT = """
    template templates downloads desktop documents spreadsheet certificate certificates
    receipts receipt invoices folders dark light every
"""
_NOUN_WORDS = _NOUN_WORDS_TEXT.split()
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
#: Lebanese and Gulf Arabizi, word by word, for the rules' Arabic patterns.
_ARABIZI = {
    "baddi": "بدي",
    "badde": "بدي",
    "bade": "بدي",
    "bedde": "بدي",
    "beddi": "بدي",
    "sadder": "صدر",
    "saddirli": "صدر لي",
    "sadderli": "صدر لي",
    "rattebli": "رتب لي",
    "rattibli": "رتب لي",
    "ratteb": "رتب",
    "rattib": "رتب",
    "7awwel": "حول",
    "7awel": "حول",
    "7awwelli": "حول لي",
    "7awelli": "حول لي",
    "khalli": "خلي",
    "khali": "خلي",
    "7otle": "حط لي",
    "7otli": "حط لي",
    "7ot": "حط",
    "shu": "شو",
    "shou": "شو",
    "sho": "شو",
    "3ande": "عندي",
    "3andi": "عندي",
    "3andak": "عندك",
    "kel": "كل",
    "kell": "كل",
    "kil": "كل",
    "shi": "شي",
    "3al": "على",
    "taba3e": "تبعي",
    "taba3i": "تبعي",
    "hayda": "هيدا",
    "hayde": "هيدي",
    "la": "ل",
    "fi": "في",
    "ma": "ما",
    "ab3atli": "ابعتلي",
    "ba3atli": "ابعتلي",
    "fta7li": "افتح لي",
    "fte7li": "افتح لي",
    "eftah": "افتح",
    "fta7": "افتح",
    "3abbili": "عبي لي",
    "3abbeele": "عبي لي",
    "3abbi": "عبي",
    "zidli": "زيد لي",
    "tala3li": "طلع لي",
    "nazzelli": "نزل لي",
    "farjine": "فرجيني",
    "farjini": "فرجيني",
    "l": "ال",
    "el": "ال",
}
_ARABIZI_SIGN = re.compile(
    r"\b[a-z]*[2375][a-z]+\b|\b(?:baddi|badde|bade|shu|shou|khalli|kel|rattebli)\b"
)


#: Words a slip away from a command that are words of their own: "file my documents"
#: is not "fill my documents".
_SPELLED_RIGHT_TEXT = """
    file files filed filing fine find finds form forms from full fills sort sorts send sent
    show shows list lists make move save copy open opens opener expert experts deign desire
    exports imports opened design designs
"""
_SPELLED_RIGHT = frozenset(_SPELLED_RIGHT_TEXT.split())


def _respelled(message: str) -> str:
    """The message with its typing slips put right for the rules; what was typed is
    kept as what was said."""
    text = message
    latin = re.findall(r"[A-Za-z0-9']+", text)
    if latin and _ARABIZI_SIGN.search(text.casefold()) and not re.search(r"[\u0600-\u06ff]", text):
        words = [_ARABIZI.get(word.casefold(), word) for word in re.split(r"(\s+)", text)]
        text = "".join(words)
    text = _split_for_me(text)
    text = re.sub(r"[A-Za-z]{3,}", _corrected_word(text), text)
    # Arabic-Indic digits as digits, "السي في" as CV, the Levantine months as English.
    text = text.translate(_DIGITS)
    text = re.sub(r"(?<!\w)(?:ال)?سي\s?في(?!\w)", "CV", text)
    return re.sub(r"(?<!\w)[\u0622\u0627]ذار(?!\w)", "March", text)


def _corrected_word(text: str) -> Callable[[re.Match[str]], str]:
    start = _Read.of(text)
    first = start.text.origin[start.start] if start.start < len(start.text.origin) else -1

    def fix(found: re.Match[str]) -> str:
        word = found.group(0)
        lower = word.casefold()
        vocabulary = _NOUN_WORDS + (_COMMAND_WORDS if found.start() == first else [])
        known = set(_NOUN_WORDS) | set(_COMMAND_WORDS) | _SPELLED_RIGHT
        # A word of the list, or its singular or plural, is spelled right.
        if lower in known or lower + "s" in known or lower.removesuffix("s") in known:
            return word
        if len(lower) < 4 and (found.start() != first or lower != "fil"):
            return "fill" if lower == "fil" and found.start() == first else word
        limit = 1 if len(lower) < 7 else 2
        plural = lower.endswith("s")
        scored = [
            (_slips(lower, v), v.endswith("s") != plural, len(v) != len(lower), v)
            for v in vocabulary
            if v[0] == lower[0]
        ]
        near = sorted(item for item in scored if item[0] <= limit)
        # The nearest, or none when two are as near ("organize" / "organise" are one).
        if not near or (len(near) > 1 and near[1][:3] == near[0][:3] and not _same_word(near)):
            return word
        return near[0][3]

    return fix


def _same_word(near: list[tuple[int, bool, bool, str]]) -> bool:
    """Whether the nearest are spellings of one word: organize / organise."""
    best = [v for d, plural, other, v in near if (d, plural, other) == near[0][:3]]
    return len({v.replace("s", "z") for v in best}) == 1


def _slips(a: str, b: str) -> int:
    """Typing slips between two words: letters left out, added, changed or swapped."""
    if abs(len(a) - len(b)) > 2:
        return 3
    rows = [list(range(len(b) + 1))]
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            cost = min(rows[-1][j] + 1, row[j - 1] + 1, rows[-1][j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, rows[-2][j - 2] + 1)
            row.append(cost)
        rows.append(row)
    return rows[-1][-1]


#: Verbs ending in lam, folded, whose «لي» is typed with the one lam: «اعملي», «شيلي».
_LAM_VERBS = frozenset(
    {"اعمل", "عمل", "شيل", "حول", "سجل", "عدل", "بدل", "كمل", "حمل", "نزل", "ارسل", "شغل"}
)


def _split_for_me(text: str) -> str:
    """Lebanese "for me" glued to the verb, apart: رتّبلي -> رتّب لي, صدّرلي -> صدّر لي."""
    read = _Read.of(text)
    found = re.match(
        r"[\u0600-\u06ff\u064b-\u0652]+",
        text[read.text.origin[read.start] :] if read.start < len(read.text.origin) else "",
    )
    if found is None:
        return text
    word = found.group(0)
    plain = re.sub(r"[\u064b-\u0652]", "", word)
    if len(plain) < 5 or not plain.endswith("\u0644\u064a"):
        return text
    at = read.text.origin[read.start] + len(word)
    cut = word.rstrip("\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652")
    head = cut[:-2] if cut.endswith("\u0644\u064a") else cut
    if "\u0644\u0651" in word[-4:] or _fold(plain[:-1]) in _LAM_VERBS:
        # The lam with a shadda is the verb's and "for me"'s at once; «اعملي» is typed
        # for «اعمل لي» with one lam (Ali, 2026-11-10: read as a question).
        head = cut[:-1]
    return text[: read.text.origin[read.start]] + head + " \u0644\u064a" + text[at:]


@dataclass(frozen=True)
class _Read:
    """A message with the politeness taken off both ends: `body` starts where the
    request does ("please, can you export ..." -> "export ...")."""

    text: _Text
    start: int
    end: int
    #: "please", "can you", "I want to", "من فضلك", "أريد": a request form was used.
    polite: bool
    #: "I want ...", "I need ...", "أريد ...": a noun can follow ("I need a CV").
    wants: bool
    #: The message ends with a question mark.
    question_mark: bool

    @classmethod
    def of(cls, message: str) -> _Read:
        text = _Text.of(message)
        folded = text.folded
        edge = _EDGE.match(folded)
        start = edge.end() if edge else 0
        polite = wants = False
        while (found := _POLITE.match(folded, start)) is not None and found.end() > start:
            polite = True
            wants = wants or bool(found.group("want") or found.group("want_ar"))
            start = found.end()
        end = len(folded)
        while True:
            trimmed = folded[:end].rstrip(_TRAILING)
            closing = _CLOSING.search(trimmed[start:])
            if closing is None:
                end = len(trimmed)
                break
            end = start + closing.start()
        question_mark = "?" in folded[end:]
        return cls(text, start, max(start, end), polite, wants, question_mark)

    @property
    def typed(self) -> str:
        return self.text.typed

    @property
    def body(self) -> str:
        return self.text.folded[self.start : self.end]

    def cut(self, start: int, end: int | None = None) -> str:
        """What was typed between two places of `body`."""
        stop = self.end if end is None else self.start + end
        return self.text.cut(self.start + start, stop)


@dataclass(frozen=True)
class _Around:
    """What a message comes with: the conversation before it, oldest first, and
    (name, path) of the files attached to the chat, oldest first."""

    history: tuple[ChatMessage, ...] = ()
    attached: tuple[tuple[str, Path], ...] = ()


@dataclass(frozen=True)
class _Hint:
    """What the model said, unchecked: _build keeps what holds up."""

    intent: Intent | None = None
    template: str = ""
    category: str = ""
    document: str = ""
    query: str = ""
    description: str = ""
    folder: str = ""
    format: str = ""
    scope: str = ""
    with_text: bool | None = None
    move: bool = False
    setting: str = ""
    value: str = ""
    screen: str = ""
    #: "clarify": what to ask, and the requests to offer.
    question: str = ""
    choices: tuple[str, ...] = ()
    #: "run_command": the command's name.
    command: str = ""

    @classmethod
    def of(cls, said: dict[str, object]) -> _Hint:
        def text(key: str) -> str:
            value = said.get(key)
            return value.strip() if isinstance(value, str) else ""

        try:
            intent: Intent | None = Intent(text("intent"))
        except ValueError:
            intent = None
        with_text = said.get("with_text")
        offered = said.get("choices")
        choices = (
            tuple(c.strip() for c in offered if isinstance(c, str) and c.strip())
            if isinstance(offered, list)
            else ()
        )
        return cls(
            command=text("command"),
            question=text("question"),
            choices=choices,
            intent=intent,
            template=text("template"),
            category=text("category"),
            document=text("document"),
            query=text("query"),
            description=text("description"),
            folder=text("folder"),
            format=text("format"),
            scope=text("scope"),
            with_text=with_text if isinstance(with_text, bool) else None,
            move=said.get("move") is True,
            setting=text("setting"),
            value=text("value"),
            screen=text("screen"),
        )


def _schema(
    templates: Sequence[str], categories: Sequence[str], commands: Sequence[str] = ()
) -> dict[str, object]:
    """The reply's shape. The lists are the person's own, so the model can only name
    a template or a category that exists."""
    text = {"type": "string"}
    properties: dict[str, object] = {
        "intent": {"type": "string", "enum": [intent.value for intent in Intent]},
        "template": {"type": "string", "enum": ["", *templates]},
        "category": {"type": "string", "enum": ["", *categories]},
        "format": {"type": "string", "enum": ["", *_FORMATS]},
        "scope": {"type": "string", "enum": list(_SCOPES)},
        "with_text": {"type": "boolean"},
        "move": {"type": "boolean"},
        "folder": text,
        "document": text,
        "query": text,
        "description": text,
        "setting": {"type": "string", "enum": ["", "theme", "language"]},
        "value": {"type": "string", "enum": ["", "light", "dark", "en", "ar"]},
        "screen": {"type": "string", "enum": ["", *SCREENS]},
        "question": text,
        "choices": {"type": "array", "items": text, "maxItems": 4},
        "command": {"type": "string", "enum": ["", *commands]},
    }
    return {"type": "object", "properties": properties, "required": list(properties)}


def _history(history: Sequence[ChatMessage]) -> str:
    """The last few turns, each cut short: enough to read "undo that" by."""
    lines = [
        f"{m['role']}: {' '.join(m['content'].split())[:_HISTORY_CHARS]}"
        for m in history[-_HISTORY_MESSAGES:]
        if m["role"] in ("user", "assistant")
    ]
    return "\n".join(lines) or "(none)"


def _loses(before: Plan, after: Plan) -> bool:
    """Whether a detail `before` had is gone from `after` (the options aside: they
    go when a template is chosen)."""
    for item in fields(Plan):
        if item.name in ("intent", "said", "options"):
            continue
        had, has = getattr(before, item.name), getattr(after, item.name)
        if had != item.default and has == item.default:
            return True
    return False


# --- small helpers ----------------------------------------------------------------------

#: Punctuation that differs only by script or typist, so one pattern reads both.
_MARKS = {
    "؟": "?",
    "،": ",",
    "؛": ";",
    "\u2019": "'",  # curly apostrophes and quotes
    "\u2018": "'",
    "\u201c": '"',
    "\u201d": '"',
    "«": '"',
    "»": '"',
    "\u00a0": " ",
    "\u200c": "",
    "\u200d": "",
    "\u200e": "",
    "\u200f": "",
}
_TRAILING = " \t\r\n.!?,;:…\"')"
_EDGE = re.compile(r"[\s,!.:;\-\"'()]*")
_FOLLOW_UP_WORDS = 8
#: Words allowed between "write" and the kind of document it makes.
_NOUN_WITHIN = 3
#: "add my CV as a template": a template is named further from its verb.
_TEMPLATE_WITHIN = 5
_HISTORY_MESSAGES = 6
_HISTORY_CHARS = 300
#: How alike a title has to be to what was asked for to count as named.
_TITLE_MATCH = 0.6
#: A word this long or longer still names a template mistyped, when this alike:
#: "tempalte inmternship" (0.88, 0.95), not "letter" for "better" (0.83).
_TYPO_LENGTH = 6
_TYPO_MATCH = 0.85


def _fold(text: str) -> str:
    return _Text.of(text).folded


def _words(folded: str) -> list[str]:
    return re.findall(r"[^\W_]+", folded)


def _plain(text: str) -> str:
    """A title or name folded, without its extension or punctuation."""
    folded = _fold(text).strip()
    folded = re.sub(r"\.(?:docx?|pdf|txt|md|pptx?|xlsx?|png|jpe?g|tiff?|bmp)$", "", folded)
    return " ".join(_words(folded))


_ARABIC = re.compile(r"[؀-ۿ]")


def _stem(word: str) -> str:
    """One word in the form matching compares: plurals and the Arabic article taken
    off, then mapped across the two languages for the usual kinds of document."""
    root = _root(word)
    return _SAME.get(root, root)


def _root(word: str) -> str:
    """A word without its plural ending, or its Arabic article and endings."""
    if _ARABIC.search(word):
        for prefix in ("وال", "بال", "فال", "كال", "لل", "ال"):
            if word.startswith(prefix) and len(word) - len(prefix) >= 2:
                word = word[len(prefix) :]
                break
        # The feminine plural, "my" after teh marbuta (سيرتي), and teh marbuta itself
        # (folded to heh).
        for suffix in ("ات", "تي", "\u0647"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 2:
                word = word[: -len(suffix)]
                break
    elif len(word) > 3:
        if word.endswith("ies"):
            word = word[:-3] + "y"
        elif word.endswith(("ses", "xes", "ches", "shes")):
            word = word[:-2]
        elif word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
    return word


#: Words that name the same kind of document, English first. Roots, as _root leaves
#: them: سيره -> سير, شهاده -> شهاد.
_SAME_WORDS = (
    "cv resume résumé سير",
    "proposal مقترح اقتراح",
    "letter رسال خطاب",
    "report تقرير تقارير",
    "certificate شهاد",
    "invoice فاتور فواتير",
    "contract عقد عقود agreement اتفاقي اتفاقيه",
    "minute محضر محاضر",
    "receipt ايصال وصل",
    "policy سياس",
    "identity هوي",
    "memo مذكر",
    "project مشروع مشاريع",
    "meeting اجتماع",
    "lease ايجار",
    "internship تدريب",
    "employment عمل توظيف",
)
_SAME = {word: group.split()[0] for group in _SAME_WORDS for word in group.split()[1:]}

#: Words that say nothing about which template or category is meant: the asking,
#: the verbs, the formats and folders. What is left of a message once these are gone
#: is what the model may be asked about.
_FILLER_WORDS = """
    a an the my our your his her their its this that these those me us you i we it them
    some any all every each one ones new another own please now just for to of in on at by
    with from into onto as and or about using use based via up out off over then also so
    too template document doc file form copy blank empty version thing stuff something
    everything anything library data list item record
    write draft compose prepare create make start begin generate produce build fill
    complete do get give send save download export import organize organise sort arrange
    tidy move put open show find search look restyle style format apply change switch set
    turn add load upload extract share email print need want like would could can will
    csv jsonl json txt text sqlite database db excel spreadsheet sheet xlsx metadata full
    whole without only selected result year date category type folder desktop downloads
    لي لنا من في علي الي عن مع هذا هذه ذلك تلك كل جميع ملف مستند وثيقه وثايق قالب قوالب
    نموذج نماذج جديد جديده كملف بصيغه صيغه نسخه اكتب صدر تصدير استورد استيراد نظم تنظيم
    رتب ترتيب حسب سنه سنوات تصنيف نوع مجلد مجلدات ان او ثم يا اريد بدي ممكن اعمل اصنع جهز
    حضر انشي انشاء افتح اعرض ابحث عبي املا بيانات قاعده نص بدون فقط محدده نتايج شي شيء
"""
_FILLER = frozenset(_stem(word) for word in _FILLER_WORDS.split())


def _content(folded: str) -> set[str]:
    """The words of a folded text that can name something, stemmed."""
    return {_stem(word) for word in _words(folded)} - _FILLER


def _said_in(text: str, body: str) -> bool:
    """Whether the model's `text` holds one of the message's own words, in its own
    language: "محاضر الاجتماعات" is not what "meeting minutes" said."""
    own = {_root(word) for word in _words(body)} - _FILLER
    return bool({_root(word) for word in _words(_fold(text))} & own)


def _match_templates(
    words: set[str], templates: Sequence[tuple[str, str, str | None]]
) -> list[tuple[str, str]]:
    """The templates whose name (or category) the words name, the best first and only
    the best: "CV" names "CV (modern)" and "CV (classic)" alike, "modern CV" one."""
    return _scored(words, templates)[1]


def _scored(
    words: set[str], templates: Sequence[tuple[str, str, str | None]]
) -> tuple[int, list[tuple[str, str]]]:
    """_match_templates, with the score the best reached (0: none named)."""
    scored: list[tuple[int, str, str]] = []
    for template_id, name, category in templates:
        own = _name_words(name)
        kind = _content(_fold(category or "")) - own
        score = 2 * len(_said(own, words)) + len(_said(kind, words))
        if score:
            scored.append((score, template_id, name))
    if not scored:
        return 0, []
    top = max(score for score, _, _ in scored)
    return top, [(template_id, name) for score, template_id, name in scored if score == top]


def _name_words(name: str) -> set[str]:
    """The words of a template's or a file's name that can name it, a file's run-
    together words apart: "Template_InternshipReport_2026.docx" -> internship, report,
    2026."""
    return _content(_plain(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)))


def _said(own: set[str], words: set[str]) -> set[str]:
    """The words of `own` that `words` say, mistyped too: "inmternship" says
    internship, "tempalte" template."""
    return {word for word in own if word in words or any(_alike(word, o) for o in words)}


def _best_file(
    words: set[str], files: Sequence[tuple[str, Path]], top: int
) -> tuple[str, Path] | None:
    """The attached file the words name at least as well as any template (`top`):
    the chat's own file is the one meant. The newest of equals."""
    best: tuple[str, Path] | None = None
    best_score = max(top, 1)
    for name, path in files:
        score = 2 * len(_said(_name_words(name), words))
        if score >= best_score:
            best, best_score = (name, path), score
    return best


def _meant(
    history: Sequence[ChatMessage],
    templates: Sequence[tuple[str, str, str | None]],
    files: Sequence[tuple[str, Path]],
) -> tuple[str | None, str, Path | None] | None:
    """What "it" is, as (template id, name, file): the file attached last, else the
    template a recent message named in full ("Shall I start a CV (modern)?")."""
    if files:
        name, path = files[-1]
        return None, name, path
    for message in reversed(history[-_HISTORY_MESSAGES:]):
        said = _content(_fold(message["content"]))
        named = [(i, n) for i, n, _ in templates if (own := _name_words(n)) and own <= said]
        if len(named) == 1:
            return named[0][0], named[0][1], None
    return None


#: Yes, and nothing more.
_CONFIRMING = re.compile(
    r"(?:(?:yes|yeah|yep|yup|sure|ok(?:ay)?|alright|please|go\s+ahead|do\s+it|do\s+that"
    r"|sounds\s+good|why\s+not|let'?s\s+do\s+it|make\s+one|make\s+it|yes\s+please|please\s+do"
    r"|go\s+for\s+it|ايه|ايوه|اي|نعم|اكيد|يلا|تمام|ماشي|اوكي|طيب|موافق|اعملها|اعمله|صممه)"
    r"[\s,.!]*)+"
)
#: What the chat offered to do: "Want me to organize them ...?", "I can design ...".
_OFFER = re.compile(
    r"(?:want\s+me\s+to|shall\s+i|should\s+i|do\s+you\s+want\s+me\s+to|would\s+you\s+like"
    r"\s+me\s+to|i\s+can|i\s+could|بدك|تحب|هل\s+تريد(?:ني)?\s+ان|هل\s+اقوم\s+ب)\s+([^?.؟]*)"
)
_MOVE_INSTEAD = re.compile(
    r"\bmoved?\b.*\bnot\s+cop(?:y|ied)\b|\bmove\s+(?:them|it|everything)\s+instead\b"
    r"|(?<!\w)[ات]?نقل(?:\u0647\u0627|\u0647ن|\u0647م)(?!\w)|ما\s+بدي\s+نسخ"
)
_OTHER_ONE = re.compile(r"\b(?:the\s+)?other\s+one\b|(?<!\w)(?:التاني|الثاني|الاخر|التانيه)(?!\w)")
_SAME_FOR = re.compile(
    r"(?:now\s+|and\s+)?(?:do|same|repeat)\s+(?:the\s+same|it|that|this)?\s*(?:again\s+)?"
    r"(?:for|to|with|on)\s+(?P<what>.+)$"
)
_LIST_WORD = re.compile(
    r"\b(?:list|sheet|spreadsheet|excel|csv|rows?)\b|(?<!\w)(?:قايمه|جدول|اكسل)"
)
_FOR_EACH_AGAIN = re.compile(r"\bfor\s+(?:each|every\s+one|everyone|all\s+of\s+them)\s*$")
#: "keep it, I'll reuse it", "add it so I can fill it later": kept as a template.
_KEEP_REUSE = re.compile(
    r"\b(?:keep|add|save|store)\s+(?:it|this|that)\b.*\b(?:re-?use|fill\s+it\s+(?:later|again)"
    r"|use\s+it\s+again|next\s+time|every\s+(?:new|time))"
)
#: Into the library with the rest: "put this one with the others", "مع مستنداتي".
_WITH_OTHERS = re.compile(
    r"\bwith\s+(?:the\s+)?(?:others|rest|other\s+(?:files|documents|docs)|my\s+(?:files|documents"
    r"|docs))\b|\b(?:in|into|to)\s+(?:my\s+|the\s+)?library\b"
    r"|مع\s+(?:ال)?(?:باقي|مستنداتي|ملفاتي|المستندات|الملفات|الباقي)"
)
#: The words of a request around the document it is about.
_STYLE_WORDS_TEXT = """
    style house look like rest stuff company match brand restyle reformat apply give put make
    template reuse future hire tenant other font fonts colour colours color colors turn use
    our my usual starting point every new ستايل نمط اسلوب تبعي الخاص معتمد مؤسستي طبق حط نسق
"""
_STYLE_WORDS = frozenset(_stem(word) for word in _STYLE_WORDS_TEXT.split())
#: "do I have an invoice template? if not make one".
_IF_NOT_MAKE = re.compile(
    r"\bif\s+not\s*,?\s+(?:please\s+)?(?:make|create|design|build)\s+(?:me\s+)?(?:one|it)\b"
    r"|(?<!\w)(?:اذا|لو|ان)\s+(?:لا|ما\s+في)\s*,?\s*(?:صمم|اعمل|انشي)"
)
#: "where can I download it?": the file asked for as a question.
_WHERE_FILE = re.compile(
    r"where\s+(?:can|do|could)\s+i\s+(?:download|get|find|save)\s+(?:it|that|this|the\s+file)\b"
    r"|(?:وين|من\s+وين)\s+(?:بنزل|بحمل|بلاقي)(?:\u0647\u0627?)?"
)


def _plausible(intent: Intent, read: _Read, history: Sequence[ChatMessage]) -> bool:
    """Whether the model's reading holds up against the message's own words: an
    export names data or a format, a restyle a style, an undo follows an organize, a
    setting names the theme or the app's language. Measured (Ali, 2026-11-04): the model
    read "turn the Q3 sales report into a PowerPoint" as an export, "make this Word file
    a PowerPoint" as a restyle and "and in arabic?" as the app's language. A request that
    does not hold up is answered with words instead -- a reply, not an action."""
    body = read.body
    # The words can be the conversation's: "sort out that thing we talked about".
    said = " ".join([body, *(_fold(m["content"]) for m in history[-4:])])
    if intent is Intent.MAKE_DOCUMENT:
        return _makes_document(read)  # only what the rules would make
    if intent is Intent.DELETE_DOCUMENT:
        return _DELETING.match(body) is not None  # asked in so many words, or not at all
    if intent is Intent.EDIT_DOCUMENT:
        return _EDITING.match(body) is not None or _IN_DOCUMENT_LEAD.match(body) is not None
    if intent is Intent.RENAME_DOCUMENT:
        return any(pattern.match(body) for pattern in _RENAMING)
    if intent is Intent.SET_CATEGORY:
        return _CATEGORY_WORD.search(body) is not None
    if intent is Intent.RUN_COMMAND:
        return True  # the command is checked by name in _build
    if intent is Intent.CORRELATE:
        return _correlates(read)
    if intent is Intent.EXPORT:
        return bool(_EXPORTING.search(said) or _FORMAT.search(said) or _DATA_WORDS.search(said))
    if intent is Intent.RESTYLE:
        return bool(_HOUSE_STYLE.search(said) or _RESTYLING.match(body) or _STYLE_SAID.search(said))
    if intent is Intent.UNDO_ORGANIZE:
        # A bare "undo" with nothing before it is the model's to read; after an export,
        # there is no organize to undo.
        return not history or _ORGANIZING_WORD.search(said) is not None
    if intent is Intent.SETTING:
        return (
            _setting(body) is not None
            or re.search(f"{_DARK}|{_LIGHT}", said) is not None
            or (
                _LANGUAGE.search(said) is not None
                and (_APP_WORD.search(said) is not None or _CHANGE.search(said) is not None)
            )
        )
    return True


_DATA_WORDS = re.compile(
    r"\b(?:data|records|spreadsheet|excel|database|backup|metadata|csv|json)\b"
    r"|(?<!\w)(?:بيانات|البيانات|اكسل|جدول|قاعده)(?!\w)"
)
_STYLE_SAID = re.compile(
    r"\b(?:style|styled|look|font|fonts|colou?rs?|brand|branding|letterhead)\b"
    r"|(?<!\w)(?:ستايل|نمط|اسلوب|تنسيق|الوان|شعار)(?!\w)"
)


#: A short message that picks: "the modern one", "the second one", "open it".
_PICK_WORDS = 10
_PICKING = re.compile(
    # One, not "the ones with rami": several is a narrower search.
    r"\b(?:the|that|this)\s+(?:[\w+#-]+\s+){0,2}one\b"
    r"|\b(?:first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th)\b"
    r"|^(?:(?:ok(?:ay)?|yes|sure|then|now)\s+)?(?:open|send|fill|use|show|rewrite)\s+"
    r"(?:it|that|this)\b"
    r"|(?<!\w)(?:الاول|الاولي|الثاني|الثانيه|الثالث|الاخير|الاخيره|العربي|العربيه|بالعربي"
    r"|الانجليزي|بالانجليزي)(?!\w)"
)
_IT_ALONE = re.compile(r"\b(?:open|send|show)\s+(?:it|that|this)\b|(?<!\w)افتح\u0647\u0627?(?!\w)")
_ORDINALS = {
    "first": 0,
    "1st": 0,
    "second": 1,
    "2nd": 1,
    "third": 2,
    "3rd": 2,
    "fourth": 3,
    "4th": 3,
    "fifth": 4,
    "5th": 4,
    "last": -1,
    "الاول": 0,
    "الاولي": 0,
    "الثاني": 1,
    "الثانيه": 1,
    "الثالث": 2,
    "الاخير": -1,
    "الاخيره": -1,
}
_PICK_WORDS_IGNORED = frozenset(
    {"one", "ones", "open", "fill", "send", "use", "show", "ok", "okay", "yes", "sure", "pick"}
)


def _choose(body: str, offered: Sequence[tuple[str, str, str]]) -> tuple[str, str, str] | None:
    """Which of `offered` a message picks: by place, by a word of its name ("the
    modern one", "the java one"), by its language ("the arabic one"), or the only one."""
    if not offered:
        return None
    for word, index in _ORDINALS.items():
        if re.search(rf"(?<!\w){word}(?!\w)", body):
            return offered[index] if -len(offered) <= index < len(offered) else None
    if re.search(r"\barabic\b|(?<!\w)(?:العربي|العربيه|بالعربي)(?!\w)", body):
        arabic = [o for o in offered if _ARABIC.search(o[2])]
        return arabic[0] if len(arabic) == 1 else None
    if re.search(r"\benglish\b|(?<!\w)(?:الانجليزي|الانكليزي)(?!\w)", body):
        latin = [o for o in offered if not _ARABIC.search(o[2])]
        return latin[0] if len(latin) == 1 else None
    words = {_stem(w) for w in _words(body)} - _FILLER - _PICK_WORDS_IGNORED
    if words:
        named = [o for o in offered if words <= _said(words, _name_words(o[2]))]
        return named[0] if len(named) == 1 else None
    return offered[0] if len(offered) == 1 else None


def _own_intent(body: str) -> Intent | None:
    """What a picking message says to do itself: "open the first one"."""
    if _OPENING.match(body):
        return Intent.OPEN_DOCUMENT
    if _FILLING_IN.match(body) or _WRITING.match(body):
        return Intent.WRITE_DOCUMENT
    if _SENDING.match(body):
        return Intent.SEND_FILE
    if _REWRITING.match(body):
        return Intent.REWRITE_DOCUMENT
    if _EXTRACTING.match(body):
        return Intent.EXTRACT_TEMPLATE
    return None


def _steps(body: str) -> list[tuple[int, int]]:
    """Where each step of a message starts and ends in its body: "make a mobile app
    for gym and fill this template and send it to me" is three. A step starts at a
    verb only, so "a gym and spa app" stays whole."""
    spans, start = [], 0
    for found in _NEXT_STEP.finditer(body):
        spans.append((start, found.start()))
        start = found.end()
    spans.append((start, len(body)))
    return [(s, e) for s, e in spans if body[s:e].strip()]


def _writing_parts(read: _Read) -> tuple[str, str]:
    """A request to write, apart: the words that name the template (folded), and what
    to write about (as typed).

    "fill it with a mobile app project about a gym" -> ("fill it", "a mobile app
    project about a gym"): the words after "with" / "about" / "for". "make a mobile
    app for gym and fill this template and send it to me" -> ("fill this template",
    "a mobile app for gym"): beside a step that fills a template, what a step makes
    is what to write about, and a step that sends or downloads it is neither."""
    body = read.body
    steps = [
        (s, e) for n, (s, e) in enumerate(_steps(body)) if n == 0 or not _DELIVERY.match(body, s)
    ]
    filling = any(_fills(body, s, e) for s, e in steps)
    named: list[str] = []
    about = ""
    for start, end in steps:
        verb = _WRITING.match(body, start)
        if filling and verb is not None and not _fills(body, start, end):
            made = _OBJECT_START.match(body, verb.end())
            about = about or _unpointed(read.cut(made.end() if made else verb.end(), end))
            continue
        cut, said = start, ""
        for found in _BRIEF.finditer(body, start, end):
            rest = body[found.end() : end]
            if _content(rest) and not _NOT_A_BRIEF.match(rest):
                cut, said = found.start(), _unpointed(read.cut(found.end(), end))
                same = _SAME_TEMPLATE.search(rest)
                if same is not None:
                    # "... بطرابلس على نفس قالب تقرير لبنان": the template is named there.
                    named.append(rest[same.start() :])
                    said = _unpointed(read.cut(found.end(), found.end() + same.start()))
                break
        else:
            cut = end
        named.append(body[start:cut])
        about = about or said
    return " ".join(named), about


def _fills(body: str, start: int, end: int) -> bool:
    """Whether a step fills a template: "fill this template", "use the attached file"."""
    return _FILLING_IN.match(body, start) is not None or (
        _USING.match(body, start) is not None and _points_at_template(body[start:end])
    )


def _unpointed(brief: str) -> str:
    """A brief without the template it ends on: "my gym app using this template" ->
    "my gym app"."""
    found = _TRAILING_POINTER.search(brief)
    if found is None:
        return brief
    word = found.group(1) or found.group(2)
    return brief[: found.start()].strip() if word is None or _template_word(word) else brief


def _template_word(word: str) -> bool:
    """Whether a word means the template or the file, mistyped too: "tempalte"."""
    root = _root(_fold(word))
    return any(_alike(root, noun) for noun in _TEMPLATE_WORDS)


def _alike(word: str, other: str) -> bool:
    return word == other or (
        len(word) >= _TYPO_LENGTH
        and len(other) >= _TYPO_LENGTH
        and difflib.SequenceMatcher(None, word, other).ratio() >= _TYPO_MATCH
    )


def _points_at_template(body: str) -> bool:
    """Whether a message points at a template or file anywhere in it: "this
    tempalte", "the attached file", "هذا القالب", "المرفق"."""
    if _ATTACHED.search(body):
        return True
    return any(
        _template_word(found.group(1) or found.group(2)) for found in _POINTER.finditer(body)
    )


def _about(brief: str, name: str) -> str:
    """The brief, unless it only names the template: "write a proposal for the FYP"
    is the FYP proposal, not a proposal about it."""
    words = _content(_fold(brief))
    return "" if not words or words <= _said(words, _name_words(name)) else brief


#: A drive letter starts a Windows path: "C:\Users\..." or "D:/scans".
_DRIVE = re.compile(r"(?<!\w)[A-Za-z]:[\\/]")


def _paths(typed: str) -> list[Path]:
    """Paths typed in a message that are on disk. A path can hold spaces, so each is
    read up to the next path or the end of the line and shortened a word at a time
    until it names something: "import C:\\My Files please" finds C:\\My Files."""
    starts = [found.start() for found in _DRIVE.finditer(typed)]
    paths: list[Path] = []
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(typed)
        candidate = re.split(r'[\n"<>|?*«»؟]', typed[start:end])[0]
        words = candidate.split(" ")
        while words:
            text = " ".join(words).rstrip(" \t.,;:!)]}'،")
            words.pop()
            if len(text) <= 3:  # a bare drive is never what is meant
                continue
            try:
                if Path(text).exists():
                    paths.append(Path(text))
                    break
            except OSError:
                continue
    return paths


_FILE_NAME = re.compile(
    r'"([^"\\/:]+\.(?:docx?|pdf|txt|md|pptx|png|jpe?g|tiff?|bmp))"'
    r"|(?<![\w\\/:.\-])([\w\-()]+(?:\.[\w\-()]+)*"
    r"\.(?:docx?|pdf|txt|md|pptx|png|jpe?g|tiff?|bmp))"
    r"(?![\w.])",
    re.IGNORECASE,
)


def _bare_names(typed: str) -> list[str]:
    """File names typed without a folder: "report.docx", or "my report.docx" quoted."""
    return [quoted or bare for quoted, bare in _FILE_NAME.findall(_DRIVE.sub(" ", typed))]


def _starts(words: str) -> re.Pattern[str]:
    """A message that starts with one of `words` (patterns, apart by whitespace), as a
    whole word."""
    return re.compile(r"(?:" + "|".join(words.split()) + r")(?!\w)")


# --- the rules ---------------------------------------------------------------------------
#
# Every pattern reads folded text (_Text): lower case; Arabic without its marks, and
# with the letters people type interchangeably folded as the search index folds them
# (hamza forms as alef, teh marbuta as heh, alef maqsura as yeh). So "صدّر" is written
# صدر here, "إلى" الي, "قائمة" قايمه. Patterns that read a message's start are matched
# at `body`, after "please", "can you", "من فضلك", "أريد" are taken off (_POLITE).
# A lone alef or heh is written \u0627 / \u0647: ruff reads them as Latin l and o.

_POLITE = re.compile(
    r"\s*(?:"
    r"please|pls|plz|kindly|hey|hi|hello|ok(?:ay)?|so|now|then|also|and|just|quickly"
    r"|hmm+|umm*|uh+|well|actually|no(?:\s+no)?|nope|nah|لا(?:\s+لا)?"
    r"|go\s+ahead\s+and|would\s+you\s+mind|(?:can|could|would|will)\s+(?:you|u)(?:\s+please)?"
    r"|(?:is|would)\s+it\s+(?:be\s+)?possible\s+(?:for\s+you\s+)?to"
    r"|(?:can|could|may)\s+i|help\s+me(?:\s+to)?|let'?s|let\s+me"
    r"|(?P<want>i(?:\s+really)?(?:\s+(?:want|need|would\s+like|would\s+love|wanna)"
    r"|'?d\s+(?:like|love))(?:\s+you)?(?:\s+to)?)"
    r"|من\s+فضلك|لو\s+سمحت|رجاء|الرجاء|لطفا|ممكن(?:\s+ان)?|يا\s+ريت"
    r"|هل\s+(?:يمكنك|يمكن|تستطيع|ممكن)(?:\s+ان)?|يمكنك(?:\s+ان)?|بامكانك(?:\s+ان)?"
    r"|(?P<want_ar>(?:اريد|اود|ابغي|ابي|بدي|حابب|احتاج)(?:ك)?(?:\s+منك)?(?:\s+ان)?)"
    r"|ساعدني(?:\s+(?:في|علي))?|دعنا|خلينا"
    # «هلّق اعمل لي ...», «الحين سوّ ...», «والآن اكتب ...»: "now" (Ali, 2026-11-10).
    r"|هلق|هلا|هسا|هسه|الحين|الان|والان"
    r")(?=[\s,!.:;?]|$)[\s,!.:;]*"
)

_CLOSING = re.compile(
    r"(?:[\s,]+(?:please|pls|thanks|thank\s+you|thx|for\s+me|now|من\s+فضلك|لو\s+سمحت|شكرا|رجاء)"
    r"|^(?:please|thanks|thank\s+you))[\s.!?,;:…]*$"
)

#: A message that starts as a question. "do" only before who or what is asked about:
#: "do I have ...?" is a question, "do a search" is not.
_QUESTION = re.compile(
    r"(?:what|what'?s|who|who'?s|whom|whose|when|where|where'?s|why|how|which"
    r"|is|isn'?t|are|aren'?t|was|wasn'?t|were|does|doesn'?t|did|didn'?t|don'?t"
    r"|do(?=\s+(?:i|we|you|they|he|she|it|the|my|our|any|these|those|all)\b)"
    r"|has|hasn'?t|have|haven'?t|had|should|shall|would|will|can|could|may|might|must|am"
    r"|ما|ماذا|ماهي|ماهو|من|متي|اين|لماذا|لم|كيف|كم|هل|اي|ايه|ايش|شو|وين|ليش|ليه|قديش|بكم"
    r"|مين|ايمتي|اديش"
    r")(?!\w)"
)
#: Said like a request, answered with words: "fill me in on ...", "reorganize that as a
#: table", "put it in bullet points" -- the last answer reshaped, not a document.
_ANSWER_ONLY = re.compile(
    r"fill\s+(?:me|us)\s+in\b"
    r"|(?:re-?organi[sz]e|re-?write|re-?format|re-?phrase|format|redo|put|make|turn|show"
    r"|give\s+(?:me|us)|present|convert|write|say)\s+(?:that|it|this|those|these|them|the\s+answer)"
    r"\s+(?:again\s+)?(?:as|in|into|like)\s+(?:a\s+|an\s+)?(?:table|list|bullets?|bullet\s+points"
    r"|points|summary|paragraph|email|e-mail|tweet|shorter|simpler|plain|english|arabic|french"
    r"|simple)\b"
)
#: A how-to or a piece of advice: "is there a way to ...?", "how do I import ...?",
#: "which of my templates should I use ...?".
_HOW_TO = re.compile(
    r"(?:is|are)\s+there\s+(?:a|any)\s+(?:way|option)"
    r"|how\s+(?:do|can|could|should|would|might)\s+(?:i|we|you|one)\b"
    r"|which\s+(?:of\s+)?(?:my\s+|the\s+|these\s+)?\w+\s+should\s+(?:i|we)\b"
    r"|(?:should|shall)\s+i\s+use\b"
    r"|كيف(?!\w)|شو\s+بعمل\s+ل"
)
_HAVING = re.compile(r"have\s+(?:a|an|the)\s+(?:copy|file|version|blank)\b")
#: A question word anywhere: a follow-up holding one is a question of its own.
_QUESTION_WORD = re.compile(
    r"\b(?:what|who|when|where|why|how|which)\b|(?<!\w)(?:ما|ماذا|متي|اين|لماذا|كيف|كم|هل)(?!\w)"
)
#: Verbs that ask for an answer from the documents.
_ASKING = _starts(
    r"summari[sz]e summary sum\s+up explain tell describe list translate compare answer "
    r"analy[sz]e check review count read quote define clarify know understand find "
    r"figure\s+out work\s+out calculate identify outline paraphrase rewrite rephrase "
    r"simplify shorten proofread recommend suggest show give\s+me display remind highlight "
    r"extract look\s+up لخص تلخيص اشرح شرح وضح اخبرني قل\s+لي قلي ترجم ترجمه قارن مقارنه "
    r"اذكر عدد حلل تحليل راجع اعطني اعطيني احسب فسر"
)
#: Verbs that ask for something to be done: when nothing more specific matches, the
#: model reads the message.
_DOING = _starts(
    r"put get turn set switch change make create build generate produce prepare start "
    r"begin convert apply save send copy move bring back do run take clean tidy arrange "
    r"group split merge use add remove delete rename update fill write draft design store "
    r"keep transfer zip print restore reset enable disable load upload download import "
    r"export organi[sz]e sort search look undo revert file style format go navigate launch "
    r"pull dump share redo compose type return come\s+up ضع حط اجعل خل(?:ي)? (?:ت)?حول "
    r"(?:ت)?غير بدل [ات]نشي [ات]عمل [ات]صنع (?:ت)?جهز تجهيز (?:ت)?حضر [ات]بدا [ات]حفظ "
    r"[ات]رسل [ات]نسخ [ات]نقل [ات]ضف [ات]حذف (?:ت)?رتب (?:ت)?نظف (?:ت)?شغل [ات]ستخدم "
    r"[ات]فتح [ات]ذهب [ات]نتقل (?:ت)?صدر [ات]ستورد (?:ت)?نظم [ات]بحث [ات]كتب (?:ت)?صمم "
    r"(?:ت)?طبق (?:ت)?نسق (?:ت)?عبي [ات]ملا [ات]عد [ات]ستخرج (?:ت)?نزل (?:ت)?حمل [ات]رفع "
    r"تراجع الغ هات (?:ت)?جيب وريني خذ روح [ات]عرض اظهر رجع"
)

# Settings: the theme and the interface language.
_LANGUAGE_NAME = r"(?:arabic|english|(?:بال|لل|ال|ل|ب)?(?:عربي|انجليزي|انكليزي)\u0647?)"
_DARK = r"(?:dark|darker|night|black|(?:ال)?(?:داكن|مظلم|ليلي|اسود|غامق))"
_LIGHT = r"(?:light|lighter|bright|white|day|(?:ال)?(?:فاتح|ساطع|نهاري|ابيض|عادي))"
_CHANGE = _starts(
    r"switch change set turn make go use enable put activate apply (?:ت)?غير تغيير "
    r"(?:ت)?حول تحويل (?:ت)?بدل تبديل اجعل(?:\u0647\u0627?)? خلي(?:\u0647\u0627?)? "
    r"[ات]ستخدم [ات]ستعمل (?:ت)?فعل (?:ت)?شغل"
)
#: "dark mode", "light theme", "theme to dark", "الوضع الداكن".
_THEME_NOUN = re.compile(
    rf"\b(?P<a>{_DARK}|{_LIGHT})\s*(?:mode|theme)\b"
    rf"|\b(?:theme|mode)\s+(?:to\s+)?(?P<b>{_DARK}|{_LIGHT})\b"
    rf"|(?:ال)?(?:وضع|ثيم|سمه|مظهر)\s+(?P<c>{_DARK}|{_LIGHT})(?!\w)"
)
#: "make it dark", "switch to light", "turn on night mode", "خلّيه داكن".
_THEME_SHORT = re.compile(
    r"(?:switch|change|set|turn|make|go|use|enable|put|activate|غير|حول|بدل|اجعل|خلي|فعل|شغل)"
    r"(?:\u0647\u0627?)?(?:\s+(?:it|everything|on|back"
    r"|the\s+(?:app|screen|theme|window|background|colou?rs)"
    r"|البرنامج|التطبيق|الشاشه|الخلفيه|الالوان|المظهر|الثيم|الوضع|كل\s+شي[يء]?))*"
    r"\s+(?:to|into|on|الي|ل|علي)?\s*(?:the\s+)?(?:ال|لل)?(?:وضع\s+)?"
    rf"(?P<value>{_DARK}|{_LIGHT})"
    r"(?:\s+(?:mode|theme|colou?rs?|background|version|look|one))?"
)
#: Words that make a language the app's: "the interface", "اللغة", "البرنامج".
_APP_WORD = re.compile(
    r"\b(?:language|interface|ui|app|application|display|menus?|screens?|program|buttons)\b"
    r"|(?<!\w)(?:ال)?(?:لغه|واجهه|برنامج|تطبيق|قوايم|ازرار)(?!\w)"
)
#: "switch to Arabic", "use English", "حوّل للعربية": the language and nothing else.
_LANGUAGE_SHORT = re.compile(
    r"(?:switch|change|set|use|go|turn|make\s+it|put\s+it|حول|غير|بدل|استخدم|استعمل|خلي|اجعل)"
    r"(?:\u0647\u0627?)?\s+(?:(?:it|everything|back)\s+)?(?:to|into|in|الي|ل|علي)?\s*"
    rf"(?P<value>{_LANGUAGE_NAME})(?:\s+(?:language|interface|ui|mode))?"
)
_LANGUAGE = re.compile(rf"(?<!\w)(?P<value>{_LANGUAGE_NAME})(?!\w)")


#: The theme asked for by how it feels: "too dark, I can't read anything", "the white
#: background is killing my eyes at night", "switch theme".
_TOO_DARK = re.compile(
    r"\btoo\s+dark\b|\bcan'?t\s+(?:read|see)\b.*\bdark\b|\bdark\b.*\bcan'?t\s+(?:read|see)\b"
    r"|(?<!\w)(?:كتير\s+)?(?:غامق|معتم)\s+(?:كتير|كثير|جدا)"
)
_TOO_BRIGHT = re.compile(
    r"\b(?:too\s+(?:bright|white)|white\s+background|bright\s+screen)\b.*\b(?:eyes?|night|hurts?"
    r"|killing|blind\w*)\b|\b(?:eyes?|night)\b.*\b(?:too\s+bright|white\s+background)\b"
    r"|(?<!\w)(?:الابيض|الضو)\s+(?:عم\s+)?(?:يوجع|يعمي|قوي)"
)
_SWITCH_THEME = re.compile(
    r"(?:switch|change|toggle|flip)\s+(?:the\s+)?(?:theme|mode|colou?rs)\s*$"
)
#: "translate the app to arabic", "switch everything to arabic for him".
_APP_TO_LANGUAGE = re.compile(
    r"\b(?:translate|switch|change|turn|set|put)\s+(?:the\s+)?(?:app|everything|interface|menus"
    r"|program|whole\s+thing)\s+(?:in)?to\s+(?P<value>arabic|english)\b"
)


def _setting(body: str) -> tuple[Literal["theme", "language"], str] | None:
    """The setting a message changes, and to what: ("theme", "dark") and the like."""
    if _TOO_DARK.search(body):
        return ("theme", "light")
    if _TOO_BRIGHT.search(body):
        return ("theme", "dark")
    to_language = _APP_TO_LANGUAGE.search(body)
    if to_language is not None:
        return ("language", "ar" if to_language.group("value") == "arabic" else "en")
    short = len(_words(body)) <= _SHORT_SETTING
    theme = _THEME_NOUN.search(body)
    if theme is not None and (short or _CHANGE.match(body)):
        said = theme.group("a") or theme.group("b") or theme.group("c") or ""
        return ("theme", "dark" if re.fullmatch(_DARK, said) else "light")
    theme = _THEME_SHORT.fullmatch(body)
    if theme is not None:
        return ("theme", "dark" if re.fullmatch(_DARK, theme.group("value")) else "light")
    language = _LANGUAGE_SHORT.fullmatch(body)
    if language is None:
        found = _LANGUAGE.search(body)
        app = _APP_WORD.search(body)
        if found is None or app is None or not (_CHANGE.match(body) or short):
            return None
        language = found
    said = language.group("value")
    return ("language", "ar" if said == "arabic" or "عربي" in said else "en")


_SHORT_SETTING = 4


def _valid_setting(setting: str, value: str) -> tuple[Literal["theme", "language"], str] | None:
    if setting == "theme" and value in ("light", "dark"):
        return ("theme", value)
    if setting == "language" and value in ("en", "ar"):
        return ("language", value)
    return None


# Undoing an organize.
_UNDO = _starts(r"undo revert reverse roll\s*back cancel restore تراجع الغ الغاء استرجع [ات]?رجع")
_ORGANIZING_WORD = re.compile(
    r"organi[sz]\w*|\bsort\w*|\bfiling\b|\btid(?:y|ied)\w*|\barrang\w*|\bmov\w*|\bfolders?\b"
    r"|تنظيم|التنظيم|ترتيب|الترتيب|(?<!\w)نقل|النقل|فرز|الفرز|المجلدات|نظمت|رتبت"
)
_UNORGANIZE = re.compile(
    r"\bun-?organi[sz]e\b"
    r"|\bput\s+(?:the\s+|my\s+|all\s+(?:the\s+|my\s+)?)?(?:files|documents|docs|everything|them|it"
    r"|things)"
    r"\s+back\b"
    r"|(?:اعد|ارجع|رجع)\s+(?:ال)?(?:ملفات|مستندات|كل\s+شي[يء]?)\s+(?:الي|ل)?\s*(?:اماكنها|مكانها"
    r"|مواقعها|كما\s+كانت)"
)
_BRING_BACK = re.compile(
    r"\bwhere\s+did\s+(?:all\s+)?(?:my|the)\s+(?:files|documents|docs)\s+go\b.*\b(?:bring|put)\s+"
    r"them\s+back\b|\bput\s+(?:everything|it\s+all)\s+back\s+(?:the\s+way|how|where)\b"
)
_UNDO_LAST = re.compile(r"[,.;]\s*(?:please\s+)?(?:undo|revert|reverse)\s+(?:that|it|this)\b")
_BARE_UNDO = re.compile(
    r"(?:undo|revert|reverse|cancel)(?:\s+(?:that|it|this|everything|(?:the\s+)?last"
    r"(?:\s+(?:one|change|action|step))?))?"
    r"|(?:تراجع|الغ|الغاء)(?:\s+(?:عن\s+)?(?:ذلك|هذا|هذه|الاخير|اخر\s+\w+|كل\s+شي[يء]?))?"
)


def _undoes(body: str, history: Sequence[ChatMessage]) -> bool:
    """Whether a message undoes an organize: says so, or says "undo that" just after
    one."""
    if _UNORGANIZE.search(body) or _BRING_BACK.search(body):
        return True
    # "I didn't want my files moved around, undo that": the undo said last.
    if _UNDO_LAST.search(body) and _ORGANIZING_WORD.search(body):
        return True
    if not _UNDO.match(body) or body.startswith(("اعد تنظيم", "اعاده تنظيم")):
        return False
    if _ORGANIZING_WORD.search(body):
        return True
    return _BARE_UNDO.fullmatch(body) is not None and any(
        _ORGANIZING_WORD.search(_fold(m["content"])) for m in history[-4:]
    )


# Listing templates: allowed to be a question ("what templates do I have?").
_TEMPLATES_PLURAL = re.compile(r"\btemplates\b|(?<!\w)(?:ال)?(?:قوالب|نماذج)(?!\w)")
_ANY_TEMPLATE = re.compile(
    r"\b(?:is|are)\s+there\s+(?:a|an|any)\s+templates?\b|\bany\s+(?:\w+\s+)?templates?\b"
    r"|\bdo\s+(?:i|we)\s+have\s+(?:a|an|any)\s+(?:\w+\s+)?templates?\b"
    r"|\bwhat\s+(?:kinds?\s+of\s+|types?\s+of\s+|sorts?\s+of\s+)?(?:documents?\s+)?can\s+"
    r"(?:you|i|we)\s+(?:write|make|fill|create|draft|generate)\b"
)
_SHOWING = _starts(
    r"list show(?:\s+me)? display see view give\s+me tell\s+me my all available templates "
    r"[ات]عرض(?:\s+لي)? اظهر(?:\s+لي)? وريني عندي لدي (?:ال)?قوالب (?:ال)?نماذج "
    r"خليني\s+اشوف فرجيني(?:\s+ياهم)?"
)


def _lists_templates(body: str, question: bool) -> bool:
    if _ANY_TEMPLATE.search(body):
        return True
    return _TEMPLATES_PLURAL.search(body) is not None and (
        question or _SHOWING.match(body) is not None
    )


# Opening a screen.
_GOING = _starts(
    r"open go\s+to goto take\s+me\s+to navigate\s+to switch\s+to jump\s+to bring\s+up "
    r"show(?:\s+me)? display view launch [ات]فتح(?:\s+لي)? [ات]ذهب\s+(?:الي|ل) "
    r"روح\s+(?:علي|ع|الي|ل) [ات]نتقل\s+(?:الي|ل) خذني\s+(?:الي|ل) ودني\s+(?:علي|ل) "
    r"[ات]عرض(?:\s+لي)? اظهر(?:\s+لي)? وريني"
)
_SCREEN_NAMES = {
    "settings": r"settings?(?:\s*(?:&|and)\s*health)?|preferences|options|(?:ال)?اعدادات"
    r"|الضبط",
    # The menus' own names too: "People & places", "Template library".
    "entities": r"entities|entity|(?:ال)?كيانات"
    r"|people(?:\s*(?:&|and)\s*(?:places|organi[sz]ations))?|(?:ال)?اشخاص\s+و\s*(?:ال)?اماكن",
    "templates": r"templates?\s+library|templates?|(?:ال)?قوالب|مكتبه\s+(?:ال)?قوالب",
    "search": r"search|(?:ال)?بحث",
    "documents": r"(?:all\s+)?documents|library|docs|files|(?:ال)?مستندات|المكتبه|(?:ال)?ملفات",
    "import": r"import|imports|(?:ال)?استيراد",
    "organize": r"organi[sz](?:e|er|ing)|(?:ال)?تنظيم",
    "export": r"exports?|(?:ال)?تصدير",
    "overview": r"(?:library\s+)?overview|dashboard|home|(?:ال)?نظره\s+(?:ال)?عامه"
    r"|لوحه\s+(?:ال)?تحكم|(?:ال)?رييسيه",
    "needs_review": r"(?:(?:documents?|files?)\s+)?(?:(?:that|which)\s+)?(?:needs?|needing)\s+"
    r"(?:a\s+)?review|(?:ال)?مستندات\s+(?:التي\s+)?(?:تحتاج|بحاجه)\s+(?:الي\s+)?(?:ال)?مراجعه"
    r"|يحتاج\s+(?:الي\s+)?مراجعه",
    "saved_searches": r"saved\s+searches|عمليات\s+(?:ال)?بحث\s+(?:ال)?محفوظه",
    "health": r"health(?:\s+checks?)?|(?:ال)?فحوصات",
    "house_style": r"house\s+style|(?:ال)?نمط\s+(?:ال)?خاص",
    "saved_details": r"(?:your\s+)?saved\s+details|(?:ال)?بيانات\s+(?:ال)?محفوظه"
    r"|بياناتي\s+(?:ال)?محفوظه",
}
_SCREEN = re.compile(
    r"\s*(?:the\s+|my\s+|(?:ال)?(?:شاشه|صفحه|قسم|تبويب)\s+)?"
    r"(?P<name>" + "|".join(f"(?P<{key}>{words})" for key, words in _SCREEN_NAMES.items()) + r")"
    r"(?:\s+(?:screen|page|tab|view|section|window|panel|menu))?"
    r"(?:\s+(?:then|now|again|please|for\s+me|بليز|هلق))?(?:\s*[,،;].*)?\s*$"
)
#: "where is the templates page?", "وين صفحة القوالب؟": asking for a screen is opening it.
_WHERE = re.compile(r"(?:where(?:'s|\s+is|\s+are|\s+do\s+i\s+find)|وين|اين)\s+")
#: "show me my documents" is the chat's list of them (ChatRouter's library_overview),
#: and "show me the templates" is LIST_TEMPLATES: "show" opens only the other screens.
_SHOW_ONLY = _starts(r"show(?:\s+me)? display view [ات]عرض(?:\s+لي)? اظهر(?:\s+لي)? وريني")


_WAITING_IN = re.compile(r"what(?:'s|\s+is)\s+(?:waiting\s+)?in\s+(?:the\s+)?needs?\s+review")
_BARE_SCREEN = re.compile(
    r"(?:my\s+|the\s+)?(?:saved\s+searches|saved\s+details|house\s+style|needs\s+review"
    r"|people\s+(?:&|and)\s+places|template\s+library)"
)


def _screen(body: str) -> str | None:
    """The screen a message opens: "open settings", "go to the entities screen", "where
    is the templates page?"."""
    if _SETS_HOUSE_STYLE.match(body):
        return "house_style"
    if _WAITING_IN.match(body):
        return "needs_review"
    if _BARE_SCREEN.fullmatch(body):
        found = _SCREEN.match(body)
        return next(key for key in _SCREEN_NAMES if found.group(key)) if found else None
    verb = _GOING.match(body)
    where = _WHERE.match(body) if verb is None else None
    if verb is None and where is None:
        return None
    found = _SCREEN.match(body, (verb or where).end())  # type: ignore[union-attr]
    if found is None:
        return None
    # The screen's name ends the message: "where are the documents about rent?" is a
    # question.
    screen = next(key for key in _SCREEN_NAMES if found.group(key))
    if _SHOW_ONLY.match(body) and screen in ("documents", "templates"):
        return None
    return screen


# Filling a template from a list.
_FROM_LIST = re.compile(
    r"\b(?:from|using|with|off|based\s+on)\s+(?:a|an|my|the|this|that|our)?\s*(?:\w+\s+){0,2}?"
    r"(?:list|spreadsheet|excel|sheet|csv|table|xlsx|roster)\b"
    r"|\b(?:for|to)\s+(?:each|every|everyone|everybody|all)\b(?:\s+[\w-]+){0,3}?\s+(?:in|on|from)\s+"
    r"(?:a|an|my|the|this|that)?\s*(?:[\w-]+\s+){0,2}(?:list|spreadsheet|sheet|excel|csv|table)\b"
    # "fill the cover letter for each of these: Murex, Anghami, Touch"
    r"|\bfor\s+(?:each|every\s+one|all)\s+of\s+(?:these|them|those|the\s+following)\s*:"
    r"|\bmail\s*-?\s*merge\b|\b(?:batch|bulk)\s+(?:fill|generate|create|make)"
    r"|\b(?:from|using|in|on)\s+[\w-]+\.(?:xlsx|xls|csv)\b"
    r"|\b(?:one|a)\s+[\w-]+(?:\s+[\w-]+)?\s+(?:per|for\s+each|for\s+every)\s+(?:person|row|name|line"
    r"|entry|student|employee|intern|company|participant)\b"
    r"|(?:من|حسب|باستخدام|بناء\s+علي)\s+(?:ال)?(?:قايمه|جدول|لايحه|اكسل|كشف|ملف\s+(?:ال)?اكسل)"
    r"|لكل\s+(?:ال)?\w+\s+(?:يلي|اللي|الذين|الي)?\s*(?:في|ب|من|علي)\s*(?:ال)?(?:ملف|قايمه|جدول|اكسل|لايحه)"
    r"|لكل\s+(?:شخص|اسم|سطر|واحد|طالب|موظف|مشارك)\s+(?:في|من|بال|علي)"
)
_EACH = re.compile(r"\b(?:each|every|per)\b|(?<!\w)(?:لكل|كل\s+واحد)(?!\w)")
_MERGE = re.compile(
    r"\bmail\s*-?\s*merge\b|\b(?:batch|bulk)\s+(?:fill|generate|create|make)"
    r"|\b(?:one|a)\s+[\w-]+(?:\s+[\w-]+)?\s+(?:per|for\s+each|for\s+every)\s+(?:person|row|name"
    r"|line|entry|student|employee|intern|company|participant)\b"
)
_FILLING = _starts(
    r"fill(?:\s+(?:in|out))? generate make create produce print prepare do run write issue "
    r"send use (?:ت)?عبي تعبيه [ات]ملا ملء [ات]صنع [ات]نشي انشاء [ات]عمل (?:ت)?ولد توليد "
    r"[ات]طبع (?:ت)?جهز (?:ت)?حضر [ات]كتب [ات]صدر [ات]ستخدم"
)

# Designing a new template.
_TEMPLATE_NOUN = re.compile(r"\btemplates?\b|(?<!\w)(?:ال)?(?:قالب|قالبا|قوالب|نموذج|نموذجا)(?!\w)")
_DESIGNING = _starts(r"design (?:ت)?صمم تصميم")
_MAKING = _starts(
    r"create make build draft generate prepare set\s+up craft produce come\s+up\s+with "
    r"write give\s+me [ات]نشي انشاء [ات]عمل [ات]صنع (?:ت)?جهز (?:ت)?حضر [ات]عد اعداد "
    r"[ات]بن(?:ي)? [ات]كتب (?:ت)?ولد"
)
#: The template made is a new one: "a template", "a new template", "a minutes template"
#: -- not "my CV from the template".
_NEW_TEMPLATE = re.compile(
    r"\s*(?:(?:me|us|لي|لنا)\s+)?(?:a|an|new|another|one|some|my\s+own|our\s+own)\b"
    r"(?:\s+(?!from\b|using\b|with\b|based\b|on\b)\w+){0,4}?\s+templates?\b"
    r"|\s*(?:(?:me|us|لي|لنا)\s+)?(?:قالب|قالبا|نموذج|نموذجا)(?!\w)"
)


#: A new deck: "a presentation", "a 10-slide deck", "some slides", "a pitch deck",
#: "عرض تقديمي", "بوربوينت", "شرائح" -- not "the kickoff slides" (one that exists).
_NEW_DECK = re.compile(
    r"\s*(?:me |us |for me )?(?!(?:the|this|that|these|those|it|its)\b)"
    r"(?:(?:a|an|some|one|new|short|quick|simple|nice|good|full|professional|\d+[- ]?slides?"
    r"|\d+[- ]?pages?|[a-z]+(?:-[a-z]+)*)\s+){0,4}?"
    r"(?:presentation|deck|slide\s?deck|slides|power\s?point|pptx|pitch\s?deck)\b"
    # Not «ملخص عن عرض ...», «تلخيص للعرض»: a summary of one that exists (the
    # analysis benchmark, 2026-11-10: a deck was made).
    r"|\s*(?:لي |للي )?(?:(?!(?:عن|حول|من|ملخص|تلخيص)(?!\w))\S+\s+){0,2}?"
    r"(?:عرض تقديمي|عرض|بوربوينت|باوربوينت|سلايدات|شرائح|شرايح|برزنتيشن)"
)
#: A Word or PDF document made from notes: "a report", "a one-pager", "a fact sheet".
_NEW_PAPER = re.compile(
    r"\s*(?:me |us )?(?!(?:the|this|that|these|those|it|its)\b)"
    r"(?:(?:a|an|one|new|short|quick|simple|full|professional|\d+[- ]?pages?"
    r"|[a-z]+(?:-[a-z]+)*)\s+){0,4}?"
    r"(?:report|one[- ]?pager|fact\s?sheet|brochure|proposal|memo|briefing|document|pdf)\b"
)
#: A message long enough to carry the notes a document is made from.
NOTES_LENGTH = 250


#: The kinds of document a short request can name: "arabic proposal for ...".
_DOCUMENT_KIND = re.compile(
    r"\b(?:proposal|report|letter|cover letter|memo|memorandum|minutes|meeting notes|invoice|"
    r"certificate|cv|resume|curriculum vitae|brochure|one-pager|one pager|contract|policy|"
    r"agreement|plan|summary|article|essay|speech|statement|announcement|newsletter|flyer)\b"
    r"|(?<!\w)(?:مقترح|تقرير|رساله|رسالة|خطاب|مذكره|مذكرة|محضر|فاتوره|فاتورة|شهاده|شهادة|"
    r"سيره ذاتيه|سيرة ذاتية|عقد|خطه|خطة|مقال|كلمه|كلمة|بيان)(?!\w)",
    re.IGNORECASE,
)
_ASKS_SOMETHING = re.compile(
    r"^(?:what|what's|who|when|where|why|how|which|is|are|was|were|does|do|did|can|could|"
    r"should|would|will|tell me|explain|show|find|search|list|summari[sz]e|translate|"
    r"ما|ماذا|من|متى|اين|أين|لماذا|كيف|هل|اشرح|ابحث|لخص)\b",
    re.IGNORECASE,
)


#: What may come before a document's name when no verb does: "an arabic", "a formal word".
_ONLY_DESCRIBING = re.compile(
    r"\s*(?:(?:a|an|new|arabic|english|french|formal|informal|short|simple|professional|word|"
    r"pdf|docx|quick|detailed|full|complete|nice|good|brief|one-page|small|modern|plain|styled|"
    r"political|academic|official|business|project|meeting|cover|weekly|monthly|annual|final|"
    # "research proposal ...", "small grant proposal for ...", "board minutes template":
    # what kind of proposal or minutes, not a verb.
    r"research|grant|funding|sales|marketing|board|community|initiative|application|job|"
    r"internship|progress|status|event|training|budget|financial|technical|legal|student|"
    r"master's|masters|phd|thesis|ngo|government|company|school|university|startup|"
    r"partnership|sponsorship|investment|donor|evaluation|performance|incident|quarterly|"
    r"daily|employee|staff|team|client|customer|internal|external|press|opinion|blog|"
    r"scientific|feasibility|strategic|lesson|course|travel|expense|purchase|service|rental|"
    r"employment|invitation|resignation|recommendation|reference|complaint|apology|"
    r"large|medium|two-page|three-page|bilingual)"
    r"\s+){0,4}"
)


def _names_new_document(read: _Read) -> bool:
    """ "arabic proposal for a politics conference about ...", "a cover letter for the
    analyst job", "مقترح مشروع عن ...": a document named, with what it is for, and no
    question -- a document to make (Ali, 2026-11-06: it was answered in words)."""
    body = read.body.strip()
    if read.wants or "?" in body or "\u061f" in body or _ASKS_SOMETHING.match(body):
        return False  # "I need a CV": the other rules read what is wanted
    kind = _DOCUMENT_KIND.search(body)
    if kind is None or not _ONLY_DESCRIBING.fullmatch(body[: kind.start()]):
        return False  # a verb before it ("write a summary of ...", "fill my CV"): other rules'
    if re.match(r"\s*(?:the|this|that|my|our)\s", read.typed, re.IGNORECASE):
        return False  # "the proposal for Nexa": one that exists
    rest = body[kind.end() :].strip()
    # "proposal for ...", "مقترح مشروع عن ...", "مقترح منحة صغيرة لتعزيز ...": what it is
    # for, at most three words after -- in Arabic often the lam glued on.
    return bool(
        re.match(
            r"(?:\S+\s+){0,3}(?:(?:for|about|on|to|regarding|of|in|عن|حول|الى|إلى|بخصوص|بشان"
            r"|في|من\s+اجل)\b|ل(?=\w{3}))",
            rest,
            re.IGNORECASE,
        )
    ) or (not rest and len(body.split()) <= 5)


#: "in my idea", "it", "that", "the same": a request that points to what was said before.
_POINTS_BACK = re.compile(
    r"\b(?:my idea|the idea|my topic|the topic|it|this|that|there|the same|as i said|above|"
    r"what i said|what i wrote|from before)\b"
    r"|(?<!\w)(?:فكرتي|الفكره|الفكرة|هذا|ذلك|نفس|ما قلت|ما كتبت)(?!\w)",
    re.IGNORECASE,
)


def _with_context(plan: Plan, message: str, history: Sequence[ChatMessage]) -> Plan:
    """A document to make, asked for in words that point back ("fill it now in arabic
    in my idea"): what the person said before goes with the request."""
    if plan.intent not in (Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT, Intent.DESIGN_TEMPLATE):
        return plan
    if plan.files or plan.template_file is not None or plan.template_id is not None:
        return plan  # a file or template says what it is about
    if not _POINTS_BACK.search(message):
        return plan
    earlier = [
        m["content"].strip() for m in history if m.get("role") == "user" and m["content"].strip()
    ]
    earlier = [m for m in earlier if m.strip() != message.strip()][-3:]
    if not earlier:
        return plan
    brief = (plan.brief or message).strip()
    context = "\n".join(f"- {m}" for m in earlier)
    added = f"\n\nWhat I said before, in this chat:\n{context}"
    return replace(plan, brief=f"{brief}{added}", notes=plan.notes + added)


def _makes_document(read: _Read) -> bool:
    """A new document for the model to write: a deck asked for, or a report, a
    one-pager or a memo asked for together with the notes it is made from. Never a
    template ("make me a template for minutes") or a document that exists ("turn the
    kickoff slides into ...")."""
    body = read.body
    if _TEMPLATE_NOUN.search(body):
        return False
    verb = _MAKING.match(body)
    start = verb.end() if verb is not None else (0 if read.wants else None)
    if start is None:
        return False
    if _NEW_DECK.match(body, start) is not None:
        return True
    return _NEW_PAPER.match(body, start) is not None and len(read.typed) >= NOTES_LENGTH


#: Words that ask how documents stand to each other.
_RELATING = re.compile(
    r"\b(?:relate[sd]?|related|relations?(?:hips?)?|connected|connections?|correlat\w*"
    r"|cross[- ]?check\w*|contradict\w*|inconsisten\w*|discrepanc\w*|conflicting"
    r"|disagree\w*|in common|consistent)\b"
    r"|(?<!\w)(?:علاقه|مرتبطه|تناقض\w*|متناقض\w*|ترابط|ارتباط)(?!\w)"
)
#: A set of documents, not one: "documents", "files", "my reports".
_DOCUMENT_SET = re.compile(
    r"\b(?:documents|docs|files|reports|papers|decks|presentations)\b"
    r"|(?<!\w)(?:المستندات|الملفات|الوثايق|التقارير|مستنداتي|ملفاتي)(?!\w)"
)
_RELATING_FILLER = re.compile(
    r"\b(?:how|do|does|did|are|is|my|our|the|these|those|all|of|each|other|another|one|"
    r"with|to|and|about|on|for|between|any|which|what|in|common|have|has|show|me|find|"
    r"check|analy[sz]e|read|together|together\??|please|can|you|i|we|there|them|it)\b"
)


def _correlates(read: _Read) -> bool:
    """Documents read together: "how do my Cedar Logistics documents relate?", "check the
    GymBuddy files for contradictions", "what do these reports have in common?" -- a
    set of documents and how they stand to each other, never one document's content
    ("how does the lease relate to Rami's contract?" names two documents, no set)."""
    body = read.body
    return _RELATING.search(body) is not None and _DOCUMENT_SET.search(body) is not None


def _related_topic(read: _Read) -> str:
    """What the documents are about: the message without the asking words."""
    text = _RELATING.sub(" ", read.body)
    text = _DOCUMENT_SET.sub(" ", text)
    text = _RELATING_FILLER.sub(" ", text)
    return re.sub(r"[\s?.!,;:]+", " ", text).strip()


def make_format_of(text: str) -> MakeFormat:
    """The format a request to make a document asks for (Word unless it says)."""
    return _make_format(_fold(text))


def _make_format(body: str) -> MakeFormat:
    if re.search(r"\bpdf\b|بي دي اف", body):
        return "pdf"
    if re.search(r"\bmark\s?down\b|\bmd\b|ماركداون", body):
        return "md"
    if re.search(r"\bhtml?\b|\bweb\s?page\b", body):
        return "html"
    if re.search(r"\btxt\b|\btext\s+file\b|\bplain\s+text\b", body):
        return "txt"
    if re.search(
        r"presentation|deck|slides?\b|power\s?point|pptx|عرض|بوربوينت|باوربوينت|شرائح|سلايد", body
    ):
        return "pptx"
    return "docx"


def _designs(read: _Read) -> bool:
    body = read.body
    if _DESIGNING.match(body) and _TEMPLATE_NOUN.search(body):
        return True
    verb = _MAKING.match(body)
    if verb is not None:
        return _NEW_TEMPLATE.match(body, verb.end()) is not None
    # "I need a template for ...", "أريد قالبًا لـ ..." -- not "a template file for my
    # teammate", which is a template's own file.
    if _FILE_WORD.search(body):
        return False
    if read.wants and _NEW_TEMPLATE.match(" " + body) is not None:
        return True
    # Said with no verb -- "proposal template", "قالب مقترح مشروع": a short line naming a
    # template of a kind there is one of, not a question.
    named = re.search(
        _NAMES_TEMPLATE.pattern + "|" + _DOCUMENT_KIND.pattern,
        body,
        re.IGNORECASE,
    )
    if named is None or not _ONLY_DESCRIBING.fullmatch(body[: named.start()]):
        return False  # "export the certificate template": a verb first, other rules'
    if _BARE_TEMPLATE.search(body) is None or _SAID_ABOUT.search(body):
        return False  # "the cv template is broken", "نموذج الذكاء الاصطناعي بطيء"
    if len(body.split()) < 2 or read.question_mark or _SAME_TEMPLATE.search(body):
        return False  # "forms", "قالب السيرة الذاتية تبعي منيح؟", "... على نفس قالب ..."
    # "قالب استمارة مقترح مشروع تقدمه منظمة ...", "research proposal template for a
    # master's student": a template named first, however long what it is for (Ali,
    # 2026-11-06: the long ones were answered in words) -- not "a report about ... on
    # the Lebanon report's template".
    head = _TEMPLATE_HEAD_END.split(body, maxsplit=1)[0]
    return _NAMES_TEMPLATE.search(head) is not None


#: "proposal template", "قالب مقترح مشروع": no question mark.
_BARE_TEMPLATE = re.compile(r"^[^?\u061f]*$")
#: The word for a template or a form to fill.
_NAMES_TEMPLATE = re.compile(
    r"\btemplates?\b|\bforms?\b|(?<!\w)(?:قالب|قالبا|نموذج|نموذجا|استماره|استمارة)(?!\w)"
)
#: Where a template's name ends and what it is for begins.
_TEMPLATE_HEAD_END = re.compile(
    r"\s(?:for|about|on|to|of|with|using|like|from|عن|حول|على|علي|الى|إلى|في|بنفس|نفس|من)\s"
)
#: Said about a template, or about the model ("نموذج" is both): not one asked for.
_SAID_ABOUT = re.compile(
    r"\b(?:is|are|was|were|isn't|aren't|doesn't|don't|didn't|won't|can't|has|have|looks?|"
    r"seems?|broke|broken|works?|failed|fails|wrong|slow)\b"
    r"|(?<!\w)(?:لا|ليس|مش|ما|لم|لن|يعمل|شغال|بطيء|بطي|خطا|غلط|مشكله|خربان)(?!\w)"
    r"|(?<!\w)(?:ال)?(?:ذكاء|لغوي|المحادثه|الدردشه)(?!\w)|qwen|llama|ollama|gpt|gemma"
)


_DESCRIPTION = re.compile(
    r"(?P<lead>.*?)(?P<noun>\btemplates?\b|(?<!\w)(?:قالب|قالبا|نموذج|نموذجا)(?!\w))"
    r"(?:\s+(?:جديد|جديده|جديدا))?"
    r"(?P<link>\s*(?:for|of|to\s+(?:write|make|use|fill|create)|that|which|about|on|:|-"
    r"|عن|حول|من\s+اجل|خاص\s+ب|يخص|بخصوص)?\s*)(?P<rest>.*)$",
    re.DOTALL,
)
_LEAD_FILLER = re.compile(
    r"(?:\s*(?:design|create|make|build|draft|generate|prepare|set\s+up|craft|produce|come\s+up"
    r"\s+with|write|give|me|us|a|an|new|another|one|some|my|our|own|blank|reusable|صمم|تصميم"
    r"|انشي|انشاء|اعمل|عمل|اصنع|جهز|حضر|اعد|اعداد|ابن|ابني|اكتب|ولد|توليد|لي|لنا)(?!\w))*\s*"
)


def _description(read: _Read) -> str:
    """What a new template is for, in the user's words: "make me a template for
    meeting minutes" -> "meeting minutes"; "create a minutes template for the board"
    -> "minutes template for the board"."""
    found = _DESCRIPTION.match(read.body)
    if found is None:
        return ""
    lead = _LEAD_FILLER.match(read.body, 0, found.end("lead"))
    lead_end = lead.end() if lead else 0
    if lead_end < found.end("lead") and read.body[lead_end : found.end("lead")].strip():
        return read.cut(lead_end)
    return read.cut(found.start("rest"))


# A template's own file.
_EXTRACTING = _starts(
    r"extract export save download get give\s+me send(?:\s+me)? share copy take\s+out "
    r"pull\s+out [ات]ستخرج استخراج (?:ت)?صدر تصدير [ات]حفظ حفظ (?:ت)?نزل تنزيل [ات]رسل "
    r"ارسال اعطني اعطيني [ات]نسخ (?:ت)?شارك طلع(?:\s+لي)? have(?!\s+a\s+look)"
)

# Restyling a Word file.
_RESTYLING = _starts(r"re-?style re-?format brand re-?brand اعد\s+تنسيق اعاده\s+تنسيق")
_STYLING = _starts(
    r"style format apply make put give get convert change update fix (?:ت)?نسق تنسيق (?:ت)?طبق "
    r"تطبيق (?:ت)?حول اجعل (?:ت)?غير حط(?:\s+لي)? طبق(?:\s+لي)?"
)
_HOUSE_STYLE = re.compile(
    r"\bhouse\s*-?\s*style\b|\b(?:my|our|the\s+company'?s?|company)\s+(?:own\s+|usual\s+)?style\b"
    r"|\bstyle\s+guide\b|\bbranding\b"
    # "match our company look", "look like the rest of my stuff"
    r"|\b(?:company|house|our|my|usual)\s+look\b"
    r"|\bmy\s+(?:own\s+)?(?:fonts?|colou?rs|logo|letterhead)\b"
    # "... looking like our company's documents" (the model test, 2026-11-09)
    r"|\blook(?:s|ing)?\s+like\s+(?:the\s+rest\s+of\s+|all\s+)?(?:my|our)\s+"
    r"(?:company'?s?\s+|other\s+)?(?:stuff|documents"
    r"|files|docs|letters|reports)\b"
    r"|(?<!\w)(?:ال)?ستايل\s+(?:تبعي|تبعنا|تاعي|الخاص\s+بي)|(?:ال)?اسلوب\s+(?:ال)?معتمد"
    r"|اسلوب\s+(?:مؤسستي|شركتي|شركتنا)|\bstyle\s+taba3[ei]\b"
    r"|(?<!\w)(?:ب|ل|علي\s+)?(?:اسلوبي|نمطي|ستايلي|اسلوبنا|نمطنا|تنسيقي|تنسيقنا|النمط\s+الخاص"
    r"|اسلوب\s+(?:ال)?شركه|نمط\s+(?:ال)?شركه)(?!\w)"
)
_WORD_FILE = re.compile(r"\.docx?\b")


#: Changing the house style itself -- "change my house style to Calibri" -- is done in
#: Settings, not to a file.
_SETS_HOUSE_STYLE = re.compile(
    r"(?:change|set|update|edit|adjust|modify|make)\s+(?:up\s+)?(?:my|our|the)\s+house\s*-?\s*"
    r"style\b"
    r"|(?:(?:ت)?غير|عدل)\s+(?:ال)?نمط\s+(?:ال)?خاص"
)
#: "convert it into my house style", "apply our house style to this", "give it my
#: house style": a document restyled.
_INTO_HOUSE_STYLE = _starts(
    r"convert turn change switch put give apply use make restyle re-?style style format "
    r"transform redo bring (?:ت)?حول طبق [ات]ستخدم [ات]عمل نسق"
)


def _restyles(body: str) -> bool:
    if _SETS_HOUSE_STYLE.match(body):
        return False
    if _RESTYLING.match(body):
        return True
    return _STYLING.match(body) is not None and (
        _HOUSE_STYLE.search(body) is not None
        or (body.startswith(("style", "format")) and _WORD_FILE.search(body) is not None)
    )


# Importing.
_IMPORTING = _starts(r"import re-?import ingest [ات]?ستورد(?:\u0647[\u0627\u0645]?)? استيراد")
_ADDING = _starts(
    r"add load upload bring\s+in pull\s+in read\s+in [ات]?ضف اضافه [ات]دخل ادخال (?:ت)?حمل زيد "
    r"تحميل [ات]?رفع"
)
_FILES_NAMED = re.compile(
    r"\b(?:files?|documents?|docs?|folders?|director(?:y|ies)|pdfs?|scans?|papers|downloads"
    r"|desktop)\b|[a-z]:[\\/]|\.(?:docx?|pdf|txt|pptx|png|jpe?g)\b"
    r"|(?<!\w)(?:ال)?(?:ملفات|ملف|مستندات|مستند|وثايق|مجلد|مجلدات|تنزيلات|تحميلات)(?!\w)"
    r"|سطح\s+المكتب"
)
_HOME_FOLDERS = (
    (
        re.compile(
            r"\bdownloads\b|\bdownload\s+folder\b"
            r"|(?<!\w)(?:ال)?(?:تنزيلات|تحميلات)(?!\w)|مجلد\s+(?:ال)?(?:تنزيل|تحميل)"
        ),
        "Downloads",
    ),
    (
        re.compile(r"\bdesktop\b|سطح\s+(?:ال)?مكتب|(?<!\w)(?:ع|علي\s*)?(?:ال)?ديسكتوب(?!\w)"),
        "Desktop",
    ),
    (
        re.compile(
            r"\bdocuments\s+(?:folder|directory|dir)\b|\b(?:folder|directory)\s+(?:called\s+"
            r"|named\s+)?"
            r"['\"]?documents\b|\bfrom\s+(?:my\s+|the\s+)?documents\b"
            r"|مجلد\s+(?:ال)?(?:مستندات|وثايق)|(?<!\w)من\s+(?:ال)?مستندات(?!\w)"
        ),
        "Documents",
    ),
)

# Exporting.
_EXPORTING = _starts(r"export (?:ت)?صدر(?:\u0647[\u0627\u0645]?)? تصدير")
#: "export" as part of a name: "export policy", "export controls".
_EXPORT_NAME = re.compile(
    r"export\s+(?:polic\w*|licen[cs]\w*|control\w*|regulation\w*|restriction\w*|dut(?:y|ies)"
    r"|tax\w*|market\w*|sales?|permit\w*|ban\w*|quota\w*|law\w*|rules?|clause\w*|business\w*"
    r"|compan\w*|price\w*|terms?)\b"
)
_SAVING = _starts(
    r"save download dump back\s*up backup give\s+me make create generate produce get send "
    r"put turn convert copy [ات]حفظ حفظ (?:ت)?نزل تنزيل اعطني اعطيني (?:ت)?حول تحويل "
    r"[ات]عمل [ات]نشي"
)
_FORMAT_WORDS: tuple[tuple[Format, str], ...] = (
    ("jsonl", r"\bjsonl\b|\bjson\s*lines\b|\bjson\b"),
    ("sqlite", r"\bsqlite3?\b|\bdatabase\b|\bdb\b|قاعده\s+(?:ال)?بيانات"),
    ("csv", r"\bcsv\b|\bexcel\b|\bxlsx?\b|\bspreadsheets?\b|(?<!\w)اكس(?:ي)?ل(?!\w)|جدول\s+بيانات"),
    (
        "txt",
        r"\btxt\b|\btext\s+files?\b|\bplain\s+text\b|\b(?:as|to|into|in)\s+(?:a\s+)?text\b"
        r"|(?<!\w)(?:ك|ب)?ملف(?:ات)?\s+نصي\u0647?(?!\w)|نص\s+عادي|(?<!\w)(?:ك|ب)نص(?!\w)",
    ),
)
_FORMAT = re.compile("|".join(f"(?P<{name}>{words})" for name, words in _FORMAT_WORDS))
_SELECTED = re.compile(
    r"\bselected\b|\b(?:the\s+)?ones?\s+i\s+(?:selected|picked|chose|ticked|checked)\b"
    r"|\bthese\s+(?:documents|files)\b|(?<!\w)(?:ال)?(?:محدده|مختاره)(?!\w)"
    r"|التي\s+(?:حددتها|اخترتها)"
)
_RESULTS = re.compile(
    r"\b(?:search\s+)?results\b|\bwhat\s+i\s+(?:found|searched)\b|(?<!\w)(?:ال)?نتايج(?!\w)"
)
_NO_TEXT = re.compile(
    r"\bwithout\s+(?:the\s+|their\s+|any\s+)?(?:full\s+|whole\s+|documents?'?\s+)?"
    r"(?:text|texts|contents?|body)\b|\bno\s+(?:full\s+)?(?:text|contents?)\b"
    r"|\b(?:just|only)\s+(?:the\s+)?(?:metadata|titles|summaries|details|list|info(?:rmation)?)\b"
    r"|\bmetadata\s+only\b|\b(?:exclude|excluding|skip|leave\s+out|drop|minus)\s+(?:the\s+)?"
    r"(?:full\s+)?(?:text|contents?)\b"
    r"|(?:بدون|دون|بلا|من\s+غير|من\s+دون)\s+(?:ال)?(?:نص|نصوص|محتوي)(?!\w)"
    r"|(?<!\w)(?:ال)?بيانات\s+(?:ال)?وصفيه(?!\w)"
)


def _exports(body: str) -> bool:
    if _EXPORTING.match(body):
        return _EXPORT_NAME.match(body) is None
    return _SAVING.match(body) is not None and _FORMAT.search(body) is not None


def _format(body: str) -> Format | None:
    """The last format named: "as jsonl, no, csv" is csv."""
    found = list(_FORMAT.finditer(body))
    if not found:
        return None
    return cast(Format, found[-1].lastgroup)


def _valid_format(said: str) -> Format | None:
    return said if said in _FORMATS else None


def _scope(body: str) -> Scope | None:
    if _SELECTED.search(body):
        return "selected"
    if _RESULTS.search(body):
        return "results"
    return None


def _valid_scope(said: str) -> Scope:
    return cast(Scope, said) if said in ("selected", "results") else "all"


# Organizing.
_ORGANIZING = _starts(
    r"organi[sz]e re-?organi[sz]e (?:ت)?نظم(?:\u0647[\u0627\u0645]?)? تنظيم اعد\s+تنظيم "
    r"اعاده\s+تنظيم"
)
_SORTING = _starts(
    r"sort arrange tidy(?:\s+up)? clean\s+up file group categori[sz]e classify move split "
    r"(?:ت)?رتب(?:\u0647[\u0627\u0645]?)? ترتيب (?:ت)?صنف(?:\u0647[\u0627\u0645]?)? تصنيف "
    r"[ات]?فرز [ات]نقل(?:\u0647[\u0627\u0645]?)? نقل"
)
_ORGANIZE_OBJECT = re.compile(
    r"\b(?:documents?|files?|docs|library|pdfs?|everything|them|folders?)\b"
    r"|\b(?:by|per)\s+(?:year|category|date|type|kind|categor\w+|years)\b"
    r"|\binto\s+(?:folders?|categor\w+|years?)\b"
    r"|(?<!\w)(?:ال)?(?:مستندات|ملفات|وثايق|مكتبه|مجلدات)(?!\w)|(?<!\w)كل\s+شي"
    r"|حسب\s+(?:ال)?(?:سنه|سنوات|تصنيف|نوع|فيه|تاريخ)"
)
_MOVE = re.compile(
    r"\bmov(?:e|ing)\b|\brelocate\b|(?<!\w)[ات]?نقل(?:\u0647[\u0627\u0645]?)?(?!\w)"
    r"|(?<!\w)النقل(?!\w)"
)
_NOT_MOVING = re.compile(
    r"\b(?:don'?t|do\s+not|without|no|never)\s+mov(?:e|ing)\b|لا\s+(?:ت)?نقل|بدون\s+نقل"
)
#: A move said some way, for a model's "move" to be believed: "transfer them", "don't
#: keep the old copies", "لا تبق نسخة".
_MOVE_SAID = re.compile(
    r"\bmov\w*|\brelocat\w*|\btransfer\w*|\bdon'?t\s+keep\b"
    r"|\b(?:no|not|without)\s+(?:the\s+)?(?:old\s+)?(?:copy|copies|duplicates)\b"
    r"|نقل|(?<!\w)لا\s+ت?(?:بق|نسخ)|بدون\s+نسخ|ما\s+بدي\s+نسخ"
)
#: Something left out, for a model's "without the text" to be believed.
_LIMITS = re.compile(
    r"\b(?:not|no|without|only|just|except|minus|exclud\w*|skip|leave\s+out)\b"
    r"|(?<!\w)(?:بدون|دون|بلا|فقط|غير|عدا|الا|مش|ليس)(?!\w)"
)


#: Folders asked for anywhere in a message: "put them in folders by year", "copy
#: everything into folders per category", "put the invoices in their own folder".
_INTO_FOLDERS = re.compile(
    r"\b(?:put|file|sort|move|copy|place|split|organi[sz]e|group)\s+(?:them|everything|it\s+all"
    r"|all\s+(?:of\s+)?(?:them|my\s+\w+|the\s+\w+)|(?:my|the|all)\s+[\w-]+(?:\s+[\w-]+)?)\s+"
    r"(?:in|into|to)\s+(?:separate\s+|their\s+own\s+|its\s+own\s+|own\s+|a\s+|different\s+)?folders?\b"
)


_MESSY_LIBRARY = re.compile(
    r"\b(?:my\s+)?(?:library|files|documents|docs)\s+(?:is|are)\s+(?:a\s+)?(?:total\s+|complete\s+"
    r"|big\s+)?mess\b.*\b(?:clean|sort|tidy|organi[sz]e)\b"
)


#: A sort asked for, then what puts things in time order.
_SORT_ASKED = _starts(r"(?:ت)?رتب(?:\s+لي)? sort arrange order put list")
_DATE_ORDER = re.compile(
    r"(?<!\w)(?:بال|ب|حسب\s+(?:ال)?)(?:تواريخ|تاريخ|تسلسل|ترتيب\s+(?:ال)?زمني|وقت|زمن)(?!\w)"
    r"|(?<!\w)(?:ال)?تسلسل\s+(?:ال)?زمني|(?<!\w)زمنيا(?!\w)"
    r"|(?<!\w)(?:ال|هال)?(?:احداث|محطات|مراحل)(?!\w)"
    r"|\bchronolog\w*|\b(?:in|by)\s+(?:date|time)\s+order\b|\bby\s+date\b|\btimeline\b"
    r"|\bevents\b|\bmilestones\b"
)
#: What is sorted when it is the library: files, documents, folders.
_FILES_SORTED = re.compile(
    r"\b(?:documents?|files?|docs|folders?|library|pdfs?|scans?)\b"
    r"|(?<!\w)(?:ال)?(?:مستندات|ملفات|وثايق|مكتبه|مجلدات|ملفاتي|مستنداتي)(?!\w)"
)


def _in_date_order(body: str) -> bool:
    """Events put in date order -- «رتّبلي بالتواريخ محطات البرنامج», «رتبلي الأحداث من
    توقيع الاتفاقية لحد الافتتاح», "put these events in chronological order": answered in
    the chat. Not the library sorted by date ("sort my files by date", «رتب الملفات حسب
    التاريخ»): files named just after the verb. (The analysis benchmark, 2026-11-10:
    all 19 were taken for organize, search or restyle.)"""
    verb = _SORT_ASKED.match(body)
    if verb is None or not _DATE_ORDER.search(body):
        return False
    return _FILES_SORTED.search(body, verb.end(), verb.end() + 30) is None


#: Colours as a definite adjective, as `plain` spells them.
_COLOUR_WORDS = (
    "اخضر خضراء احمر حمراء ازرق زرقاء اسود سوداء ابيض بيضاء اصفر صفراء رمادي رماديه بني "
    "بنيه برتقالي برتقاليه بنفسجي بنفسجيه وردي ورديه ذهبي ذهبيه كحلي كحليه فضي فضيه"
)
#: The parts of a page a colour is said of: «العناوين الحمراء», «باللون الأخضر».
_PAGE_PARTS = (
    "لون الوان خط خطوط عنوان عناوين نص نصوص جدول جداول خلفيه صفحه صفحات فقره فقرات قسم "
    "اقسام كتابه حروف ارقام كلام رئيسي فرعي متن راس رؤوس روس هوامش اطار حدود ترويسه "
    "تذييل خلايا اعمده عمود صفوف سطر سطور شعار غلاف مربع مربعات خانه خانات"
)
_COLOUR_NAME = re.compile(
    r"(?<!\w)(?:[وف]?[بلك]?ال|هال)(?!(?:" + "|".join(_PAGE_PARTS.split()) + r")(?!\w))\w+"
    r"\s+ال(?:" + "|".join(_COLOUR_WORDS.split()) + r")(?!\w)"
)
_COLOUR_NAME_LATIN = re.compile(
    r"\b[A-Z]\w+\s+(?:Green|Red|Blue|Black|White|Yellow|Grey|Gray|Brown|Golden|Silver)\b"
    r"|\b(?:Green|Red|Blue|Black|White|Yellow|Grey|Gray|Brown|Golden|Silver)\s+[A-Z]\w+"
)


def _without_colour_names(typed: str) -> str:
    """`typed` without the names a colour is part of -- «الوادي الأخضر», «البحر الأحمر»,
    «الهلال الأحمر», "the Red Sea", "Green Valley" -- for reading the look asked: a
    definite noun with a definite colour after it, the noun no part of a page. (The
    analysis benchmark, 2026-11-10: three questions about «الوادي الأخضر» restyled
    a document.) Unchanged when it names none."""
    from offline_analyzer.builder.look_words import plain

    flat = plain(typed)
    if not _COLOUR_NAME.search(flat) and not _COLOUR_NAME_LATIN.search(typed):
        return typed
    return _COLOUR_NAME_LATIN.sub(" ", _COLOUR_NAME.sub(" ", flat))


def _organizes(body: str) -> bool:
    if _ORGANIZING.match(body) or _INTO_FOLDERS.search(body) or _MESSY_LIBRARY.search(body):
        return True
    return (
        _SORTING.match(body) is not None
        and _ORGANIZE_OBJECT.search(body) is not None
        and _RESULTS.search(body) is None
    )


# Searching.
_SEARCHING = _starts(
    r"search(?:\s+for)? look\s+for locate hunt\s+for dig\s+up [ات]بحث(?:\s+(?:لي|عن|في))? "
    r"بحث\s+عن فتش(?:\s+عن)? دور(?:\s+(?:علي|عن))? [ات]عثر\s+علي"
)
#: "find" is a search only when it asks for documents: "find the rent" is a question.
_FINDING = re.compile(
    r"find(?:\s+me)?\s+(?:all\s+|every\s+|any\s+)?(?:the\s+|my\s+)?(?:documents?|files?|docs|papers"
    r"|pdfs?|everything|anything|records)\b"
    r"|find\s+me\b"
    # "find all invoices", "list every document that talks about ...", "docs with the
    # word termination", "anything from 2024?"
    r"|find\s+(?:me\s+)?(?:all|every)\s+(?!the\s+(?:rent|dates?|amounts?)\b)"
    r"|(?:list|show)\s+(?:me\s+)?every\s+(?:document|file|doc)\b"
    r"|(?:docs|documents|files)\s+(?:with|containing|mentioning)\s+(?:the\s+word\s+)?"
    r"|anything\s+(?=(?:from|dated|in)\s+\d{4}\b)"
    # "show all the reports": every document of a kind, as a list.
    r"|(?:show|list|pull\s+up)\s+(?:me\s+)?all\s+(?:the\s+|my\s+)?"
    r"(?!documents\b|files\b|docs\b|templates\b)(?=\w+s\b)"
    r"|show\s+(?:me\s+)?(?:all\s+)?(?:the\s+|my\s+)?(?:documents|files|docs|everything|anything)\s+"
    r"(?:about|on|mentioning|with|that|which|containing|related|regarding|from|for)\b"
    r"|(?:هات|اعرض|وريني)(?:\s+لي)?\s+(?:كل\s+)?(?:ال)?(?:ملفات|مستندات|وثايق)\s+(?:التي|اللي|عن"
    r"|حول)"
)
_QUERY_FILLER = re.compile(
    r"(?:\s*(?:me|for|through|in|the|my|our|all|every|any|library|documents?|files?|docs|papers"
    r"|pdfs?|everything|anything|records|that|which|who|are|is|mention|mentions|mentioning|about"
    r"|on|with|containing|contain|contains|related\s+to|relating\s+to|regarding|concerning"
    r"|referring\s+to|talk\s+about|talks\s+about|talking\s+about|عن|في|علي|حول|كل|جميع|لي"
    r"|(?:ال)?ملفات|(?:ال)?مستندات|(?:ال)?وثايق|التي|اللي|تتحدث\s+عن|تتكلم\s+عن|تذكر|فيها|بخصوص"
    r"|تخص|المتعلقه\s+ب|المكتبه)(?!\w))*\s*"
)


#: A file of their own made into a template: "as a template", "into one of my
#: templates", "become a template"; "كقالب".
_AS_TEMPLATE = re.compile(
    r"\b(?:as|into|become|becomes|be)\s+(?:a\s+|an\s+|my\s+|our\s+"
    r"|one\s+of\s+(?:my|our|the)\s+)?(?:new\s+|reusable\s+)?templates?\b"
    r"|(?<!\w)ك(?:ال)?(?:قالب|نموذج)(?!\w)"
    # "خلّي هالملف قالب عندي": make this file a template
    r"|(?<!\w)خل(?:ي|يه)?\s+\S+\s+(?:قالب|نموذج|template)(?!\w)"
)


#: Into the template library: "... to my templates", "إلى القوالب".
_TO_TEMPLATES = re.compile(
    r"\b(?:to|into|in|among|with)\s+(?:my|our|the)\s+(?:other\s+)?templates?(?:\s+library)?\b"
    r"|(?<!\w)(?:الي|ل|مع|بين|في)\s*(?:ال)?قوالب(?:ي)?(?!\w)"
)
_PUTTING = _starts(r"put save store keep move include حط [ات]حفظ (?:ت)?خزن")


def _adds_template(body: str) -> bool:
    """ "Import a template", "add my CV as a template": a file of their own to the
    templates, not documents to the library."""
    verb = _IMPORTING.match(body) or _ADDING.match(body) or _PUTTING.match(body)
    if verb is None:
        return False
    rest = body[verb.end() :]
    # "add the Word file 'Offer letter.docx' on my desktop to my templates"
    if _TO_TEMPLATES.search(rest):
        return True
    if _PUTTING.match(body):
        return False
    noun = _TEMPLATE_NOUN.search(rest)
    if noun is None:
        return False
    before = rest[: noun.start()]
    # "import files from the templates folder" names files: an import.
    return len(_words(before)) <= _TEMPLATE_WITHIN and _FILES_NAMED.search(before) is None


def _searches(body: str) -> bool:
    return _SEARCHING.match(body) is not None or _FINDING.match(body) is not None


def _query(read: _Read) -> str:
    """What to search for, as typed: "find documents about rent" -> "rent"."""
    body = read.body
    verb = _SEARCHING.match(body) or _FINDING.match(body)
    if verb is None:
        return ""
    start = verb.end()
    filler = _QUERY_FILLER.match(body, start)
    return read.cut(filler.end() if filler else start)


# Writing a document from a template.
_WRITING = _starts(
    r"write(?:\s+(?:me|us))? draft compose prepare create make(?:\s+(?:me|us))? start "
    r"begin generate produce build put\s+together type\s+up do work\s+on set\s+up "
    r"open\s+a\s+new [ات]كتب(?:\s+لي)? كتابه (?:ت)?حرر تحرير [ات]نشي انشاء (?:ت)?جهز تجهيز "
    r"(?:ت)?حضر تحضير [ات]عد(?:\s+لي)? اعداد [ات]صنع [ات]عمل(?:\s+لي)? [ات]بدا (?:ت)?ولد"
)
_FILLING_IN = _starts(
    r"fill(?:\s+(?:in|out))? complete (?:ت)?عبي(?:\u0647\u0627)? تعبيه "
    r"[ات]?ملا(?:\u0647\u0627?)? ملء"
)
#: "fill it", "this one", "the template", "the attached file", "املأه": the template
#: the chat is about.
_POINTING = re.compile(
    r"\b(?:it|this|that|same|attached|attachment|the\s+(?:template|file|document|form|one))\b"
    r"|(?<!\w)(?:هذا|هذه|ذلك|تلك|نفس|المرفق|المرفقه|(?:[ات]?ملا|عبي)\u0647\u0627?)(?!\w)"
    r"|(?<!\w)(?:هال\w+|هيدا|هيدي|هاد|هادا|ياه|ياها|اياه|اياها)(?!\w)"
)
#: "let me read Rami's contract myself": open it.
_READ_MYSELF = re.compile(r"\s*let\s+me\s+(?:read|see|look\s+at|check|go\s+through)\s+")
#: How many words of a message's head can name a template on their own.
_HEAD_WORDS = 3
#: "my CV needs updating", "he needs his certificate": a document to write.
_NEEDS_DOCUMENT = re.compile(
    r"\b(?:my|his|her|their|our)\s+(?:cv|resume|certificate|cover\s+letter|internship\s+report)"
    r"\s+needs?\s+(?:updating|an?\s+update|to\s+be\s+updated|redoing)\b"
    r"|\b(?:he|she|they|i)\s+needs?\s+(?:his|her|their|my)\s+(?:certificate|cv|cover\s+letter)\b"
)
#: Where what to write about starts: "fill it with ...", "a CV for ...", "عن ...".
_BRIEF = re.compile(
    r"\s(?:with|about|for)\s|\s(?:عن|حول)\s"
    # "رسالة تغطية لوظيفة مهندس": what it is for, said with the prefix lam
    r"|\sل(?=(?:وظيفه|شركه|مشروع|زبون|عميل|نادي|تطبيق|موقع|مطعم|محل|مدرسه|جامعه|دوره|مؤتمر)\w*)"
)
#: The template named inside the brief: "... on the same template as the Lebanon report".
_SAME_TEMPLATE = re.compile(
    r"\s+(?:on|using|with|in|like)\s+(?:the\s+)?(?:same\s+)?(?:template|format|layout)\s+"
    r"(?:as\s+|of\s+)?(?:the\s+)?\S.*$"
    r"|\s+(?:علي|ب)\s*نفس\s+(?:ال)?(?:قالب|نموذج|شكل)\s+\S.*$"
)
#: Words after "with" / "for" that are not what to write about: "fill it in for me",
#: "fill it with my details".
_NOT_A_BRIEF = re.compile(
    r"(?:me|us|you|him|her|them)\b"
    r"|(?:my|our)\s+(?:own\s+)?(?:details|info|information|data|profile|answers|files?"
    r"|names?|email|phone|address)\b"
)
#: The next step of a message: "... and fill this template", "..., then send it to
#: me", "... واملأ". Only before a verb: "a gym and spa app" is one thing.
_STEP_VERB = (
    r"(?:fill|complete|use|put|make|write|create|generate|prepare|draft|turn|download"
    r"|export|save|print|convert|take|grab|bring|pull|load|import|add)\b"
    r"|(?:(?:re)?send|give|return|e-?mail|mail|share)\s+(?:it|this|that|them|me|us|back|to)\b"
)
_NEXT_STEP = re.compile(
    rf"\s*[,;]?\s+(?:and\s+then|and|then|after\s+that)\s+(?={_STEP_VERB})"
    rf"|\s*[,;]\s*(?={_STEP_VERB})"
    r"|\s+(?:ثم\s+|و(?=(?:[ات]?ملا|عبي|[ات]?رسل|ابعث|ارجع|رجع|حمل|نزل|صدر|احفظ|[ات]كتب|اعمل)))"
)
#: A step that sends the document back or saves it: the download at the end, not
#: what to write. "resend to me to download it", "export it as PDF", "وأرسله لي".
_DELIVERY = _starts(
    r"(?:re)?send give return download export save print convert e-?mail mail share "
    r"[ات]?رسل ابعث ارجع رجع حمل نزل صدر احفظ"
)
#: The template a brief ends on: "... using this template", "... in the attached
#: file", "... بهذا القالب".
_TRAILING_POINTER = re.compile(
    r"\s+(?:using|with|from|in|on|into|by|for|to|based\s+on)\s+(?:this|that|the|my|our|it)"
    r"(?:\s+attached)?(?:\s+([^\W_]+))?\s*$"
    r"|\s+(?:ب|في\s+|على\s+|من\s+)?(?:هذا|هذه)\s+([^\W_]+)\s*$",
    re.IGNORECASE,
)
#: "use the attached file", "استخدم هذا القالب": a template filled, said otherwise.
_USING = _starts(r"use apply [ات]?ستخدم")
#: What a "write" step makes starts after "about": "write about a gym app".
_OBJECT_START = re.compile(r"\s*(?:about|on|عن|حول)\s+")
#: The words for a template or the file sent, as _root leaves them.
_TEMPLATE_WORDS: tuple[str, ...] = (
    *("template", "file", "document", "form", "attachment", "one"),
    *("قالب", "ملف", "نموذج", "مستند"),
)
#: "this template", "the file", "هذا القالب": a template pointed at.
_POINTER = re.compile(
    r"\b(?:this|that|the|same)\s+(?:attached\s+)?([^\W_]+)"
    r"|(?<!\w)(?:هذا|هذه|ذلك|تلك|نفس)\s+([^\W_]+)"
)
_ATTACHED = re.compile(r"\battach(?:ed|ments?)\b|(?<!\w)(?:ال)?مرفق")
#: After "I want" / "I need": "a CV", "my proposal".
_ARTICLE = re.compile(r"(?:a|an|new|my|the|some)\b|(?=\w)")
_DOCUMENT_NOUN = re.compile(
    r"\b(?:proposals?|cvs?|resumes?|résumés?|letters?|reports?|contracts?|invoices?|certificates?"
    r"|minutes|memos?|forms?|applications?|agreements?|documents?|docs?|offers?|quotes?"
    r"|quotations?|statements?|plans?|briefs?|nda|receipts?|notices?|requests?|petitions?"
    r"|thesis|bio|profiles?|projects?|articles?|essays?|speech(?:es)?|announcements?"
    r"|newsletters?|press\s+releases?|white\s+papers?|research\s+papers?|call\s+for\s+\w+)\b"
    r"|(?<!\w)(?:ال)?(?:مقترح|اقتراح|سيره|سيرتي|رساله|خطاب|تقرير|عقد|فاتوره|شهاده|محضر|مذكره|طلب"
    r"|استماره|مستند|وثيقه|خطه|اتفاقيه|ايصال|اشعار|مشروع"
    # "اكتب مقالا عن ...", "اكتب دعوة لتقديم مقترحات": an article, a call -- documents.
    r"|مقال|مقالا|مقاله|دعوه|بيان|اعلان|دراسه|بحث|بحثا|نشره)(?!\w)"
)
#: What the chat writes from the documents: "write a summary of the lease".
_ANSWER_NOUN = re.compile(
    r"\b(?:summary|summaries|overview|answer|explanation|list|table|comparison|translation"
    r"|outline|analysis|email|e-mail|reply|response|message|note|paragraph|sentence|tweet"
    r"|post|poem|story)\b"
    r"|(?<!\w)(?:ال)?(?:ملخص|خلاصه|شرح|ترجمه|مقارنه|قايمه|جدول|ايميل|بريد|رد|مسج|ماسج)(?!\w)"
    # "رسالة قصيرة لسارة": a short message to copy is text, not a letter from a template.
    r"|(?<!\w)رساله\s+(?:قصيره|صغيره|سريعه|واتساب|نصيه)"
)

#: "I need the Q3 report file", "the original CV file": a file, not a new document.
_FILE_WORD = re.compile(
    r"\b(?:file|copy|pdf|docx|word\s+(?:file|version|doc))\b|(?<!\w)(?:ملف|نسخه)(?!\w)"
)
#: An empty template: "the blank cover letter", "the original CV file, empty".
_BLANK = re.compile(r"\b(?:blank|empty|unfilled|original)\b|(?<!\w)(?:فاضي|فاضيه|فارغ|فارغه)(?!\w)")
#: What a file is wanted for, after its name: "to forward to my boss", "so I can ...".
_PURPOSE = re.compile(
    r"\s+(?:to\s+(?:forward|send|email|e-mail|show|give|print|share|attach|read|check|sign)"
    r"|so\s+(?:that\s+)?(?:i|we|he|she|they)\s+can|in\s+order\s+to|for\s+my\s+\w+|before\s+i)\b.*$"
)
#: Into the app: "add some new contracts to the app".
_INTO_APP = re.compile(
    r"\b(?:to|into|in)\s+(?:the\s+app|my\s+library|the\s+library|offline\s+analy[sz]er)\b"
    r"|(?<!\w)(?:الي|ل|في)\s*(?:ال)?(?:برنامج|تطبيق|مكتبه)(?!\w)"
)
#: A later step that takes files in: "... and take everything in it".
_TAKING_ALL = re.compile(
    r"(?:take|grab|import|add|bring\s+in|pull\s+in|load|ingest)\s+(?:in\s+)?(?:everything|all"
    r"(?:\s+of\s+(?:it|them))?|them(?:\s+all)?|it\s+all|the\s+files|whatever)\b"
)

# Rewriting one document into a clean structure.
_REWRITING = _starts(
    r"rewrite re-?write restructure re-?structure reorgani[sz]e re-?organi[sz]e tidy(?:\s+up)? "
    r"clean(?:\s+up)? reformat re-?format format fix(?:\s+up)? polish rearrange redo "
    r"[ات]عد\s+صياغه [ات]عد\s+كتابه [ات]?عد\s+ترتيب نسق (?:ت)?نسيق رتب\s+محتوى"
)
#: "turn the notes into a proper report": what a document becomes, cleanly laid out.
_TURNING = _starts(r"turn make convert change (?:ت)?حول")
#: "make a clean version of the lease".
_CLEAN_VERSION = re.compile(
    r"(?:make|give\s+me|create|produce|prepare|write)\s+(?:me\s+)?(?:a\s+)?(?:clean|tidy|neat"
    r"|proper|readable|structured|cleaner|tidier|nicer|clearer|better)\s+(?:version|copy)\s+of\b"
)
_ORGANIZING_ONE = _starts(r"organi[sz]e structure (?:ت)?نظم (?:ت)?رتب(?:لي)?")
_INTO_PROPER = re.compile(
    r"\binto\s+(?:an?\s+)?(?:clean|proper|structured|formal|readable|organi[sz]ed|neat|tidy"
    r"|well[- ]structured|clear|nicely\s+formatted)\b[\w\s-]*$"
)
#: Several documents: organized into folders, not rewritten.
_MANY = re.compile(
    r"\b(?:documents|files|docs|everything|them|these|those|my\s+library|papers)\b"
    r"|\ball\s+(?:of\s+)?(?:the\s+|my\s+|our\s+)?\w+s\b"
    r"|(?<!\w)(?:كل|جميع|الملفات|المستندات|الوثايق)(?!\w)"
)
#: The levels: numbered sections and clauses, else paragraphs and headings.
_SECTIONS = re.compile(
    r"\b(?:numbered|clauses?|sections?|articles?|numbering)\b"
    r"|(?<!\w)(?:و|ب)?(?:ال)?(?:بنود|مواد|اقسام)(?!\w)"
)
_REWRITE_FILLER_WORDS = """
    into with clear clean proper properly structure structured format formatting layout
    readable better nice nicely neat sections section clauses clause headings heading
    paragraphs paragraph numbered numbering parts so easier read version copy up whole
    text wording words not table tables broken messy mess anything
    اقسام مرقمه واضحه واضح بنود عناوين فقرات بشكل اوضح
"""
_REWRITE_FILLER = frozenset(_REWRITE_FILLER_WORDS.split())

# Sending a file back in the chat.
_SENDING = _starts(
    r"(?:re)?send(?:\s+(?:me|us|it|them|back|over))* give(?:\s+(?:me|us))? "
    r"hand(?:\s+(?:me|us))?(?:\s+over)? download attach forward pass(?:\s+(?:me|us))? "
    r"(?:e-?)?mail(?:\s+(?:me|us))? share drop ابعث(?:لي)? ابعتلي ابعت بعتلي بعت "
    r"[ات]?رسل(?:لي)? نزل(?:لي)? "
    r"هات(?:\s+لي)? هاتلي"
)
#: Something new rather than a file that is there: "give me a CV", "send me a
#: summary" -- but "a copy of the lease" is the lease.
_NEW_THING = re.compile(
    r"\s*(?:(?:me|us)\s+)?(?:a|an|new|another|some)\b(?!\s+(?:copy|version|pdf|file|word)\b)"
)
#: The file format asked for: "as PDF", "in Word", "a PDF copy", "بصيغة PDF".
_FILE_FORMAT = re.compile(
    r"\b(?:as|in|to|into)\s+(?:an?\s+)?(?:pdf|word|docx?)\b(?:\s+(?:file|format|version|copy))?"
    # "a PDF copy" is a format asked for; "this word file" only says what the file is.
    r"|\b(?:pdf|docx?|word)\s+(?:version|copy)\b"
    r"|(?<!\w)(?:بصيغه\s+|ك|ب)?(?:pdf|وورد)(?!\w)"
)
#: Words around a file sent that do not name it: "send me the filled one back here".
_SEND_FILLER_WORDS = """
    here back again over filled final latest ready finished done pdf word docx doc so can
    i we able download see keep not instead rather too also chat save them لي هنا هون
    مره ثانيه بالشات الشات
"""
_SEND_FILLER = frozenset(_SEND_FILLER_WORDS.split())


#: "convert the lease to PDF", "make a PDF of the minutes", "save my CV as Word": a
#: file sent back in another format -- only with the format said.
_CONVERTING = _starts(
    r"convert turn change save export make put (?:ت)?حول تحويل [ات]?حفظ (?:ت)?صدر [ات]عمل"
)


def _file_verb(body: str) -> re.Match[str] | None:
    """The verb a request for a file starts with: send, give, download ... or
    convert, save, make when a file format is named."""
    found = _SENDING.match(body)
    if found is None and (_FILE_FORMAT.search(body) or _OTHER_FORMAT.search(body)):
        found = _CONVERTING.match(body)
    return found


def _file_format(body: str) -> SendFormat | None:
    """The format a file is asked for as, the last one named: "as PDF", "in Word", "as
    markdown", "an excel file"; None when none is."""
    said = [m for m in _SEND_FORMAT.finditer(body) if _is_format_said(body, m)]
    if not said:
        return None
    return cast(SendFormat, said[-1].lastgroup)


def _is_format_said(body: str, found: re.Match[str]) -> bool:
    """Whether a format word asks for a format: "as PDF", "the PDF version", "excel" --
    not "the word indemnity" (Word only with a file word or "as/in/to Word")."""
    return found.lastgroup != "docx" or found.group(0).strip() not in ("word",)


# Opening a document.
_OPENING = _starts(
    r"open(?:\s+up)? pull\s+up bring\s+up show(?:\s+me)? display view launch "
    r"(?:have\s+a\s+)?look\s+at see "
    r"[ات]فتح(?:\s+لي)? [ات]عرض(?:\s+لي)? اظهر(?:\s+لي)? وريني هات(?:\s+لي)?"
)
_STRICT_OPENING = _starts(r"open(?:\s+up)? pull\s+up bring\s+up [ات]فتح(?:\s+لي)?")
_REFERENCE_FILLER = re.compile(
    r"(?:\s*(?:the|my|our|this|that|document|file|doc|called|named|titled|(?:ال)?مستند|(?:ال)?ملف"
    r"|(?:ال)?وثيقه|المسمي|بعنوان|اسمه)(?!\w))*\s*"
)


def _reference(read: _Read) -> str:
    """The document a message opens, as typed: "open the board minutes" -> "board
    minutes"."""
    verb = _OPENING.match(read.body)
    if verb is None:
        return ""
    filler = _REFERENCE_FILLER.match(read.body, verb.end())
    return read.cut(filler.end() if filler else verb.end())


# --- files of every kind; deleting, changing, renaming; asking ---------------------------

#: Formats besides PDF and Word (_FILE_FORMAT): "as markdown", "a txt file", "in excel".
_OTHER_FORMAT = re.compile(
    r"\b(?:as|in|to|into)\s+(?:an?\s+)?(?:md|markdown|txt|html?|web\s?page|excel|xlsx?|csv"
    r"|spreadsheet|power\s?point|pptx?|text\s+file|plain\s+text)\b"
    r"(?:\s+(?:file|format|version|copy|document))?"
    r"|\b(?:md|markdown|txt|html?|excel|xlsx|csv|text|pptx)\s+(?:file|version|copy|format)s?\b"
    r"|\bplain\s+text\b|(?<!\w)\.(?:md|txt|html|xlsx|csv)\b"
    r"|(?<!\w)(?:ملف\s+)?(?:markdown|ماركداون|ماركدون|html|اكسل|اكسيل)(?!\w)"
)
#: The format asked for, by name: the last one said wins ("as pdf, no, word").
_SEND_FORMAT_WORDS: tuple[tuple[str, str], ...] = (
    ("pdf", r"\bpdf\b|بي\s*دي\s*اف"),
    (
        "docx",
        r"\bdocx?\b|\b(?:ms\s+|microsoft\s+)?word\s+(?:file|doc(?:ument)?|version|copy|format)s?\b"
        r"|\b(?:as|to|into)\s+(?:an?\s+)?(?:ms\s+|microsoft\s+)?word\b"
        r"|\bin\s+(?:ms\s+|microsoft\s+)?word\b|(?<!\w)وورد(?!\w)",
    ),
    ("md", r"\bmd\b|\bmark\s?down\b|ماركداون|ماركدون"),
    (
        "txt",
        r"\btxt\b|\btext\s+files?\b|\bplain\s+text\b|\b(?:as|to|into)\s+(?:a\s+)?text\b"
        r"|ملف(?:ات)?\s+نصي|نص\s+عادي",
    ),
    ("html", r"\bhtml?\b|\bweb\s?page\b|صفحه\s+ويب"),
    ("xlsx", r"\bexcel\b|\bxlsx?\b|\bspreadsheets?\b|(?<!\w)اكس(?:ي)?ل(?!\w)"),
    ("csv", r"\bcsv\b"),
    ("pptx", r"\bpptx?\b|\bpower\s?point\b|باور\s?بوينت|بوربوينت"),
)
_SEND_FORMAT = re.compile("|".join(f"(?P<{n}>{w})" for n, w in _SEND_FORMAT_WORDS))
#: An answer asked for as a file: "in a word file", "as a pdf", "to a text file".
_ANSWER_FILE = re.compile(
    r"\b(?:as|in|into|to)\s+(?:an?\s+)?(?:ms\s+|microsoft\s+)?(?:word|pdf|markdown|md|txt"
    r"|html|text)\s+(?:file|document|doc|version|copy)\b"
    r"|\b(?:as|in|into|to)\s+(?:an?\s+)?(?:pdf|markdown|md|txt|html|docx)\b"
    r"|\b(?:as|into|to)\s+(?:ms\s+|microsoft\s+)?word\b|\bin\s+(?:ms\s+|microsoft\s+)?word\b"
    r"|\b(?:word|pdf|markdown|md|txt|text|html)\s+file\b"
    r"|\b(?:an?|the)\s+(?:ms\s+|microsoft\s+)?(?:word|pdf|markdown|md|txt|html)\s+(?:document|doc)\b"
    r"|\ban?\s+pdf\b(?=\s+(?:about|on|listing|with|explaining|describing|covering|of)\b)"
    r"|(?:ب|ك)?(?:ملف|مستند)\s+(?:وورد|pdf|markdown|نصي)"
)
#: What a document asked for as a file is to hold: "a word document listing 7 facts
#: about lebanon" -- an answer to write, not a template to fill.
_HOLDING = re.compile(
    r"\b(?:listing|list\s+of|about|on|with|containing|explaining|describing|summari[sz]ing"
    r"|covering|that\s+(?:lists|explains|describes|has|covers|says))\b"
    r"|(?<!\w)(?:عن|فيه|يشرح|يحتوي)(?!\w)"
)
#: Words beyond the format that make "... in a word file" an answer: "7 facts about
#: lebanon" (two or more), not "it" or "my CV".
_TOPIC_WORDS = 2
#: "yes this one, wrap it up and send it as a Word document": the send is a later step.
_LATER_SEND = re.compile(
    r"(?:,|\band\b|\bthen\b)\s*(?:then\s+)?(?=(?:re)?send\b|give\s+(?:me|us)\b|download\b"
    r"|attach\b|share\b|(?:ابعث|ابعت|ارسل)(?!\w))"
)
_DELETING = _starts(
    r"delete remove erase trash discard drop get\s+rid\s+of throw\s+(?:away|out) bin wipe "
    r"take\s+out احذف(?:لي)? حذف امسح(?:لي)? مسح شيل(?:لي)? ازل(?:لي)? ازاله"
)
_GETTING = _starts(r"get(?:\s+(?:me|us))? have receive grab")
_CHAT_NOUN = re.compile(r"\b(?:chats?|conversations?|messages?)\b|(?<!\w)(?:ال)?محادثه(?!\w)")
#: "... from my library", "... from the app": where a document is taken out of.
_FROM_PLACE = re.compile(r"\s+(?:from|out\s+of|off)\s+|(?<!\w)من\s+")
_INTO_PLACE = re.compile(
    r"\s+(?:to|into|in|inside|at\s+the\s+end\s+of|onto)\s+|(?<!\w)(?:الي|ل|في)\s+"
)
_LIBRARY_PLACE = re.compile(
    r"(?:the\s+|my\s+|our\s+)?(?:library|app|application|documents|files|list|offline\s+analy[sz]er)\b"
    r"|(?:ال)?(?:مكتبه|برنامج|تطبيق|مستندات|ملفات)(?!\w)"
)
#: A part of a document: removing one is a change, not a deletion.
_PART_NOUN = re.compile(
    r"\b(?:paragraphs?|sections?|lines?|sentences?|pages?|tables?|rows?|columns?|clauses?"
    r"|words?|headings?|titles?|bullets?|points?|parts?|items?|names?|dates?|signatures?"
    r"|images?|pictures?|photos?|logos?|footers?|headers?|chapters?)\b"
    r"|(?<!\w)(?:ال)?(?:فقره|قسم|سطر|جمله|صفحه|جدول|بند|عنوان|اسم|تاريخ)(?!\w)"
)
_EDITING = _starts(
    r"modify edit change update revise amend correct adjust tweak alter replace swap "
    r"add insert append include remove delete cut drop take\s+out "
    r"عدل(?:لي)? تعديل غير(?:لي)? تغيير بدل(?:لي)? ضيف(?:لي)? اضف(?:لي)? زيد(?:لي)? "
    r"حدث(?:لي)? صحح(?:لي)? احذف(?:لي)? شيل(?:لي)?"
)
_ADDING_VERB = _starts(r"add insert append include ضيف(?:لي)? اضف(?:لي)? زيد(?:لي)?")
_REMOVING_VERB = _starts(r"remove delete cut drop take\s+out احذف(?:لي)? شيل(?:لي)?")
#: "in the loan offer, change the interest rate to 6%".
_IN_DOCUMENT_LEAD = re.compile(
    r"(?:in|inside|on)\s+(?P<doc>.+?)[,\s]+(?:please\s+)?(?:change|replace|update|add|insert"
    r"|remove|delete|fix|correct|edit|modify|put|make)\b"
)
_RENAMING = (
    re.compile(r"re-?name\s+(?P<what>.+?)\s+(?:to|as|into)\s+(?P<name>.+)$"),
    re.compile(
        r"(?:change|set|update)\s+(?:the\s+)?(?:title|name)\s+of\s+(?P<what>.+?)\s+to\s+(?P<name>.+)$"
    ),
    re.compile(
        r"(?:change|set|update)\s+(?P<what>.+?)(?:'s)?\s+(?:title|name)\s+to\s+(?P<name>.+)$"
    ),
    re.compile(
        r"call\s+(?P<what>.+?)\s+(?P<name>['\"\u201c\u2018].+?['\"\u201d\u2019])(?:\s+.*)?$"
    ),
    re.compile(r"(?:غير|بدل)\s+(?:اسم|عنوان)\s+(?P<what>.+?)\s+(?:الي|ل)\s*(?P<name>.+)$"),
)
_NAME_QUOTES = "'\"\u201c\u201d\u2018\u2019 "
#: "do something with the lease", "deal with the invoice", "fix it".
_VAGUE = re.compile(
    r"(?:do\s+(?:something|anything|stuff|whatever|what\s+you\s+can)\s+(?:with|to|about)"
    r"|deal\s+with|handle|take\s+care\s+of|work\s+on|sort\s+out|process|help\s+(?:me\s+)?with"
    r"|fix|improve)(?!\w)\s*"
)
#: Words a document can be named with and still be named alone: "the loan offer file".
_BARE_EXTRA = frozenset({"file", "document", "doc", "copy", "one", "pdf", "word"})
#: The chat's own questions, answered next.
_WHICH_ASKED = re.compile(
    r"which\s+(?:document|file|one)s?\s+should\s+i\s+(?P<verb>send|remove|delete|change|edit"
    r"|rename|open)\b"
)
_WHICH_INTENT = {
    "send": Intent.SEND_FILE,
    "remove": Intent.DELETE_DOCUMENT,
    "delete": Intent.DELETE_DOCUMENT,
    "change": Intent.EDIT_DOCUMENT,
    "edit": Intent.EDIT_DOCUMENT,
    "rename": Intent.RENAME_DOCUMENT,
    "open": Intent.OPEN_DOCUMENT,
}
_CHANGE_ASKED = re.compile(r"what\s+should\s+i\s+change\s+in\b")
#: What a model's choice may be: a short request.
_CHOICE_CHARS = 80


def _without_formats(text: str) -> str:
    return _OTHER_FORMAT.sub(" ", _FILE_FORMAT.sub(" ", text))


def _later_send(body: str) -> re.Match[str] | None:
    """A send in a later step, when the first step asks for nothing of its own ("yes
    this one, wrap it up and send it"): "summarize it and send it as markdown" is an
    answer handed over as a file, not a document sent."""
    if _ASKING.match(body) or _WRITING.match(body):
        return None
    found = _LATER_SEND.search(body)
    if found is None:
        return None
    return _SENDING.match(body, found.end()) or _file_verb(body[found.end() :])


def _answer_format(body: str) -> AnswerFormat | None:
    """The file an answer is asked for as: "... in a Word file" -> docx."""
    found = list(_ANSWER_FILE.finditer(body))
    if not found:
        return None
    said = _file_format(found[-1].group(0))
    if said == "pdf" or said == "docx" or said == "md" or said == "txt" or said == "html":
        return said
    return "txt" if "text" in found[-1].group(0) or "نصي" in found[-1].group(0) else None


def _on_document(plan: Plan, document: tuple[str, str] | None) -> Plan:
    if document is None:
        return plan
    return replace(plan, document_id=document[0], document_title=document[1])


def _what_to_do(said: str, document: tuple[str, str]) -> Plan:
    """The question for a document named with no clear action, and what to click."""
    title = document[1]
    return Plan(
        Intent.CLARIFY,
        said,
        document_id=document[0],
        document_title=title,
        question=f"What should I do with {title}?",
        choices=(
            ("Open it", f"open {title}"),
            ("Send it to me", f"send me {title}"),
            ("Summarize it", f"summarize {title}"),
            ("Change something in it", f"edit {title}"),
            ("Rewrite it cleanly", f"rewrite {title} into clear sections"),
            ("Remove it from the library", f"delete {title}"),
        ),
    )


def _model_question(question: str, choices: Sequence[str]) -> Plan | None:
    """The model's question when it could not tell what to do, its choices kept short."""
    asked = " ".join(question.split())
    if not asked:
        return None
    if not asked.endswith(("?", "؟")):
        asked += "?"
    kept = tuple(
        (choice, choice)
        for choice in dict.fromkeys(" ".join(c.split()) for c in choices)
        if 0 < len(choice) <= _CHOICE_CHARS
    )
    return Plan(Intent.CLARIFY, "", question=asked, choices=kept[:4])


#: "update me on the lease", "correct me if I'm wrong": said to the chat, not a change.
_TELL_ME = re.compile(r"(?:update|correct|fill|catch)\s+(?:me|us)\b")
_REPLACING_VERB = _starts(r"replace swap بدل(?:لي)?")
_IN_PLACE = re.compile(r"\s+(?:in|inside|within|throughout)\s+|(?<!\w)في\s+")
_EMPTY = re.compile("")
#: The chat's last answer, pointed at: "save it as markdown", "the answer as a pdf",
#: "put that in a Word file".
_ANSWER_POINTED = re.compile(
    r"(?:save|put|write|turn|copy|convert|export|make|keep|download)\s+(?:it|that|this)\b"
    r"|\b(?:the|that|this|your|last)\s+(?:answer|reply|response|summary|list|text|explanation"
    r"|translation|table)\b"
    r"|(?<!\w)(?:احفظ|حط|حول)(?:\u0647|\u0647\u0627)?\s+(?:هذا|هيدا|الجواب|الرد)?"
)


def _last_answer(plan: Plan, read: _Read, around: _Around) -> Plan:
    """A file asked for of the chat's last answer: "save it as markdown" just after an
    answer, "give me the answer as a pdf". Sent as the answer, not a document."""
    history = around.history
    if not history or history[-1]["role"] != "assistant":
        return plan
    pointed = _ANSWER_POINTED.search(read.body)
    if pointed is None:
        return plan
    asked = plan.answer_as or _answer_format(read.body)
    said = plan.file_format if plan.intent is Intent.SEND_FILE else None
    wanted = asked or (said if said in ("pdf", "docx", "md", "txt", "html") else None)
    if wanted is None:
        return plan
    # "send it as Word" right after a reply naming a document sends the document.
    named = plan.document_id or plan.project_id or plan.selected
    if (
        plan.intent is Intent.SEND_FILE
        and named
        and not re.search(r"answer|reply|response|summary|list|text|explanation", pointed.group(0))
    ):
        return plan
    if plan.intent not in (Intent.ASK, Intent.SEND_FILE):
        return plan
    return Plan(Intent.SEND_FILE, read.typed, answer_as=wanted)


#: Words of a change request that say only that something should change.
_CHANGE_ONLY_TEXT = """
    modify edit change update revise amend correct adjust tweak alter fix improve redo
    better nicer good great best perfect right polish
    something things bit little some please my it this that document file doc
    عدل تعديل غير تغيير حدث صحح
"""
_CHANGE_ONLY = frozenset(_stem(word) for word in _CHANGE_ONLY_TEXT.split())


def says_change(request: str, title: str) -> bool:
    """Whether a change request says what to change: "change the tenant name to Ali"
    does, "edit my board minutes" does not (the chat asks what)."""
    words = _content(_fold(request)) - _name_words(title) - _CHANGE_ONLY
    return bool(words)


#: A request with no action of its own: "do something with ...", "deal with ...".
_NO_ACTION = re.compile(
    r"(?:do\s+(?:something|anything|stuff|whatever|what\s+you\s+can)\s+(?:with|to|about)"
    r"|deal\s+with|handle|take\s+care\s+of|work\s+on|help\s+(?:me\s+)?with)(?!\w)\s*"
)


# --- task 1: categories, one document's content, settings asked, the app's commands -------

#: The document the chat is about, while a message is read (Assistant.plan's focus).
_FOCUS: ContextVar[tuple[str, str] | None] = ContextVar("assistant_focus", default=None)
_CATEGORY_WORD = re.compile(
    r"\b(?:categor(?:y|ies|i[sz]e)|re-?categori[sz]e|classif(?:y|ied|ication)|type|kind)\b"
    r"|(?<!\w)(?:ال)?(?:تصنيف|فئه|نوع)(?!\w)|صنف"
)
_CAT_TAIL = r"(?:\s+(?:category|type|one))?(?:\s+(?:please|instead))?"
#: (pattern, loose): a loose one names a category only when it is one of theirs.
_RECATEGORIZING: tuple[tuple[re.Pattern[str], bool], ...] = (
    (
        re.compile(
            r"(?:change|set|update|switch|fix|correct|make)\s+(?:the\s+)?(?:category|type|kind"
            r"|classification)\s+(?:of|for)\s+(?P<what>.+?)\s+(?:to|into|as)\s+(?:an?\s+|the\s+)?"
            rf"(?P<cat>.+?){_CAT_TAIL}$"
        ),
        False,
    ),
    (
        re.compile(
            r"(?:change|set|update|switch|fix|correct)\s+(?P<what>.+?)(?:'s)?\s+(?:category|type)"
            rf"\s+(?:to|into|as)\s+(?:an?\s+|the\s+)?(?P<cat>.+?){_CAT_TAIL}$"
        ),
        False,
    ),
    (
        re.compile(
            r"(?:move|put|file|place|switch|add)\s+(?P<what>.+?)\s+(?:to|in|into|under)\s+"
            r"(?:the\s+|my\s+|a\s+(?:new\s+)?)?(?P<cat>.+?)\s+(?:category|categories)$"
        ),
        False,
    ),
    (
        re.compile(
            r"(?:re-?categori[sz]e|categori[sz]e|re-?classify|classify|label|tag|mark|file)\s+"
            r"(?P<what>.+?)\s+(?:as|to|into|under)\s+(?:an?\s+|the\s+)?"
            rf"(?P<cat>.+?){_CAT_TAIL}$"
        ),
        True,
    ),
    (
        re.compile(
            r"(?P<what>.+?)\s+(?:is|'s)\s+(?:an?\s+|actually\s+(?:an?\s+)?)?(?P<cat>[\w\s]+?),?"
            r"\s+not\s+(?:an?\s+)?[\w\s]+$"
        ),
        True,
    ),
    (
        re.compile(
            r"(?P<what>.+?)\s+(?:should|must)\s+be\s+(?:in\s+|under\s+)?(?:an?\s+|the\s+)?"
            rf"(?P<cat>[\w\s]+?){_CAT_TAIL}$"
        ),
        True,
    ),
    (
        re.compile(r"(?:غير|بدل)\s+(?:تصنيف|فئه|نوع)\s+(?P<what>.+?)\s+(?:الي|ل)\s*(?P<cat>.+)$"),
        False,
    ),
    (re.compile(r"صنف\s+(?P<what>.+?)\s+(?:ك|علي\s+انه|ضمن)\s*(?P<cat>.+)$"), True),
)
#: "organize this document's content", "restructure the text of the lease".
_CONTENT_WORD = re.compile(
    r"\b(?:content|contents|text|layout|structure|paragraphs|sections|headings)\b"
    r"|(?<!\w)(?:ال)?(?:محتوي|نص|فقرات)(?!\w)"
)
_ONE_DOCUMENT = re.compile(
    r"\b(?:this|that|the|my)\s+(?:document|file|doc|pdf|report|letter|contract)(?:'s)?\b"
    r"|\bits\b|\bof\s+(?:the|my)\s+\w+"
)
#: "change language", "switch the theme": the setting, with nothing said of the value.
_SETTING_ONLY = re.compile(
    r"(?:change|switch|set|toggle|swap)\s+(?:the\s+)?(?:app'?s?\s+|interface\s+)?"
    r"(?:language|theme|mode|colou?r\s+(?:mode|scheme)|look)(?:\s+of\s+the\s+app)?"
    r"|(?:غير|بدل)\s+(?:ال)?(?:لغه|ثيم|مظهر)"
)
_LANGUAGE_NOUN = re.compile(r"\blanguage\b|لغه")
#: "please", "for me", "now" at the end of a command said by its name.
_CLOSING_WORDS = re.compile(r"\b(?:please|for\s+me|now|again\s+please)\s*$")
#: How alike a message and a command's name must be, said in other order or a slip.
_COMMAND_MATCH = 0.85


def _organizes_content(body: str) -> bool:
    """ "Organize this document's content": one document's own text, rewritten into a
    clean structure -- not the library filed into folders."""
    verb = _ORGANIZING_ONE.match(body) or _REWRITING.match(body)
    if verb is None or _MANY.search(body):
        return False
    rest = body[verb.end() :]
    return _CONTENT_WORD.search(rest) is not None and _ONE_DOCUMENT.search(rest) is not None


#: The chat's own answer, named: "add more detail to your answer", "redo that reply".
_YOUR_ANSWER = re.compile(
    r"\b(?:your|the|that|this|last)\s+(?:answer|reply|response|explanation|summary)\b"
    r"|(?<!\w)(?:ال)?(?:جواب|رد|اجابه)(?!\w)"
)


# --- the new logic: documents made and changed in the chat --------------------------------

#: How a change to the open document starts: "make the title blue", "add a line ...".
_REVISING = _starts(
    r"make change add remove delete replace put use set turn translate shorten lengthen "
    r"expand rewrite reword rephrase fix correct update insert move swap bold underline "
    r"italici[sz]e highlight colou?r resize increase decrease reduce enlarge shrink cut "
    r"include append cent(?:er|re) align give drop split merge sort rename write "
    r"(?:ت)?غير(?:لي)? عدل(?:لي)? [ات]ضف(?:لي)? ضيف(?:لي)? [ات]حذف(?:لي)? شيل(?:لي)? "
    r"[ات]جعل(?:\u0647|\u0647\u0627)? خلي(?:\u0647|\u0647\u0627)? حط(?:لي)? "
    r"(?:ت)?رجم(?:\u0647|\u0647\u0627)? "
    r"بدل(?:لي)? كبر صغر زيد(?:لي)? زود(?:لي)? ضع"
)
#: Something new made, in Arabic or with a verb _NEW_ONE does not know: "design a cv
#: template with black headings", «اعمل لي سيرة ذاتية بعناوين سوداء».
_MAKES_NEW = re.compile(
    r"^(?:please\s+)?(?:design|build|craft)\s+(?:me\s+|us\s+)?(?:a|an|another|new|some)\b"
    r"|^(?:[ات]عمل|[ات]صنع|[ات]نشي|انشاء|صمم|(?:ت)?جهز|(?:ت)?حضر|[ات]كتب|(?:ت)?ولد)"
    r"(?:\s+(?:لي|لنا))?\s+(?!ال)[ء-ي]"
)
#: Said about a document, not asked of it: "the report is in Arial".
_STATES = re.compile(r"\b(?:is|are|was|were|isn't|aren't|wasn't|weren't|looks|seems)\b")
#: "undo", «تراجع»: the open document's last change taken back.
_UNDOING = re.compile(r"^(?:please\s+)?(?:undo|revert|go back)\b|^(?:تراجع|ارجع|الغ)(?!\w)")
#: "modify ...", «عدّل ...»: something to change, said before what.
_MODIFYING = re.compile(
    r"^(?:please\s+)?(?:modify|edit|change|adjust|update|customi[sz]e|tweak|open|restyle"
    r"|style|format)\b|^(?:[ات]?عدل|تعديل|غير|تغيير|افتح|حرر|نسق|تنسيق)(?!\w)"
)
#: "a template", "my templates", «قالب»: one of the person's templates, not yet which.
_A_TEMPLATE_SAID = re.compile(
    r"\b(?:a|one\s+of\s+my|my|the)\s+templates?\b|(?<!\w)(?:ال)?(?:قالب|قالبا|نموذج|نموذجا)(?!\w)"
)
#: "can you make the headers black": a request, asked politely.
_LOOK_ASKING = re.compile(r"^(?:can|could|would|will)\s+you\b|^(?:ممكن|بتقدر|تقدر|هل\s+يمكنك)")
#: "ask me some questions and ...", "first ask me a few questions, then ...": the
#: questions asked first, before what follows.
_ASK_FIRST = re.compile(
    r"^(?:please\s+)?(?:first\s+)?(?:ask|asking|question)\s+me\s+(?:about\s+)?"
    r"(?:some\s+|a\s+few\s+|few\s+|any\s+|the\s+)?(?:questions?|things|details)?\s*"
    r"(?:first\s*)?(?:,\s*)?(?:and|then|before|so|to)?\s*(?:then\s+|after\s+that\s+)?"
    r"|^(?:please\s+)?interview\s+me\s*(?:first\s*)?(?:,\s*)?(?:and|then)?\s*",
    re.IGNORECASE,
)
#: "yes", "go on", "do it": the go-ahead to what the chat offered.
_GO_ON = re.compile(
    r"^(?:yes|yeah|yep|sure|ok(?:ay)?|go\s+on|go\s+ahead|proceed|do\s+it|please\s+do|"
    r"continue|carry\s+on|create\s+it|make\s+it|write\s+it|draft\s+it|"
    r"نعم|اي|إيه|ايوه|تمام|يلا|كمل|تابع)(?:\s+(?:please|now|then|thanks|ok))*[.! ]*$",
    re.IGNORECASE,
)
#: What the chat says when it offers to write something: "Let me proceed with drafting it".
_OFFERS_DRAFT = re.compile(
    r"\b(?:let\s+me|i'?ll|i\s+will|shall\s+i|should\s+i|want\s+me\s+to|i\s+can)\b"
    r"[^.?!\n]{0,60}\b(?:draft|write|create|make|prepare|craft|put\s+together)",
    re.IGNORECASE,
)
#: "update the cover letter", "make the cover letter now", "apply it", "apply the changes".
_UPDATE_IT = re.compile(
    r"^(?:please\s+)?(?:now\s+)?(?:update|apply|redo|refresh|fix|make|put)\s+"
    r"(?P<what>it|this|that|them|everything|the\s+changes?|these\s+changes|those\s+changes"
    r"|(?:the|my)\s+[\w ]{2,40}?)"
    r"(?:\s+(?:now|again|then|please|in|with\s+(?:that|this|these|them|it)))*[.! ]*$",
    re.IGNORECASE,
)
#: "my address: ...", "email: ...", "my name is ...": details given, for the open document.
_DETAILS_GIVEN = re.compile(
    r"^\s*(?:my\s+)?(?:details|answers|name|full\s+name|address|email|e-mail|phone|mobile|"
    r"number|location|city|degree|major|university|date|company(?:\s+address)?)\s*(?:is\b|:)",
    re.IGNORECASE,
)
#: What starts the chat's own action messages: what came after was answered in words.
_ACTION_SAID = re.compile(r"^(?:Changing |Writing it now|A few questions|Done:|Ready)")


def _told_to_open(
    read: _Read, typed: str, history: Sequence[ChatMessage], current: str
) -> Plan | None:
    """What, said with a document open, is said to it though no rule of a change reads
    it (Ali, 2026-11-09, his cover letter): a correction ("CCE not CS", "computer and
    communication engineering, not computer science"), details ("my address:
    Achrafieh"), the whole letter pasted, or "update the cover letter" / "make the cover
    letter now" after things were said in words -- those things, made now."""
    from offline_analyzer.builder import header_words
    from offline_analyzer.builder.rules import _CORRECTION, _NOT_A_CORRECTION
    from offline_analyzer.builder.service import asks_to_tidy_or_fill

    body = read.body
    text = typed.strip()
    last = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
    if _DISMISSED.match(text.casefold()) or (
        _ACKNOWLEDGED.match(text.casefold()) and _NOT_ASKED.match(last.strip())
    ):
        # "okay no need then", "never mind"; "okay" after "I did not do that ...": nothing
        # to do -- answered in words (2026-11-09: the refused pie was tried again twice).
        return Plan(Intent.ASK, typed)
    if not body or (read.question_mark and not _DETAILS_GIVEN.match(text)):
        return None
    from offline_analyzer.builder.look_words import NEW_LOOK
    from offline_analyzer.builder.rules import _ASKS_A_LOOK

    if NEW_LOOK.search(text) and _ASKS_A_LOOK.match(text) and not _asks_new_document(read):
        # "different colors and new styling": a new look for the open one (2026-11-09: the
        # chat answered with a greeting in words).
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=text)
    before = _previous_request(history)
    if before and _ANOTHER_ONE.match(text) and NEW_LOOK.search(before):
        # "i dont like this one give me a new one" after "give this a new style".
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=f"a new style -- {text}")
    if before and _ON_THE_DOCUMENT.match(text):
        # "on the doc": what was just asked, for the document.
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=before)
    if _CORRECTION.match(body) and not _NOT_A_CORRECTION.search(body) and len(body.split()) <= 16:
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=text)
    if _DETAILS_GIVEN.match(text):
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=text)
    detail = header_words.said(body)
    if detail is not None and not _asks_new_document(read):
        # "email alidarwish1221@gmail.com", "my name is Ali Darwish", "software engineer": the
        # person's detail, for the document open -- not a question (Ali, 2026-11-09: "I
        # cannot assist with sending emails"; a made-up biography of him).
        if detail[0] == "email" and "@" not in detail[1]:
            # "replace the current email with alidarwish1221": the address he gave before.
            said_before = [m["content"] for m in history if m.get("role") == "user"]
            whole = header_words.address_said(said_before, detail[1])
            if whole:
                return Plan(Intent.CHANGE_ARTIFACT, typed, brief=f"change the email to {whole}")
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=text)
    if asks_to_tidy_or_fill(body) and not _asks_new_document(read):
        # "fix the proper names and errors on top", "fill random content": the document
        # open, tidied or filled (Ali, 2026-11-09, "Create a cv inpo").
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=text)
    if _pasted_whole(text):
        if "letter" not in Path(current).stem.casefold():
            # A letter pasted with a form open: a letter, made of that text.
            return Plan(Intent.MAKE_DOCUMENT, typed, brief="Make this cover letter:\n" + text)
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=text)
    asked_back = _question_back(history, current)
    if asked_back is not None and not (
        _REVISING.match(body)
        or _MODIFYING.match(body)
        or _UNDOING.match(body)
        or _COMMAND_WORD.match(body)
    ):
        # The open document asked what it should hold ("What information about religions
        # should be added?"): the answer is for it, with what was asked.
        return Plan(Intent.CHANGE_ARTIFACT, typed, brief=f"{asked_back}: {text}")
    into = _INTO_THE_DOCUMENT.match(body)
    if into is not None:
        answer = _last_long_answer(history)
        if answer:
            topic = next(
                (
                    m["content"].strip()
                    for m in reversed(history)
                    if m["role"] == "user" and m["content"].strip() and len(m["content"]) < 200
                ),
                "",
            )
            return Plan(
                Intent.CHANGE_ARTIFACT,
                typed,
                brief=f"{ADD_AS_SECTION} (about: {topic[:120]})\n{answer}",
            )
    if _BARE_REVERT.match(body):
        # "revert" after two changes went wrong: how far back, asked in the box.
        return Plan(
            Intent.CLARIFY,
            typed,
            question="How far back should I go?",
            choices=(
                ("Undo the last change", "undo"),
                ("Undo the last two changes", "undo 2 changes"),
                ("Back to how it was first made", "undo all changes"),
            ),
        )
    if _STILL_SAYS.match(body):
        # "it still says Computer Science": the corrections asked before, made again.
        asked = _corrections_asked(history)
        return Plan(
            Intent.CHANGE_ARTIFACT,
            typed,
            brief="Make these changes:\n" + "\n---\n".join(asked) if asked else text,
        )
    update = _UPDATE_IT.match(body)
    if update and _about_it(update.group("what"), current):
        pending = _said_since_last_change(history)
        if pending:
            return Plan(
                Intent.CHANGE_ARTIFACT,
                typed,
                brief="Make these changes:\n" + "\n---\n".join(pending),
            )
    return None


#: A short message to copy into a phone ("اكتبلي رسالة قصيرة لسارة ... أنا بنسخها"):
#: written in the chat, no document.
_TO_COPY = re.compile(
    r"\b(?:short\s+message|text\s+message|sms|whatsapp|i'?ll\s+copy|to\s+copy|copy\s+it)\b"
    r"|(?<!\w)(?:رسال[ةه]\s+قصير[ةه]|بنسخ\w*|انسخ\w*|واتساب)(?!\w)",
    re.IGNORECASE,
)
#: A file format named: "pdf version", "as a word file", «بي دي اف».
_A_FORMAT = re.compile(
    r"\b(?:pdf|docx|word|markdown|md|txt|csv|excel|xlsx|power\s?point|pptx)\b|بي\s?دي\s?اف|وورد",
    re.IGNORECASE,
)
#: Asked to be rewritten: "restructure", "redo", "clean up", «رتّب», «أعد صياغة».
_REDOING = re.compile(
    r"\b(?:restructure|re-?organi[sz]e|redo|rewrite|re-?write|clean\s+up|tidy|rearrange|reformat)\b"
    r"|(?<!\w)(?:رتب|رتّب|رتبلي|نظم|نظّم|[اأ]عد\s+صياغ)",
    re.IGNORECASE,
)
#: A document made into another: "turn the notes into a report", «حوّل المحضر لمحضر رسمي».
_TRANSFORMS = re.compile(
    r"^(?:please\s+)?(?:turn|transform|convert)\b.*\binto\b"
    r"|^(?:ت)?حو[ّ]?ل(?:لي|ي)?\s+.+?\s+(?:ل|ال|الى\s+|إلى\s+)?(?:محضر|تقرير|مستند|عقد|رسال[ةه]|كتاب|وثيق[ةه]|ملخص)",
    re.IGNORECASE,
)
#: "... in the chat", «بالشات»: written in the chat, not as a file.
_IN_THE_CHAT = re.compile(
    r"\b(?:in|into|here\s+in)\s+(?:the\s+|this\s+)?chat\b"
    r"|(?<!\w)(?:بالشات|عالشات|بالمحادث[ةه]|بالدردش[ةه])(?!\w)",
    re.IGNORECASE,
)
#: ... asked to be written, summed up or explained -- not a file sent ("send me the lease
#: in the chat").
_WRITTEN_HERE = re.compile(
    r"^\s*(?:please\s+)?(?:write|draft|compose|summari[sz]e|explain|list|tell)\b"
    r"|^\s*(?:اكتب|صيغ|صغ|لخص|اشرح|عدد|قلي|قول)\w*",
    re.IGNORECASE,
)
#: "add it to the doc", "put this in the document", "add that to the report", «أضفه للمستند».
_INTO_THE_DOCUMENT = re.compile(
    r"^(?:please\s+)?(?:add|put|insert|include|paste|place)\s+(?:it|this|that|them|the\s+"
    r"(?:answer|text|info(?:rmation)?|above|last\s+answer))\s+(?:to|in|into|on)\s+(?:the\s+|my\s+)?"
    r"(?:doc|document|file|report|it|letter|cv)\b"
    r"|^(?:أضفه|اضفه|ضيفه|حطه|ضعه)\s+(?:لل|إلى\s+ال|الى\s+ال|في\s+ال)(?:مستند|ملف|تقرير)",
    re.IGNORECASE,
)


#: "okay no need then", "never mind", "forget it", "leave it", «خلص ما في داعي».
_DISMISSED = re.compile(
    r"^(?:(?:ok(?:ay)?|fine|alright|all\s+right|sure|no|nope|oh)[\s,.!]*)*"
    r"(?:no\s+need|never\s*mind|nevermind|forget\s+(?:it|about\s+it)|leave\s+it|skip\s+it|"
    r"don'?t\s+bother|no\s+thanks?|that'?s\s+(?:ok|okay|fine)|it'?s\s+(?:ok|okay|fine)|cancel\s+(?:it|that))"
    r"(?:\s+(?:then|than|tyhen|thanks|anymore|for\s+now))*[\s.!]*$"
    r"|^(?:خلص|ما\s+في\s+داعي|لا\s+داعي|انسى|اتركه|ما\s+بدي|مش\s+ضروري)(?:\s+\S+){0,3}$",
    re.IGNORECASE,
)
#: "okay", "ok thanks", "fine", "no thanks": taken in, after a failure or a notice.
_ACKNOWLEDGED = re.compile(
    r"^(?:ok(?:ay)?|fine|alright|all right|thanks?|thank you|no|nope|cool|got it|i see)"
    r"(?:[\s,.!]+(?:ok(?:ay)?|thanks?|thank you|then))*[\s.!]*$"
)
#: What the chat says that is no question, though it ends in one: a failure, a notice.
_NOT_ASKED = re.compile(
    r"^(?:I could not|I did not|It is already|Done|Undone|Nothing)", re.IGNORECASE
)
#: Words that are the app's own commands, never an answer: "undo", "redo", "what changed".
_COMMAND_WORD = re.compile(
    r"^(?:please\s+)?(?:undo|redo|revert|what\s+(?:did\s+you|changed)|show\s+(?:me\s+)?the\s+changes)\b",
    re.IGNORECASE,
)


def _question_back(history: Sequence[ChatMessage], current: str) -> str | None:
    """What was asked of the open document when it asked back: "add religions", when its
    last words were a question after "Changing <it>: add religions"."""
    if len(history) < 2:
        return None
    last, before = history[-1], history[-2]
    if last["role"] != "assistant" or before["role"] != "assistant":
        return None
    if "?" not in last["content"] and "\u061f" not in last["content"]:
        return None
    if _NOT_ASKED.match(last["content"].strip()):
        return None  # "I could not make that change ... Can you say it another way?": no question
    stem = Path(current).stem
    found = re.match(rf"Changing {re.escape(stem)}: (.+)$", before["content"].strip(), re.DOTALL)
    return found.group(1).strip() if found else None


def _last_long_answer(history: Sequence[ChatMessage]) -> str:
    """The chat's last long answer, its "not in your documents" lead taken off."""
    answer = next(
        (
            m["content"]
            for m in list(reversed(history))[:8]
            if m["role"] == "assistant"
            and len(m["content"]) >= 200
            and not _ACTION_SAID.match(m["content"])
        ),
        "",
    )
    answer = re.sub(
        r"(?i)^i couldn't find the answer to that in your documents\.?\s*", "", answer.strip()
    )
    return re.sub(r"(?i)^from general knowledge:\s*", "", answer).strip()


#: What goes before an answer from the chat added to a document as a section (the
#: builder reads it: builder/service.ADD_AS_SECTION).
ADD_AS_SECTION = "Add this as a new section"
#: "give me a new one", "another one", "i don't like this one", "try again".
_ANOTHER_ONE = re.compile(
    r"^(?:(?:no|nah|hmm|ugh)[,.!\s]+)?(?:i\s+(?:don'?t|do\s+not)\s+like\s+(?:it|this|that|this\s+one|that\s+one)[,.!\s]*)?"
    r"(?:(?:give\s+me|make|try|show\s+me|do)\s+)?(?:a\s+|an\s+)?(?:new|another|different|other)?\s*"
    r"(?:one|version|try)?(?:\s+(?:again|please|instead))*[.!\s]*$"
    r"|^i\s+(?:don'?t|do\s+not)\s+like\s+(?:it|this|that|this\s+one|that\s+one)\b.*$"
    r"|^try\s+again\b",
    re.IGNORECASE,
)
#: "on the doc", "to the document", "in the file", "apply it to the doc", "do it on the doc".
_ON_THE_DOCUMENT = re.compile(
    r"^(?:(?:apply|do|put|make)\s+(?:it|that|this|them)\s+)?(?:on|to|in|into)\s+(?:the\s+|my\s+)?"
    r"(?:doc|document|file|word\s+(?:file|doc)|it)['\s.!]*$",
    re.IGNORECASE,
)


def _previous_request(history: Sequence[ChatMessage]) -> str:
    """What the person asked last, before this message."""
    return next(
        (
            m["content"].strip()
            for m in reversed(history)
            if m["role"] == "user" and m["content"].strip()
        ),
        "",
    )


#: "revert", "revert it", "revert back": how far back is not said.
_BARE_REVERT = re.compile(
    r"^(?:please\s+)?revert(?:\s+(?:it|that|this|back|the\s+document))?[.! ]*$", re.IGNORECASE
)
#: "it still says ...", "nothing changed", "it didn't change": a change asked, not made.
_STILL_SAYS = re.compile(
    r"^(?:but\s+|no\s+|still\s+)?(?:it|this|the\s+\w+(?:\s+\w+)?)?\s*(?:still\s+(?:says|shows|has|reads|is)"
    r"|(?:did\s*n'?t|did\s+not|does\s*n'?t)\s+change)\b|^nothing\s+changed\b",
    re.IGNORECASE,
)
#: A change of words said as a correction: "X not Y", "X becomes Y", "change X to Y".
_A_CORRECTION = re.compile(
    r"\b(?:not|instead\s+of|becomes|should\s+be)\b|^(?:change|replace|swap)\s+.+\s+(?:to|with|by)\s+",
    re.IGNORECASE,
)


def _corrections_asked(history: Sequence[ChatMessage]) -> list[str]:
    """The corrections the person asked in the last turns, oldest first."""
    found = [
        m["content"].strip()
        for m in history[-12:]
        if m["role"] == "user"
        and len(m["content"].split()) <= 16
        and _A_CORRECTION.search(m["content"])
        and not _STILL_SAYS.match(m["content"].strip())
    ]
    return list(dict.fromkeys(found))[-4:]


#: "make the cover letter now", "create the letter", "write the cv" -- the kind and no
#: more: "make the cv one page" is a change to a CV.
_MAKES_THE_KIND = re.compile(
    r"^(?:please\s+)?(?:now\s+)?(?:make|create|write|draft|generate|prepare|do)\s+"
    r"(?:me\s+)?(?:the|a|an|my)\s+(?:[\w-]+\s+){0,2}?(?:cover\s+letter|letter|cv|resume"
    r"|proposal|report|invoice|contract|agreement|certificate|memo|minutes|brochure|article"
    r"|essay|newsletter|flyer)s?(?:\s+(?:now|again|please|then|already|for\s+me))*[.! ]*$",
    re.IGNORECASE,
)
#: Words that send the chat's files with a change: "as shown in the cv", "my details".
_FROM_FILES = re.compile(
    r"\b(?:cv|resume|résumé|attached|attachment|the\s+file|my\s+(?:details|info|information))\b"
    r"|(?<!\w)(?:السيرة|سيرتي|المرفق)(?!\w)",
    re.IGNORECASE,
)
#: "put it into a word doc", "make it a pdf", "save that as a document".
_INTO_FILE = re.compile(
    r"^(?:please\s+)?(?:put|turn|make|save|convert|write|export|give\s+me|send\s+me)\s+"
    r"(?:it|this|that|the\s+(?:last\s+)?(?:answer|response|letter|text))\s+"
    r"(?:in|into|as|to)\s+(?:a\s+|an\s+)?(?:new\s+|separate\s+)?"
    r"(?P<kind>word|docx|pdf|document|doc|file)"
    r"(?:\s+(?:doc|document|file))?\s*[.!]*$",
    re.IGNORECASE,
)
#: "a new one", "make a new one", "create a new one".
_NEW_ONE_SAID = re.compile(
    r"^(?:(?:make|create|write|do)\s+)?(?:a\s+)?(?:brand\s+)?new\s+one(?:\s+(?:please|then|now))*[.!]*$",
    re.IGNORECASE,
)


#: "make me a cover letter", "write me a letter", "create a cv for me" -- said anywhere.
_MAKE_ME = re.compile(
    r"\b(?:make|write|create|draft|prepare|generate)\s+(?:me|us)\s+(?:a|an|the|my)\s+"
    r"(?:[\w-]+\s+){0,2}?(?:cover\s+letter|letter|cv|resume|proposal|report|invoice|contract"
    r"|agreement|certificate|memo|minutes|brochure|article|essay|newsletter|flyer|email|e-mail"
    r"|document|word\s+(?:document|file)|pdf)s?\b",
    re.IGNORECASE,
)


def _asks_within(read: _Read, typed: str) -> bool:
    """A document asked for after other words ("this is my cv ... make me a cover letter
    ..."), in a message that is no question."""
    if read.question_mark or _QUESTION.match(read.body) or _asks_new_document(read):
        return False
    return _MAKE_ME.search(typed) is not None


def _answer_into_document(read: _Read, typed: str, history: Sequence[ChatMessage]) -> Plan | None:
    """ "put it into a word doc" after the chat wrote a letter in words: that letter made
    a document (Ali, 2026-11-09: it was taken as a change to the open form)."""
    found = _INTO_FILE.match(read.body.strip())
    if found is None:
        return None
    # The last long answer -- past "Done: ..." and "Which document ...?" said after it.
    answer = next(
        (
            m["content"]
            for m in list(reversed(history))[:8]
            if m["role"] == "assistant"
            and len(m["content"]) >= 300
            and not _ACTION_SAID.match(m["content"])
        ),
        "",
    )
    if not answer:
        return None
    asked = next(
        (
            m["content"]
            for m in reversed(history)
            if m["role"] == "user" and _asks_document(m["content"])
        ),
        "",
    )
    kind = found.group("kind").casefold()
    fmt = "pdf" if kind == "pdf" else "docx"
    brief = (asked.strip() or "Make this document") + "\n\nUse this text:\n" + answer.strip()
    return Plan(Intent.MAKE_DOCUMENT, typed, brief=brief, make_format=fmt)  # type: ignore[arg-type]


def _a_new_one(read: _Read, typed: str, history: Sequence[ChatMessage]) -> Plan | None:
    """ "a new one": the document asked for in the chat, made new."""
    if not _NEW_ONE_SAID.match(read.body.strip()):
        return None
    asked = next(
        (
            m["content"]
            for m in reversed(history)
            if m["role"] == "user" and _asks_document(m["content"])
        ),
        None,
    )
    if asked is None:
        return None
    return Plan(
        Intent.MAKE_DOCUMENT, typed, brief=asked.strip(), make_format=_make_format(_fold(asked))
    )


def _pasted_whole(text: str) -> bool:
    """A whole letter or page pasted: many lines, a greeting and a sign-off."""
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 6:
        return False
    return bool(
        re.search(r"(?im)^\s*(?:dear|to whom|hello|hi)\b", text)
        and re.search(
            r"(?im)^\s*(?:sincerely|yours|best regards|kind regards|regards|respectfully)\b", text
        )
    )


def _about_it(what: str, current: str) -> bool:
    """ "it", "the changes", "the cover letter" (the open one's own name): the open one."""
    said = re.sub(r"^(?:the|my)\s+", "", what.strip().casefold())
    if said in (
        "it",
        "this",
        "that",
        "them",
        "everything",
        "changes",
        "change",
        "these changes",
        "those changes",
    ):
        return True
    words = set(re.findall(r"\w+", said)) - {"document", "file", "doc"}
    return not words or words <= _title_words(Path(current).stem)


def _said_since_last_change(history: Sequence[ChatMessage]) -> list[str]:
    """What the person said after the chat last changed or made the document, oldest
    first -- answered in words then, to be made now; not questions, not "yes"."""
    found: list[str] = []
    for message in reversed(history[-16:]):
        content = message["content"].strip()
        if message["role"] == "assistant":
            if _ACTION_SAID.match(content):
                break
            continue
        if not content or content.endswith("?") or _GO_ON.match(content):
            continue
        found.append(content)
    return list(reversed(found))[-6:]


def _draft_confirmed(read: _Read, history: Sequence[ChatMessage]) -> Plan | None:
    """ "yes", "go on" after the chat said it would draft something ("Let me proceed with
    drafting it"): the document asked for earlier in the chat, made now (Ali, 2026-11-09:
    it said so twice and made nothing)."""
    if not _GO_ON.match(read.body.strip()):
        return None
    reply = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
    if not reply or not _OFFERS_DRAFT.search(reply):
        return None
    asked = next(
        (
            m["content"]
            for m in reversed(history)
            if m["role"] == "user" and _asks_document(m["content"])
        ),
        None,
    )
    if asked is None:
        return None
    return Plan(
        Intent.MAKE_DOCUMENT,
        read.typed,
        brief=asked.strip(),
        make_format=_make_format(_fold(asked)),
    )


def _asks_document(text: str) -> bool:
    """Whether a message asks for a document to be made, anywhere in it ("ask me some
    questions and make me a cover letter ...")."""
    read = _Read.of(text)
    body = read.body
    first = _ASK_FIRST.match(body)
    if first:
        body = body[first.end() :]
    return _asks_new_document(_Read.of(body)) or bool(
        re.search(r"\b(?:make|write|create|draft|prepare)\s+(?:me\s+)?(?:a|an|the|my)\s+", body)
        and _DOCUMENT_KIND.search(body)
    )


#: "from all this", "from our chat", «من كل هالمعلومات», «من هذا كله», «من الشات», «اللي
#: حكيناه» (folded): a document made from what the chat found (Ali, 2026-11-10: a leases
#: report asked for after eight questions held nothing the chat had found).
_FROM_THE_TALK = re.compile(
    r"\b(?:from|based\s+on|using|out\s+of)\s+(?:all\s+(?:of\s+)?)?(?:this|that|these|those"
    r"|the\s+above|above|it\s+all|(?:the|our|this)\s+(?:chat|conversation|discussion)"
    r"|what\s+(?:we|you)\s+(?:said|discussed|found|talked\s+about|wrote)"
    r"|(?:the|your|these|this)\s+(?:info(?:rmation)?|data|figures|numbers|answers|findings"
    r"|results|details))\b"
    r"|\ball\s+(?:of\s+)?(?:this|that)\s+(?:info(?:rmation)?|data)\b"
    r"|\bthe\s+(?:info(?:rmation)?|data|figures|numbers)\s+above\b"
    r"|(?<!\w)(?:من|ب|علي|حسب)\s*(?:كل\s+)?(?:هذا|هذه|هذي|هيدا|هيدي|هاد|هاي|ذلك|هالشي|هالحكي)"
    r"(?!\w)"
    r"|(?<!\w)(?:كل\s+)?(?:هذه|هذي|هيدي|هاي)\s+(?:المعلومات|الارقام|البيانات|النتايج|الاجوبه"
    r"|المعطيات)(?!\w)"
    r"|(?:هال|هل)(?:معلومات|ارقام|بيانات|نتايج|اجوبه|معطيات)(?!\w)"
    r"|(?<!\w)(?:المعلومات|الارقام|البيانات|النتايج)\s+(?:السابقه|اعلاه|فوق|(?:اللي|يلي|التي|الي)"
    r"\s+(?:فوق|حكيناها|قلناها|جمعناها|طلعناها|لقيتها|عطيتني|اعطيتني|ذكرتها))(?!\w)"
    r"|(?<!\w)من\s+(?:ال)?(?:شات|محادثه|دردشه|نقاش)(?!\w)"
    r"|(?<!\w)(?:اللي|يلي|الذي|ما)\s+(?:حكيناه|حكينا|قلناه|قلنا|ناقشناه|تناقشنا|جمعناه|طلعناه"
    r"|لقيناه)(?!\w)"
    r"|(?<!\w)كل\s+(?:هذا|هيدا|هاد)(?!\w)"
)
#: "I'll give you the details", «رح عطيك التفاصيل شوي شوي», «لا تكتب هلق» (folded): a
#: document talked about, to be asked for later.
_DETAILS_TO_COME = re.compile(
    r"\bi(?:'ll|\s+will)\s+(?:give|send|tell)\s+you\b|\bstep\s+by\s+step\b"
    r"|\b(?:don'?t|do\s+not)\s+(?:write|make|start)\s+(?:it\s+)?yet\b"
    r"|\bbefore\s+you\s+(?:write|make|start)\b"
    r"|(?<!\w)(?:رح|راح|ح|س)\s*(?:عطيك|اعطيك|ابعتلك|ابعثلك|ارسل\s*لك|اقلك|احكيلك|ازودك|زودك)(?!\w)"
    r"|(?<!\w)(?:بعطيك|ببعتلك|بقلك|بحكيلك)(?!\w)"
    r"|(?<!\w)(?:شوي\s+شوي|خطوه\s+خطوه|خطوه\s+بخطوه|قبل\s+ما\s+تكتب|لا\s+تكتب\s+(?:هلق|هلا|الان|بعد))(?!\w)"
)
#: Where the chat's findings start in a brief (services/file_delivery reads it).
FROM_THIS_CHAT = (
    "(from this chat: the person's questions and the chat's answers, oldest first -- what "
    "the person said is theirs; the chat's answers may leave out or get wrong what a "
    "document says, and where a document's own text is given, the text is right)"
)
#: The chat's own lines for an action -- a document made or changed -- in either language.
_SAID_FOR_AN_ACTION = re.compile(
    r"^(?:Writing it now|Changing |A few questions|Done:|Ready|أكتبه الآن|أعدّل|أغيّر شكل|تمّ:)"
)
_MADE_SAID = re.compile(r"^(?:Writing it now|أكتبه الآن)")
#: A total asked for: "what is the total", «قديش المجموع», «كم الإجمالي» (folded).
_TOTAL_SAID = re.compile(
    r"\b(?:total|sum|add\s+up|altogether)\b|(?<!\w)[وبل]?(?:ال)?(?:مجموع|اجمالي|مجمل|كلي)(?!\w)"
)
#: The answer's source marks: "[2]", "[1, 3]".
_CITED = re.compile(r"\s?\[\d+(?:\s*[,،]\s*\d+)*\]")


def _with_findings(plan: Plan, message: str, history: Sequence[ChatMessage]) -> Plan:
    """A document asked for "from all this" after questions in the chat («اعمل لي تقرير
    ... من هذا كله»): the questions and the chat's answers go with the request, as notes to
    write from -- the figures the chat found, and what the person told it («سجّل عندك:
    ... بزيادة 5%»). Only what came after the last document made in the chat."""
    if plan.intent not in (Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT) or plan.interview:
        return plan
    if plan.files or plan.template_file is not None:
        return plan  # a file says what it is made from
    if FROM_THIS_CHAT in plan.brief or not _FROM_THE_TALK.search(_fold(message)):
        return plan
    recent = list(history[-40:])
    for n in range(len(recent) - 1, -1, -1):
        if recent[n]["role"] == "assistant" and _MADE_SAID.match(recent[n]["content"].strip()):
            recent = recent[n + 1 :]
            break
    pairs = []
    for n, said in enumerate(recent):
        asked = said["content"].strip()
        if said["role"] != "user" or not asked or asked == message.strip():
            continue
        after = recent[n + 1] if n + 1 < len(recent) else None
        reply = after["content"].strip() if after and after["role"] == "assistant" else ""
        if not reply or _SAID_FOR_AN_ACTION.match(reply):
            continue
        if _TOTAL_SAID.search(_fold(asked)):
            # The chat's sums are the model's arithmetic -- 40,350 and 43,605 for rents of
            # 27,400 (2026-11-10): the writer adds the amounts up itself, checked in code.
            # The question stays: its figures are the person's own.
            pairs.append(f"Asked: {asked[:600]}")
            continue
        reply = _CITED.sub("", reply).strip()[:1500]
        pairs.append(f"Asked: {asked[:600]}\nAnswered: {reply}")
    kept: list[str] = []
    for pair in reversed(pairs):
        if sum(len(p) for p in kept) + len(pair) > 6000:
            break
        kept.insert(0, pair)
    if not kept:
        return plan
    added = "\n\nNotes:\n" + FROM_THIS_CHAT + "\n" + "\n\n".join(kept)
    return replace(plan, brief=(plan.brief or message).strip() + added, notes=plan.notes + added)


def _with_conversation(plan: Plan, message: str, history: Sequence[ChatMessage]) -> Plan:
    """A document made after it was talked about in the chat: what the person said about
    it since they first asked for it -- their name, address, degree -- and the draft the
    chat wrote, go with the request, so the document holds them."""
    if not history or "What they told me:" in plan.brief:
        return plan
    if plan.files or plan.template_file is not None or plan.template_id is not None:
        return plan  # a file or a template says what it is made from
    recent = list(history[-40:])
    start = next(
        (n for n, m in enumerate(recent) if m["role"] == "user" and _asks_document(m["content"])),
        None,
    )
    if start is None:
        return plan
    said = [
        m["content"].strip()
        for m in recent[start:]
        if m["role"] == "user"
        and m["content"].strip()
        and m["content"].strip() != message.strip()
        and m["content"].strip() not in plan.brief  # the request itself, already there
        and not _GO_ON.match(m["content"].strip())
    ]
    draft = next(
        (
            m["content"].strip()
            for m in reversed(recent[start:])
            if m["role"] == "assistant"
            and len(m["content"]) >= 300
            and re.search(r"(?im)^\s*(?:\*\*)?(?:dear|sincerely|subject|re:)", m["content"])
        ),
        "",
    )
    if not said and not draft:
        return plan
    notes = ""
    if draft and not said:  # their own words, when there are any: the draft had made up a degree
        draft = re.sub(
            r"(?i)^i couldn't find the answer to that in your documents\.?\s*", "", draft
        )
        notes += (
            "\n\nA draft the chat wrote earlier -- for wording only; its facts may be wrong:\n"
            + draft[:3500]
        )
    if said:
        notes += (
            "\n\nWhat the person said in the chat, oldest first -- their own facts, true over "
            "anything in the draft (their degree, their address -- 'my address' is theirs, "
            "'company address' the company's; a later message replaces an "
            "earlier one, so their address is the last one they gave):\n"
            + "\n".join(f"- {s}" for s in said)
        )
    notes = notes[:7000]
    return replace(plan, brief=(plan.brief or message).strip() + notes, notes=plan.notes + notes)


#: What the model may do only to a document someone named (opening or sending one it
#: picked from the conversation's drift is harmless; changing one is not).
_CHANGES_A_DOCUMENT = frozenset(
    {
        Intent.EDIT_DOCUMENT,
        Intent.DELETE_DOCUMENT,
        Intent.RENAME_DOCUMENT,
        Intent.REWRITE_DOCUMENT,
        Intent.SET_CATEGORY,
    }
)


def _named_in(title: str, body: str, history: Sequence[ChatMessage]) -> bool:
    """Whether a document's name was said -- in the message or the last few turns."""
    said = " ".join([body, *(m["content"] for m in history[-6:])]).casefold()
    words = [
        w
        for w in re.findall(r"[^\W_]+", Path(title).stem.casefold())
        if len(w) > 2 and w not in _TITLE_FILLER
    ]
    return any(re.search(rf"(?<!\w){re.escape(w)}", said) for w in words) if words else True


#: "ask me some questions first", «اسألني», "interview me": questions before it is made.
_INTERVIEW = re.compile(
    r"\b(?:and\s+)?(?:ask|asking)\s+me\s+(?:about\s+)?(?:some\s+|a\s+few\s+|few\s+|any\s+)?"
    r"(?:questions?|things|details)\b[^.?!]*"
    r"|\binterview\s+me\b[^.?!]*"
    r"|(?<!\w)(?:و)?(?:اسألني|اسالني|اسئلني|إسألني)(?!\w)[^.?!؟]*",
    re.IGNORECASE,
)
#: What the chat says when it asks those questions (read back: the answers that come).
_INTERVIEW_ASKED = re.compile(r"A few questions before I (?:write|make)|بعض الأسئلة قبل أن")
#: The answers, as the question box sends them.
_ANSWERS_SENT = re.compile(r"^\s*(?:my answers|answers|إجاباتي|اجاباتي)\s*:\s*", re.IGNORECASE)
#: "In <document>: <change>": which document a change is for, as the choice sends it.
_IN_DOCUMENT = re.compile(
    r"^in\s+(?P<title>[^:\n]{2,120}):\s*(?P<rest>.+)$", re.IGNORECASE | re.DOTALL
)
#: "make the plan section ...": a part of the document, not a document.
_A_PART = re.compile(r"^\s*(?:sections?|parts?|paragraphs?|tables?|headings?|pages?|chapters?)\b")
_TITLE_FILLER = frozenset(
    {"the", "and", "for", "with", "document", "template", "draft", "styled", "new"}
)


#: Words that ask for something to be made, anywhere in a message (folded).
_MAKE_WORD = re.compile(
    r"\b(?:make|write|create|draft|prepare|generate|produce|build|design|compose|type\s+up"
    r"|put\s+together|turn|convert|redo|rewrite)\b"
    r"|\b(?:want|need|like)\s+(?:a|an|one|some|another)\s"
    r"|(?<!\w)(?:[ات]عمل|[ات]كتب|(?:ت)?جهز|(?:ت)?حضر|[ات]نشي|انشاء|(?:ت)?صمم|سوي|[ات]صنع"
    r"|(?:ت)?ولد|(?:ت)?حول|صيغ)(?:\s*لي)?(?!\w)"
    r"|(?<!\w)(?:عمل|سو)\s*لي(?!\w)"
)
#: "it", "them" after "I want": a detail of what is already being talked about.
_WANTS_IT = re.compile(r"(?:ياه|اياه|ياها|اياها|it|them|that|this)(?!\w)")


#: Words that may ask for something other than an answer, whatever the rules read:
#: an undo, questions first, a change, a file.
_MORE_THAN_ASKING = re.compile(
    r"\b(?:undo|revert|ask\s+me|questions?\s+first|change|edit|add|remove|delete|replace|"
    r"send|export|save|download|translate|summari[sz]e|file|document|template|report|"
    r"letter|table|list)\b"
    r"|(?<!\w)(?:تراجع|ارجع|رجع|[اتي]سال(?:ني|نا)|غير|عدل|بدل|ضيف|اضف|احذف|شيل|امسح|ابعت|ارسل|"
    r"صدر|نزل|احفظ|ترجم|لخص|ملف|مستند|وثيقه|قالب|نموذج|تقرير|رساله|كتاب|جدول|لائحه|قائمه)"
)


def _plain_question(
    plan: Plan, message: str, attached: Sequence[tuple[str, Path]], current: str | None
) -> bool:
    """Whether a message is a question and nothing more: read as one by the rules, said
    as one (a question word first, or a question mark), with no document open, no file
    sent with it, and no word that could ask for something to be made, changed or sent."""
    if plan.intent is not Intent.ASK or current or attached:
        return False
    read = _Read.of(_respelled(message))
    body = read.body
    if not (read.question_mark or _QUESTION.match(body)):
        return False
    folded = read.text.folded
    return not (
        _MAKE_WORD.search(folded)
        or _MORE_THAN_ASKING.search(folded)
        or _A_FORMAT.search(body)
        or _TRANSFORMS.search(body)
        or _REDOING.search(body)
        or _asks_to_make(read)
    )


def _asks_to_make(read: _Read) -> bool:
    """The message asks for something to be made: a verb of making anywhere, a document
    asked for ("a cover letter for the bank"), or "I want / I need" a thing -- not "I
    want it formal", not "the report is for the manager"."""
    if _MAKE_WORD.search(read.text.folded) or _asks_new_document(read):
        return True
    return read.wants and bool(read.body) and _WANTS_IT.match(read.body) is None


def _asks_new_document(read: _Read) -> bool:
    """ "make me a CV under my name ...", "write a cover letter for ...", "create a new
    letter to the bank", «اعمل لي سيرة ذاتية»: a new document, whatever is open -- not
    "make a page break ...", "write a paragraph about ...", "make a summary of it"."""
    body = _LEADING_FILLER.sub("", read.body)
    if not body or read.question_mark or _QUESTION.match(body):
        return False
    found = _NEW_ONE.match(body)
    if found is None and _MAKES_NEW.match(body):
        # «اعمل لي سيرة ذاتية», "design me a ...": new -- but «اكتب فقرة عن ...» (write a
        # paragraph) is a part of the open one.
        word = re.match(
            r"^\S+(?:\s+(?:لي|لنا|me|us))?\s+(?:(?:a|an|another|new|some)\s+)?(\S+)", body
        )
        return not (word and _A_PART_SAID.match(word.group(1)))
    if found is None:
        return _names_new_document(read)
    if re.search(r"\b(?:document|file|doc|one)\s*$", found.group(0)):
        return True  # "a new document", "another one"
    rest = body[found.end() :][:80]
    noun = _DOCUMENT_NOUN.search(rest)
    if noun is None or _A_PART.match(rest[noun.end() :]):
        return False
    if re.search(r"\b(?:of|from|in|into)\s+(?:it|this|that)\b", rest[: noun.end() + 12]):
        return False  # "make a summary of it ..."
    return len(rest[: noun.start()].split()) <= 4


#: "now make a letter ...", "ok write ...": words before the request.
_LEADING_FILLER = re.compile(
    r"^(?:(?:now|ok|okay|so|then|and|also|alright|great|thanks|thank you|next|cool|perfect)"
    r"[\s,.!]+)+",
    re.IGNORECASE,
)
#: «فقرة», «قسم», "section": a part of a document, said after a verb that makes things.
_A_PART_SAID = re.compile(
    r"(?:ال)?(?:فقر[ةه]|قسم|جدول|عنوان|سطر|جمل[ةه]|فاصل|صفح[ةه]|خط|نص|مقدم[ةه]|خاتم[ةه]|بند)(?!\w)"
    r"|(?:sections?|paragraphs?|tables?|headings?|lines?|page|bullets?)\b"
)
#: Kinds of document a person makes and names by kind ("my cv", "the proposal") -- not
#: "summary", "profile", "plan", which are as often a section of one.
_A_DOCUMENT_KIND = re.compile(
    r"\b(?:the|my|our|a|an|this|that)\s+(?:\w+\s+){0,2}?(?P<kind>cv|resume|résumé|curriculum vitae"
    r"|cover letter|letter|proposal|report|invoice|contract|agreement|certificate|memo"
    r"|minutes|brochure|article|essay|newsletter|flyer|presentation|deck)s?\b"
    r"(?!\s+(?:section|part|paragraph|heading|table|title))"
    r"|(?<!\w)(?:ال)?(?P<ar>سير[ةه] ذاتي[ةه]|سيرتي|مقترح|تقرير|رسال[ةه]|خطاب|فاتور[ةه]|عقد|شهاد[ةه]"
    r"|مذكر[ةه]|محضر|مقال)(?!\w)",
    re.IGNORECASE,
)


def _kinds_said(body: str) -> set[str]:
    """The kinds of document a message names as documents ("my cv", "the letter")."""
    found = set()
    for m in _A_DOCUMENT_KIND.finditer(body):
        kind = (m.group("kind") or m.group("ar") or "").casefold()
        kind = {"resume": "cv", "résumé": "cv", "curriculum vitae": "cv"}.get(kind, kind)
        found.add(kind.rstrip("s") if kind != "cv" else kind)
    return found - {""}


def _title_words(title: str) -> set[str]:
    words = {w.rstrip("s") for w in re.findall(r"\w+", title.casefold())}
    if words & {"resume", "cv", "curriculum"}:
        words |= {"cv", "resume"}
    if "cover" in words and "letter" in words:
        words.add("cover letter")
    return words


def _documents_named(
    body: str, documents: Sequence[tuple[str, Path]], current: str
) -> list[tuple[str, Path]]:
    """The documents a message names: by their title's own words ("the C++ proposal"),
    or by a kind of document only they are ("my cv", with one CV made)."""
    words = set(re.findall(r"\w+", body))
    kinds = _kinds_said(body) - _title_words(Path(current).stem)
    by_title, by_kind = [], []
    for title, path in documents:
        significant = {
            w for w in re.findall(r"\w+", title.casefold()) if len(w) > 2 and w not in _TITLE_FILLER
        }
        if significant and significant <= words:
            by_title.append((title, path))
        elif kinds and kinds & _title_words(title):
            by_kind.append((title, path))
    return by_title or by_kind


def _which_one(
    typed: str, documents: Sequence[tuple[str, Path]], current: str, *, offer_new: bool = False
) -> Plan:
    """Asked, with a choice for each: which document the change is for."""
    open_title = Path(current).stem
    choices = [(f"Change {open_title}", f"In {open_title}: {typed.strip()}")]
    choices += [
        (f"Change {t}", f"In {t}: {typed.strip()}") for t, _ in documents if t != open_title
    ]
    if offer_new:
        choices.append(("Make a new document", f"make me a new document: {typed.strip()}"))
    question = (
        f"Should I change {open_title}, or make a new document?"
        if offer_new
        else "Which document is this for?"
    )
    return Plan(Intent.CLARIFY, typed, question=question, choices=tuple(choices[:4]))


#: A new document, not a change to the open one: "make me a CV", "write a new letter".
_NEW_ONE = re.compile(
    r"^(?:make|write|create|draft|prepare|generate|produce|give)\s+(?:me\s+|us\s+)?"
    r"(?:a|an|another|new|some)\b(?!\s+(?:bit|little|lot)\b)"
    r"|\b(?:new|another|separate|different)\s+(?:document|file|doc|one|version\s+from\s+scratch)\b"
)
#: Words that are about a document's parts and look: a change, when said to the open one.
_DOCUMENT_PART = re.compile(
    r"\b(?:it|this|that|title|heading|headings|header|footer|section|sections|paragraph"
    r"|paragraphs|line|lines|sentence|word|words|page|pages|font|fonts|colou?r|colou?rs"
    r"|theme|table|tables|list|bullets?|logo|signature|name|date|margin|margins|spacing"
    r"|text|tone|language|intro|introduction|conclusion|ending|greeting|summary|slide"
    r"|slides|chart|charts|document|file|letter|cv|report|bold|blue|red|green|black"
    r"|bigger|smaller|shorter|longer|formal|arabic|english|french)\b"
    r"|(?<!\w)(?:ال)?(?:عنوان|فقره|سطر|خط|لون|صفحه|جدول|اسم|تاريخ|نص|لغه)\u0627?(?!\w)"
    # «ضيف قسم عن التحديات», «حط فاصل صفحات بعد المقدمة» (the night run, 2026-11-09:
    # each made a new document instead of changing the one open).
    r"|(?<!\w)[وب]?(?:ال)?(?:قسم|اقسام|فاصل|صفحات|عناوين|مقدمه|خاتمه|ملخص|فقرات|جداول"
    r"|رسم|رسمه|رسوم|خطوط|هامش|هوامش|نقاط|نقطه|بند|بنود|توقيع|ترويسه|تذييل|سطور"
    r"|كلمه|كلمات|توصيات|استنتاج|خلاصه)\u0627?(?!\w)"
)
#: The file asked for in another format: "as a pdf", "make it a powerpoint".
_FORMAT_CHANGE = re.compile(
    r"\b(?:as|to|into|in)\s+(?:an?\s+)?(?:pdf|word|docx|markdown|md|txt|html|power\s?point"
    r"|pptx|excel|xlsx)\b|\bmake\s+it\s+(?:an?\s+)?(?:pdf|word|power\s?point|presentation)\b"
)
#: "change Ali to Sara", "replace the date with 4 April": a swap in the open document.
_SWAP = re.compile(r"\b(?:to|with|into|instead\s+of|by)\b|(?<!\w)(?:الي|ب|بدل)(?!\w)")
#: "... at the end", "... at the top": a place in the open document.
_PLACE_IN_IT = re.compile(
    r"\b(?:at|to|on)\s+(?:the\s+)?(?:end|start|top|bottom|beginning|first\s+page|last\s+page)\b"
)


# --- styled or plain, asked before a document is made ------------------------------------

#: What is made by the model, and so asked about its look first.
_MADE = frozenset(
    {Intent.MAKE_DOCUMENT, Intent.WRITE_DOCUMENT, Intent.DESIGN_TEMPLATE, Intent.EXTRACT_TEMPLATE}
)
#: The chat's question (ChatActions.STYLE_QUESTION), read back in the conversation.
_STYLE_ASKED = re.compile(r"should\s+i\s+style\s+it\b|(?<!\w)انسقه\s+ام\s+اتركه")
_PLAIN = re.compile(
    r"\b(?:plain|unstyled|un-styled|no\s+(?:styl\w*|design|colou?rs?|formatting|theme)"
    r"|without\s+(?:any\s+)?(?:styl\w*|design|colou?rs?|formatting)|simple|basic|bare|raw"
    r"|keep\s+it\s+(?:plain|simple|basic|clean)|just\s+(?:the\s+)?(?:text|words)"
    # "unstyle it", "remove the styling", "strip its formatting": back to plain.
    r"|un-?style|remove\s+(?:the\s+|all\s+(?:the\s+)?|its\s+)?(?:styl\w*|design|formatting"
    r"|colou?rs?)|strip\s+(?:the\s+|its\s+)?(?:styl\w*|formatting|design))\b"
    r"|(?<!\w)(?:بدون|بلا|من\s+غير)\s+(?:تنسيق|تصميم|الوان)|(?<!\w)(?:عادي|بسيط)(?!\w)"
)
_STYLED = re.compile(
    r"\b(?:styled|style\s+it|design\s+it|designed|with\s+(?:a\s+)?(?:design|style|colou?rs?|"
    r"theme)|nicely|beautiful|pretty|colou?rful|fancy|professional\s+(?:look|design)"
    r"|modern\s+(?:look|design|style))\b"
    r"|(?<!\w)(?:منسق|مع\s+تنسيق|بتصميم|ملون)(?!\w)"
)
#: "yes", "sure", "go ahead", "style it" alone: styled.
_YES_STYLED = re.compile(
    r"(?:yes|yeah|yep|sure|ok(?:ay)?|go\s+ahead|do\s+it|style|styled|nice|ايه|نعم|اكيد)"
    r"(?:\s+please)?"
)
#: A look described: what goes with the request when the answer is styled.
_LOOK_WORDS = re.compile(
    r"\b(?:blue|green|red|orange|purple|pink|grey|gray|black|navy|teal|gold|beige|dark|light"
    r"|colou?rs?|theme|font|fonts|modern|classic|elegant|minimal|bold|formal|corporate|warm"
    r"|cool|bright|soft|clean|serif|sans)\b"
    r"|(?<!\w)(?:ازرق|اخضر|احمر|اسود|رمادي|كحلي|الوان|لون|خط|عصري|كلاسيكي|انيق)(?!\w)"
)
#: The most words of an answer that is only a look described ("blue and modern").
_LOOK_WORDS_MOST = 12


def style_said(body: str) -> DocumentStyle | None:
    """The look a request or an answer names: "plain", "in my house style", "styled";
    None when it names none."""
    if _HOUSE_STYLE.search(body):
        return "house"
    if _PLAIN.search(body):
        return "plain"
    if _STYLED.search(body):
        return "styled"
    return None


#: The house style named, plural too ("my house styles").
_HOUSE_STYLES = re.compile(r"\bhouse\s*-?\s*styles?\b|\b(?:my|our)\s+(?:own\s+)?styles?\b")


def into_house_style(body: str) -> bool:
    """Whether a message asks for a document in the house style: "convert it into my
    house styles", "use our house style on this" -- not "change my house style to
    Calibri", which changes the style itself."""
    return (
        _INTO_HOUSE_STYLE.match(body) is not None
        and (_HOUSE_STYLES.search(body) is not None or _HOUSE_STYLE.search(body) is not None)
        and _SETS_HOUSE_STYLE.match(body) is None
    )


#: Words for a document's look and format, between a verb and the kind of document.
_LOOK_AND_FORMAT = frozenset(
    [
        "plain",
        "unstyled",
        "styled",
        "simple",
        "basic",
        "designed",
        "nice",
        "new",
        "word",
        "ms",
        "microsoft",
        "pdf",
        "markdown",
        "md",
        "txt",
        "text",
        "html",
        "powerpoint",
        "pptx",
        "docx",
    ]
)


def _what_changed(message: str) -> bool:
    """ "what did you change?", «شو غيّرت؟» -- the reader's own words for it."""
    from offline_analyzer.services.reader import _CHANGES

    return _CHANGES.search(message) is not None and len(message.split()) <= 8
