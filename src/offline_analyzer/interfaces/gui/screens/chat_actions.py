"""What the chat does when it is asked to do something (the 2026-11 redesign).

The assistant (services/assistant.py) reads a message and says what it asks for. A
question goes to ChatService as before; anything else becomes an action card here:
what will happen, one main button, Cancel. Confirmed, it runs -- under Tasks running,
with its progress in the card -- and ends with what happened, and Undo where it can
be undone. Nothing that changes files or the library happens without that click
(the human-in-the-loop pattern: docs/design/ui-review/refactor.html).

The cards call the same services the screens do -- OrganizeService, ExportService,
the templates -- or ask the window to (`requested`): an import, opening a document,
a template to write. So the chat, the menus and the screens all do one thing one way.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from offline_analyzer.core.models import (
    AnswerTable,
    ExportFormat,
    ExportOptions,
    ExportScope,
    FileOutcome,
    IngestReport,
    IngestStatus,
    OrganizePlan,
    OrganizeStrategy,
    RewriteLevel,
    SearchMode,
)
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.file_panel import FileChip
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.selection import DocumentSelection
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import Button, Label, ProgressCard, Variant
from offline_analyzer.interfaces.gui.widgets.flow import FlowLayout
from offline_analyzer.interfaces.gui.widgets.icons import Icon, IconLabel
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, Skeleton
from offline_analyzer.interfaces.gui.workers import WorkContext, Worker
from offline_analyzer.services import replies
from offline_analyzer.services.assistant import (
    AnswerFormat,
    DocumentStyle,
    Intent,
    Plan,
    make_format_of,
    says_change,
)
from offline_analyzer.services.document_editor import Edited
from offline_analyzer.services.file_delivery import (
    FileFormat,
    MadeFile,
    MadeFormat,
    Rewritten,
)
from offline_analyzer.services.house_style import HouseStyles
from offline_analyzer.services.interview import (
    Asking,
    choosing,
    details_asked,
    free_answer,
    is_arabic,
)

#: How many of an organize plan's rows a card shows before "and N more".
PLAN_ROWS = 4

_FORMATS = {"csv": "CSV", "jsonl": "JSONL", "txt": "Text", "sqlite": "Library copy"}


#: What each format is called in the chat's words.
FORMAT_NAMES: dict[str, str] = {
    "pdf": "a PDF",
    "docx": "a Word file",
    "md": "a Markdown file",
    "txt": "a text file",
    "html": "a web page",
    "xlsx": "an Excel file",
    "csv": "a CSV file",
    "pptx": "a PowerPoint deck",
}
#: A choice button's words before they are cut short (the whole name is its tooltip).
_CHOICE_CHARS = 36
#: Changes listed on a change's card; the rest are counted.
_CHANGES_SHOWN = 8
#: The settings the chat can change, and what each is called.
_SETTING_NAMES: dict[tuple[str, str], str] = {
    ("theme", "dark"): "the dark theme",
    ("theme", "light"): "the light theme",
    ("language", "en"): "English",
    ("language", "ar"): "Arabic",
}


def _sending(name: str, file_format: str | None) -> str:
    """Whole sentences, so the Arabic catalog has each."""
    return f"Send {name} as {FORMAT_NAMES[file_format]}" if file_format else f"Send {name}"


def _here_is(name: str, file_format: str | None) -> str:
    if file_format:
        return f"Here is {name} as {FORMAT_NAMES[file_format]}."
    return f"Here is {name}."


def _import_title(files: int) -> str:
    """A whole sentence for one and for many, so the Arabic catalog has each."""
    return "Import 1 file" if files == 1 else f"Import {files} files"


#: Width of one page's picture on a card, in pixels.
PAGE_WIDTH = METRIC.page_thumb
#: Most documents read together from one request.
RELATE_LIMIT = 12


class _PagePicture(QLabel):
    """One page of a document, pictured on a card; a click opens the document. A label,
    not a button: the theme sizes buttons for words, and a page is taller than a word."""

    def __init__(self, picture: QPixmap, on_click: Callable[[], object]) -> None:
        super().__init__()
        self._on_click = on_click
        self.setPixmap(picture)
        self.setFixedSize(picture.size())
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Open the document")
        self.setProperty("pagePicture", True)  # a hairline round it (theme/stylesheet.py)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_click()
        super().mousePressEvent(event)


class ActionCard(QFrame):
    """A card in the conversation: an icon, what will happen, and what to do about it.

    Its footer is a row of buttons until one is pressed, then a progress line, then
    what happened: the card shows every stage of the action in one place. While its
    work runs, the body shows a skeleton of what is coming (a document's pages, lines)."""

    def __init__(self, icon: Icon, title: str, subtitle: str = "") -> None:
        super().__init__()
        self.setProperty("actionCard", True)
        self.setAccessibleName(t(title))
        column = QVBoxLayout(self)
        column.setContentsMargins(SPACE.md, SPACE.md, SPACE.md, SPACE.md)
        column.setSpacing(SPACE.xs)
        head = QHBoxLayout()
        head.setSpacing(SPACE.sm)
        box = QFrame()
        box.setProperty("actionIcon", True)
        box.setFixedSize(METRIC.menu_icon + SPACE.xxs, METRIC.menu_icon + SPACE.xxs)
        inner = QHBoxLayout(box)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(IconLabel(icon, COLOR.accent, ICON.banner), 0, Qt.AlignmentFlag.AlignCenter)
        head.addWidget(box, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = Label(title, TYPE.strong, wrap=True)
        words.addWidget(self.title)
        self.subtitle = Label(subtitle, TYPE.small, tone="muted", wrap=True)
        self.subtitle.setVisible(bool(subtitle))
        words.addWidget(self.subtitle)
        head.addLayout(words, 1)
        column.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(METRIC.menu_icon + SPACE.md, 0, 0, 0)
        self.body.setSpacing(SPACE.xxs)
        column.addLayout(self.body)
        self.footer = QHBoxLayout()
        self.footer.setContentsMargins(METRIC.menu_icon + SPACE.md, SPACE.xs, 0, 0)
        self.footer.setSpacing(SPACE.xs)
        column.addLayout(self.footer)
        self.buttons: dict[str, QPushButton] = {}
        #: The progress line while the card's work runs.
        self.progress: ProgressCard | None = None
        #: The shape of the result while it is made; gone when the card moves on.
        self.skeleton: Skeleton | None = None

    def line(self, text: str, *, muted: bool = True) -> Label:
        label = Label(text, TYPE.body, tone="secondary" if muted else None, wrap=True)
        self.body.addWidget(label)
        return label

    def pages(self, pictures: Sequence[Path], on_click: Callable[[], object]) -> None:
        """Pictures of a document's first pages, side by side; a click opens it."""
        row = QHBoxLayout()
        row.setSpacing(SPACE.sm)
        for number, picture in enumerate(pictures, 1):
            image = QPixmap(str(picture))
            if image.isNull():
                continue
            scaled = image.scaledToWidth(PAGE_WIDTH, Qt.TransformationMode.SmoothTransformation)
            page = _PagePicture(scaled, on_click)
            page.setAccessibleName(f"Page {number} of the document")
            row.addWidget(page, 0, Qt.AlignmentFlag.AlignTop)
        row.addStretch(1)
        self.body.addLayout(row)
        self.page_count = row.count() - 1

    def choices(
        self, options: Sequence[str], current: str, on_pick: Callable[[str], None]
    ) -> Callable[[str], None]:
        """A row of one-of-several buttons (Copy / Move, CSV / JSONL …), wrapping onto
        more lines when they do not fit, each as wide as its words. Returns what picks
        one from code, as a click would."""
        holder = QWidget()
        row = FlowLayout(holder, spacing=SPACE.xxs)
        buttons: dict[str, QPushButton] = {}
        for option in options:
            shown = option if len(option) <= _CHOICE_CHARS else option[: _CHOICE_CHARS - 1] + "…"
            button = QPushButton(shown)
            button.setToolTip(option if shown != option else "")
            button.setAccessibleName(option)
            button.setProperty("choice", True)
            button.setCheckable(True)
            button.setChecked(option == current)
            buttons[option] = button
            row.addWidget(button)

            def picked(_: bool = False, chosen: str = option) -> None:
                for name, other in buttons.items():
                    other.setChecked(name == chosen)
                on_pick(chosen)

            button.clicked.connect(picked)
        self.body.addWidget(holder)

        def select(option: str) -> None:
            button = buttons.get(option)
            if button is not None and not button.isChecked():
                button.click()

        return select

    def requests(self, options: Sequence[tuple[str, str]], on_pick: Callable[[str], None]) -> None:
        """Buttons that each say something to the chat: (shown, what is sent)."""
        holder = QWidget()
        row = FlowLayout(holder, spacing=SPACE.xxs)
        for shown, said in options:
            button = QPushButton(shown)
            button.setProperty("choice", True)
            button.setToolTip(said if said != shown else "")
            button.clicked.connect(lambda _=False, text=said: on_pick(text))
            row.addWidget(button)
        self.body.addWidget(holder)

    def kinds(
        self, options: Sequence[tuple[str, str]], current: str, on_pick: Callable[[str], None]
    ) -> QComboBox:
        """A list to choose the kind of document from: (value, shown) pairs."""
        row = QHBoxLayout()
        row.setSpacing(SPACE.xs)
        row.addWidget(Label("Type", TYPE.small, tone="muted"))
        box = QComboBox()
        box.setAccessibleName("Type of document")
        for value, shown in options:
            box.addItem(shown, value)
        box.setCurrentIndex(max(box.findData(current), 0))
        box.currentIndexChanged.connect(lambda _i: on_pick(str(box.currentData())))
        row.addWidget(box)
        row.addStretch(1)
        self.body.addLayout(row)
        return box

    def sketch(self, shape: Shape, count: int) -> None:
        """A skeleton of what the card will show, under what it says now."""
        self._drop_skeleton()
        self.skeleton = Skeleton(shape, count)
        self.body.addWidget(self.skeleton)

    def offer(self, *buttons: tuple[str, Callable[..., object], Variant]) -> None:
        """The footer's buttons; the first is the main one."""
        self._drop_skeleton()
        self._clear_footer()
        for text, run, variant in buttons:
            button = Button(text, variant, compact=True)
            button.clicked.connect(run)
            self.buttons[text] = button
            self.footer.addWidget(button)
        self.footer.addStretch(1)

    def working(
        self,
        what: str,
        *buttons: tuple[str, Callable[[], object]],
        skeleton: tuple[Shape, int] | None = (Shape.LINES, 2),
    ) -> ProgressCard:
        """The footer becomes a progress line, with `buttons` beside it, and the body
        a `skeleton` of the result to come (None for none)."""
        if skeleton is not None:
            self.sketch(*skeleton)
        self._clear_footer()
        progress = ProgressCard(what, cancellable=False)
        progress.reset(what, value=None, cancellable=False)
        self.footer.addWidget(progress, 1)
        for label, run in buttons:
            button = Button(label, Variant.SECONDARY, compact=True)
            button.clicked.connect(run)
            self.buttons[label] = button
            self.footer.addWidget(button)
        self.progress = progress
        return progress

    def done(self, text: str, *buttons: tuple[str, Callable[[], object]], ok: bool = True) -> None:
        """What happened, and what can follow (Undo, Show folder, Open Documents)."""
        self._drop_skeleton()
        self._clear_footer()
        state = Label(text, TYPE.small_strong, wrap=True)
        state.setProperty("actionState", "done" if ok else "off")
        self.footer.addWidget(state, 1)
        for label, run in buttons:
            button = Button(label, Variant.GHOST, compact=True)
            button.clicked.connect(run)
            self.buttons[label] = button
            self.footer.addWidget(button)

    def _drop_skeleton(self) -> None:
        if self.skeleton is not None:
            self.skeleton.hide()
            self.skeleton.deleteLater()
            self.skeleton = None

    def _clear_footer(self) -> None:
        self.buttons.clear()
        while self.footer.count():
            item = self.footer.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()


class ChatActions(QObject):
    """Turns the assistant's plans into cards, and runs what they confirm."""

    #: Something the window does: (what, its detail). What is one of: "import"
    #: ((folder or None, files)), "search" (query), "open_document" (document id),
    #: "screen" (screen name), "setting" ((setting, value)), "restyle" (files),
    #: "command" (a menu command's name), "palette" (a command's label),
    #: "library_edited" ((ids, removed)).
    requested = Signal(str, object)
    #: A Worker started: listed under Tasks running.
    work_started = Signal(object)
    #: Something a card made -- a document, a report (an Artifact) -- for the chat to
    #: keep among its artifacts.
    made = Signal(object, object)
    #: A file a card made, to show beside the chat (FilePanel): at once, and from its
    #: chip when it is clicked.
    show_file = Signal(object)
    #: A request picked from the chat's question ("Send it to me"), sent as typed.
    say = Signal(str)
    #: Every file being made or changed is done: a change held meanwhile can go.
    files_ready = Signal()
    #: What a card's work says after the reply was given (the model's question about a
    #: change): said in the chat, and saved with it.
    said = Signal(str)
    #: Questions for the box over the chat's field (services/interview.Asking): asked
    #: before a document is made, or when it is not clear what is meant.
    ask_user = Signal(object)
    #: A template picked, shown beside the chat -- not a document the chat's next
    #: change is to.
    show_preview = Signal(object)

    def __init__(
        self, services: AppServices, parent: QWidget, selection: DocumentSelection | None = None
    ) -> None:
        super().__init__(parent)
        self._services = services
        self._parent = parent
        self._import_card: ActionCard | None = None
        #: The documents picked in Documents and Search, and Search's latest results:
        #: what "export the selected documents" and "... the search results" mean.
        self._selection = selection
        self._results: tuple[str, list[str]] = ("", [])
        #: The chat's last answer and its question, for "save it as markdown"
        #: (ChatScreen sets it).
        self.last_answer: Callable[[], tuple[str, str] | None] = lambda: None
        #: The document open in the chat -- the last made or opened -- which a change
        #: like "make the title blue" is to (ChatScreen sets it).
        self.current_file: Callable[[], Path | None] = lambda: None
        #: Files being made or changed now (see _run's file_job).
        self.file_jobs = 0
        #: The look of the last document made ("plain" until one is asked for): the next
        #: one is made in it without asking.
        self.last_style: DocumentStyle = "plain"
        #: A template picked in the sidebar and the request it was asked with: its
        #: questions answered, the document is written in it.
        self._template_pick: tuple[Path | str, str, str] | None = None

    def use_search_results(self, query: str, document_ids: list[str]) -> None:
        """Search's results, as they stand (SearchScreen.results_changed)."""
        self._results = (query, list(dict.fromkeys(document_ids)))

    # --- building -------------------------------------------------------------------

    def card_for(self, plan: Plan) -> tuple[str, QWidget | None]:
        """What the assistant says for `plan`, and its card (None: words are enough).
        The words are what a reopened chat shows in its place."""
        if plan.intent is Intent.USE_TEMPLATE:
            return self._use_template(plan)
        if plan.intent in MADE_BY_THE_MODEL:
            # The old template logic gone (Ali, 2026-11-05): a CV, a proposal, "a
            # template for meeting minutes" -- the model writes it, with its skills.
            plan = Plan(
                Intent.MAKE_DOCUMENT,
                plan.said,
                brief=plan.said.strip() + plan.notes,
                make_format=make_format_of(plan.said),
                style=plan.style,
            )
        if plan.intent is Intent.LIST_TEMPLATES:
            return self._what_i_write()
        if plan.intent is Intent.CHANGE_ARTIFACT:
            return self._change_artifact(plan)
        build = {
            Intent.IMPORT: self._import,
            Intent.ORGANIZE: self._organize,
            Intent.UNDO_ORGANIZE: self._undo,
            Intent.EXPORT: self._export,
            Intent.RESTYLE: self._restyle,
            Intent.SETTING: self._setting,
            Intent.OPEN_DOCUMENT: self._open_document,
            Intent.SEARCH: self._search,
            Intent.OPEN_SCREEN: self._open_screen,
            Intent.SEND_FILE: self._send_file,
            Intent.REWRITE_DOCUMENT: self._rewrite,
            Intent.MAKE_DOCUMENT: self._make_document,
            Intent.CORRELATE: self._correlate,
            Intent.DELETE_DOCUMENT: self._delete,
            Intent.EDIT_DOCUMENT: self._edit,
            Intent.RENAME_DOCUMENT: self._rename,
            Intent.CLARIFY: self._clarify,
            Intent.SET_CATEGORY: self._set_category,
            Intent.RUN_COMMAND: self._run_command,
        }.get(plan.intent)
        if build is None:
            return "", None
        return build(plan)

    # --- import -----------------------------------------------------------------------

    def _import(self, plan: Plan) -> tuple[str, QWidget | None]:
        if plan.files:
            names = ", ".join(p.name for p in plan.files[:3])
            more = f" and {len(plan.files) - 3} more" if len(plan.files) > 3 else ""
            card = ActionCard(
                Icon.IMPORT,
                _import_title(len(plan.files)),
                names + more,
            )
            what: tuple[Path | None, tuple[Path, ...]] = (None, tuple(plan.files))
        elif plan.folder is not None:
            card = ActionCard(
                Icon.IMPORT, f"Import everything in {plan.folder.name}", str(plan.folder)
            )
            what = (plan.folder, ())
        else:
            card = ActionCard(Icon.IMPORT, "Import files", "Choose a folder or a few files")
            card.line("PDF, Word, slides, images and scans are read; scans with OCR.")
            card.line("Your files stay where they are.")
            card.offer(
                ("Choose a folder…", lambda: self._pick_folder(card), Variant.PRIMARY),
                ("Choose files…", lambda: self._pick_files(card), Variant.SECONDARY),
                ("Cancel", lambda: self._cancelled(card), Variant.GHOST),
            )
            return "Which files should I import? Choose a folder or a few files.", card
        card.line("Each document is read, summarized and made searchable.")
        card.line("Your files stay where they are. You can keep working meanwhile.")
        card.offer(
            ("Import", lambda: self._start_import(card, what), Variant.PRIMARY),
            ("Choose another folder…", lambda: self._pick_folder(card), Variant.SECONDARY),
            ("Cancel", lambda: self._cancelled(card), Variant.GHOST),
        )
        return f"{card.title.text()}?", card

    def _pick_folder(self, card: ActionCard) -> None:
        folder = self._services.choose_folder(self._parent)
        if folder is not None:
            card.title.setText(f"Import everything in {folder.name}")
            card.subtitle.setText(str(folder))
            card.subtitle.show()
            self._start_import(card, (folder, ()))

    def _pick_files(self, card: ActionCard) -> None:
        files = list(self._services.choose_files(self._parent) or [])
        if files:
            card.title.setText(_import_title(len(files)))
            self._start_import(card, (None, tuple(files)))

    def _start_import(self, card: ActionCard, what: tuple[Path | None, tuple[Path, ...]]) -> None:
        self._import_card = card
        card.working("Importing… you can follow it under Tasks running")
        self.requested.emit("import", what)

    def import_finished(self, report: IngestReport) -> None:
        """The import the chat started has ended: its card says how it went, and
        offers what is left to do -- a password for a protected file, another try
        for one that could not be read -- there in the card."""
        card, self._import_card = self._import_card, None
        if card is not None:
            self._import_said(card, len(report.processed), report.needs_password, report.failed)

    def _import_said(
        self,
        card: ActionCard,
        imported: int,
        locked: Sequence[FileOutcome],
        failed: Sequence[FileOutcome],
    ) -> None:
        said = "Imported 1 document" if imported == 1 else f"Imported {imported} documents"
        if locked:
            said += f"; {len(locked)} need a password"
        if failed:
            said += f"; {len(failed)} could not be read"
        follow: list[tuple[str, Callable[[], object]]] = []
        if locked:
            follow.append(
                ("Enter password…", lambda: self._ask_password(card, imported, locked, failed))
            )
        if failed:
            follow.append(("Try again", lambda: self._try_again(card, imported, locked, failed)))
        follow.append(("Open Documents", lambda: self.requested.emit("screen", "documents")))
        card.done(said + ".", *follow, ok=not (locked or failed))

    def _ask_password(
        self,
        card: ActionCard,
        imported: int,
        locked: Sequence[FileOutcome],
        failed: Sequence[FileOutcome],
    ) -> None:
        """The first protected file's password, asked in the card: Open it imports
        it, Skip leaves it for the next import, as on the Import screen."""
        first, rest = locked[0], list(locked[1:])
        card.offer(
            ("Open it", lambda: unlock(), Variant.PRIMARY),
            ("Skip", lambda: self._import_said(card, imported, rest, failed), Variant.GHOST),
        )
        asked = Label(f"Password for {first.path.name}", TYPE.small, tone="secondary")
        field = QLineEdit()
        field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setAccessibleName(f"Password for {first.path.name}")
        card.footer.insertWidget(0, asked)
        card.footer.insertWidget(1, field, 1)
        field.returnPressed.connect(lambda: unlock())
        field.setFocus()

        def unlock() -> None:
            password = field.text()
            if not password:
                return
            importer = self._services.importer

            def opened(outcome: FileOutcome) -> None:
                if outcome.status is IngestStatus.NEEDS_PASSWORD:
                    self._import_said(card, imported, locked, failed)
                    card.line(f"That password did not open {first.path.name}.")
                    return
                done = imported + (outcome.status is IngestStatus.PROCESSED)
                still = [*failed, outcome] if outcome.status is IngestStatus.FAILED else failed
                self._import_said(card, done, rest, still)

            self._run(
                card,
                f"Opening {first.path.name}",
                lambda _: importer.retry(first.path, password=password),
                opened,
            )

    def _try_again(
        self,
        card: ActionCard,
        imported: int,
        locked: Sequence[FileOutcome],
        failed: Sequence[FileOutcome],
    ) -> None:
        """Import the files that could not be read once more."""
        importer = self._services.importer

        def work(_: WorkContext) -> list[FileOutcome]:
            return [importer.retry(outcome.path) for outcome in failed]

        def tried(outcomes: list[FileOutcome]) -> None:
            done = sum(o.status is IngestStatus.PROCESSED for o in outcomes)
            more = [o for o in outcomes if o.status is IngestStatus.NEEDS_PASSWORD]
            still = [o for o in outcomes if o.status is IngestStatus.FAILED]
            self._import_said(card, imported + done, [*locked, *more], still)

        self._run(card, "Trying again", work, tried)

    def import_failed(self, reason: str) -> None:
        card, self._import_card = self._import_card, None
        if card is not None:
            card.done(f"The import stopped: {reason}", ok=False)

    # --- organize and undo ------------------------------------------------------------

    def _organize(self, plan: Plan) -> tuple[str, QWidget | None]:
        organize = self._services.organize
        card = ActionCard(Icon.FOLDER, "Organize documents into folders", "By category and year")
        note = card.line("Making the plan…")
        card.sketch(Shape.ROWS, 4)
        strategy = [OrganizeStrategy.MOVE if plan.move else OrganizeStrategy.COPY]

        def made(result: Any) -> None:
            ready = list(result.ready)
            if plan.category:
                ready = [
                    item
                    for item in ready
                    if (item.category or "").casefold() == plan.category.casefold()
                ]
            if not ready:
                note.setText("There is nothing to organize: every document is already in place.")
                card.done("Nothing to do.", ok=False)
                return
            to_apply = OrganizePlan(base=result.base, items=ready)
            card.title.setText(
                "Organize 1 document" if len(ready) == 1 else f"Organize {len(ready)} documents"
            )
            card.subtitle.setText(f"Into {result.base}, by category and year")
            note.setText("A plan first: nothing moves until you press the button.")
            for item in ready[:PLAN_ROWS]:
                folder = item.destination.parent if item.destination else result.base
                where = (
                    folder.relative_to(result.base)
                    if folder.is_relative_to(result.base)
                    else folder
                )
                card.line(f"{item.source.name}  →  {where}")
            if len(ready) > PLAN_ROWS:
                card.line(f"and {len(ready) - PLAN_ROWS} more")

            def chose(option: str) -> None:
                strategy[0] = OrganizeStrategy.MOVE if option == "Move" else OrganizeStrategy.COPY
                main = card.buttons.get(go_text[0])
                go_text[0] = f"{option} {len(ready)} files"
                if main is not None:
                    main.setText(go_text[0])
                    card.buttons[go_text[0]] = main

            go_text = [f"{'Move' if plan.move else 'Copy'} {len(ready)} files"]
            card.choices(["Copy", "Move"], "Move" if plan.move else "Copy", chose)
            card.offer(
                (go_text[0], lambda: self._apply(card, to_apply, strategy[0]), Variant.PRIMARY),
                (
                    "See the whole plan",
                    lambda: self.requested.emit("command", "organize"),
                    Variant.SECONDARY,
                ),
                ("Cancel", lambda: self._cancelled(card), Variant.GHOST),
            )

        self._run(card, "Making an organize plan", lambda _: organize.plan(), made, show=False)
        return "Here is the plan. Nothing moves until you press the button.", card

    def _apply(self, card: ActionCard, plan: OrganizePlan, strategy: OrganizeStrategy) -> None:
        organize = self._services.organize
        doing = "Copying" if strategy is OrganizeStrategy.COPY else "Moving"

        def applied(report: Any) -> None:
            done = "Copied" if strategy is OrganizeStrategy.COPY else "Moved"
            text = f"{done} {len(report.placed)} files into {plan.base}."
            if report.skipped:
                text += f" {len(report.skipped)} left alone."
            card.done(
                text,
                ("Show folder", lambda: self._services.show_in_folder(plan.base)),
                ("Undo", lambda: self._undo_now(card)),
            )

        self._run(
            card,
            f"{doing} {len(plan.items)} files",
            lambda _: organize.apply(plan, strategy),
            applied,
        )

    def _undo(self, plan: Plan) -> tuple[str, QWidget | None]:
        card = ActionCard(
            Icon.UNDO, "Undo the last organize", "Puts the files back where they were"
        )
        if not self._services.organize.can_undo():
            card.done("There is no organize to undo.", ok=False)
            return "There is no organize to undo.", card
        card.offer(
            ("Undo it", lambda: self._undo_now(card), Variant.PRIMARY),
            ("Cancel", lambda: self._cancelled(card), Variant.GHOST),
        )
        return "Undo the last organize?", card

    def _undo_now(self, card: ActionCard) -> None:
        organize = self._services.organize

        def undone(report: Any) -> None:
            if report.run_id is None:
                card.done("There was no run to undo.", ok=False)
            else:
                card.done(f"Put back {len(report.restored)} files.")

        self._run(card, "Putting the last organize back", lambda _: organize.undo_last(), undone)

    # --- export -------------------------------------------------------------------------

    def _export(self, plan: Plan) -> tuple[str, QWidget | None]:
        chosen: list[str] = [plan.format or "csv"]
        picked: list[str] | None = None
        if plan.scope == "selected":
            picked = self._selection.ids() if self._selection is not None else []
            if not picked:
                return (
                    "No documents are selected. Tick them in Documents or Search, then ask again.",
                    None,
                )
            what = (
                "the 1 selected document"
                if len(picked) == 1
                else f"the {len(picked)} selected documents"
            )
        elif plan.scope == "results":
            query, picked = self._results
            if not picked:
                return "There are no search results yet. Search first, then ask again.", None
            what = f"the {len(picked)} documents found for “{query}”"
        elif plan.category:
            what = f"the {plan.category} documents"
        else:
            what = "all documents"
        card = ActionCard(
            Icon.EXPORT, f"Export {what}", "Their names, categories, dates, summaries and people"
        )
        card.choices(
            list(_FORMATS.values()),
            _FORMATS[chosen[0]],
            lambda label: chosen.__setitem__(0, next(k for k, v in _FORMATS.items() if v == label)),
        )
        full_text = [plan.with_text]
        card.choices(
            ["With the full text", "Without it"],
            "With the full text" if plan.with_text else "Without it",
            lambda label: full_text.__setitem__(0, label.startswith("With ")),
        )

        def go() -> None:
            # "save a csv of my contracts to the desktop": there, without asking.
            folder = plan.folder or self._services.choose_destination(self._parent)
            if folder is None:
                return
            export = self._services.export
            fmt = ExportFormat(chosen[0])
            scope = (
                ExportScope(document_ids=picked)
                if picked is not None
                else ExportScope(category=plan.category)
                if plan.category
                else None
            )

            def wrote(report: Any) -> None:
                names = ", ".join(p.name for p in report.files[:2]) or "the export"
                first = report.files[0] if report.files else folder
                card.done(
                    f"Saved {names} ({report.documents} documents).",
                    ("Show in folder", lambda: self._services.show_in_folder(first)),
                )

            self._run(
                card,
                f"Exporting {what}",
                lambda _: export.export(
                    fmt,
                    scope=scope,
                    options=ExportOptions(include_text=full_text[0]),
                    out_dir=folder,
                ),
                wrote,
            )

        card.offer(
            ("Export…", go, Variant.PRIMARY),
            ("Cancel", lambda: self._cancelled(card), Variant.GHOST),
        )
        return f"Export {what}? Choose the format, then where to save it.", card

    # --- templates ----------------------------------------------------------------------

    # --- the rest -----------------------------------------------------------------------

    def _sources(self, plan: Plan) -> tuple[Path, ...]:
        """The files a request is about: named on disk or sent to the chat, else the
        library document's own file."""
        if plan.files:
            return plan.files
        if plan.template_file is not None:
            return (plan.template_file,)
        if plan.document_id is not None:
            document = self._services.documents.get(plan.document_id)
            if document is not None:
                return (Path(document.path),)
        return ()

    def _restyle(self, plan: Plan) -> tuple[str, QWidget | None]:
        """ "Convert it into my house style": the document open beside the chat, as its
        next version; a document or file the request names, as a styled copy; with
        neither, the card asks which -- from Artifacts, or a file from this computer.
        Done at once, shown on the right, kept in Artifacts."""
        if plan.look is not None:
            return self._look(plan)
        delivery, house = self._services.delivery, self._services.house_style
        if delivery is None or house is None:
            return "No house style is set up on this computer.", None
        sources = self._sources(plan)
        if sources:
            title = plan.document_title if plan.document_id and not plan.files else None
            return self._restyle_these(sources, house, title)
        current = self.current_file()
        if current is not None:
            card = ActionCard(Icon.BRUSH, f"{current.stem} in your house style")
            self._restyle_one(card, current)
            return (
                f"Putting {current.stem} in your house style. The new version shows on the "
                "right; the one before stays.",
                card,
            )
        card = ActionCard(Icon.BRUSH, "Restyle in your house style", "Which document?")
        card.offer(
            ("From Artifacts", lambda: self._restyle_from_artifacts(card), Variant.PRIMARY),
            (
                "Choose a file from this computer",
                lambda: self._restyle_from_computer(card),
                Variant.SECONDARY,
            ),
            ("Cancel", lambda: self._cancelled(card), Variant.GHOST),
        )
        return (
            "Which document should I put in your house style? Pick one from Artifacts, or "
            "a Word file from this computer.",
            card,
        )

    # --- a look asked for, on a template or document ------------------------------------

    def _look(self, plan: Plan) -> tuple[str, QWidget | None]:
        """ "make the headers of my cv template black", «اجعل عناوين القالب سوداء»,
        "modify the cv template": the template or document named, in a working copy
        beside the chat with the look asked -- the library's own file untouched; a
        template's copy can be kept as its new version. Further changes go to the copy,
        in place. With nothing named, the card asks which (Ali, 2026-11-06: "i want to
        be able to edit template and document styling by prompts")."""
        look = plan.look or {}
        template = self._template_file(plan.template_id) if plan.template_id else None
        if plan.template_id and template is None:
            return f"I could not find the file of {plan.template_name or 'that template'}.", None
        sources = (template,) if template is not None else self._sources(plan)
        named = plan.template_name or plan.document_title
        if sources:
            path = sources[0]
            if path.suffix.lower() != ".docx":
                return (
                    f"{path.name} is not a Word file, so I can only change its words, not its "
                    "look. Ask me for the change in words, or send the Word file.",
                    None,
                )
            card = ActionCard(Icon.BRUSH, f"{named or path.stem}", f"“{plan.said.strip()}”")
            self._look_one(card, path, look, plan.said, plan.template_id, named)
            if not look:
                return (
                    f"{named or path.stem} is open beside the chat (a copy: your template "
                    "stays as it is). Tell me what to change -- fonts, colours, sizes, "
                    "alignment, spacing, margins, or its words.",
                    card,
                )
            return (
                replies.line(
                    "changing_look",
                    replies.is_arabic(plan.said),
                    named or path.stem,
                    plan.said.strip(),
                ),
                card,
            )
        if not look:
            return self._pick_template(plan)
        card = ActionCard(Icon.BRUSH, "Change the look", f"“{plan.said.strip()}”")
        card.offer(
            ("From Artifacts", lambda: self._look_from_artifacts(card, plan), Variant.PRIMARY),
            ("From my templates", lambda: self._look_from_templates(card, plan), Variant.SECONDARY),
            (
                "Choose a file from this computer",
                lambda: self._look_from_computer(card, plan),
                Variant.SECONDARY,
            ),
            ("Cancel", lambda: self._cancelled(card), Variant.GHOST),
        )
        return (
            "Which document should I change? Pick one from Artifacts or your templates, or a "
            "Word file from this computer.",
            card,
        )

    def _look_one(
        self,
        card: ActionCard,
        path: Path,
        look: dict[str, Any],
        request: str,
        template_id: str | None = None,
        name: str | None = None,
    ) -> None:
        delivery = self._services.delivery
        if delivery is None:
            card.done("Documents cannot be changed here.", ok=False)
            return
        folder = self._services.chat_files
        templates = self._services.templates

        def make(_: WorkContext) -> object:
            return delivery.look_file(path, look, folder, request, name=name)

        def shown(result: object) -> None:
            if not isinstance(result, MadeFile):
                card.done("Nothing came back to show.", ok=False)
                return
            buttons: list[tuple[str, Callable[[], object]]] = []
            if template_id is not None and templates is not None:
                buttons.append(
                    (
                        "Save as a new version",
                        lambda: self._keep_version(card, template_id, result.path, name),
                    )
                )
            card.done("Ready: it is shown beside the chat. Download keeps a copy.", *buttons)
            card.body.addWidget(self.file_chip(result.path))
            if result.summary:
                card.line(result.summary, muted=False)
            self._kept(card, result.path)

        self._run(
            card, f"Changing {path.stem}", make, shown, skeleton=(Shape.PAGES, 2), file_job=True
        )

    def _keep_version(
        self, card: ActionCard, template_id: str, path: Path, name: str | None
    ) -> None:
        """The changed copy kept as the template's next version; the ones before stay."""
        templates = self._services.templates
        if templates is None:
            return
        try:
            version = templates.add_version(template_id, path)
        except (KeyError, ValueError, OSError) as error:
            card.line(f"It could not be saved as a version: {error}")
            return
        button = card.buttons.get("Save as a new version")
        if button is not None and isValid(button):
            button.setEnabled(False)
        card.line(
            f"Saved as version {version.number} of {name or 'the template'}; the versions "
            "before are kept.",
            muted=False,
        )

    def _template_file(self, template_id: str) -> Path | None:
        """The newest version's file of a library template."""
        templates = self._services.templates
        if templates is None:
            return None
        try:
            template = templates.get(template_id)
        except KeyError:
            return None
        if not template.versions:
            return None
        newest = max(template.versions, key=lambda v: v.number)
        path = templates.file(newest)
        return path if path.is_file() else None

    def _pick_template(self, plan: Plan) -> tuple[str, QWidget | None]:
        """ "modify a template": the person's templates, each a click away."""
        templates = self._services.templates
        listed = templates.list_templates() if templates is not None else []
        if not listed:
            return (
                "You have no templates in the library yet. Ask me to make one, or add one "
                "from Tools > Templates.",
                None,
            )
        card = ActionCard(Icon.BRUSH, "Which template?", "It opens beside the chat to change")
        card.offer(("Cancel", lambda: self._cancelled(card), Variant.GHOST))
        card.requests(
            [(t.name, t.id) for t in listed[:12]],
            lambda template_id: self._open_template(card, template_id, plan),
        )
        return "Which template should I open to change?", card

    def _open_template(self, card: ActionCard, template_id: str, plan: Plan) -> None:
        path = self._template_file(template_id)
        templates = self._services.templates
        name = templates.get(template_id).name if templates is not None else None
        if path is None or path.suffix.lower() != ".docx":
            card.line("Only a Word template can be changed here.")
            return
        self._look_one(card, path, plan.look or {}, plan.said, template_id, name)

    def _look_from_artifacts(self, card: ActionCard, plan: Plan) -> None:
        store = self._services.chat_projects
        made = store.artifacts() if store is not None else []
        words = {
            str(a.path): a.title
            for a in made
            if a.path is not None and a.path.suffix.lower() == ".docx" and a.path.is_file()
        }
        card.offer(("Cancel", lambda: self._cancelled(card), Variant.GHOST))
        if not words:
            card.line("Nothing in Artifacts is a Word document yet.")
            return
        card.line("Which one?")
        card.requests(
            [(title, path) for path, title in words.items()],
            lambda path: self._look_one(card, Path(path), plan.look or {}, plan.said),
        )

    def _look_from_templates(self, card: ActionCard, plan: Plan) -> None:
        templates = self._services.templates
        listed = templates.list_templates() if templates is not None else []
        card.offer(("Cancel", lambda: self._cancelled(card), Variant.GHOST))
        if not listed:
            card.line("You have no templates in the library yet.")
            return
        card.line("Which template?")
        card.requests(
            [(t.name, t.id) for t in listed[:12]],
            lambda template_id: self._open_template(card, template_id, plan),
        )

    def _look_from_computer(self, card: ActionCard, plan: Plan) -> None:
        chosen = list(self._services.choose_files(self._parent) or [])
        word = [path for path in chosen if path.suffix.lower() == ".docx"]
        if chosen and not word:
            card.line("Only Word files can have their look changed here.")
        for path in word[:1]:
            self._look_one(card, path, plan.look or {}, plan.said)

    def _restyle_one(self, card: ActionCard, path: Path) -> None:
        delivery = self._services.delivery
        assert delivery is not None
        self._save(
            card,
            f"Restyling {path.stem}",
            lambda folder: delivery.restyle_artifact(path, folder),
            skeleton=(Shape.PAGES, 2),
        )

    def _restyle_from_artifacts(self, card: ActionCard) -> None:
        """The Word documents in Artifacts, each a click away."""
        store = self._services.chat_projects
        made = store.artifacts() if store is not None else []
        words = {
            str(a.path): a.title
            for a in made
            if a.path is not None and a.path.suffix.lower() == ".docx" and a.path.is_file()
        }
        card.offer(("Cancel", lambda: self._cancelled(card), Variant.GHOST))
        if not words:
            card.line("Nothing in Artifacts is a Word document yet.")
            return
        card.line("Which one?")
        card.requests(
            [(title, path) for path, title in words.items()],
            lambda path: self._restyle_one(card, Path(path)),
        )

    def _restyle_from_computer(self, card: ActionCard) -> None:
        chosen = list(self._services.choose_files(self._parent) or [])
        if not chosen:
            return
        word = [path for path in chosen if path.suffix.lower() == ".docx"]
        others = [path.name for path in chosen if path.suffix.lower() != ".docx"]
        if others:
            card.line(f"Only Word files take your house style: {', '.join(others[:3])} not.")
        for path in word:
            self._restyle_one(card, path)

    def _restyle_these(
        self, sources: Sequence[Path], house: HouseStyles, title: str | None = None
    ) -> tuple[str, QWidget | None]:
        """ "apply my house style to the employment contract", "brand this doc": a styled
        copy of each, made at once and shown beside the chat."""
        not_word = [p.name for p in sources if p.suffix.lower() != ".docx"]
        if not_word:
            return (
                f"Only Word files can be given your house style, and {not_word[0]} is not "
                "one. Send it as a PDF instead, or restyle the Word file it came from.",
                None,
            )
        names = title or ", ".join(p.name for p in sources[:3])
        card = ActionCard(Icon.BRUSH, "Restyle in your house style", names)
        card.line("A styled copy is made; the file itself is not changed.")

        def make(folder: Path) -> Path:
            made = [path for source in sources for path in house.restyle(source, folder)]
            return made[0]

        self._save(card, "Restyling", make, skeleton=(Shape.PAGES, 2))
        return f"Putting {names} in your house style.", card

    def _setting(self, plan: Plan) -> tuple[str, QWidget | None]:
        """ "Change into dark mode", "use Arabic": done at once, with Undo (Ali,
        2026-11-05: "full access onto actions"); "change language" alone asks which."""
        setting, value = plan.setting or "", plan.value or ""
        what = _SETTING_NAMES.get((setting, value))
        if what is None and setting in ("theme", "language"):
            options = [(v, name) for (s, v), name in _SETTING_NAMES.items() if s == setting]
            card = ActionCard(
                Icon.SETTINGS,
                "Which language?" if setting == "language" else "Which theme?",
                "Saved in Settings → Preferences",
            )

            def chosen(name: str) -> None:
                picked = next(v for v, shown in options if shown == name)
                self._switch(card, setting, picked)

            card.choices([name for _, name in options], "", chosen)
            return (
                "Which language should the app use?"
                if setting == "language"
                else "Which theme should the app use?"
            ), card
        if what is None:
            return "Which setting? Settings & health has them all.", None
        card = ActionCard(Icon.SETTINGS, f"Switch to {what}", "Saved in Settings → Preferences")
        self._switch(card, setting, value)
        return f"Switched to {what}.", card

    def _switch(self, card: ActionCard, setting: str, value: str) -> None:
        """A preference changed now, with Undo back to what it was."""
        before = getattr(self._services.preferences.read(), setting, "")
        self.requested.emit("setting", (setting, value))
        what = _SETTING_NAMES.get((setting, value), value)

        def undo() -> None:
            if before:
                self.requested.emit("setting", (setting, before))
            card.done("Put back as it was.")

        later = (
            " The window is laid out again from the next start." if setting == "language" else ""
        )
        card.done(f"Switched to {what}.{later}", ("Undo", undo))

    def _open_document(self, plan: Plan) -> tuple[str, QWidget | None]:
        if plan.project_id is not None:
            self.requested.emit("open_project", plan.project_id)
            return f"Opened {plan.document_title} to go on writing it.", None
        if plan.document_id is None:
            return "I could not find that document. Try its name, or search for it.", None
        self.requested.emit("open_document", plan.document_id)
        return f"Opened {plan.document_title} in Documents.", None

    # --- a file handed back -------------------------------------------------------------

    def _send_file(self, plan: Plan) -> tuple[str, QWidget | None]:
        """Asked to "send me the lease as PDF", "the selected documents as Word" or "the
        last answer as markdown": the file made at once and shown beside the chat, with
        Download."""
        delivery = self._services.delivery
        if delivery is None:
            return "Files cannot be sent from the chat here.", None
        if plan.answer_as is not None:
            return self._send_answer(plan.answer_as)
        if plan.selected:
            return self._send_selected(plan.file_format)
        if plan.document_id is None:
            return "Which document should I send? Say its name, or search for it.", None
        file_format = plan.file_format
        document_id = plan.document_id
        card = ActionCard(
            Icon.DOCUMENT,
            _sending(plan.document_title or "", file_format),
            "A copy; the document in your library is not changed",
        )
        # Made at once and shown beside the chat (Ali, 2026-11-05).
        self._save(
            card,
            f"Sending {plan.document_title}",
            lambda folder: delivery.document(document_id, folder, file_format),
        )
        return _here_is(plan.document_title or "", file_format), card

    def _rewrite(self, plan: Plan) -> tuple[str, QWidget | None]:
        """Asked to "reorganize the lease into clear sections": a new Word file, the
        document rewritten -- paragraphs and headings, or numbered sections and clauses
        -- with nothing it does not say. Saved like a file sent back."""
        delivery = self._services.delivery
        if delivery is None or not delivery.can_rewrite:
            return (
                "Rewriting a document needs the assistant's model, which is not available "
                "on this computer.",
                None,
            )
        document_id, title = plan.document_id, plan.document_title or ""
        if document_id is None:
            return "Which document should I rewrite? Say its name.", None
        levels = {
            "Paragraphs and headings": RewriteLevel.TIDY,
            "Numbered sections and clauses": RewriteLevel.SECTIONS,
        }
        chosen = [RewriteLevel.SECTIONS if plan.level == "sections" else RewriteLevel.TIDY]
        card = ActionCard(
            Icon.PEN,
            f"Rewrite {title} into a clean structure",
            "A new Word file; the original is not changed",
        )
        card.choices(
            list(levels),
            next(name for name, level in levels.items() if level is chosen[0]),
            lambda name: chosen.__setitem__(0, levels[name]),
        )
        card.line(
            "Nothing is added that the document does not say: a sentence it cannot back "
            "is left out, and named."
        )
        self._offer_saving(
            card,
            f"Rewriting {title}",
            lambda folder: delivery.rewrite(document_id, folder, chosen[0]),
            main="Rewrite it",
        )
        return f"Shall I rewrite {title} into a clean structure?", card

    def _send_selected(self, file_format: FileFormat | None) -> tuple[str, QWidget | None]:
        """ "Send me the selected documents (as Word)": each a copy, in Downloads."""
        delivery = self._services.delivery
        picked = self._selection.items() if self._selection is not None else []
        if delivery is None or not picked:
            return (
                "Nothing is selected. Tick documents in Documents or Search, or say which "
                "document to send.",
                None,
            )
        if len(picked) == 1:
            document_id, title = picked[0]
            return self._send_file(
                Plan(
                    Intent.SEND_FILE,
                    "",
                    document_id=document_id,
                    document_title=title,
                    file_format=file_format,
                )
            )
        ids = [document_id for document_id, _ in picked]
        named = f" as {FORMAT_NAMES[file_format]}" if file_format else ""
        card = ActionCard(
            Icon.DOCUMENT,
            f"Send the {len(ids)} selected documents{named}",
            "Copies; the documents in your library are not changed",
        )
        folder = self._services.chat_files

        def sent(paths: list[Path]) -> None:
            card.done(f"Made {len(paths)} files: each is shown beside the chat when clicked.")
            for path in paths:
                card.body.addWidget(self.file_chip(path))
                self._kept(card, path)

        self._run(
            card,
            "Sending the selected documents",
            lambda _: delivery.documents(ids, folder, file_format),
            sent,
        )
        return f"Here are the {len(ids)} selected documents{named}.", card

    def _send_answer(self, file_format: AnswerFormat) -> tuple[str, QWidget | None]:
        """ "Save it as markdown" after an answer: the answer as a file of its own."""
        found = self.last_answer()
        if found is None:
            return "There is no answer in this chat to save yet. Ask something first.", None
        text, question = found
        card = self.answer_file(text, question, file_format)
        if card is None:
            return "Files cannot be sent from the chat here.", None
        return (
            replies.line(
                "last_answer", replies.is_arabic(question or text), FORMAT_NAMES[file_format]
            ),
            card,
        )

    def answer_file(self, text: str, question: str, file_format: AnswerFormat) -> ActionCard | None:
        """An answer saved as a file, at once (Ali, 2026-11-05: "give me 7 facts about
        lebanon in a word file"): the card under the answer says where it is."""
        delivery = self._services.delivery
        if delivery is None or not text.strip():
            return None
        card = ActionCard(Icon.DOCUMENT, f"The answer as {FORMAT_NAMES[file_format]}")
        namer = self._services.namer

        def make(folder: Path) -> Path:
            # A name the AI gives it, not the request (Ali, 2026-11-05: "it should name
            # the file as an ai generated logical name").
            name = (namer.name(question, text) if namer is not None else None) or answer_name(text)
            return delivery.answer(text, name, folder, file_format)

        self._save(card, "Making the file", make)
        return card

    def table_file(self, table: AnswerTable, question: str) -> ActionCard | None:
        """A list answer saved as a spreadsheet, when its Save as Excel is pressed: every
        row of it, in a file of the chat's shown beside it."""
        delivery = self._services.delivery
        if delivery is None:
            return None
        card = ActionCard(Icon.DOCUMENT, "The list as an Excel file")
        namer = self._services.namer

        def make(folder: Path) -> Path:
            name = (
                namer.name(question, table.caption) if namer is not None else None
            ) or answer_name(question)
            return delivery.table(
                table, name, folder, right_to_left=replies.is_arabic(table.caption)
            )

        self._save(card, "Making the file", make)
        return card

    def _delete(self, plan: Plan) -> tuple[str, QWidget | None]:
        """ "Delete the lease": out of the library after a yes; the file stays where it
        is (Ali, 2026-11-05), as Documents' Remove from library does."""
        remove = self._services.remove_document
        if remove is None:
            return "Documents cannot be removed from the chat here.", None
        if plan.selected:
            picked = self._selection.items() if self._selection is not None else []
            if not picked:
                return (
                    "Nothing is selected. Tick documents in Documents or Search, or say which "
                    "document to remove.",
                    None,
                )
        elif plan.document_id is not None:
            picked = [(plan.document_id, plan.document_title or "")]
        else:
            return "Which document should I remove from the library? Say its name.", None
        ids = [document_id for document_id, _ in picked]
        what = picked[0][1] if len(picked) == 1 else f"these {len(picked)} documents"
        document = self._services.documents.get(ids[0]) if len(ids) == 1 else None
        where = (
            f"The file stays at {document.path}."
            if document is not None
            else "Their files stay where they are."
        )
        card = ActionCard(Icon.WARNING, f"Remove {what} from the library?", where)
        card.line(
            "Its text, summary and search entries leave the app; nothing on your computer "
            "is deleted.",
        )

        def removed(_: object) -> None:
            card.done(
                f"Removed {what} from the library. {where}",
                *(
                    (("Show the file", lambda: self._services.show_in_folder(Path(document.path))),)
                    if document is not None
                    else ()
                ),
            )
            self.requested.emit("library_edited", (ids, True))

        def go() -> None:
            self._run(
                card,
                f"Removing {what}",
                lambda _: [remove(document_id) for document_id in ids],
                removed,
            )

        card.offer(
            ("Remove from library", go, Variant.PRIMARY),
            ("Cancel", lambda: self._cancelled(card), Variant.GHOST),
        )
        return f"Remove {what} from the library? The file itself stays where it is.", card

    def _edit(self, plan: Plan) -> tuple[str, QWidget | None]:
        """ "Change the tenant name to Ali in the lease": a changed copy, made at once
        and saved in Downloads; the original is not touched (Ali, 2026-11-05)."""
        delivery = self._services.delivery
        if delivery is None or not delivery.can_edit:
            return (
                "Changing a document needs the assistant's model, which is not available on "
                "this computer.",
                None,
            )
        document_id, title = plan.document_id, plan.document_title or ""
        if document_id is None and plan.selected and self._selection is not None:
            picked = self._selection.items()
            if len(picked) == 1:
                document_id, title = picked[0]
        if document_id is None:
            return "Which document should I change? Say its name.", None
        request = plan.brief or plan.said
        if not says_change(request, title):
            return f"What should I change in {title}?", None
        card = ActionCard(
            Icon.PEN, f"Change {title}", "A changed copy; the original is not touched"
        )
        card.line(f"“{request.strip()}”")
        folder = self._services.chat_files
        changed_id = document_id

        def changed(edited: Edited) -> None:
            if edited.path is None:
                asked = f"Before I change {title}: {edited.question}"
                card.done("Nothing changed yet.", ok=False)
                self.said.emit(asked)
                return
            path = edited.path
            card.done("Ready: it is shown beside the chat. Download keeps a copy.")
            card.body.addWidget(self.file_chip(path))
            for line in edited.changes[:_CHANGES_SHOWN]:
                card.line(line, muted=False)
            if len(edited.changes) > _CHANGES_SHOWN:
                card.line(f"… and {len(edited.changes) - _CHANGES_SHOWN} more changes.")
            if edited.unchecked:
                card.line(
                    "Check these figures; neither the document nor your request has them: "
                    + ", ".join(edited.unchecked)
                    + "."
                )
            self._kept(card, path)

        self._run(
            card,
            f"Changing {title}",
            lambda _: delivery.edit(changed_id, request, folder, plan.file_format),
            changed,
            skeleton=(Shape.LINES, 3),
        )
        return (
            f"Changing {title} as you asked. The original stays as it is; the changed copy "
            "is shown beside the chat.",
            card,
        )

    def _rename(self, plan: Plan) -> tuple[str, QWidget | None]:
        """ "Rename the loan offer to Loan 2024": the name the app shows, at once, with
        Undo; the file keeps its own name."""
        documents = self._services.documents
        if plan.document_id is None:
            return "Which document should I rename? Say its name and the new one.", None
        title = plan.document_title or ""
        new = (plan.value or "").strip()
        if not new:
            return f"What should I call {title}?", None
        document = documents.get(plan.document_id)
        if document is None:
            return "That document is no longer in the library.", None
        old = document.title or title
        documents.upsert(document.model_copy(update={"title": new}))
        self.requested.emit("library_edited", ([document.id], False))
        card = ActionCard(
            Icon.PEN, f"Renamed {old} to {new}", "Its name in the app; the file keeps its own name"
        )

        def undo() -> None:
            now = documents.get(document.id)
            if now is not None:
                documents.upsert(now.model_copy(update={"title": old}))
                self.requested.emit("library_edited", ([document.id], False))
            card.done(f"Back to {old}.")

        card.done(f"It is called {new} now.", ("Undo", undo))
        return f"Renamed {old} to {new}.", card

    def _set_category(self, plan: Plan) -> tuple[str, QWidget | None]:
        """ "Change the category of the lease to Contract": done at once, with Undo; a
        category the library does not have yet is made by it."""
        documents = self._services.documents
        if plan.document_id is None:
            return "Which document should go under another category? Say its name.", None
        document = documents.get(plan.document_id)
        if document is None:
            return "That document is no longer in the library.", None
        title = document.title or plan.document_title or ""
        category = (plan.category or "").strip()
        if not category:
            return f"Which category should {title} go under?", None
        before = document.category
        if before == category:
            return f"{title} is already under {category}.", None
        known = {d.category for d in documents.list_all() if d.category}
        documents.upsert(document.model_copy(update={"category": category}))
        self.requested.emit("library_edited", ([document.id], False))
        card = ActionCard(
            Icon.FOLDER,
            f"{title} is under {category} now",
            f"It was under {before}" if before else "It had no category",
        )
        if category not in known:
            card.line(f"{category} is a new category; it shows in Documents' filters.")

        def undo() -> None:
            now = documents.get(document.id)
            if now is not None:
                documents.upsert(now.model_copy(update={"category": before}))
                self.requested.emit("library_edited", ([document.id], False))
            card.done(f"Back under {before}." if before else "Back to no category.")

        card.done("Its file stays where it is.", ("Undo", undo))
        return f"Moved {title} to {category}.", card

    def _run_command(self, plan: Plan) -> tuple[str, QWidget | None]:
        """One of the app's own commands, by its name (Ali, 2026-11-05: "full access
        onto actions"): run as Ctrl+K would."""
        if not plan.command:
            return "Which command? Ctrl+K lists them all.", None
        self.requested.emit("palette", plan.command)
        return f"Done: {plan.command.rstrip('…')}.", None

    def _clarify(self, plan: Plan) -> tuple[str, QWidget | None]:
        """Not clear what to do (Ali, 2026-11-05: "if something is not clear for the
        model let it ask"): the question, and the likely requests to click."""
        question = plan.question or "What should I do?"
        if not plan.choices:
            return question, None
        card = ActionCard(Icon.INFO, question, "Pick one, or say it in your own words")
        card.requests(plan.choices, self.say.emit)
        # And in the box over the field, to answer there (Ali, 2026-11-09).
        self.ask_user.emit(choosing(question, plan.choices, arabic=is_arabic(question)))
        return question, card

    def _use_template(self, plan: Plan) -> tuple[str, QWidget | None]:
        """A template picked in the sidebar: shown beside the chat at once, each blank
        labelled -- no card, nothing that looks like work (Ali, 2026-11-10: "i just chose
        one") -- and the next message with the details writes the document in it."""
        delivery = self._services.delivery
        source: Path | str | None = plan.template_file or plan.template_id
        if delivery is None or source is None or not delivery.can_make:
            return "Templates are not available on this computer.", None
        name = plan.brief or "template"
        self._template_pick = (source, plan.said.strip(), name)
        arabic = is_arabic(plan.said)
        try:
            # Drawn in a moment (no model, no page count): shown, not worked on.
            self.show_preview.emit(delivery.preview(source, arabic=arabic, name=name))
        except Exception:
            import logging

            logging.getLogger(__name__).exception("The template %s could not be shown", name)
        said = (
            f"هذا نموذج «{name}»، تراه بجانب المحادثة. اكتب لي معلوماتك في رسالة واحدة "
            "(الأسماء والتواريخ والأرقام وما تريده فيه)، وأكتبه لك بهذا النموذج."
            if arabic
            else f"Here is the {name} template, beside the chat. Send me your details in one "
            "message (names, dates, figures, what it should say) and I write it in this "
            "template."
        )
        return said, None

    def template_waiting(self) -> str | None:
        """The request a template was picked with, while it waits for the details."""
        return self._template_pick[1] if self._template_pick is not None else None

    def forget_template(self) -> None:
        self._template_pick = None

    def _make_document(self, plan: Plan) -> tuple[str, QWidget | None]:
        """Asked to "create me a word document greeting Ali", "write a CV", "make a
        10-slide presentation about ...": the model writes it at once with the skill for
        its kind, the design engine draws it, and it shows on the right, kept in
        Artifacts (Ali, 2026-11-05). What to change next is said in the chat."""
        delivery = self._services.delivery
        if delivery is None or not delivery.can_make:
            return (
                "Making a document needs the assistant's model, which is not available on "
                "this computer.",
                None,
            )
        brief = plan.brief or plan.said
        if plan.interview:
            return self._interview(brief)
        # Never asked first (Ali, 2026-11-06: "too bad always questioning for styled or
        # not"): the look said in the request, else the one chosen last, else plain --
        # and "make it styled" / "use my house style" changes it after.
        style = plan.style or self.last_style
        self.last_style = style
        sources = self._sources(plan)
        named, said = delivery.plan_for(brief)
        chosen: MadeFormat = plan.make_format or said
        template: Path | str | None = None
        template_name = ""
        pick = self._template_pick
        if pick is not None and brief.startswith(pick[1]):
            # The details for a template picked: written in that template.
            template, template_name, self._template_pick = pick[0], pick[2], None
        card = ActionCard(
            Icon.SPARKLE,
            f"Writing {_MADE_NOUNS.get(chosen, 'a document')}",
            # Its own design, not "Word's own look" (Ali, 2026-11-10).
            "In the template's design" if template is not None else _STYLE_NOTES[style],
        )
        if plan.library:
            # About the library's own documents: built from their summaries.
            self._save(
                card,
                "Writing the document",
                lambda folder: delivery.overview(plan.library, brief, folder, chosen, style),
                skeleton=(Shape.PAGES, 2),
            )
            return (replies.line("writing_from_documents", replies.is_arabic(plan.said)), card)
        self._save(
            card,
            "Writing the document",
            lambda folder: delivery.make(
                brief, folder, chosen, named, style, sources, template=template
            ),
            skeleton=(Shape.PAGES, 2),
            after=None if _made_up(delivery, brief) else self._ask_empty_fields,
        )
        arabic = replies.is_arabic(plan.said)
        if template is not None:
            # The template said by name: a wrong pick is seen at once.
            return replies.line("writing_template", arabic, template_name), card
        return (
            replies.line("writing", arabic)
            + (replies.line("styles", arabic) if style == "plain" else "."),
            card,
        )

    def _house_style_on(self) -> bool:
        house = self._services.house_style
        return house is not None and house.get().enabled

    def style_question(self) -> str:
        """What the chat asks before it makes a document (read back by the assistant:
        services/assistant.py _STYLE_ASKED)."""
        if self._house_style_on():
            return (
                "Should I style it, or keep it plain? Styled gets a designed layout; your "
                "house style puts your own fonts and colours on it; plain keeps Word's own "
                "simple look."
            )
        return (
            "Should I style it, or keep it plain? Styled gets a designed layout -- tell me "
            "how you'd like it to look if you have something in mind; plain keeps Word's "
            "own simple look."
        )

    def _style_choices(self) -> list[tuple[str, str]]:
        """The answers to click: (shown, said)."""
        choices = [("Styled", "Styled")]
        if self._house_style_on():
            choices.append(("In my house style", "In my house style"))
        choices.append(("Plain, no styling", "Plain, no styling"))
        return choices

    def _what_i_write(self) -> tuple[str, QWidget | None]:
        """ "What templates do I have?": what it can write, each a click away."""
        delivery = self._services.delivery
        kinds = delivery.kinds() if delivery is not None else []
        if not kinds:
            return "Say what document you need, and I write it.", None
        card = ActionCard(Icon.SPARKLE, "What should I write?", "Pick one, or describe it")
        card.requests(
            [(title, f"write {_article(title)} {title.lower()} for me") for _, title, _ in kinds][
                :_KINDS_OFFERED
            ],
            self.say.emit,
        )
        return "I can write any of these, or anything you describe:", card

    def _undo_copy(self, copy: Path) -> tuple[str, QWidget | None]:
        """ "Undo what you did" to a document the chat changed in a copy: the copy gone,
        from the chat and Artifacts -- the document itself was never changed."""
        store = self._services.chat_projects
        if store is not None:
            for artifact in store.artifacts(500):
                if artifact.path is not None and artifact.path == copy:
                    store.delete_artifact(artifact.id)
        copy.unlink(missing_ok=True)
        if self.current_file() == copy:
            self.show_file.emit(None)
        original = copy.stem.removesuffix("(changed)").strip()
        return (
            f"Undone: the changed copy of {original} is gone. {original} itself was never changed.",
            None,
        )

    def _ask_empty_fields(self, path: Path) -> None:
        """After a document is made: the fields it still has empty -- filled from what
        the assistant remembers about the person first (Settings → Memory), the rest
        asked in the box."""
        delivery = self._services.delivery
        empty = delivery.missing_fields(path) if delivery is not None else []
        if empty and delivery is not None:
            remembered = _remembered_details(self._services, empty)
            if remembered:
                try:
                    delivery.revise(path, remembered, path.parent)
                except Exception:
                    pass
                else:
                    empty = delivery.missing_fields(path)
        if empty:
            self.ask_user.emit(details_asked(empty, arabic=is_arabic(path.stem)))

    def _interview(self, brief: str) -> tuple[str, QWidget | None]:
        """ "Make me a CV ... ask me some questions and when the answers are final create
        it": the questions first, in the box over the field; the answers sent back make
        it (Ali, 2026-11-09)."""
        delivery = self._services.delivery
        assert delivery is not None
        arabic = is_arabic(brief)
        card = ActionCard(
            Icon.INFO,
            "أسئلة قبل الكتابة" if arabic else "A few questions first",
            "أجب عنها في المربع تحت المحادثة" if arabic else "Answer them in the box below",
        )

        def asked(result: object) -> None:
            questions = tuple(result) if isinstance(result, list) else ()
            card.done(
                f"{len(questions)} أسئلة" if arabic else f"{len(questions)} questions to answer"
            )
            self.ask_user.emit(Asking(questions, "answers", arabic))

        self._run(
            card,
            "أحضّر الأسئلة" if arabic else "Preparing the questions",
            lambda _: delivery.questions_for(brief),
            asked,
            skeleton=(Shape.LINES, 3),
        )
        said = (
            "بعض الأسئلة قبل أن أكتبه. أجب عنها في المربع تحت المحادثة (اختر أو اكتب)، "
            "وأكتبه فور إرسالها."
            if arabic
            else "A few questions before I write it. Answer them in the box below the chat "
            "(pick an answer or type your own), and I write it as soon as you send them."
        )
        return said, card

    def _change_artifact(self, plan: Plan) -> tuple[str, QWidget | None]:
        """A change to the document open in the chat -- "make the title blue", "make it
        one page", "undo", "now as a pdf": made at once, in place -- the same document,
        the same file, shown again on the right (Ali, 2026-11-05: "no versions or copies
        when modifying"). Filling a template makes a new document; the template stays."""
        delivery = self._services.delivery
        # Another of their documents, when the change names it ("make my cv one page"
        # with the proposal open): that one, shown beside the chat.
        path = plan.target or self.current_file()
        if (
            plan.target is not None
            and plan.brief == "undo"
            and plan.target.stem.endswith("(changed)")
        ):
            return self._undo_copy(plan.target)
        if plan.target is not None and plan.target.is_file():
            self.show_file.emit(plan.target)
        if delivery is None:
            return "Documents cannot be changed here.", None
        if path is None or not path.is_file():
            return (
                "Which document should I change? Open it from Artifacts, or ask me to write one.",
                None,
            )
        request = plan.brief or plan.said
        # What the card and the line quote: the person's own words for the builder's set
        # requests -- «تراجع», not "undo" (the night run, 2026-11-09).
        shown = plan.said if plan.said and request in ("undo", "what did you change?") else request
        listing = request == "what did you change?"
        file_format = plan.file_format
        card = ActionCard(Icon.PEN, f"Changing {path.stem}", f"“{shown.strip()}”")
        folder = self._services.chat_files
        store = self._services.chat_projects

        sources = tuple(p for p in self._sources(plan) if p != path)

        def make(_: WorkContext) -> object:
            if file_format is not None:
                return delivery.convert_file(path, file_format, folder)
            return delivery.revise(path, request, folder, sources)

        arabic = replies.is_arabic(plan.said or request)

        def changed(result: object) -> None:
            if isinstance(result, Edited) and result.path is None:
                if listing:
                    # "what did you change?": the changes, said in the chat -- an answer,
                    # not a failure.
                    card.done("The changes are listed in the chat.")
                else:
                    card.done("Nothing changed.", ok=False)
                self.said.emit(replies.in_language(result.question, arabic))
                failed = result.question.startswith(("I could not", "I did not"))
                if ("?" in result.question or "؟" in result.question) and not failed:
                    # Asked back ("What should I change?"): answered in the box.
                    self.ask_user.emit(
                        free_answer(
                            result.question,
                            f"In {path.stem}: {request.strip()} -- ",
                            arabic=is_arabic(result.question),
                        )
                    )
                return
            new = result.path if isinstance(result, (Edited, MadeFile)) else None
            if not isinstance(new, Path):
                card.done("Nothing came back to show.", ok=False)
                return
            replaced = result.replaces if isinstance(result, MadeFile) else None
            if store is not None and replaced is not None:
                store.repath(replaced, new)  # the same document, now in another format
            card.done("Ready: it is shown beside the chat. Download keeps a copy.")
            card.body.addWidget(self.file_chip(new))
            if isinstance(result, Edited):
                for line in result.changes[:_CHANGES_SHOWN]:
                    card.line(replies.in_language(line, arabic), muted=False)
            if isinstance(result, MadeFile) and result.summary:
                card.line(replies.in_language(result.summary, arabic), muted=False)
            self._kept(card, new)

        self._run(
            card, f"Changing {path.stem}", make, changed, skeleton=(Shape.PAGES, 2), file_job=True
        )
        return replies.line("changing", arabic, path.stem, shown.strip()), card

    def _correlate(self, plan: Plan) -> tuple[str, QWidget | None]:
        """Asked how a set of documents relate: the documents about what the message
        names, read together into a report -- which belong together, who and what they
        share, which figures disagree -- saved like a file sent back."""
        delivery = self._services.delivery
        if delivery is None or not delivery.can_relate:
            return "Reading documents together is not available on this computer.", None
        topic = plan.query.strip()
        if not topic:
            return "Which documents should I read together? Name their subject.", None
        found = self._documents_about(topic)
        if len(found) < 2:
            return (
                f"I found {len(found)} document about “{topic}”; reading documents "
                "together needs two or more.",
                None,
            )
        card = ActionCard(
            Icon.ENTITIES,
            f"Read {len(found)} documents about {topic} together",
            "Which belong together, who and what they share, which figures disagree",
        )
        names = [title for _, title in found]
        more = f" and {len(names) - 6} more" if len(names) > 6 else ""
        card.line(", ".join(names[:6]) + more)
        card.line("It takes a few minutes: the figures of each document are read and compared.")
        ids = [document_id for document_id, _ in found]
        self._offer_saving(
            card,
            "Reading the documents together",
            lambda folder: delivery.relate(ids, folder, f"How the documents about {topic} relate"),
            main="Analyse and write the report",
            skeleton=(Shape.PAGES, 4),
        )
        return f"Shall I read these {len(found)} documents together?", card

    def _documents_about(self, topic: str, limit: int = RELATE_LIMIT) -> list[tuple[str, str]]:
        """The documents a search for `topic` finds, best first, each once."""
        found: dict[str, str] = {}
        # The topic's own words first ("Cedar Logistics"); by meaning only when the words
        # find too few -- a meaning search always fills its quota, related or not.
        for mode in (SearchMode.KEYWORD, SearchMode.HYBRID):
            for result in self._services.search.search(topic, mode=mode, top_k=limit * 6):
                found.setdefault(result.document_id, result.title or result.path.name)
                if len(found) >= limit:
                    break
            if len(found) >= 2:
                break
        return list(found.items())

    def _offer_saving(
        self,
        card: ActionCard,
        what: str,
        make: Callable[[Path], Path | Rewritten | MadeFile],
        *,
        main: str = "Make it",
        extra: Sequence[tuple[str, Callable[..., object]]] = (),
        skeleton: tuple[Shape, int] = (Shape.LINES, 2),
    ) -> None:
        """The main button makes it (shown beside the chat, Download from there), or
        Cancel. `skeleton` is the shape of the result shown while it is made."""
        card.offer(
            (main, lambda: self._save(card, what, make, skeleton=skeleton), Variant.PRIMARY),
            *[(text, run, Variant.SECONDARY) for text, run in extra],
            ("Cancel", lambda: self._cancelled(card), Variant.GHOST),
        )

    def _save(
        self,
        card: ActionCard,
        what: str,
        make: Callable[[Path], Path | Rewritten | MadeFile],
        folder: Path | None = None,
        skeleton: tuple[Shape, int] = (Shape.LINES, 2),
        after: Callable[[Path], None] | None = None,
    ) -> None:
        """Make the file -- in the chat's own folder unless `folder` says -- then show it
        beside the chat, with its chip on the card (Ali, 2026-11-05: "show it on the
        right with a top button for download")."""
        where = folder or self._services.chat_files

        def saved(made: Path | Rewritten | MadeFile) -> None:
            path = made if isinstance(made, Path) else made.path
            left_out = len(made.left_out) if isinstance(made, Rewritten) else 0
            said = "Ready: it is shown beside the chat. Download keeps a copy."
            if left_out:
                said += (
                    " Left out 1 sentence the document does not say."
                    if left_out == 1
                    else f" Left out {left_out} sentences the document does not say."
                )
            card.done(said)
            card.body.addWidget(self.file_chip(path))
            if isinstance(made, MadeFile) and made.summary:
                card.line(made.summary, muted=False)
            self._kept(card, path, "report" if what.startswith("Reading the documents") else "")
            if after is not None:
                after(path)

        self._run(card, what, lambda _: make(where), saved, skeleton=skeleton, file_job=True)

    def file_chip(self, path: Path) -> FileChip:
        """The chip of a file the chat made: a click shows it beside the chat."""
        chip = FileChip(self._services, path)
        chip.opened.connect(self.show_file.emit)
        return chip

    def _kept(self, card: ActionCard, path: Path, kind: str = "") -> None:
        """A file made here: kept as an artifact of the chat, under the answer whose card
        made it, and shown beside the chat now."""
        from offline_analyzer.core.models import Artifact

        self.made.emit(Artifact(kind=kind or "document", title=path.stem, path=path), card)
        self.show_file.emit(path)

    def _search(self, plan: Plan) -> tuple[str, QWidget | None]:
        self.requested.emit("search", plan.query or plan.said)
        return f"Searching for “{plan.query or plan.said}” in Search.", None

    def _open_screen(self, plan: Plan) -> tuple[str, QWidget | None]:
        screen = plan.screen or "overview"
        # A screen by its name, or a menu entry that opens part of one (needs_review).
        is_screen = screen in {s.name.lower() for s in ScreenId}
        self.requested.emit("screen" if is_screen else "command", screen)
        return "Here it is.", None

    # --- running ------------------------------------------------------------------------

    def _run(
        self,
        card: ActionCard,
        what: str,
        work: Callable[[WorkContext], Any],
        done: Callable[[Any], None],
        *,
        show: bool = True,
        skeleton: tuple[Shape, int] = (Shape.LINES, 2),
        file_job: bool = False,
    ) -> None:
        """`work` in the background, the card saying so. A `file_job` makes or changes
        a file: while one runs, the chat holds a further change to the open document
        until its new version shows (files_ready)."""
        if show:
            card.working(f"{what}…", skeleton=skeleton)
        worker = Worker(work, title=what, parent=self)

        def finished(result: Any) -> None:
            if isValid(card):
                done(result)
            else:
                self._orphaned(result)  # the chat was left or cleared while it ran

        def failed(error: object) -> None:
            if isValid(card):
                card.done(f"That did not work: {error}", ok=False)

        worker.result.connect(finished)
        worker.error.connect(failed)
        if file_job:
            self.file_jobs += 1
            worker.finished.connect(self._file_job_done)
        self.work_started.emit(worker)
        worker.start()

    def _orphaned(self, result: Any) -> None:
        """A file made after its card was closed (New chat, another chat opened while it
        was written): kept in Artifacts all the same, so nothing made is lost."""
        from offline_analyzer.core.models import Artifact

        path = getattr(result, "path", result)
        if isinstance(path, Path) and path.is_file():
            self.made.emit(Artifact(kind="document", title=path.stem, path=path), None)

    def _file_job_done(self) -> None:
        self.file_jobs = max(0, self.file_jobs - 1)
        if not self.file_jobs:
            self.files_ready.emit()

    def _cancelled(self, card: ActionCard) -> None:
        card.done("Cancelled. Nothing changed.", ok=False)


def answer_name(text: str) -> str:
    """A file's name from an answer when no model names it: its first heading, else
    its first words."""
    import re

    for line in text.splitlines():
        heading = re.match(r"^#{1,6}\s+(.+)$", line.strip())
        if heading:
            return heading.group(1).strip(" *_")[:60]
    words = re.findall(r"[^\W_][\w'-]*", text)[:6]
    return " ".join(words) or "Answer"


#: What the template filler did, written by the model now (Ali, 2026-11-05: "i want the
#: old logic COMPLETELY GONE").
MADE_BY_THE_MODEL = frozenset(
    {Intent.WRITE_DOCUMENT, Intent.DESIGN_TEMPLATE, Intent.EXTRACT_TEMPLATE}
)
#: What there is no card for any more: the chat answers it in words.
ANSWERED_NOW = frozenset({Intent.FILL_FROM_LIST, Intent.ADD_TEMPLATE})
#: Under a document being written: the look chosen for it.
_STYLE_NOTES = {
    "styled": "Styled",
    "house": "In your house style",
    "plain": "Plain: Word's own look",
}
_MADE_NOUNS = {
    "docx": "a Word document",
    "pdf": "a PDF",
    "pptx": "a presentation",
    "md": "a Markdown file",
    "txt": "a text file",
    "html": "a web page",
}
#: Kinds of document offered when asked what it can write.
_KINDS_OFFERED = 10


def _article(title: str) -> str:
    return "an" if title[:1].lower() in "aeiou" else "a"


def _made_up(delivery: Any, brief: str) -> bool:
    """A sample asked for ("a cv with fake content"): nothing of the person's to ask for."""
    builder = getattr(delivery, "builder", None)
    return bool(
        builder is not None
        and builder.is_sample(brief)
        and not builder.wants_own_details(brief)  # "... but my own info": asked for
    )


#: The details that are a person's own: kept in memory when given, used when asked.
_PERSONAL = ("full_name", "email", "phone", "location", "address", "links", "linkedin", "github")


def _remembered_details(services: Any, empty: list[Any]) -> str:
    """ "My details:" lines for the empty fields the assistant remembers (a CV's name,
    email, phone ...), or "" when it remembers none of them."""
    profile = getattr(services, "user_profile", None)
    if profile is None:
        return ""
    known = {e.key.casefold(): e for e in profile.entries()}
    known.update({e.label.casefold(): e for e in profile.entries()})
    lines = []
    for field in empty:
        name = str(field[0] if isinstance(field, tuple) else field)
        label = name.split(".")[-1].replace("_", " ")
        entry = known.get(name.casefold()) or known.get(label.casefold())
        if entry is not None and isinstance(entry.value, str) and entry.value.strip():
            lines.append(f"- {name}: {entry.value}")
    return "My details:\n" + "\n".join(lines) if lines else ""


def remember_details(services: Any, message: str) -> list[str]:
    """The person's own details answered in the box ("My details:\n- Email: ..."),
    remembered for next time (Settings → Memory); the labels kept."""
    profile = getattr(services, "user_profile", None)
    if profile is None or not message.startswith("My details:"):
        return []
    kept = []
    for line in message.splitlines()[1:]:
        label, _, value = line.lstrip("- ").partition(":")
        label, value = label.strip(), value.strip()
        key = "_".join(label.casefold().split())
        if key in ("name", "your_name"):
            key = "full_name"
        if not value or value.casefold() in ("(skipped)", "skip", "no", "none", "no links"):
            continue
        if key in _PERSONAL:
            try:
                profile.set(key, label, value)
            except ValueError:
                continue
            kept.append(label)
    return kept
