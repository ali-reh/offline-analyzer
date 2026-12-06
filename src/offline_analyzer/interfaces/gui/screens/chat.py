"""The Ask screen: questions answered from the documents, with the pages they came from.

A conversation, top to bottom: each question, its answer as the model writes it, and
the passages the answer cites as links that open the document at that page.

The answer is written on a worker. Its words reach this thread through a queued
signal, and no widget is touched anywhere else. Stop ends an answer where it is; New
chat starts another one. Scope narrows what is asked about: everything, the documents
picked in Documents or Search, or one category.

Conversations are saved as they happen, and the list on the left reopens one with its
answers and the pages they cited. A question is saved when it is asked and its answer
when it is finished, so a chat that was interrupted keeps what it had.
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.core.models import (
    AnswerTable,
    ChatAnswer,
    ChatAttachment,
    ChatSession,
    ChatTrace,
    ChatTurn,
    ContextChunk,
    DocumentStatus,
    SearchFilters,
)
from offline_analyzer.core.ports import ChatMessage
from offline_analyzer.interfaces.gui.i18n import exact, t
from offline_analyzer.interfaces.gui.screens.artifacts_gallery import (
    ArtifactsPage,
    Item,
)
from offline_analyzer.interfaces.gui.screens.base import EmptySpec, Screen, describe_error
from offline_analyzer.interfaces.gui.screens.chat_actions import (
    ANSWERED_NOW,
    FORMAT_NAMES,
    MADE_BY_THE_MODEL,
    ChatActions,
)
from offline_analyzer.interfaces.gui.screens.chat_home import ChatHome
from offline_analyzer.interfaces.gui.screens.chat_pages import (
    ProjectPage,
    ProjectsPage,
)
from offline_analyzer.interfaces.gui.screens.chat_result import ResultTable
from offline_analyzer.interfaces.gui.screens.chat_sidebar import ChatSidebar
from offline_analyzer.interfaces.gui.screens.common import short_date
from offline_analyzer.interfaces.gui.screens.file_panel import FilePanel
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.library import document_rows
from offline_analyzer.interfaces.gui.selection import DocumentSelection, documents_count
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.fonts import set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    BannerKind,
    Button,
    Card,
    FilterChip,
    Icon,
    IconButton,
    InlineBanner,
    Label,
    LinkButton,
    MessageBox,
    Status,
    Toast,
    Variant,
    dialogs,
    icon,
    isolate,
)
from offline_analyzer.interfaces.gui.widgets.question_sheet import QuestionSheet
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, Skeleton
from offline_analyzer.interfaces.gui.widgets.text import has_rtl
from offline_analyzer.interfaces.gui.workers import WorkContext, Worker
from offline_analyzer.services.assistant import AnswerFormat, Intent, Plan
from offline_analyzer.services.chat_attachments import ATTACHMENT
from offline_analyzer.services.chat_service import NOT_FOUND, question_language
from offline_analyzer.services.interview import Asking, answers_message

#: The scope option for the documents picked in Documents and Search.
SELECTED = "Selected documents"
#: Not searchable by meaning yet: the import has not reached its index stage.
_NOT_READY = {DocumentStatus.DISCOVERED, DocumentStatus.EXTRACTED, DocumentStatus.CHUNKED}
logger = logging.getLogger(__name__)

#: Most characters of attached files given as a document's notes (about 3,000 tokens).
ATTACHED_NOTES = 12_000

#: A source link longer than this ends in "…", with the whole title as its tooltip.
_TITLE_CHARS = 60
#: How wide the list of saved chats is. Fixed: the conversation takes the rest, and a
#: long first question elides rather than widening the column it is listed in.
_LIST_WIDTH = 248
#: How many chats the list shows. Older ones are still saved and still searchable from
#: the database; a sidebar is not where a year of them belongs.
_LIST_SHOWN = 50

#: Said when a question reaches a chat with no language model to answer it.
NO_MODEL_ANSWER = (
    "I can't answer questions on this computer: the language model is not running. "
    "I can still import, organize, export and start documents -- just say what to do. "
    "Settings & health says how to start the model."
)

_INTRO = (
    "Ask anything about your documents, in English, Arabic or French. Each answer "
    "names the pages it comes from: open one to check it. Ask a follow-up and it "
    "remembers what you were talking about."
)


#: A piece written for the person -- a letter, an email -- not an answer read from pages:
#: it cites none, and is not warned about (Ali, 2026-11-09, a cover letter from his CV).
_WRITTEN_PIECE = re.compile(
    r"(?im)^\s*(?:\*\*)?(?:dear\b|to whom it may concern|sincerely|yours (?:sincerely|faithfully)"
    r"|best regards|kind regards)"
)


@dataclass(frozen=True)
class _Library:
    documents: int
    categories: list[str]
    not_ready: int
    #: "Last import: 14 Sep 2026, 14 imported", or "" before the first.
    last_import: str = ""
    needs_review: int = 0


@dataclass(frozen=True)
class _FileAnswer:
    """An answer asked for as a file too ("... in a Word file"): the answer, and the
    format it is saved in once it is shown."""

    answer: ChatAnswer
    file_format: AnswerFormat


#: Told to the model when its answer is saved as a file: write the thing itself.
_AS_FILE = (
    "This answer is saved as {name} for the person: write the content itself, ready to "
    "keep (headings and lists are welcome), and never say you cannot make or send files -- "
    "the app saves it."
)


@dataclass
class _Answering:
    """An answer being written, and the chat it belongs to.

    It outlives the view. `turn` is the widget showing it, and is None whenever that
    chat is not the one on screen -- the text still arrives and is still saved.
    """

    id: int  # what the relay stamps on each piece
    session_id: str | None  # the chat it will be saved to; None without a repository
    question: str
    worker: Worker
    #: What the answer does inside, filled while it is written and saved with it
    #: (0020_chat_signal.sql): its route, its passages, its calls.
    trace: ChatTrace
    turn: _Turn | None = None
    #: Everything streamed so far, so reopening the chat shows the part written.
    text: str = ""
    #: Until the first word: what it is doing, and since when -- for a chat reopened
    #: while it waits.
    step: str = ""
    asked_at: float = 0.0


class _Relay(QObject):
    """Words of an answer, from the worker's thread to the UI thread: (answer, words)."""

    piece = Signal(int, str)
    #: What the answer is doing before its first word: (answer, ChatStep).
    step = Signal(int, object)


#: While an answer is on its way, after the first few seconds: things the app does
#: that are worth knowing, one at a time. Every one of them is true of this app.
TIPS = (
    "Double-click Documents on the left to clear every filter and start the list over.",
    "Right-click a document for Open, Ask about it, Change category and more.",
    "Ask about it, on a document, starts a chat that answers from that document only.",
    "Ctrl+A in Documents picks every document shown, for export.",
    "Two records of one person? Merge them on the Entities screen, and chat counts them as one.",
    "A thumbs-down on a wrong answer is kept, to measure answers and improve them.",
    "Ctrl+F searches the screen you are on.",
    "Summarize again, in a document's More menu, writes its summary anew in the "
    "language Settings asks for.",
    "Questions that gather from every document -- how many, which ones -- take longer: "
    "the model goes through each passage.",
)
#: Seconds before the first tip, and between tips.
TIP_SECONDS = 8


def step_text(kind: str, titles: Sequence[str] = ()) -> str:
    """What an answer is doing, as the waiting line says it."""
    if kind == "searching":
        return "Searching your documents"
    if kind == "reading":
        if not titles:
            return "Nothing in your documents matched; answering without them"
        shown = ", ".join(titles[:3])
        more = f" and {len(titles) - 3} more" if len(titles) > 3 else ""
        noun = "document" if len(titles) == 1 else "documents"
        return f"Reading {len(titles)} {noun}: {shown}{more}"
    if kind == "thinking":
        return "Thinking it through, passage by passage"
    if kind == "writing":
        return "Writing the answer"
    return "Understanding your question"


def arabic_request(text: str) -> bool:
    """Whether a request is mostly Arabic: its primary language decides the sides."""
    return question_language(text) == "ar"


def on_the_right(*, question: bool, arabic: bool) -> bool:
    """Where a turn sits. In English the question is on the right and the answer on
    the left; in Arabic, read from the right, the other way round."""
    return question != arabic


#: Right-to-left isolate and its end (UAX #9): what is between them is laid out right to
#: left, whatever letter it starts with and whichever way the window runs.
_RLI, _PDI = chr(0x2067), chr(0x2069)


class _SourceLink(LinkButton):
    """A source under an answer, cut short with "…" when the column is narrow -- beside
    a file shown on the right, a long title pushed the whole conversation past its edge.
    The whole of it stays its text and its tooltip.

    A line with Arabic in it -- an Arabic title, or the Arabic interface's «صفحة» -- is
    laid out right to left whatever it starts with: "[3] ar-05 بيروت…" read left to right
    under an Arabic answer (Ali's hand test, 2026-11-11). And it asks for the width of
    the whole line, not of what it shows: once cut it asked for the cut text's width,
    so every source stayed at "[1] a…" in a column with room for all of it."""

    def __init__(self, text: str) -> None:
        self._whole = text
        self._line = t(text)  # as it is shown: in the interface's language
        super().__init__(text, small=True)
        # As wide as its line and no wider, and narrower when the column is: a button's
        # own policy (fixed) would hold the conversation open to its longest title.
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def text(self) -> str:
        return self._whole

    def _direct(self, text: str) -> None:
        shown = t(text)
        rtl = has_rtl(shown)
        self._plain = shown
        self.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        )
        Button.setText(self, f"{_RLI}{shown}{_PDI}" if rtl else shown)

    def _text_width(self, text: str) -> int:
        return self.fontMetrics().size(Qt.TextFlag.TextShowMnemonic, text).width()

    def _chrome(self) -> int:
        """What the button adds around its text: padding, border, the focus frame."""
        hint = LinkButton.sizeHint(self).width()
        return max(hint - self._text_width(QPushButton.text(self)), 0)

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        # With "&" doubled, as the button is given it: measured as it stands, a title's
        # "&" is taken for a mnemonic mark and left out, the line comes out a letter
        # short, and what is cut for it is the page number.
        hint.setWidth(self._chrome() + self._text_width(self._line.replace("&", "&&")))
        return hint

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        hint.setWidth(min(hint.width(), _LINK_LEAST))
        return hint

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        room = max(event.size().width() - self._chrome(), _LINK_LEAST // 2)
        shown = self.fontMetrics().elidedText(self._line, Qt.TextElideMode.ElideRight, room)
        if shown != self._plain:
            self._direct(shown)


#: The narrowest a source link gets before its title is cut.
_LINK_LEAST = 160
#: The most lines of one answer the page draws. A label is laid out whole, and again at
#: every resize and every new message: 4,378 lines took three seconds each time, and the
#: window stopped responding (Ali's test of the archive, 2026-11-11). Answers that long
#: are lists read from the documents' tables; they come with their opening and a file
#: (ChatAnswer.whole), and this is for the ones saved before that, and whatever else.
_PAGE_LINES = 400


def _page_of(text: str) -> str:
    """`text` as the page shows it: all of it, or its opening and how much more there is."""
    lines = text.split(chr(10))
    if len(lines) <= _PAGE_LINES:
        return text
    more = t(f"... {len(lines) - _PAGE_LINES} more lines are not shown here.")
    return chr(10).join([*lines[:_PAGE_LINES], "", more])


class _Turn(Card):
    """One question, or one answer and its sources."""

    def __init__(self, speaker: str, text: str = "") -> None:
        super().__init__()
        # Who speaks is the side it sits on -- the person's on the right, the
        # assistant's on the left -- not a "You" / "Answer" line over each turn (Ali,
        # 2026-11-05); a screen reader still says it. As in Claude: the person's words
        # in a soft bubble, the assistant's on the page itself.
        self.setAccessibleName(speaker)
        self.setProperty("turn", "user" if speaker == "You" else "assistant")
        self._written = text
        # An answer is the model's Markdown -- tables, lists, bold -- shown laid
        # out; what the person typed is shown exactly as they typed it.
        self._markdown = speaker == "Answer"
        #: Which side of the conversation it sits on (set when it is added).
        self.right = False
        # A purely Arabic message on the right, as a conversation in Arabic reads; one
        # with English or French in it on the left, like the rest of the app. Shown as
        # written: the person's words (a start card's request in the interface language)
        # and the answers -- no catalog pattern changes them.
        shown = exact(text) if speaker == "You" else text
        self.text = Label(shown, TYPE.body, wrap=True, pure_arabic_right=True, translate=False)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if self._markdown and text:
            self.text.set_markdown(_page_of(text))
        self.body.addWidget(self.text)
        # Until the first word: the shape of the answer to come, then what it is doing,
        # for how long, and a tip.
        self.skeleton = Skeleton(Shape.LINES, 3)
        self.skeleton.hide()
        self.body.addWidget(self.skeleton)
        self.status = Label("", TYPE.small, tone="muted", wrap=True)
        self.tip = Label("", TYPE.small, tone="subtle", wrap=True)
        for label in (self.status, self.tip):
            label.hide()
            self.body.addWidget(label)
        self._step = step_text("understanding")
        self._since = 0.0
        self._ticks = 0
        self._tips = random.sample(range(len(TIPS)), len(TIPS))
        self._clock = QTimer(self)
        self._clock.setInterval(400)
        self._clock.timeout.connect(self._tick)

    @property
    def waiting(self) -> bool:
        return self._clock.isActive()

    def wait(self, step: str | None = None, *, since: float | None = None) -> None:
        """Show what the answer is doing until its first word: the step, a count of
        the seconds, dots that move, and after a few seconds a tip. `since` is when
        it was asked (time.monotonic), for a chat reopened mid-answer."""
        self._step = step or self._step
        self._since = time.monotonic() if since is None else since
        self.text.setVisible(bool(self._written))  # no empty line above the wait
        self.skeleton.show()
        self.status.show()
        self._clock.start()
        self._tick()

    def show_step(self, step: str) -> None:
        self._step = step
        if self.waiting:
            self._tick()

    def _tick(self) -> None:
        self._ticks += 1
        seconds = int(time.monotonic() - self._since)
        dots = "." * (self._ticks % 4)
        self.status.setText(f"{self._step} · {seconds} s {dots}")
        if seconds >= TIP_SECONDS:
            tip = TIPS[self._tips[(seconds // TIP_SECONDS - 1) % len(TIPS)]]
            self.tip.setText(f"While you wait: {tip}")
            self.tip.show()

    def _done_waiting(self) -> None:
        self._clock.stop()
        self.text.show()
        self.skeleton.hide()
        self.status.hide()
        self.tip.hide()

    def add(self, piece: str) -> None:
        self._done_waiting()
        self._written += piece
        self._show(self._written)

    def finish(self, text: str) -> None:
        self._done_waiting()
        self._written = text
        self._show(text)

    def _show(self, text: str) -> None:
        if self._markdown:
            self.text.set_markdown(_page_of(text))
        else:
            self.text.setText(text)

    def note(self, text: str) -> None:
        self._done_waiting()
        self.body.addWidget(Label(text, TYPE.small, tone="muted", wrap=True))

    def offer_rating(self, rating: int | None, rate: Callable[[int | None], bool]) -> None:
        """Thumbs under an answer (trainplan.md Phase 7): the only signal there is of
        an answer that was wrong -- a stopped or failed one is never saved. `rate`
        records one, or None to take it back, and says whether it could."""
        self._rate, self._rating = rate, rating
        row = QHBoxLayout()
        row.setSpacing(SPACE.xxs)
        self.thumbs_up = IconButton(Icon.THUMBS_UP, "Good answer", compact=True)
        self.thumbs_down = IconButton(Icon.THUMBS_DOWN, "Wrong answer", compact=True)
        for button, value in ((self.thumbs_up, 1), (self.thumbs_down, -1)):
            button.setCheckable(True)
            button.clicked.connect(lambda _=False, value=value: self._rated(value))
            row.addWidget(button)
        row.addStretch(1)
        self.body.addLayout(row)
        self._show_rating()

    def _rated(self, value: int) -> None:
        # The same thumb again takes it back: a rating is a choice, not a tally.
        wanted = None if self._rating == value else value
        if self._rate(wanted):
            self._rating = wanted
        self._show_rating()

    def _show_rating(self) -> None:
        for button, value, name in (
            (self.thumbs_up, 1, Icon.THUMBS_UP),
            (self.thumbs_down, -1, Icon.THUMBS_DOWN),
        ):
            chosen = self._rating == value
            button.setChecked(chosen)
            button.setIcon(icon(name, COLOR.accent_strong if chosen else COLOR.text_muted))
            button.setAccessibleDescription("chosen" if chosen else "")


class _SessionRow(QFrame):
    """One saved chat in the list: what it was first asked, when it was last used, and
    the way to delete it."""

    #: Delete this chat, by id. The row does not delete it itself: the screen owns the
    #: repository, and deleting the open chat has to clear the conversation too.
    delete_requested = Signal(str)

    def __init__(self, session: ChatSession) -> None:
        super().__init__()
        self.session_id = session.id
        # A line of the sidebar's Recents, as in Claude: its name, small; when it was
        # last used in its tooltip (Ali, 2026-11-05: "make the left sidebar font smaller").
        self.setProperty("recentRow", True)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE.xs, SPACE.xxs, SPACE.xxs, SPACE.xxs)
        row.setSpacing(SPACE.xxs)
        # A long name ends in "…" with the whole of it in the tooltip: one chat's name
        # must not widen the column every other one is listed in.
        self.title = Label(session.label, TYPE.small, elide=True)
        row.addWidget(self.title, 1)
        self.setToolTip(f"{session.label}\nLast used {short_date(session.updated_at)}")
        delete = IconButton(Icon.CLOSE, f"Delete the chat {session.label}", compact=True)
        delete.clicked.connect(lambda: self.delete_requested.emit(self.session_id))
        row.addWidget(delete)
        self.setAccessibleName(f"{session.label}, last used {short_date(session.updated_at)}")

    def set_current(self, current: bool) -> None:
        self.setProperty("current", current)
        self.style().unpolish(self)
        self.style().polish(self)


class ChatScreen(Screen):
    #: A cited passage was opened: (document id, page).
    open_document = Signal(str, int)
    #: Files to import, picked from the chat (Add documents): the window runs
    #: the import the way the Import screen does.
    import_files = Signal(list)
    #: A card's confirmed action that the window carries out: (what, detail). See
    #: ChatActions.requested.
    action_requested = Signal(str, object)

    loading_text = "Getting your library ready to ask"
    loading_skeleton = ((Shape.LINES, 3),)

    def __init__(self, services: AppServices, selection: DocumentSelection) -> None:
        super().__init__(
            ScreenId.CHAT,
            "Ask about your documents, or say what to do: import, organize, export, write a "
            "document.",
        )
        self._services = services
        self._selection = selection
        self._history: list[ChatMessage] = []
        #: Answers still being written, by id. One per chat at most, any number of
        #: chats: leaving a chat no longer stops the answer it was waiting for.
        self._running: dict[int, _Answering] = {}
        self._answer: _Turn | None = None
        self._answer_id = 0
        #: The saved chat this conversation is, once something has been asked in it.
        self._session_id: str | None = None
        #: The files attached to the chat on screen (for it only, never imported),
        #: and the chats whose files are still being read.
        self._attachments: list[ChatAttachment] = []
        self._reading: set[str] = set()
        #: One document the chat was opened about (Documents' Ask about it), as (id,
        #: the scope's label for it); and the library's categories, the other scopes.
        self._only: tuple[str, str] | None = None
        self._categories: list[str] = []
        self._sessions: list[ChatSession] = []
        self._rows: list[_SessionRow] = []
        # Rebuilding the list moves the current row, which would otherwise read as a
        # click and reopen the chat that is already open.
        self._relisting = False
        self._relay = _Relay(self)
        self._relay.piece.connect(self._on_piece, Qt.ConnectionType.QueuedConnection)
        self._relay.step.connect(self._on_step, Qt.ConnectionType.QueuedConnection)

        # Claude's design (Ali, 2026-11-05): no screen header -- the chat's name over
        # the conversation, New chat and the rest in the sidebar.
        self.header.hide()
        self.rename_button = Button("Rename", Variant.GHOST, compact=True)
        self.rename_button.setToolTip("Give this chat a name of your own.")
        self.rename_button.setEnabled(False)
        self.rename_button.clicked.connect(self.start_rename)
        self.chat_title = Label("New chat", TYPE.strong, elide=True)
        self.project_label = Label("", TYPE.small, tone="muted", elide=True)
        #: The project the chat on screen is in, if any.
        self._project_id: str | None = None
        #: Chats named by the AI already (or tried), so each is named once.
        self._named: set[str] = set()
        #: Chats being named now, so an answer landing meanwhile asks no second time.
        self._naming: set[str] = set()
        #: Each chat's last answer and its question, since the window opened.
        self._answers: dict[str, tuple[str, str]] = {}
        self._search = ""

        self.scope = FilterChip("Scope", [SELECTED], multiple=False, any_label="all documents")
        self.scope.setToolTip(
            "What answers come from: every document, the documents selected in "
            "Documents or Search, or one category."
        )

        self._banner_slot = QVBoxLayout()
        self._banner_slot.setContentsMargins(0, 0, 0, 0)
        self.body.addLayout(self._banner_slot)

        self._turns = QWidget()
        self._column = QVBoxLayout(self._turns)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(SPACE.sm)
        self._column.addStretch(1)
        # The start page (the redesign): a greeting, the library at a glance, and four
        # ways to start, each sending its request to this chat.
        self.intro = ChatHome()
        self.intro.start.connect(self.ask)
        self.intro.review.connect(lambda: self.action_requested.emit("command", "needs_review"))
        # What the chat does when asked to do something (chat_actions.py).
        self.chat_actions = ChatActions(services, self, selection)
        if services.assistant is not None:
            services.assistant.set_editor(self._edits_open_document)
            services.assistant.set_artifacts(self._artifact_files)
        self.chat_actions.requested.connect(self.action_requested.emit)
        self.chat_actions.work_started.connect(self.work_started.emit)
        self.chat_actions.made.connect(self._made)
        self.chat_actions.ask_user.connect(self._ask_user)
        #: Changes to the open document held while its new version is made.
        self._held: list[str] = []
        self.chat_actions.files_ready.connect(self._send_held)
        # A file the chat made, shown on the right with Download (Ali, 2026-11-05).
        self.file_panel = FilePanel(services)
        self.file_panel.work_started.connect(self.work_started.emit)
        self.chat_actions.show_file.connect(self.show_file)
        self.chat_actions.show_preview.connect(self._show_preview)
        # A request picked from the chat's question is sent as if typed; what a card's
        # work says later (the model's question about a change) is said here.
        self.chat_actions.say.connect(self.ask)
        self.chat_actions.said.connect(self._say)
        self.chat_actions.last_answer = self._last_answer
        #: The document open in the chat: the last one made, changed or opened -- what
        #: "make the title blue" changes (Ali, 2026-11-05).
        self._current_file: Path | None = None
        self.chat_actions.current_file = lambda: self._current_file
        self._column.insertWidget(0, self.intro)
        self.conversation = QScrollArea()
        self.conversation.setWidgetResizable(True)
        self.conversation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.conversation.setAccessibleName("Conversation")
        self.conversation.setProperty("conversation", True)
        # Centred, a reading column wide, whatever the window's width.
        centred = QWidget()
        centring = QHBoxLayout(centred)
        centring.setContentsMargins(0, 0, 0, 0)
        centring.addStretch(1)
        self._turns.setMaximumWidth(METRIC.chat_column)
        centring.addWidget(self._turns, 100)
        centring.addStretch(1)
        self.conversation.setWidget(centred)

        self.chats = QListWidget()
        self.chats.setProperty("results", True)
        self.chats.setAccessibleName("Saved chats")
        self.chats.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.chats.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chats.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.chats.currentRowChanged.connect(self._open_session)
        self.chats.itemDoubleClicked.connect(lambda _: self.start_rename())
        self.chats.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.chats.customContextMenuRequested.connect(self._chat_menu)
        self.chats.setProperty("recents", True)
        self._saved = QWidget()
        saved = QVBoxLayout(self._saved)
        saved.setContentsMargins(0, 0, 0, 0)
        saved.setSpacing(0)
        self._no_chats = QWidget()
        no_chats = QVBoxLayout(self._no_chats)
        no_chats.setContentsMargins(SPACE.xs, 0, SPACE.xs, 0)
        no_chats.addWidget(
            Label(
                "Chats are saved here as you ask. Open one to pick it up again.",
                TYPE.small,
                tone="muted",
                wrap=True,
            )
        )
        saved.addWidget(self._no_chats)
        saved.addWidget(self.chats, 1)
        self._saved.hide()  # until there is a library to ask about, and chats to list
        self.sidebar = ChatSidebar(self._saved, projects=services.chat_projects is not None)
        self.sidebar.new_chat.connect(self.new_chat)
        self.sidebar.open_page.connect(self.show_page)
        self.sidebar.open_project.connect(self.show_project)
        self.sidebar.searched.connect(self._searched)
        self.sidebar.template_chosen.connect(self.use_template)
        self._refresh_templates()
        self.new_chat_button = self.sidebar.new_button

        # The pages: the conversation, and Projects, a project, Artifacts.
        self.pages = QStackedWidget()
        self.chat_page = QWidget()
        self._right = QVBoxLayout(self.chat_page)
        self._right.setContentsMargins(0, 0, 0, 0)
        self._right.setSpacing(SPACE.sm)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(SPACE.md, 0, SPACE.md, 0)
        title_row.setSpacing(SPACE.xs)
        # The project first, then the chat's name with the rest of the row (Ali,
        # 2026-11-05: a name cut short with room to spare).
        title_row.addWidget(self.project_label, 0)
        title_row.addWidget(self.chat_title, 1)
        title_row.addWidget(self.rename_button)
        self._right.addLayout(title_row)
        self._right.addWidget(self.conversation, 1)
        self.pages.addWidget(self.chat_page)
        self.projects_page = ProjectsPage(services)
        self.projects_page.open_project.connect(self.show_project)
        self.projects_page.changed.connect(self._show_pinned)
        self.project_page = ProjectPage(services)
        self.project_page.back.connect(lambda: self.show_page("projects"))
        self.project_page.start_chat.connect(self.start_project_chat)
        self.project_page.open_chat.connect(self.open_chat)
        self.project_page.changed.connect(self._show_pinned)
        self.artifacts_page = ArtifactsPage(services)
        self.artifacts_page.open_item.connect(self.open_item)
        self.artifacts_page.make.connect(self.make_new)
        self.artifacts_page.changed.connect(self._artifact_changed)
        self.artifacts_page.work_started.connect(self.work_started.emit)
        for page in (
            self.projects_page,
            self.project_page,
            self.artifacts_page,
        ):
            self.pages.addWidget(page)

        panes = QHBoxLayout()
        panes.setSpacing(SPACE.md)
        panes.addWidget(self.sidebar, 0)
        panes.addWidget(self.pages, 1)
        panes.addWidget(self.file_panel, 1)
        self.body.addLayout(panes, 1)
        self._stick_to_end = True
        bar = self.conversation.verticalScrollBar()
        bar.rangeChanged.connect(self._on_range)
        bar.valueChanged.connect(self._on_scrolled)

        ask = QHBoxLayout()
        ask.setSpacing(SPACE.sm)
        self.field = MessageBox()
        set_text_style(self.field, TYPE.body)
        # No placeholder: the theme draws placeholders below 4.5:1, for hints nobody
        # has to read. The intro above says what to type; the name and tooltip say it too.
        self.field.setAccessibleName("Your question")
        self.field.setToolTip(
            "Type a question about your documents and press Enter. Shift+Enter starts a new line."
        )
        self.field.returnPressed.connect(self.ask)
        self.upload_button = IconButton(Icon.ATTACH, "Attach files to this chat")
        self.upload_button.setToolTip(
            "Attach files to this chat only: I read them and answer from them here. They "
            "are not added to your library."
        )
        self.upload_button.clicked.connect(self.attach_files)
        self.upload_button.setVisible(
            services.chat_attachments is not None and services.chats is not None
        )
        self.field.setProperty("plainField", True)
        ask.addWidget(self.upload_button)
        ask.addWidget(self.scope)
        ask.addStretch(1)
        self.ask_button = Button("Ask", Variant.PRIMARY, icon_name=Icon.ARROW_RIGHT)
        self.ask_button.clicked.connect(self.ask)
        ask.addWidget(self.ask_button)
        self.stop_button = Button("Stop", icon_name=Icon.CLOSE)
        self.stop_button.setToolTip("Stop this answer where it is.")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.hide()
        ask.addWidget(self.stop_button)
        # The files attached to this chat, over the question field.
        self.attached_bar = QWidget()
        self._attached_row = QHBoxLayout(self.attached_bar)
        self._attached_row.setContentsMargins(0, 0, 0, 0)
        self._attached_row.setSpacing(SPACE.xs)
        self.attached_bar.hide()
        self.composer = QFrame()
        self.composer.setProperty("composer", True)
        self.composer.setMaximumWidth(METRIC.chat_column)
        boxed = QVBoxLayout(self.composer)
        boxed.setContentsMargins(SPACE.sm, SPACE.sm, SPACE.sm, SPACE.xs)
        boxed.setSpacing(SPACE.xxs)
        boxed.addWidget(self.attached_bar)
        boxed.addWidget(self.field)
        boxed.addLayout(ask)
        # The questions the chat asks before it acts rise here, over the field (Ali,
        # 2026-11-09: "a pop up from down, like the one Claude offers").
        self.question_sheet = QuestionSheet()
        self.question_sheet.setMaximumWidth(METRIC.chat_column)
        self.question_sheet.submitted.connect(self._questions_answered)
        self.question_sheet.dismissed.connect(self._questions_put_away)
        self._asking: Asking | None = None
        asking_row = QHBoxLayout()
        asking_row.setContentsMargins(SPACE.md, 0, SPACE.md, SPACE.xs)
        asking_row.addStretch(1)
        asking_row.addWidget(self.question_sheet, 100)
        asking_row.addStretch(1)
        self._right.addLayout(asking_row)
        under = QHBoxLayout()
        under.setContentsMargins(SPACE.md, 0, SPACE.md, SPACE.xs)
        under.addStretch(1)
        under.addWidget(self.composer, 100)
        under.addStretch(1)
        self._right.addLayout(under)

        # Renaming happens in place, the way the review bar asks its questions: a
        # modal box for one short name is more interruption than the name is worth.
        self._renaming = QWidget()
        renaming = QHBoxLayout(self._renaming)
        renaming.setContentsMargins(0, 0, 0, 0)
        renaming.setSpacing(SPACE.sm)
        self.rename_field = QLineEdit()
        set_text_style(self.rename_field, TYPE.body)
        self.rename_field.setAccessibleName("A name for this chat")
        self.rename_field.setToolTip("Type a name for this chat and press Enter. Esc cancels.")
        self.rename_field.returnPressed.connect(self.finish_rename)
        renaming.addWidget(self.rename_field, 1)
        self.rename_save = Button("Save", Variant.PRIMARY, icon_name=Icon.CHECK)
        self.rename_save.clicked.connect(self.finish_rename)
        renaming.addWidget(self.rename_save)
        self.rename_cancel = Button("Cancel")
        self.rename_cancel.clicked.connect(self.cancel_rename)
        renaming.addWidget(self.rename_cancel)
        self._renaming.hide()
        self._right.addWidget(self._renaming)

    # --- the library ---------------------------------------------------------

    def load(self) -> None:
        if self._services.chat is None:
            self.show_empty(self._no_model())
            return
        documents = self._services.documents

        services = self._services

        def read(_: WorkContext) -> _Library:
            stored = documents.list_all()
            run = services.import_runs.last()
            return _Library(
                documents=len(stored),
                categories=sorted({d.category for d in stored if d.category}),
                not_ready=sum(d.status in _NOT_READY for d in stored),
                last_import=(
                    f"Last import: {short_date(run.finished_at)}, {run.imported} imported."
                    if run is not None
                    else ""
                ),
                needs_review=sum(
                    row.status is Status.NEEDS_REVIEW for row in document_rows(services)
                ),
            )

        # No "empty library" page: the chat can import and write documents before
        # there is anything to ask about, so it opens on its start page either way.
        self.run(read, what=self.loading_text, on_result=self._show_library)

    def _show_library(self, library: _Library) -> None:
        self._categories = list(library.categories)
        self.intro.show_library(
            library.documents,
            len(library.categories),
            library.not_ready,
            last_import=library.last_import,
            needs_review=library.needs_review,
        )
        self.scope.set_options(self._scope_options())
        self._saved.setVisible(self._services.chats is not None)
        self._refresh_sessions(current=self._session_id)
        self._show_pinned()
        while self._banner_slot.count():
            item = self._banner_slot.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.hide()
                widget.deleteLater()
        if library.not_ready:
            count = documents_count(library.not_ready)
            self._banner_slot.addWidget(
                InlineBanner(
                    BannerKind.WARNING,
                    f"{count} not ready to ask about yet",
                    "They are still being imported, so answers may leave them out "
                    "until the import has read and indexed them.",
                    fix=Action("See the import", self.open_screen(ScreenId.IMPORT)),
                )
            )

    def empty_spec(self) -> EmptySpec:
        return EmptySpec(
            Icon.CHAT,
            "Nothing to ask about yet",
            "Import documents first. Once they are read, ask about them here and each "
            "answer shows the pages it came from.",
            primary=Action("Import documents", self.open_screen(ScreenId.IMPORT)),
        )

    def _no_model(self) -> EmptySpec:
        return EmptySpec(
            Icon.CHAT,
            "Asking needs a language model",
            "None is available on this machine, so questions cannot be answered. "
            "Settings & health says what is missing and how to add it.",
            primary=Action("Open Settings & health", self.open_screen(ScreenId.SETTINGS)),
        )

    # --- asking ----------------------------------------------------------------

    @property
    def answering(self) -> bool:
        """Whether the chat on screen is waiting for an answer. Another chat may be
        waiting for one too; this is about this one."""
        return self._current() is not None

    def _current(self) -> _Answering | None:
        """The answer being written for the chat on screen, if there is one."""
        return next(
            (run for run in self._running.values() if run.session_id == self._session_id),
            None,
        )

    def ask(self, question: str | None = None, *, planned: Plan | None = None) -> None:
        """Ask `question`, or what is in the field.

        One answer at a time per chat. A chat already waiting for one says so rather
        than dropping the question in silence; another chat can be asked meanwhile,
        and both answers arrive wherever you happen to be.
        """
        text = (question if isinstance(question, str) else self.field.text()).strip()
        chat, assistant = self._services.chat, self._services.assistant
        if text and self.question_sheet.isVisible():
            self._questions_put_away()  # answered another way: a card's button, typed
        if self.answering:
            Toast.show_in(self, "This chat is still answering. Press Stop, or ask in a new chat.")
            return
        if not text or (chat is None and assistant is None):
            return
        if (
            self.chat_actions.file_jobs
            and self._current_file is not None
            and assistant is not None
            and assistant.changes_open_document(text)
        ):
            # A change sent while the new version is still being made goes to that new
            # version, once it shows -- not to the one before (Ali, 2026-11-05: a change
            # went to v3 while v4 was being made).
            self._held.append(text)
            self.field.clear()
            Toast.show_in(self, "Still making the new version: this change goes to it next.")
            return
        filters = self._filters()
        if filters is None:
            return
        # A chat in a project answers from the project's files and follows its
        # instructions (Ali, 2026-11-05: projects as in Claude).
        instructions = ""
        store = self._services.chat_projects
        project = store.get(self._project_id) if store and self._project_id else None
        if project is not None:
            instructions = project.instructions
            if project.document_ids:
                filters = SearchFilters(document_ids=list(project.document_ids))
        if self._session_id is not None and self._session_id in self._reading:
            Toast.show_in(self, "Your attached files are still being read. Ask again in a moment.")
            return
        attached = [a for a in self._attachments if not a.error]
        # What "fill it" can mean: every file sent, read or not -- a Word template can
        # be filled even when the chat could not read it.
        sent = [(a.name, a.path) for a in self._attachments]
        waiting = [a for a in self._attachments if a.message_seq is None]
        fresh = [a.id for a in waiting if not a.error]
        self.field.clear()
        self.intro.hide()
        self.cancel_rename()
        asked_turn = _Turn("You", text)
        self._add_turn(asked_turn, text)
        # Saved now, not when the answer lands: a question whose answer failed or was
        # stopped was still asked, and the chat it started should still be there.
        session_id, seq = self._remember(ChatTurn(role="user", content=text))
        if waiting and seq is not None and self._services.chat_attachments is not None:
            # The files go with this message (Ali, 2026-11-03), shown in it; the box
            # is clear for the next.
            self._services.chat_attachments.send_with(waiting, seq)
            self._attachments = [
                a.model_copy(update={"message_seq": seq}) if a.message_seq is None else a
                for a in self._attachments
            ]
            self._show_sent(asked_turn, [a for a in self._attachments if a.message_seq == seq])
            self._show_attachments()
        turn = _Turn("Answer")
        self._add_turn(turn, text)
        self._answer = turn
        self._answer_id += 1
        answer_id, history, relay = self._answer_id, list(self._history), self._relay
        focus = self._focus()
        current = self._current_file.name if self._current_file is not None else None
        trace = ChatTrace()

        def work(context: WorkContext) -> ChatAnswer | Plan | _FileAnswer:
            if planned is not None:
                return planned  # asked by a click (a template picked), not in words

            def on_token(piece: str) -> None:
                context.check()  # Stop lands at the next word
                relay.piece.emit(answer_id, piece)

            # One chat for everything (the redesign): asked to do something -- import,
            # organize, export, write or design a template -- it answers with a card.
            # A message sent with files is about those files. The files sent before
            # are what "fill it" means.
            # ... unless it asks for a document made from them ("make a presentation
            # from this"): that is the assistant's to do.
            making = (
                assistant is not None
                and bool(fresh)
                and (
                    assistant.understood(text, history).intent
                    in (Intent.MAKE_DOCUMENT, *MADE_BY_THE_MODEL)
                    or assistant.asks_document(text)
                )
            )
            as_file: AnswerFormat | None = None
            waiting = self.chat_actions.template_waiting()
            if waiting is not None and _gives_details(text):
                # The details for the template picked: written in it.
                return Plan(
                    Intent.MAKE_DOCUMENT,
                    text,
                    brief=f"{waiting}\n\nWhat they told me:\n{text}",
                )
            if assistant is not None and (not fresh or making):
                plan = assistant.plan(text, history, sent, focus=focus, current=current)
                # A list filled, a file kept as a template: no place for them any more
                # (the old template logic, gone): the chat answers in words.
                if plan.intent is not Intent.ASK and plan.intent not in ANSWERED_NOW:
                    return plan
                as_file = plan.answer_as
            if chat is None:
                return ChatAnswer(text=NO_MODEL_ANSWER)
            told = instructions
            if as_file is not None:
                told = "\n".join(
                    part
                    for part in (instructions, _AS_FILE.format(name=FORMAT_NAMES[as_file]))
                    if part
                )
            answer = chat.ask(
                text,
                history=history,
                filters=filters,
                on_token=on_token,
                trace=trace,
                on_step=lambda step: relay.step.emit(answer_id, step),
                attached=attached,
                fresh=fresh,
                instructions=told,
            )
            return answer if as_file is None else _FileAnswer(answer, as_file)

        worker = Worker(work, title="Answering a question", parent=self)
        self._running[answer_id] = _Answering(
            id=answer_id,
            session_id=session_id,
            question=text,
            worker=worker,
            trace=trace,
            turn=turn,
            step=step_text("understanding"),
            asked_at=time.monotonic(),
        )
        turn.wait(since=self._running[answer_id].asked_at)
        worker.result.connect(lambda result: self._answered(answer_id, result))
        worker.error.connect(lambda error: self._failed(answer_id, error))
        worker.cancelled.connect(lambda: self._stopped(answer_id))
        worker.finished.connect(lambda: self._idle(answer_id))
        self._show_busy()
        # Listed under Tasks running while it answers, so nothing runs out of sight;
        # quiet when it ends -- the answer appearing is the news, and a "Done" toast
        # would sit over the question field.
        worker.quiet = True
        self.work_started.emit(worker)
        worker.start()

    def stop(self) -> None:
        """Stop the answer this chat is waiting for. Another chat's keeps going."""
        running = self._current()
        if running is not None:
            running.worker.cancel()

    def has_chat(self) -> bool:
        """Whether a conversation is open (one was started or picked since the app
        opened)."""
        return self._session_id is not None

    def toast_clearance(self) -> int:
        """The field and the question box over it, from the window's bottom: a toast
        floats above them, never over what is being typed."""
        window = self.window()
        tops = [
            widget.mapTo(window, widget.rect().topLeft()).y()
            for widget in (self.question_sheet, self.composer)
            if widget.isVisible()
        ]
        return window.height() - min(tops) if tops else 0

    def new_chat(self) -> None:
        """Start another conversation. This one is saved and stays in the list, and an
        answer it is still waiting for keeps being written and will be there."""
        self._questions_put_away()
        self._detach()
        self.file_panel.close_panel()
        self._current_file = None
        self._project_id = None
        self.chat_actions.forget_template()
        # The chat gone first, then the title: shown before, it was the last chat's
        # name over the new one (Ali, 2026-11-09).
        self._session_id = None
        self._show_title()
        self.show_page("chat")
        self._attachments = []
        self._show_attachments()
        self.rename_button.setEnabled(False)
        self._select_row(None)
        self.intro.show()
        self.field.setFocus()

    def show_chats(self) -> None:
        """Chat → Recent chats: the list of saved chats, with the keyboard in it."""
        self._refresh_sessions(current=self._session_id)
        if self._sessions:
            self._saved.show()
            self.chats.setFocus()
        else:
            Toast.show_in(self.window(), "No saved chats yet: ask something to start one.")

    def _detach(self) -> None:
        """Take down the conversation on screen, leaving the saved chats alone -- and
        leaving any answer still being written alone too.

        It used to stop the answer and throw away what had arrived. The question was
        left in the list with nothing under it, and nothing brought it back.
        """
        self.cancel_rename()
        for running in self._running.values():
            running.turn = None  # its widget is about to go; the text keeps arriving
        self._answer = None
        self._history.clear()
        while self._column.count() > 1:  # all but the closing stretch
            item = self._column.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                if widget is self.intro:
                    continue
                widget.hide()
                widget.deleteLater()
        self._column.insertWidget(0, self.intro)
        self._show_busy()

    # --- saved chats ----------------------------------------------------------

    def _remember(
        self, turn: ChatTurn, session_id: str | None = None, trace: ChatTrace | None = None
    ) -> tuple[str | None, int | None]:
        """Save one turn and return the chat it went to, and its row.

        `session_id` names that chat, for an answer landing after the reader has moved
        on; without it the turn goes to the chat on screen, starting one if this is its
        first question. A set of services with no chat repository saves nothing and
        shows no list: the screen is otherwise exactly as it was.
        """
        chats = self._services.chats
        if chats is None:
            return None, None
        target = session_id
        if target is None:
            if self._session_id is None:
                self._session_id = chats.create_session(project_id=self._project_id).id
                self.rename_button.setEnabled(True)
            target = self._session_id
        seq = chats.append(target, turn, trace=trace)
        self._refresh_sessions(current=self._session_id)
        if turn.role == "assistant" and target not in self._named:
            self._name_chat(target)
        return target, seq

    def _offer_rating(self, turn: _Turn, seq: int | None, rating: int | None = None) -> None:
        """Thumbs on an answer saved with what it did; none on one saved before there
        was anything to rate it against, or with no repository to save a rating to."""
        chats = self._services.chats
        if chats is None or seq is None:
            return
        turn.offer_rating(rating, lambda value: chats.rate(seq, value))

    def _refresh_sessions(self, *, current: str | None = None) -> None:
        """Read the list again and show `current` as the open one."""
        chats = self._services.chats
        if chats is None:
            return
        self._sessions = (
            chats.search_sessions(self._search, limit=_LIST_SHOWN)
            if self._search.strip()
            else chats.list_sessions(limit=_LIST_SHOWN)
        )
        self._relisting = True
        try:
            self.chats.clear()
            self._rows = []
            for session in self._sessions:
                row = _SessionRow(session)
                row.delete_requested.connect(self.delete_session)
                item = QListWidgetItem()
                # Height from the row, width from the list: a long title elides, it
                # never widens the column or scrolls it sideways.
                item.setSizeHint(QSize(0, row.sizeHint().height()))
                item.setData(Qt.ItemDataRole.AccessibleTextRole, row.accessibleName())
                self.chats.addItem(item)
                self.chats.setItemWidget(item, row)
                self._rows.append(row)
        finally:
            self._relisting = False
        self._no_chats.setVisible(not self._sessions)
        self.chats.setVisible(bool(self._sessions))
        self._select_row(current)
        self._show_title()

    def _select_row(self, session_id: str | None) -> None:
        """Mark the open chat in the list, without that reading as a click on it."""
        index = next((i for i, s in enumerate(self._sessions) if s.id == session_id), -1)
        self._relisting = True
        try:
            self.chats.setCurrentRow(index)
        finally:
            self._relisting = False
        for position, row in enumerate(self._rows):
            row.set_current(position == index)

    def _open_session(self, row: int) -> None:
        """Reopen a saved chat: its turns, the pages they cited, and the history a
        follow-up needs to make sense of "and when?"."""
        chats = self._services.chats
        if self._relisting or chats is None or not 0 <= row < len(self._sessions):
            return
        session_id = self._sessions[row].id
        if session_id == self._session_id:
            return
        session = chats.load(session_id)
        if session is None:  # deleted in another window since the list was read
            self._refresh_sessions(current=self._session_id)
            return
        self._detach()
        self._session_id = session.id
        self._project_id = session.project_id
        if session.title_source != "question":  # named by the AI or the person already
            self._named.add(session.id)
        self._show_title()
        self.show_page("chat")
        self._load_attachments()
        self.rename_button.setEnabled(True)
        asked = ""
        # The files each answer made (Ali, 2026-11-05: "when restarting i dont want this
        # rectangle to be gone keep it").
        store = self._services.chat_projects
        files = store.turn_files(session.id) if store is not None else {}
        latest = [a.path for seq in sorted(files) for a in files[seq] if a.path is not None]
        self._current_file = latest[-1] if latest and latest[-1].is_file() else None
        for turn in session.messages:
            if turn.role == "user":
                asked = turn.content
                shown = _Turn("You", turn.content)
                self._add_turn(shown, asked)
                sent = [a for a in self._attachments if a.message_seq == turn.seq]
                if sent and turn.seq is not None:
                    self._show_sent(shown, sent)
            else:
                answer = _Turn("Answer", turn.content)
                self._add_turn(answer, asked or turn.content)
                if turn.table is not None:
                    self._show_table(answer, turn.table, asked, turn.seq, session.id)
                before = answer.body.count()
                self._show_sources(answer, turn.content, turn.citations)
                if turn.table is not None and not turn.table.beside_text:
                    self._fold_sources(answer, before)
                for made in files.get(turn.seq, []) if turn.seq is not None else []:
                    if made.path is not None:
                        answer.body.addWidget(self.chat_actions.file_chip(made.path))
                self._offer_rating(answer, turn.seq if turn.rateable else None, turn.rating)
        self._history = [{"role": turn.role, "content": turn.content} for turn in session.messages]
        # An answer this chat is still waiting for: its question is already above,
        # saved when it was asked, so what is missing is the part written so far.
        running = self._current()
        if running is not None:
            running.turn = _Turn("Answer", running.text)
            asked = next((m.content for m in reversed(session.messages) if m.role == "user"), "")
            self._add_turn(running.turn, asked)
            self._answer = running.turn
            if not running.text:  # still before its first word
                running.turn.wait(running.step, since=running.asked_at)
        self.intro.setVisible(not session.messages)
        self._select_row(session.id)
        self._show_busy()
        self.field.setFocus()

    def delete_session(self, session_id: str) -> None:
        """Delete a saved chat, with Undo: a conversation is work, and the button that
        removes one sits beside every row in the list."""
        chats = self._services.chats
        if chats is None:
            return
        deleted = chats.load(session_id)  # kept whole, to put back if Undo is pressed
        files = (
            self._services.chat_attachments.list(session_id)
            if self._services.chat_attachments is not None
            else []
        )
        if deleted is None:
            self._refresh_sessions(current=self._session_id)
            return
        if not dialogs.ask(
            self,
            "Delete this chat?",
            "Its questions and answers are removed. Your documents are not touched, and "
            "you can press Undo right after.",
            yes="Yes, delete it",
            danger=True,
        ):
            return
        # Its answer has nowhere to be saved now, and appending to a deleted chat
        # breaks the foreign key, so it stops with the chat.
        for running in list(self._running.values()):
            if running.session_id == session_id:
                running.worker.cancel()
        chats.delete(session_id)
        if session_id == self._session_id:
            self.new_chat()
        self._refresh_sessions(current=self._session_id)
        Toast.show_in(self, "Chat deleted.", undo=lambda: self._restore(deleted, files))

    def _restore(self, session: ChatSession, files: Sequence[ChatAttachment] = ()) -> None:
        """Put a deleted chat back, turn by turn. Each turn keeps the time it was
        written, so the chat returns to the place in the list it was deleted from."""
        chats = self._services.chats
        if chats is None:
            return
        restored = chats.create_session(title=session.title)
        seqs: dict[int, int] = {}
        for turn in session.messages:
            seq = chats.append(restored.id, turn)
            if turn.seq is not None:
                seqs[turn.seq] = seq
        if files and self._services.chat_attachments is not None:
            self._services.chat_attachments.put_back(files, restored.id, seqs)
        self._refresh_sessions(current=self._session_id)

    def _chat_menu(self, position: QPoint) -> None:
        """Right-click on a saved chat: Rename or Delete it, as its row's buttons do."""
        item = self.chats.itemAt(position)
        if item is None:
            return
        row = self.chats.itemWidget(item)
        if not isinstance(row, _SessionRow):
            return
        menu = QMenu(self.chats)
        rename = menu.addAction("Rename")
        delete = menu.addAction("Delete")
        chosen = menu.exec(self.chats.viewport().mapToGlobal(position))
        if chosen is rename:
            self.chats.setCurrentItem(item)  # opens it: the open chat is the one renamed
            self.start_rename()
        elif chosen is delete:
            self.delete_session(row.session_id)

    # --- naming a chat --------------------------------------------------------

    def start_rename(self) -> None:
        """Rename the open chat. Nothing to rename until something has been asked."""
        if self._session_id is None:
            return
        current = next((s for s in self._sessions if s.id == self._session_id), None)
        self.rename_field.setText(current.title if current and current.title else "")
        self._renaming.show()
        self.rename_field.setFocus()
        self.rename_field.selectAll()

    def finish_rename(self) -> None:
        chats = self._services.chats
        name = self.rename_field.text().strip()
        if chats is None or self._session_id is None or not name:
            self.cancel_rename()
            return
        chats.rename(self._session_id, name)
        self.cancel_rename()
        self._refresh_sessions(current=self._session_id)
        self.field.setFocus()

    def cancel_rename(self) -> None:
        if not self._renaming.isHidden():
            self._renaming.hide()
            self.field.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Esc leaves the name alone, the way it closes anything else asked in place.
        if event.key() == Qt.Key.Key_Escape and not self._renaming.isHidden():
            self.cancel_rename()
            return
        super().keyPressEvent(event)

    def _scope_options(self) -> list[str]:
        only = [self._only[1]] if self._only is not None else []
        return [*only, SELECTED, *self._categories]

    def ask_about(self, document_id: str, title: str) -> None:
        """A new chat about one document: Documents' "Ask about it". The scope says so,
        and stays until another is chosen."""
        self.new_chat()
        self._only = (document_id, f"Only {isolate(title)}")
        self.scope.set_options(self._scope_options())
        self.scope.set_selected([self._only[1]])
        self.field.setFocus()

    def _filters(self) -> SearchFilters | None:
        chosen = self.scope.selected()
        if not chosen:
            return SearchFilters()
        if self._only is not None and chosen == [self._only[1]]:
            return SearchFilters(document_ids=[self._only[0]])
        if chosen == [SELECTED]:
            if not len(self._selection):
                Toast.show_in(
                    self, "Nothing is selected. Tick documents in Documents or Search first."
                )
                return None
            return SearchFilters(document_ids=self._selection.ids())
        return SearchFilters(categories=chosen)

    # --- the answer, as it arrives -------------------------------------------

    def _on_piece(self, answer_id: int, piece: str) -> None:
        """A word of an answer. Kept whatever chat is on screen, shown when it is this
        one: the text is what makes a reopened chat show the part already written."""
        running = self._running.get(answer_id)
        if running is None:
            return
        running.text += piece
        if running.turn is not None:
            running.turn.add(piece)
            self._follow()

    def _on_step(self, answer_id: int, step: object) -> None:
        running = self._running.get(answer_id)
        if running is None or running.text:
            return
        running.step = step_text(getattr(step, "kind", ""), getattr(step, "titles", ()))
        if running.turn is not None:
            running.turn.show_step(running.step)

    def _answered(self, answer_id: int, answer: object) -> None:
        running = self._running.get(answer_id)
        if running is None:
            return
        if isinstance(answer, Plan):
            self._acted(running, answer)
            return
        file_format: AnswerFormat | None = None
        if isinstance(answer, _FileAnswer):
            file_format = answer.file_format
            answer = answer.answer
        assert isinstance(answer, ChatAnswer)
        self._answers[running.session_id or ""] = (answer.text, running.question)
        # Saved to the chat it was asked in, which may not be the one on screen.
        _, seq = self._remember(
            ChatTurn(
                role="assistant",
                content=answer.text,
                citations=list(answer.citations),
                table=answer.table,
            ),
            session_id=running.session_id,
            trace=running.trace,
        )
        if running.turn is not None:
            running.turn.finish(answer.text)
            if answer.table is not None:
                self._show_table(
                    running.turn, answer.table, running.question, seq, running.session_id
                )
            before = running.turn.body.count()
            self._show_sources(
                running.turn, answer.text, answer.citations, offered=answer.passages_offered
            )
            if answer.table is not None and not answer.table.beside_text:
                self._fold_sources(running.turn, before)
            self._offer_rating(running.turn, seq)
            if file_format is not None and answer.text.strip():
                card = self.chat_actions.answer_file(answer.text, running.question, file_format)
                if card is not None:
                    card.setProperty("messageSeq", seq)
                    card.setProperty("sessionId", running.session_id)
                    running.turn.body.addWidget(card)
            self._follow()
        if running.session_id == self._session_id:
            # A reopened chat already has the question, read back from the database
            # with the rest of it; a chat answered where it was asked does not.
            last = self._history[-1] if self._history else None
            if not (last and last["role"] == "user" and last["content"] == running.question):
                self._history.append({"role": "user", "content": running.question})
            self._history.append({"role": "assistant", "content": answer.text})

    def _with_attached_notes(self, plan: Plan) -> Plan:
        """A document asked for "from this": the text of the files attached to the chat
        is what it is made from, after what the message says."""
        texts = [
            f"[{a.name}]\n" + "\n".join(a.pages)
            for a in self._attachments
            if a.error is None and any(page.strip() for page in a.pages)
        ]
        if not texts:
            return plan
        notes = "\n\n".join(texts)[:ATTACHED_NOTES]
        added = f"\n\nNotes:\n(from the files attached to the chat)\n{notes}"
        return replace(plan, brief=f"{plan.brief}{added}", notes=plan.notes + added)

    def _with_library_notes(self, plan: Plan) -> Plan:
        """A document asked about the library's own documents ("explain all my
        documents", "a report on invoices_q3"): made from them -- the text of the few
        named, or an overview of many from their summaries (Ali, 2026-11-09: it came
        back as a template of [brackets])."""
        if any(a.error is None and any(p.strip() for p in a.pages) for a in self._attachments):
            return plan  # the files sent with it are what it is about
        from offline_analyzer.services.library_notes import gather

        try:
            found = gather(plan.said or plan.brief, self._services.documents)
            if found is None and plan.brief and plan.brief != plan.said:
                # "the same thing, as a PDF": the request it repeats ("a document
                # explaining all my documents") is what says which documents.
                found = gather(plan.brief.split("\n\nNotes:")[0], self._services.documents)
        except Exception:
            return plan
        if found is None:
            return plan
        if found.overview:
            return replace(plan, intent=Intent.MAKE_DOCUMENT, library=found.overview)
        added = f"\n\nNotes:\n(from the documents named, in the library)\n{found.notes}"
        return replace(plan, brief=f"{plan.brief}{added}", notes=plan.notes + added)

    def _acted(self, running: _Answering, plan: Plan) -> None:
        """Asked to do something: the assistant's words, and the action's card under
        them. The words are saved, so a reopened chat says what was offered."""
        if plan.intent is Intent.MAKE_DOCUMENT or plan.intent in MADE_BY_THE_MODEL:
            plan = self._with_attached_notes(plan)
            plan = self._with_library_notes(plan)
        said, card = self.chat_actions.card_for(plan)
        said = said or "Done."
        _, seq = self._remember(
            ChatTurn(role="assistant", content=said), session_id=running.session_id
        )
        if card is not None:
            card.setProperty("messageSeq", seq)
            card.setProperty("sessionId", running.session_id)
        if running.turn is not None:
            running.turn.finish(said)
            if card is not None:
                running.turn.body.addWidget(card)
            self._follow()
        if running.session_id == self._session_id:
            last = self._history[-1] if self._history else None
            if not (last and last["role"] == "user" and last["content"] == running.question):
                self._history.append({"role": "user", "content": running.question})
            self._history.append({"role": "assistant", "content": said})

    def _show_table(
        self,
        turn: _Turn,
        table: AnswerTable,
        question: str,
        seq: int | None,
        session_id: str | None,
    ) -> None:
        """A list answer as its table, in place of the text of it: the figure, what
        limited it, the rows to search and sort, and Save as Excel. Under the text when
        the text says something else -- why, where the table says who."""
        if not table.beside_text:
            turn.text.hide()
        result = ResultTable(table)
        turn.body.addWidget(result)

        def save() -> None:
            card = self.chat_actions.table_file(table, question)
            if card is not None:
                card.setProperty("messageSeq", seq)
                card.setProperty("sessionId", session_id)
                turn.body.addWidget(card)
                self._follow()

        result.save_requested.connect(save)

    def _fold_sources(self, turn: _Turn, first: int) -> None:
        """The source links of a table answer -- the ten documents with the most rows --
        behind one line that opens them: under a table they are ten lines nobody asked
        for yet."""
        links: list[_SourceLink] = []
        for n in range(first, turn.body.count()):
            item = turn.body.itemAt(n)
            widget = item.widget() if item is not None else None
            if isinstance(widget, _SourceLink):
                links.append(widget)
        if not links:
            return
        for link in links:
            link.hide()
        toggle = LinkButton("Show the sources")

        def flip() -> None:
            hidden = links[0].isHidden()
            for link in links:
                link.setVisible(hidden)
            toggle.setText("Hide the sources" if hidden else "Show the sources")

        toggle.clicked.connect(flip)
        rtl = turn.layoutDirection() is Qt.LayoutDirection.RightToLeft
        edge = (
            Qt.AlignmentFlag.AlignRight if rtl else Qt.AlignmentFlag.AlignLeft
        ) | Qt.AlignmentFlag.AlignAbsolute
        turn.body.insertWidget(first, toggle, 0, edge)

    def _show_sources(
        self,
        turn: _Turn,
        text: str,
        citations: list[ContextChunk],
        *,
        offered: int = 0,
    ) -> None:
        """The pages an answer cited, as links that open them. Used for an answer as it
        lands and for one read back out of a saved chat, so a reopened conversation has
        the same sources to click as the one that was had.

        `offered` is how many passages the model was given. The warning below belongs
        to an answer that had passages and cited none of them; on a greeting, a general
        question or a count read from the library's own rows there was never a page to
        cite, and the warning there only teaches people to ignore it. A reopened chat
        does not record the number, so it shows the sources without the warning.
        """
        # At the turn's own leading edge -- the right, in an Arabic conversation --
        # whichever way each line reads.
        rtl = turn.layoutDirection() is Qt.LayoutDirection.RightToLeft
        edge = (
            Qt.AlignmentFlag.AlignRight if rtl else Qt.AlignmentFlag.AlignLeft
        ) | Qt.AlignmentFlag.AlignAbsolute
        for chunk in citations:
            pages = (
                f"page {chunk.page_start}"
                if chunk.page_start == chunk.page_end
                else f"pages {chunk.page_start}-{chunk.page_end}"
            )
            title = chunk.title
            short = title if len(title) <= _TITLE_CHARS else title[: _TITLE_CHARS - 1] + "…"
            if chunk.document_id.startswith(ATTACHMENT):
                # A file attached to this chat: opened as a file, not from the library.
                link = _SourceLink(f"[{chunk.n}] {short} (attached), {pages}")
                link.setToolTip(f"Open {title}, attached to this chat")
                link.setAccessibleName(f"Source {chunk.n}: {title}, attached, {pages}")
                link.clicked.connect(
                    lambda _=False, c=chunk: self._open_attached(
                        c.document_id.removeprefix(ATTACHMENT)
                    )
                )
                turn.body.addWidget(link, 0, edge)
                continue
            link = _SourceLink(f"[{chunk.n}] {short}, {pages}")
            link.setToolTip(f"Open {title} at {pages}")
            link.setAccessibleName(f"Source {chunk.n}: {title}, {pages}")
            link.clicked.connect(
                lambda _=False, c=chunk: self.open_document.emit(c.document_id, c.page_start)
            )
            turn.body.addWidget(link, 0, edge)
        written = _WRITTEN_PIECE.search(text) is not None
        if offered and not citations and text not in NOT_FOUND.values() and not written:
            turn.note("This answer cites no page of your documents; check it before relying on it.")

    def _failed(self, answer_id: int, error: object) -> None:
        """An answer that could not be written. Said where it was asked: a banner in
        another chat would be about something the reader is no longer looking at."""
        running = self._running.get(answer_id)
        if running is None:
            return
        if running.turn is None:
            logger.info("Answer in another chat failed: %s", error)
            return
        problem = describe_error(error if isinstance(error, BaseException) else Exception())
        running.turn.hide()
        running.turn.deleteLater()
        running.turn = None
        self._answer = None
        question = running.question
        self._add(
            InlineBanner(
                BannerKind.ERROR,
                problem.title,
                f"{problem.cause} {problem.fix}",
                fix=Action("Ask again", lambda: self.ask(question)),
            )
        )

    def _stopped(self, answer_id: int) -> None:
        running = self._running.get(answer_id)
        if running is not None and running.turn is not None:
            # Not remembered: a follow-up should not build on half an answer.
            running.turn.note("Stopped. This answer is incomplete and is not remembered.")
            self._follow()

    def _idle(self, answer_id: int) -> None:
        running = self._running.pop(answer_id, None)
        if running is not None and running.turn is not None:
            running.turn._done_waiting()  # an answer that came all at once
        self._show_busy()

    # --- layout ------------------------------------------------------------------

    def _show_busy(self) -> None:
        """Stop stands in for Ask while this chat is waiting for an answer. Another
        chat waiting for one of its own does not change what this chat offers."""
        busy = self.answering
        self.ask_button.setVisible(not busy)
        self.stop_button.setVisible(busy)

    # --- the pages: Projects, a project, Artifacts ------------------------------

    def show_page(self, page: str) -> None:
        """Show "chat", "projects" or "artifacts", read afresh."""
        shown = {
            "chat": self.chat_page,
            "projects": self.projects_page,
            "artifacts": self.artifacts_page,
        }.get(page, self.chat_page)
        if shown is self.projects_page:
            self.projects_page.load()
        elif shown is self.artifacts_page:
            self.artifacts_page.load()
        self.pages.setCurrentWidget(shown)
        self.sidebar.set_page(page if shown is not self.chat_page else "chat")

    def show_project(self, project_id: str) -> None:
        self.project_page.show_project(project_id)
        self.pages.setCurrentWidget(self.project_page)
        self.sidebar.set_page("projects")

    def start_project_chat(self, project_id: str) -> None:
        """A new chat in a project: it answers from the project's files and follows its
        instructions."""
        self.new_chat()
        self._project_id = project_id
        self._show_title()
        self.field.setFocus()

    def open_chat(self, session_id: str) -> None:
        """A saved chat, by its id (a project's list of chats)."""
        self._questions_put_away()
        self._refresh_sessions(current=self._session_id)
        row = next((n for n, s in enumerate(self._sessions) if s.id == session_id), None)
        if row is None:  # not among the recents shown: searched away, or older
            self._search = ""
            self.sidebar.search_button.setChecked(False)
            self._refresh_sessions(current=self._session_id)
            row = next((n for n, s in enumerate(self._sessions) if s.id == session_id), None)
        if row is not None:
            self._open_session(row)
        self.show_page("chat")

    def _searched(self, text: str) -> None:
        self._search = text
        self._refresh_sessions(current=self._session_id)

    def _show_pinned(self) -> None:
        store = self._services.chat_projects
        self.sidebar.show_pinned(store.listed() if store is not None else [])

    def _show_title(self) -> None:
        """The chat's name over the conversation, and its project."""
        current = next((s for s in self._sessions if s.id == self._session_id), None)
        self.chat_title.setText(current.label if current is not None else "New chat")
        store = self._services.chat_projects
        project = store.get(self._project_id) if store and self._project_id else None
        self.project_label.setText(f"{project.name} /" if project is not None else "")
        self.project_label.setVisible(project is not None)

    def _name_chat(self, session_id: str) -> None:
        """The AI's name for a chat, from its first question and answer (Ali,
        2026-11-05: "name chats using ai naming"); quietly, in the background. A chat with
        no subject yet ("hello", random letters) is not named, and is tried again after
        its next answer, from that exchange."""
        namer, chats = self._services.namer, self._services.chats
        if namer is None or chats is None or session_id in self._naming:
            return
        session = chats.load(session_id)
        if session is None or session.title_source != "question":
            self._named.add(session_id)
            return
        question = next((t.content for t in reversed(session.messages) if t.role == "user"), "")
        answer = next((t.content for t in reversed(session.messages) if t.role == "assistant"), "")
        if not question:
            return
        self._naming.add(session_id)

        def name(_: WorkContext) -> bool:
            title = namer.name(question, answer)
            return bool(title) and chats.name_by_model(session_id, title or "")

        def named(renamed: object) -> None:
            self._naming.discard(session_id)
            if renamed:
                self._named.add(session_id)
                self._refresh_sessions(current=self._session_id)

        worker = Worker(name, title="Naming the chat", parent=self)
        worker.result.connect(named)
        worker.error.connect(lambda _e: self._naming.discard(session_id))
        worker.quiet = True
        worker.start()

    def _made(self, artifact: object, card: object = None) -> None:
        """A file a card made: kept as an artifact of the chat it was made in, under the
        answer whose card made it -- shown there again when the chat is reopened."""
        from offline_analyzer.core.models import Artifact

        store = self._services.chat_projects
        if store is None or not isinstance(artifact, Artifact):
            return
        session_id, seq = self._session_id, None
        if isinstance(card, QWidget):
            session_id = card.property("sessionId") or session_id
            kept = card.property("messageSeq")
            seq = int(kept) if isinstance(kept, int) else None
        kind = artifact.kind
        if artifact.path is not None and any(
            a.path == artifact.path and a.kind not in ("edit", "superseded")
            for a in store.artifacts()
        ):
            # Changed in place: Artifacts keeps its one entry; this row is the chip under
            # the answer that changed it.
            kind = "edit"
        store.add_artifact(
            artifact.model_copy(update={"session_id": session_id, "message_seq": seq, "kind": kind})
        )
        delivery = self._services.delivery
        if (
            kind != "edit"
            and artifact.path is not None
            and delivery is not None
            and delivery.is_template(artifact.path)
        ):
            self._refresh_templates()  # a template made here: in the sidebar at once

    def _artifact_files(self) -> list[tuple[str, Path]]:
        """(title, file) of the documents the chats made, newest first, one each: what a
        change may be for when it names another than the one open."""
        store = self._services.chat_projects
        if store is None:
            return []
        found: dict[str, tuple[str, Path]] = {}
        try:
            artifacts = store.artifacts(200)
        except Exception:  # the list is a help to reading a request, never a must
            logger.exception("Reading the artifacts failed")
            return []
        for artifact in artifacts:
            if artifact.path is None or artifact.kind in ("evaluation", "superseded"):
                continue
            found.setdefault(str(artifact.path), (artifact.title, artifact.path))
        return list(found.values())

    # --- questions in the box over the field ---------------------------------------------

    def _ask_user(self, asking: object) -> None:
        """Questions for the person (services/interview.Asking), in the box that rises
        over the field; the field comes back when they are answered or put away."""
        if not isinstance(asking, Asking) or not asking.questions:
            return
        self._asking = asking
        self.question_sheet.ask(asking.questions, arabic=asking.arabic)
        self.composer.hide()

    def _questions_answered(self, answers: list[list[str]]) -> None:
        asking, self._asking = self._asking, None
        self.composer.show()
        if asking is None:
            return
        if asking.mode == "choice":
            question = asking.questions[0]
            picked = self.question_sheet.picked()[0] if self.question_sheet.picked() else []
            if picked and question.sends:
                text = question.sends[picked[0]]
            else:
                text = answers[0][-1] if answers and answers[0] else ""
                if text and asking.extra.get("prefix"):
                    text = f"{asking.extra['prefix']}{text}"
        else:
            text = answers_message(asking, answers)
            from offline_analyzer.interfaces.gui.screens.chat_actions import remember_details

            # The person's own details, kept for next time (Settings → Memory).
            remember_details(self._services, text)
        if text.strip():
            self.ask(text)
        self.field.setFocus()

    def _questions_put_away(self) -> None:
        self._asking = None
        if self.question_sheet.isVisible():
            self.question_sheet.hide()
        self.composer.show()

    def _edits_open_document(self, name: str, message: str) -> bool:
        """The document open beside the chat -- one the builder made -- reads `message` as
        a change to itself ("undo", "tighter spacing", "I also worked at Zain"). Asked
        from the assistant's worker: it only reads."""
        delivery = self._services.delivery
        path = self._current_file
        builder = delivery.builder if delivery is not None else None
        if builder is None or path is None or (name and path.name != name):
            return False
        if not builder.handles(path):
            return False
        return builder.reads_as_change(path, message)

    def _send_held(self) -> None:
        """The new version is there: the change held for it, sent."""
        if self._held and not self.answering:
            self.ask(self._held.pop(0))

    def show_file(self, path: object) -> None:
        """A file the chat made, on the right."""
        if not isinstance(path, Path):
            return
        self.show_page("chat")
        self._current_file = path
        self.file_panel.show_file(path)

    def open_item(self, item: object) -> None:
        """An artifact from the gallery: shown beside the chat, and the document the
        chat's next change is to."""
        if isinstance(item, Item) and item.path is not None:
            if not item.path.is_file():
                Toast.show_in(self, f"{item.path.name} is not there any more.")
                return
            self.show_file(item.path)
            self.field.setFocus()

    def use_template(self, source: str) -> None:
        """A template picked in the sidebar: asked in this chat as if typed -- «اكتب
        «فاتورة» بهذا القالب» -- answered with its questions, then written in it
        (ChatActions._use_template)."""
        from offline_analyzer.interfaces.gui.i18n import language, t

        shown = t(self.sidebar.template_title(source))
        # A choice, said as one -- «اخترت نموذج «سيرة ذاتية»» -- not a request to write
        # yet (Ali, 2026-11-10: "i just chose one of the templates").
        said = f"اخترت نموذج «{shown}»" if language() == "ar" else f"I picked the {shown} template"
        if source.startswith("library:"):
            plan = Plan(Intent.USE_TEMPLATE, said, brief=shown, template_id=source.split(":", 1)[1])
        else:
            plan = Plan(Intent.USE_TEMPLATE, said, brief=shown, template_file=Path(source))
        self.show_page("chat")
        self.ask(said, planned=plan)

    def _show_preview(self, path: object) -> None:
        """A template picked, shown beside the chat -- not the document a change is to."""
        if isinstance(path, Path):
            self.show_page("chat")
            self.file_panel.show_file(path)
            self.field.setFocus()

    def _refresh_templates(self) -> None:
        """The sidebar's templates: the library's, and those made in the chat."""
        delivery = self._services.delivery
        store = self._services.chat_projects
        if delivery is None:
            self.sidebar.show_templates([])
            return
        made = [a.path for a in store.artifacts()] if store is not None else []
        try:
            from offline_analyzer.interfaces.gui.i18n import language

            listed = delivery.templates(
                [p for p in made if p is not None], arabic=language() == "ar"
            )
        except Exception:
            logger.exception("The templates could not be listed")
            listed = []
        self.sidebar.show_templates(listed)

    def make_new(self, what: str) -> None:
        """ "Make something new" on Artifacts: a new chat, the request begun for the
        person to finish ("Write a Word document about ...")."""
        begun = {
            "docx": "Write a Word document about ",
            "pptx": "Make a presentation about ",
            "pdf": "Write a PDF about ",
        }.get(what, "Write a document about ")
        self.new_chat()
        self.field.setText(begun)
        self.field.setFocus()

    def _artifact_changed(self, item: object) -> None:
        """Renamed or deleted in the gallery: the file open beside the chat follows."""
        shown = self.file_panel.path
        if shown is not None and not shown.is_file():
            self.file_panel.close_panel()
            if self._current_file == shown:
                self._current_file = None
        moved = item.path if isinstance(item, Item) else None
        if moved is not None and self.file_panel.isVisible() and shown and not shown.is_file():
            self.show_file(moved)

    # --- a template designed or changed here, the page beside the chat ---------

    def _focus(self) -> tuple[str, str] | None:
        """The document this chat is about, when it is about one: "Only <document>",
        or the one document selected while the scope is the selected documents -- what
        "this document" means (Ali, 2026-11-05: "change the text of that specific
        document")."""
        chosen = self.scope.selected()
        if self._only is not None and chosen == [self._only[1]]:
            title = self._only[1].removeprefix("Only ").strip("\u2068\u2069")
            return self._only[0], title
        if chosen == [SELECTED] and len(self._selection) == 1:
            return self._selection.items()[0]
        return None

    def _last_answer(self) -> tuple[str, str] | None:
        """This chat's last answer and the question it answered: what "save it as
        markdown" saves. One answered since the chat opened, else the last of the
        chat's words read back with it."""
        kept = self._answers.get(self._session_id or "")
        if kept is not None:
            return kept
        for at in range(len(self._history) - 1, 0, -1):
            said, before = self._history[at], self._history[at - 1]
            if said["role"] == "assistant" and before["role"] == "user":
                return said["content"], before["content"]
        return None

    def _say(self, text: str, card: QWidget | None = None) -> _Turn:
        """The chat's own words in the conversation (and its card), saved with it."""
        turn = _Turn("Answer")
        self._add_turn(turn, text)
        turn.finish(text)
        self._answer = turn  # the newest of the chat's words
        if card is not None:
            turn.body.addWidget(card)
        self._remember(ChatTurn(role="assistant", content=text))
        self._history.append({"role": "assistant", "content": text})
        self._follow()
        return turn

    # --- files attached to this chat only -------------------------------------

    def attach_files(self) -> None:
        """Pick files and attach them to this chat: read for it, never imported, so no
        other chat and no search sees them (Ali, 2026-11-03)."""
        attachments, chats = self._services.chat_attachments, self._services.chats
        if attachments is None or chats is None:
            return
        paths = list(self._services.choose_files(self) or [])
        if not paths:
            return
        if self._session_id is None:
            self._session_id = chats.create_session().id
            self.rename_button.setEnabled(True)
            self._refresh_sessions(current=self._session_id)
        session_id = self._session_id
        self._reading.add(session_id)
        self._show_attachments(reading=[p.name for p in paths])

        def read(context: WorkContext) -> list[ChatAttachment]:
            done = []
            for number, path in enumerate(paths, start=1):
                context.check()
                context.report(number - 1, len(paths), f"Reading {path.name}")
                done.append(attachments.attach(session_id, path))
            return done

        def finished(read_now: list[ChatAttachment]) -> None:
            unread = [a for a in read_now if a.error]
            said = (
                f"Attached {len(read_now) - len(unread)} of {len(read_now)} files to this chat."
                if unread
                else f"Attached to this chat: {', '.join(a.name for a in read_now)}. "
                "Ask about them below."
            )
            Toast.show_in(self.window(), said)

        def idle() -> None:
            self._reading.discard(session_id)
            if self._session_id == session_id:
                self._load_attachments()

        worker = Worker(read, title="Reading files attached to a chat", parent=self)
        worker.result.connect(finished)
        worker.error.connect(lambda error: Toast.show_in(self.window(), str(error)))
        worker.finished.connect(idle)
        self.work_started.emit(worker)
        worker.start()

    def _load_attachments(self) -> None:
        attachments = self._services.chat_attachments
        self._attachments = (
            attachments.list(self._session_id)
            if attachments is not None and self._session_id is not None
            else []
        )
        self._show_attachments()

    def _show_attachments(self, reading: Sequence[str] = ()) -> None:
        """One chip per attached file over the question field; files still being
        read show as such."""
        while self._attached_row.count():
            item = self._attached_row.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        if self._session_id in self._reading and not reading:
            return  # the chips stay as "Reading" until the files are read
        waiting = [a for a in self._attachments if a.message_seq is None]
        for attachment in waiting:
            self._attached_row.addWidget(self._chip(attachment))
        for name in reading:
            chip = Button(f"Reading {name} ...", Variant.GHOST, icon_name=Icon.ATTACH, compact=True)
            chip.setEnabled(False)
            self._attached_row.addWidget(chip)
        self._attached_row.addStretch(1)
        self.attached_bar.setVisible(bool(waiting) or bool(reading))

    def _show_sent(self, turn: _Turn, sent: Sequence[ChatAttachment]) -> None:
        """The files a message was sent with, in it: each opens, or can be added to
        the library or taken off the chat."""
        for attachment in sent:
            turn.body.addWidget(self._chip(attachment), 0, Qt.AlignmentFlag.AlignLeft)

    def _chip(self, attachment: ChatAttachment) -> QWidget:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        shown = attachment.name if not attachment.error else f"{attachment.name} (not read)"
        chip = Button(shown, Variant.GHOST, icon_name=Icon.ATTACH, compact=True)
        chip.setToolTip(
            attachment.error
            or "Attached to this chat only. Click for more: open it, add it to your "
            "library too, or remove it."
        )
        menu = QMenu(chip)
        menu.addAction("Open the file", lambda: self._open_attached(attachment.id))
        menu.addAction("Add to my library too", lambda: self.add_to_library(attachment))
        menu.addSeparator()
        menu.addAction("Remove from this chat", lambda: self.remove_attachment(attachment, holder))
        chip.clicked.connect(lambda: menu.popup(chip.mapToGlobal(chip.rect().bottomLeft())))
        row.addWidget(chip)
        remove = IconButton(Icon.CLOSE, f"Remove {attachment.name} from this chat", compact=True)
        remove.clicked.connect(lambda: self.remove_attachment(attachment, holder))
        row.addWidget(remove)
        holder.setAccessibleName(f"Attached file {attachment.name}")
        return holder

    def remove_attachment(self, attachment: ChatAttachment, chip: QWidget | None = None) -> None:
        attachments = self._services.chat_attachments
        if attachments is None:
            return
        if not dialogs.ask(
            self,
            f"Remove {attachment.name} from this chat?",
            "This chat can no longer answer from it. The file itself is not touched, and "
            "answers already given keep what they said.",
            yes="Yes, remove it",
            danger=True,
        ):
            return
        attachments.remove(attachment.id)
        if chip is not None:  # in a message already sent, too
            chip.hide()
            chip.deleteLater()
        self._load_attachments()

    def add_to_library(self, attachment: ChatAttachment) -> None:
        """The attached file imported into the library as well, for every chat."""
        if not attachment.path.is_file():
            Toast.show_in(self.window(), f"{attachment.name} is not where it was any more.")
            return
        if not dialogs.ask(
            self,
            f"Add {attachment.name} to your library?",
            "It is imported like any document, so every chat and search can use it. It "
            "stays attached to this chat too.",
            yes="Yes, add it",
        ):
            return
        self.import_files.emit([attachment.path])
        Toast.show_in(
            self.window(),
            f"Adding {attachment.name} to your library. You can follow it under Tasks running.",
        )

    def _open_attached(self, attachment_id: str) -> None:
        found = next((a for a in self._attachments if a.id == attachment_id), None)
        if found is None:
            Toast.show_in(self.window(), "That file is no longer attached to this chat.")
        elif not self._services.open_file(found.path):
            Toast.show_in(self.window(), f"{found.name} is not where it was any more.")

    def _add(self, widget: QWidget) -> None:
        self._column.insertWidget(self._column.count() - 1, widget)  # before the stretch
        self._follow()

    def _add_turn(self, turn: _Turn, request: str) -> None:
        """A turn on its side of the conversation, by the language of the request it
        belongs to (the question it is, or answers): four fifths wide, the space on
        the other side. Arabic turns are laid out right to left."""
        arabic = arabic_request(request)
        right = on_the_right(question=turn.accessibleName() == "You", arabic=arabic)
        turn.right = right
        turn.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if arabic else Qt.LayoutDirection.LeftToRight
        )
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        if turn.accessibleName() == "You":  # a bubble on its side, the rest left empty
            if right:
                line.addStretch(1)
            line.addWidget(turn, 4)
            if not right:
                line.addStretch(1)
        else:  # the assistant's words: the column's width
            line.addWidget(turn, 1)
        self._add(row)

    def _follow(self) -> None:
        """Keep the newest words in sight. The jump happens as the scroll range grows
        (`_on_range`), which is after the layout has made room for them; jumping now
        would stop short of the lines and links still being laid out."""
        self._stick_to_end = True
        bar = self.conversation.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _on_range(self, _minimum: int, maximum: int) -> None:
        if self._stick_to_end:
            self.conversation.verticalScrollBar().setValue(maximum)

    def _on_scrolled(self, value: int) -> None:
        # Scrolled up to reread: stop pulling the view down until something new is added.
        self._stick_to_end = value >= self.conversation.verticalScrollBar().maximum()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._services.chat is not None:
            self.field.setFocus()


def _gives_details(text: str) -> bool:
    """A message that gives a picked template its details -- names, dates, figures --
    not a question about it nor a short command ("make it blue")."""
    said = text.strip()
    if said.endswith(("?", "؟")):
        return False
    return "\n" in said or len(said) >= 40 or bool(re.search(r"\d", said) and len(said) >= 15)
