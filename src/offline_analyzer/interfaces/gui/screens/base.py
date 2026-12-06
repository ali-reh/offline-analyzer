"""The base screen and its four states.

Every screen is in exactly one of:

* READY    -- showing its content (`screen.body`);
* LOADING  -- work is running: what it is, how far along, and Cancel, over a skeleton
              of the content to come (`loading_skeleton`);
* EMPTY    -- nothing to show yet: what is missing and the action that fixes it;
* ERROR    -- something failed: what, why, and what to do. Never a traceback.

`screen.run(work, what=...)` drives all four for the common case: it shows LOADING,
runs `work` on a Worker off the UI thread, and lands in READY, EMPTY or ERROR by the
outcome, with Try again on an error and the previous state back after a Cancel.

A screen fetches its data in `load()`, which the shell calls the first time the
screen is opened. `preview_state` puts a screen in any state on demand, from what the
screen says it would show (`loading_text`, `empty_spec`, `sample_error`), so every
state of every screen can be reviewed without arranging the conditions for it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget

from offline_analyzer.core.errors import (
    AnalyzerError,
    ConfigurationError,
    ExtractionError,
    GraphUnavailableError,
    ModelNotAvailableError,
    ProtectedDocumentError,
    UnsupportedFileTypeError,
)
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    BannerKind,
    Card,
    EmptyState,
    HeaderLevel,
    Icon,
    InlineBanner,
    ProgressCard,
    SectionHeader,
)
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, Skeleton
from offline_analyzer.interfaces.gui.workers import WorkContext, Worker


class ScreenState(Enum):
    READY = "ready"
    LOADING = "loading"
    EMPTY = "empty"
    ERROR = "error"


# --- errors in words --------------------------------------------------------

_LOG = "data/logs/offline-analyzer.log"
#: A cause longer than this is a dump, not an explanation; the log has the rest.
_MAX_CAUSE = 300


@dataclass(frozen=True)
class Problem:
    """A failure as a person reads it: what went wrong, why, and what to do."""

    title: str
    cause: str
    fix: str


# Most specific first: ProtectedDocumentError is an ExtractionError too.
_KNOWN: list[tuple[type[BaseException], str, str]] = [
    (
        ProtectedDocumentError,
        "This document is protected",
        "Enter its password to read it, or skip it and carry on with the rest.",
    ),
    (
        ModelNotAvailableError,
        "A model is missing",
        "Open Settings & health to see which file is missing and where it goes, then try again.",
    ),
    (
        ConfigurationError,
        "The settings cannot be used",
        "Correct the value in config/local.toml, then restart Offline Analyzer.",
    ),
    (
        GraphUnavailableError,
        "Neo4j is not available",
        "Start Neo4j, or turn the graph off in the settings. Entities keep working without it.",
    ),
    (
        UnsupportedFileTypeError,
        "This kind of file cannot be read",
        "Save it as PDF, Word, PowerPoint, text or an image, then import it again.",
    ),
    (
        ExtractionError,
        "This file could not be read",
        "Check that it opens in its own program. If it does not, it is damaged; if "
        "it does, save a fresh copy and import that.",
    ),
    (
        PermissionError,
        "Windows would not allow that",
        "Check that the file is not open in another program and that you can write "
        "to the folder, then try again.",
    ),
    (
        FileNotFoundError,
        "A file or folder is missing",
        "Check that it has not been moved, renamed or disconnected, then try again.",
    ),
    (
        TimeoutError,
        "That took too long",
        "Try again. If it keeps timing out, check Settings & health.",
    ),
]


def describe_error(error: BaseException) -> Problem:
    """Words for a person, from any exception. The traceback belongs in the log
    (the Worker has already written it there), never on the screen."""
    first_line = str(error).strip().splitlines()[0] if str(error).strip() else ""
    cause = first_line[:_MAX_CAUSE].rstrip(".")
    for kind, title, fix in _KNOWN:
        if isinstance(error, kind):
            return Problem(title, (cause or title) + ".", fix)
    if isinstance(error, AnalyzerError):
        return Problem("That did not work", (cause or "The operation failed") + ".", _retry())
    # Something nobody anticipated: say so plainly, and where the details are.
    detail = f" ({cause})" if cause else ""
    return Problem(
        "Something went wrong",
        f"An unexpected problem stopped this{detail}.",
        _retry(),
    )


def _retry() -> str:
    return f"Try again. If it keeps happening, the details are in {_LOG}."


@dataclass(frozen=True)
class EmptySpec:
    """What an empty screen says, and the action that fills it."""

    icon: Icon
    title: str
    message: str
    primary: Action | None = None
    secondary: Action | None = None


# --- the screen --------------------------------------------------------------


class Screen(QWidget):
    """A screen: its header, then one of the four states below it.

    Subclasses put their content in `self.body` (the READY page) and use the
    show_* methods, or `run`, to move between states. The shell asks a screen to take
    Ctrl+F; one without a search field says no, and the shell opens Search instead.
    """

    state_changed = Signal(object)  # ScreenState
    #: Go to another screen (a ScreenId): how an empty state's action leads somewhere.
    navigate = Signal(object)
    #: A Worker this screen started, for the activity panel to list and cancel.
    work_started = Signal(object)

    def __init__(self, screen: ScreenId, description: str) -> None:
        super().__init__()
        self.screen_id = screen
        self.setAccessibleName(screen.label)
        column = QVBoxLayout(self)
        pad = METRIC.screen_padding
        # Tighter at the top and bottom than at the sides: the menus across the top
        # took that height (the redesign).
        column.setContentsMargins(pad, SPACE.md, pad, SPACE.md)
        column.setSpacing(SPACE.md)
        self.header = SectionHeader(screen.label, description, level=HeaderLevel.SCREEN)
        column.addWidget(self.header)
        # Controls that stay put in every state: a search field, filters, a switch.
        self.controls = QVBoxLayout()
        self.controls.setSpacing(METRIC.card_padding)
        column.addLayout(self.controls)

        self._pages = QStackedWidget()
        column.addWidget(self._pages, 1)

        ready = QWidget()
        self.body = QVBoxLayout(ready)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(METRIC.section_gap)

        loading = QWidget()
        loading_column = QVBoxLayout(loading)
        loading_column.setContentsMargins(0, 0, 0, 0)
        loading_column.setSpacing(METRIC.section_gap)
        self._progress = ProgressCard("")
        self._progress.cancel_requested.connect(self._cancel_work)
        loading_column.addWidget(self._progress)
        # Under it, the shape of what is coming: a wait reads as the screen filling in.
        self.skeletons: list[Skeleton] = []
        for shape, count in self.loading_skeleton:
            card = Card()
            skeleton = Skeleton(shape, count)
            card.body.addWidget(skeleton)
            loading_column.addWidget(card)
            self.skeletons.append(skeleton)
        loading_column.addStretch(1)

        self._empty = QWidget()
        self._empty_column = QVBoxLayout(self._empty)
        self._empty_column.setContentsMargins(0, 0, 0, 0)

        self._error = QWidget()
        self._error_column = QVBoxLayout(self._error)
        self._error_column.setContentsMargins(0, 0, 0, 0)

        self._page = {
            ScreenState.READY: ready,
            ScreenState.LOADING: loading,
            ScreenState.EMPTY: self._empty,
            ScreenState.ERROR: self._error,
        }
        for page in self._page.values():
            self._pages.addWidget(page)

        self._state = ScreenState.READY
        self._cancel: Callable[[], None] | None = None
        self._worker: Worker | None = None
        self.problem: Problem | None = None

    # State

    @property
    def state(self) -> ScreenState:
        return self._state

    def _enter(self, state: ScreenState) -> None:
        self._pages.setCurrentWidget(self._page[state])
        if state is not self._state:
            self._state = state
            self.state_changed.emit(state)

    def show_ready(self) -> None:
        self._enter(ScreenState.READY)

    def show_loading(
        self,
        what: str,
        detail: str = "",
        *,
        value: int | None = None,
        cancel: Callable[[], None] | None = None,
    ) -> None:
        """`what` says what is happening ("Comparing meaning across 1,284 documents"):
        a loading state without it is the bare spinner the design rules out."""
        if not what.strip():
            raise ValueError("a loading state says what is happening")
        self._cancel = cancel
        self._progress.reset(what, detail, value=value, cancellable=cancel is not None)
        self._enter(ScreenState.LOADING)

    def set_progress(self, value: int | None, detail: str | None = None) -> None:
        self._progress.set_progress(value, detail)

    def show_empty(self, spec: EmptySpec) -> None:
        _clear(self._empty_column)
        card = Card(padded=False)
        card.body.addWidget(
            EmptyState(
                spec.icon,
                spec.title,
                spec.message,
                primary=spec.primary,
                secondary=spec.secondary,
            )
        )
        self._empty_column.addWidget(card, 1)
        self._enter(ScreenState.EMPTY)

    def show_error(
        self,
        error: BaseException | Problem,
        *,
        fix: Action,
        secondary: Action | None = None,
    ) -> None:
        """An error names what failed and what to do; `fix` is the button that does
        it. Pass the exception itself: it is put into words here."""
        problem = error if isinstance(error, Problem) else describe_error(error)
        self.problem = problem
        _clear(self._error_column)
        self._error_column.addWidget(
            InlineBanner(
                BannerKind.ERROR,
                problem.title,
                f"{problem.cause} {problem.fix}",
                fix=fix,
                secondary=secondary,
            )
        )
        self._error_column.addStretch(1)
        self._enter(ScreenState.ERROR)

    # Work

    def run(
        self,
        work: Callable[[WorkContext], Any],
        *,
        what: str,
        on_result: Callable[[Any], None],
        empty_when: Callable[[Any], bool] | None = None,
        empty: EmptySpec | None = None,
    ) -> Worker:
        """Show LOADING, run `work` off the UI thread, then land by the outcome:

        * a result: `on_result(result)`, then READY -- or EMPTY with `empty`, when
          `empty_when(result)` says there is nothing to show;
        * a failure: ERROR, with Try again running the same work;
        * Cancel: back to the state before the work began.
        """
        if self._worker is not None and self._worker.running:
            self._worker.cancel()  # the newest request wins
        before = self._state if self._state is not ScreenState.LOADING else ScreenState.READY

        def again() -> None:
            self.run(work, what=what, on_result=on_result, empty_when=empty_when, empty=empty)

        worker = Worker(work, title=what, parent=self)
        self._worker = worker

        def landed(result: object) -> None:
            if worker is not self._worker:
                return  # superseded by a newer run
            on_result(result)
            if worker is not self._worker:
                return  # on_result started another run: LOADING stays until it lands
            if empty is not None and empty_when is not None and empty_when(result):
                self.show_empty(empty)
            else:
                self.show_ready()

        def failed(error: object) -> None:
            if worker is self._worker and isinstance(error, BaseException):
                self.show_error(error, fix=Action("Try again", again))

        def stopped() -> None:
            if worker is self._worker:
                self._enter(before)

        def progressed(done: int, total: int, detail: str) -> None:
            if worker is self._worker:
                self.set_progress(round(100 * done / total) if total else None, detail or None)

        worker.result.connect(landed)
        worker.error.connect(failed)
        worker.cancelled.connect(stopped)
        worker.progress.connect(progressed)
        self.show_loading(what, cancel=worker.cancel)
        self.work_started.emit(worker)
        return worker.start()

    def _cancel_work(self) -> None:
        if self._cancel is not None:
            self._cancel()

    # Content, and previewing each state

    #: What LOADING says while this screen fetches its content.
    loading_text = "Loading"
    #: And the skeleton under it, card by card: the shape of the content to come.
    loading_skeleton: tuple[tuple[Shape, int], ...] = ((Shape.ROWS, 6),)

    def load(self) -> None:
        """Fetch what the screen shows. The shell calls it the first time the screen
        opens, and Try again calls it after a failure."""

    def restart(self) -> None:
        """Start over, as if just opened: its item in the rail double-clicked. Most
        screens have nothing to start over from and do nothing."""

    def empty_spec(self) -> EmptySpec:
        """What EMPTY says on this screen, and the action that fills it -- never a
        dead end: an empty screen always offers the way to fill it."""
        return EmptySpec(
            self.screen_id.icon,
            f"Nothing in {self.screen_id.label} yet",
            "It fills up as documents are imported.",
            primary=Action("Import documents", self.open_screen(ScreenId.IMPORT)),
        )

    def open_screen(self, screen: ScreenId) -> Callable[[], None]:
        """An action that goes to `screen`."""
        return lambda: self.navigate.emit(screen)

    def sample_error(self) -> BaseException:
        """A failure this screen can really meet, for previewing ERROR."""
        return ModelNotAvailableError(
            "LLM weights not found: models/qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf"
        )

    def preview_state(self, state: ScreenState) -> None:
        """Show `state` as this screen would, whatever its data. READY loads the real
        content again; the others come from the screen's own words for them."""
        if state is ScreenState.READY:
            self.show_ready()
            self.load()
        elif state is ScreenState.LOADING:
            self.show_loading(
                self.loading_text,
                "Previewing the loading state. Cancel goes back to the content.",
                cancel=self.show_ready,
            )
        elif state is ScreenState.EMPTY:
            self.show_empty(self.empty_spec())
        else:
            self.show_error(self.sample_error(), fix=Action("Try again", self._reload))

    def _reload(self) -> None:
        self.show_ready()
        self.load()

    # Search

    def focus_search(self) -> bool:
        return False

    def search_for(self, text: str) -> None:
        """Run `text` as a search on this screen, when it has one."""


def _clear(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget() if item is not None else None
        if widget is not None:
            widget.hide()  # deleted when Qt is next idle; never seen beside its successor
            widget.deleteLater()
