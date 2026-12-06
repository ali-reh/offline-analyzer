"""The Import screen (T8): how documents get in, and the first thing a new user does.

Choose a folder and how to read it -- or pick the files themselves -- then Import.
Windows' folder picker shows folders only, so a folder of documents looks empty in
it; Choose files shows the documents. The table fills as the run goes:
every file the moment the folder has been looked through -- queued, or skipped with
the reason -- then each one as it is read, and as it ends. One file failing never
stops the rest. Cancel stops after the files being read; they resume next time.

A protected PDF asks for its password in place: Import tries it (and again, if it
was wrong), Skip leaves the file out of this import, Cancel closes the question. A
file that failed or was cancelled can be tried again on its own.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from offline_analyzer.core.models import FileOutcome, ImportRun, IngestReport, IngestStatus
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.base import EmptySpec, Screen, describe_error
from offline_analyzer.interfaces.gui.screens.common import ingest_status, percent, short_date
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.fonts import set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    Button,
    Card,
    Column,
    DataTable,
    Icon,
    Label,
    ProgressCard,
    SegmentedControl,
    Status,
    Toast,
    Variant,
    display_path,
    isolate,
)
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape
from offline_analyzer.interfaces.gui.workers import run_in_background

_WHERE = {"This folder and its subfolders": True, "This folder only": False}
_NOTHING_CHOSEN = "No folder or files chosen yet"
#: Still to be settled: waiting, or being read.
_OPEN = {IngestStatus.QUEUED, IngestStatus.IMPORTING}
#: A file read for longer than this gets its time shown, and the reason it is slow.
_SLOW_SECONDS = 30
#: What Skip on a protected PDF says, in the service's lower-case style.
_LEFT_OUT = "left out without its password; the next import asks again"
#: The summary's words for each ending, for one file and for several.
_ENDINGS = [
    (IngestStatus.PROCESSED, "imported", "imported"),
    (IngestStatus.SKIPPED, "skipped", "skipped"),
    (IngestStatus.NEEDS_PASSWORD, "needs a password", "need a password"),
    (IngestStatus.FAILED, "failed", "failed"),
    (IngestStatus.CANCELLED, "not imported", "not imported"),
]


@dataclass(frozen=True)
class ImportRequest:
    """What to import: a folder (and whether to look in its subfolders), or files
    picked by hand -- and a password to try on the protected PDFs among them."""

    folder: Path | None = None
    files: tuple[Path, ...] = ()
    password: str | None = None
    subfolders: bool = True

    def describe(self) -> str:
        """The source, in a line: the folder, or the files and where they are."""
        if self.folder is not None:
            return display_path(self.folder)
        if len(self.files) == 1:
            return display_path(self.files[0])
        names = ", ".join(isolate(path.name) for path in self.files)
        return f"{len(self.files)} files: {names}"


#: Starts an import; the window runs it, so Activity can list and cancel it.
Start = Callable[[ImportRequest], None]


def _sentence(reason: str | None) -> str:
    """A reason as a person reads it: no exception class in front, a capital first."""
    text = re.sub(r"^\w+(?:Error|Exception): ", "", reason or "").strip()
    return text[:1].upper() + text[1:]


@dataclass(frozen=True)
class ImportRow:
    outcome: FileOutcome

    @property
    def name(self) -> str:
        return self.outcome.path.name

    @property
    def status(self) -> Status:
        return ingest_status(self.outcome.status, self.outcome.ocr_confidence)

    @property
    def pages(self) -> object:
        if self.outcome.pages:
            return self.outcome.pages
        return "" if self.outcome.status in _OPEN else "—"

    @property
    def ocr(self) -> str:
        if self.outcome.status in _OPEN:
            return ""
        if not self.outcome.ocr_pages:
            return "Not needed" if self.outcome.status is IngestStatus.PROCESSED else "—"
        language = {"ar": "Arabic", "en": "English"}.get(self.outcome.language or "", "")
        return f"{language} · {percent(self.outcome.ocr_confidence)}".strip(" ·")

    @property
    def result(self) -> str:
        status = self.outcome.status
        if status is IngestStatus.QUEUED:
            return "Waiting its turn"
        if status is IngestStatus.IMPORTING:
            return "Reading…"
        if status is IngestStatus.NEEDS_PASSWORD:
            return "Protected: select it to enter its password"
        if status is IngestStatus.CANCELLED:
            return "Cancelled: importing again picks it up"
        if self.status is Status.NEEDS_REVIEW:
            return "Low OCR confidence — check the text"
        if status is IngestStatus.PROCESSED:
            pages = self.outcome.pages
            return f"Read {pages} page{'' if pages == 1 else 's'}"
        return _sentence(self.outcome.reason)


def _tally(files: int, endings: Mapping[IngestStatus, int]) -> str:
    """'10 files · 6 imported · 2 skipped · 1 needs a password · 1 failed', each part in
    the interface language (the whole is in no catalog)."""
    parts = [t(f"{files} file{'' if files == 1 else 's'}")]
    for status, one, several in _ENDINGS:
        number = endings.get(status, 0)
        if number:
            parts.append(t(f"{number} {one if number == 1 else several}"))
    return " · ".join(parts)


def _duration(seconds: float) -> str:
    """'45 s', '2 min 5 s'."""
    whole = int(seconds)
    if whole < 60:
        return f"{whole} s"
    return f"{whole // 60} min {whole % 60} s"


# --- the options ------------------------------------------------------------------


class _Options(Card):
    """Where to import from: a folder (and whether to look in its subfolders) or files
    picked by hand. No password here: each protected PDF asks for its own once the
    import is done."""

    choose_requested = Signal()
    choose_files_requested = Signal()
    import_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.body.setSpacing(SPACE.sm)

        where = QHBoxLayout()
        where.setSpacing(SPACE.sm)
        where.addWidget(Label("Import from", TYPE.strong))
        self.folder = Label(_NOTHING_CHOSEN, TYPE.body, tone="secondary", elide=True)
        where.addWidget(self.folder, 1)
        self.choose = Button("Choose folder…", icon_name=Icon.FOLDER_OPEN)
        self.choose.setToolTip(
            "Windows shows only folders here, not the files in them. Every file inside "
            "is imported; any that cannot be are listed with the reason."
        )
        self.choose.clicked.connect(self.choose_requested.emit)
        where.addWidget(self.choose)
        self.choose_files = Button("Choose files…", icon_name=Icon.DOCUMENT)
        self.choose_files.setToolTip("Pick the documents themselves, one or several.")
        self.choose_files.clicked.connect(self.choose_files_requested.emit)
        where.addWidget(self.choose_files)
        self.body.addLayout(where)

        how = QHBoxLayout()
        how.setSpacing(SPACE.sm)
        self.subfolders = SegmentedControl(list(_WHERE), label="Look in")
        how.addWidget(self.subfolders)
        how.addStretch(1)
        self.start = Button("Import", Variant.PRIMARY, icon_name=Icon.IMPORT)
        self.start.clicked.connect(self.import_requested.emit)
        how.addWidget(self.start)
        self.body.addLayout(how)

    def set_source(self, source: ImportRequest | None) -> None:
        self.folder.setText(source.describe() if source is not None else _NOTHING_CHOSEN)

    def set_running(self, running: bool, *, source: ImportRequest | None) -> None:
        for widget in (self.choose, self.choose_files):
            widget.setEnabled(not running)
        # Subfolders are a folder's question; picked files have none.
        by_folder = source is None or source.folder is not None
        self.subfolders.setEnabled(not running and by_folder)
        self.subfolders.setToolTip("" if by_folder else "Only for a folder.")
        self.start.setEnabled(source is not None and not running)
        if running:
            self.start.setToolTip("An import is running.")
        elif source is None:
            self.start.setToolTip("Choose a folder or files first.")
        else:
            self.start.setToolTip("")

    def request(self, source: ImportRequest) -> ImportRequest:
        return ImportRequest(
            folder=source.folder,
            files=source.files,
            subfolders=_WHERE[self.subfolders.current()],
        )


# --- the password question ----------------------------------------------------------


class _PasswordPanel(QFrame):
    """Under the table, for the protected PDF selected in it: Import with this
    password, Skip the file for now, or Cancel. Enter imports, Esc cancels."""

    unlock_requested = Signal(str)
    skip_requested = Signal()
    closed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("askPanel", True)
        self.setAccessibleName("Password for a protected PDF")
        column = QVBoxLayout(self)
        pad = METRIC.card_padding
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(SPACE.sm)
        self.title = Label("This PDF needs a password", TYPE.subtitle)
        column.addWidget(self.title)
        self.question = Label("", TYPE.body, wrap=True, max_ch=METRIC.reading_column_ch)
        column.addWidget(self.question)

        row = QHBoxLayout()
        row.setSpacing(SPACE.sm)
        self.field = QLineEdit()
        set_text_style(self.field, TYPE.body)
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.setPlaceholderText("Password")
        self.field.setAccessibleName("Password")
        self.field.textChanged.connect(self._sync)
        self.field.returnPressed.connect(self._unlock)
        row.addWidget(self.field, 1)
        self.cancel = Button("Cancel", Variant.GHOST)
        self.cancel.clicked.connect(self.closed.emit)
        self.skip = Button("Skip file")
        self.skip.setToolTip("Leave it out of this import. The next import asks again.")
        self.skip.clicked.connect(self.skip_requested.emit)
        self.unlock = Button("Import", Variant.PRIMARY)
        self.unlock.clicked.connect(self._unlock)
        for button in (self.cancel, self.skip, self.unlock):
            row.addWidget(button)
        column.addLayout(row)

        self.hint = Label("", TYPE.small, tone="secondary", wrap=True)
        column.addWidget(self.hint)
        self._busy = False
        self.hide()

    def ask(self, name: str) -> None:
        # Opens with English words: a sentence takes its direction from its first
        # letter, and an Arabic file name first would turn it right to left.
        self.question.setText(
            f"The file “{isolate(name)}” is protected. "
            "Enter its password to import it, or skip it for now."
        )
        self.field.clear()
        self._busy = False
        self._set_hint("Enter imports it. Esc cancels.")
        self._sync()
        self.show()
        self.field.setFocus()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self._set_hint("Opening the file…")
        self._sync()

    def wrong_password(self, message: str) -> None:
        self.set_busy(False)
        self._set_hint(message, tone="danger")
        self.field.selectAll()
        self.field.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # The field and the buttons pass Esc up to here.
        if event.key() == Qt.Key.Key_Escape and not self._busy:
            self.closed.emit()
            return
        super().keyPressEvent(event)

    def _unlock(self) -> None:
        if self.field.text() and not self._busy:
            self.unlock_requested.emit(self.field.text())

    def _sync(self) -> None:
        self.field.setEnabled(not self._busy)
        self.cancel.setEnabled(not self._busy)
        self.skip.setEnabled(not self._busy)
        self.unlock.setEnabled(not self._busy and bool(self.field.text()))

    def _set_hint(self, text: str, *, tone: str = "secondary") -> None:
        self.hint.setText(text)
        if self.hint.property("tone") != tone:
            self.hint.setProperty("tone", tone)
            self.hint.style().unpolish(self.hint)
            self.hint.style().polish(self.hint)


# --- the screen -------------------------------------------------------------------------


class ImportScreen(Screen):
    """Starts an import and shows every file as it goes. Its progress is here and in
    Activity; Cancel works from either."""

    loading_text = "Importing"
    loading_skeleton = ((Shape.ROWS, 5),)

    def __init__(self, services: AppServices, start: Start, cancel: Callable[[], None]) -> None:
        super().__init__(
            ScreenId.IMPORT,
            "Bring a folder of PDFs, Word and PowerPoint files, and scans into the library.",
        )
        self._services, self._start, self._cancel_run = services, start, cancel
        #: What Import will import: a folder or files, before the options are added.
        self._source: ImportRequest | None = None
        self._running = False
        self._cancelling = False
        self._busy = False  # a single file being tried again
        self._rows: list[ImportRow] = []
        self._index: dict[Path, int] = {}
        self._in_table = 0  # rows the table has been given; the rest wait for _flush
        self._settled = 0
        #: The files being read now: name, and when they started (earliest first).
        self._reading: dict[Path, tuple[str, float]] = {}
        # While a file is being read the only news is time passing: the progress
        # says how long, once a second, so a long read is not mistaken for a hang.
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._sync_progress)

        self.options = _Options()
        self.options.choose_requested.connect(self.choose)
        self.options.choose_files_requested.connect(self.choose_files)
        self.options.import_requested.connect(self.import_now)
        self.controls.addWidget(self.options)

        self.progress = ProgressCard("")
        self.progress.cancel_requested.connect(self._stop_run)
        self.progress.hide()
        self.body.addWidget(self.progress)

        card = Card(padded=False)
        self.summary = Label("", TYPE.small, tone="secondary", tabular=True, wrap=True)
        self.summary.setContentsMargins(
            METRIC.card_padding, SPACE.sm, METRIC.card_padding, SPACE.sm
        )
        card.body.addWidget(self.summary)
        self.table = DataTable(
            [
                Column("File", lambda r: r.name),
                Column("Pages", lambda r: r.pages, numeric=True, width=METRIC.rail // 3),
                Column("OCR", lambda r: r.ocr, width=METRIC.rail // 2),
                Column("Status", lambda r: r.status, pill=True, width=METRIC.rail * 2 // 3),
                Column("Result", lambda r: r.result),
            ],
            label="Files in this import",
        )
        self.table.selectionModel().selectionChanged.connect(self._sync_actions)
        self.table.row_activated.connect(lambda _: self._act_on_selection())
        card.body.addWidget(self.table, 1)

        # Under the table, for the file selected in it; gone when there is nothing to do.
        self.action_row = QWidget()
        actions = QHBoxLayout(self.action_row)
        actions.setContentsMargins(METRIC.card_padding, SPACE.sm, METRIC.card_padding, SPACE.sm)
        actions.setSpacing(SPACE.sm)
        self.password_button = Button("Enter password…")
        self.password_button.clicked.connect(self._ask_password)
        self.retry_button = Button("Try again", icon_name=Icon.UNDO)
        self.retry_button.clicked.connect(self._retry)
        actions.addWidget(self.password_button)
        actions.addWidget(self.retry_button)
        self.hint = Label("", TYPE.small, tone="muted", wrap=True)
        actions.addWidget(self.hint, 1)
        card.body.addWidget(self.action_row)

        self.password_panel = _PasswordPanel()
        self.password_panel.unlock_requested.connect(self._unlock)
        self.password_panel.skip_requested.connect(self._skip)
        self.password_panel.closed.connect(self._close_password)
        card.body.addWidget(self.password_panel)
        self.body.addWidget(card, 1)

        self._sync_actions()
        self._sync_options()
        self.show_empty(self.empty_spec())

    @property
    def running(self) -> bool:
        return self._running

    def rows(self) -> list[ImportRow]:
        return list(self._rows)

    # Choosing and starting

    def choose(self) -> None:
        """Choose a folder: everything in it is imported."""
        folder = self._services.choose_folder(self)
        if folder is not None:
            self._chosen(ImportRequest(folder=folder))

    def choose_files(self) -> None:
        """Pick the files themselves."""
        files = self._services.choose_files(self)
        if files:
            self._chosen(ImportRequest(files=tuple(files)))

    def _chosen(self, source: ImportRequest) -> None:
        self._source = source
        self.options.set_source(source)
        self._sync_options()
        self.options.start.setFocus()

    def import_now(self) -> None:
        if self._source is None:
            self.choose()
            if self._source is None:
                return
        if not self._running:
            self._start(self.options.request(self._source))

    # The run, as the window reports it

    def begin(self, request: ImportRequest) -> None:
        """A run has started: an empty table, and the progress over it."""
        self._source = replace(request, password=None)  # the source; never the password
        self.options.set_source(request)
        self._running, self._cancelling = True, False
        self._rows, self._index, self._in_table = [], {}, 0
        self._settled, self._reading = 0, {}
        self._clock.start()
        self.table.set_rows([])
        self._close_password()
        self.summary.hide()
        looking = "Looking through the folder…" if request.folder else "Reading the files…"
        self.progress.reset(f"Importing from {request.describe()}", looking)
        self.progress.show()
        self._sync_options()
        self._sync_actions()
        self.show_ready()

    def show_file(self, outcome: object) -> None:
        """One file's outcome as it changes: queued, reading, how it ended."""
        if not isinstance(outcome, FileOutcome):
            return
        self._put(ImportRow(outcome))
        if self._running:
            self._sync_progress()

    def finish(self, report: IngestReport) -> None:
        """The run is over. The report is the last word on every file."""
        for outcome in report.outcomes:
            self._put(ImportRow(outcome))
        self._flush()
        self._running = False
        self._clock.stop()
        self.progress.hide()
        self._sync_summary(cancelled=report.cancelled)
        self._sync_options()
        self._sync_actions()
        if not self._rows:
            self.show_empty(
                EmptySpec(
                    Icon.FOLDER_OPEN,
                    "No files in that folder",
                    "Nothing to import was found there. Choose another folder, look in "
                    "its subfolders too, or pick the files themselves.",
                    primary=Action("Choose folder…", self.choose),
                    secondary=Action("Choose files…", self.choose_files),
                )
            )
        else:
            self.show_ready()

    def fail(self, error: BaseException) -> None:
        self._running = False
        self._clock.stop()
        self.progress.hide()
        self._sync_options()
        self._sync_actions()
        self.show_error(error, fix=Action("Try again", self.import_now))

    # Rows

    def _put(self, row: ImportRow) -> None:
        path = row.outcome.path
        index = self._index.get(path)
        before = self._rows[index].outcome.status if index is not None else None
        if index is None:
            self._index[path] = len(self._rows)
            self._rows.append(row)
            # The folder's files arrive all at once at the start: added to the table
            # together, once they have, rather than one reset per file.
            QTimer.singleShot(0, self._flush)
        else:
            self._rows[index] = row
            if index < self._in_table:
                self.table.replace_row(index, row)
        after = row.outcome.status
        if (before is None or before in _OPEN) and after not in _OPEN:
            self._settled += 1
        elif before is not None and before not in _OPEN and after in _OPEN:
            self._settled -= 1  # being tried again
        if after is IngestStatus.IMPORTING:
            self._reading.setdefault(path, (row.name, time.monotonic()))
        else:
            self._reading.pop(path, None)

    def _flush(self) -> None:
        if self._in_table == len(self._rows):
            return
        selected = self._selected()
        self.table.set_rows(self._rows)
        self._in_table = len(self._rows)
        if selected is not None:
            self.table.select_row(self._index[selected.outcome.path])

    def _selected(self) -> ImportRow | None:
        index = self.table.selected_row()
        return self._rows[index] if index is not None and index < len(self._rows) else None

    # Progress and summary

    def _sync_progress(self) -> None:
        total = len(self._rows)
        if not total:
            return
        noun = "file" if total == 1 else "files"
        where = self._source.folder if self._source is not None else None
        self.progress.set_title(
            f"Importing {total} {noun} from {where}" if where else f"Importing {total} {noun}"
        )
        reading = list(self._reading.values())
        done = f"{self._settled} of {total} done"
        if reading:
            # The one reading longest is the one worth naming.
            name, since = reading[0]
            seconds = time.monotonic() - since
            took = f" ({_duration(seconds)})" if seconds >= 10 else ""
            more = f" and {len(reading) - 1} more" if len(reading) > 1 else ""
            detail = f"Reading {isolate(name)}{took}{more} · {done}"
            if seconds >= _SLOW_SECONDS:
                detail += (
                    ". Text in scans and images is read by the local vision model, "
                    "which can take minutes a page without a GPU."
                )
        else:
            detail = done
        if self._cancelling:
            detail = f"Stopping after the files being read · {done}"
        self.progress.set_progress(round(100 * self._settled / total), detail)

    def _sync_summary(self, *, cancelled: bool = False) -> None:
        counts = _tally(len(self._rows), Counter(row.outcome.status for row in self._rows))
        self.summary.setText(("Import cancelled. " if cancelled else "") + counts)
        self.summary.setVisible(bool(self._rows))

    def load(self) -> None:
        """The last run, as the Overview's card shows it, until one starts here (the
        redesign's File → Import). A run on show already, or under way, stays."""
        if self._running or self._rows:
            return
        run = self._services.import_runs.last()
        if run is not None:
            self.show_last_run(run)

    def show_last_run(self, run: ImportRun) -> None:
        when = f"{short_date(run.finished_at)}, {run.finished_at:%H:%M}"
        counts = _tally(
            run.files,
            {
                IngestStatus.PROCESSED: run.imported,
                IngestStatus.SKIPPED: run.skipped,
                IngestStatus.NEEDS_PASSWORD: run.needs_password,
                IngestStatus.FAILED: run.failed,
            },
        )
        cancelled = "Cancelled. " if run.cancelled else ""
        self.summary.setText(
            f"Last import: {when}, from {display_path(run.source)}. {cancelled}{counts}"
        )
        self.summary.show()
        self.show_ready()

    # Acting on a file

    def _sync_actions(self) -> None:
        row = self._selected()
        status = row.outcome.status if row is not None else None
        idle = not self._running and not self._busy
        self.password_button.setVisible(status is IngestStatus.NEEDS_PASSWORD)
        self.password_button.setEnabled(idle)
        retryable = status in (IngestStatus.FAILED, IngestStatus.CANCELLED)
        self.retry_button.setVisible(retryable)
        self.retry_button.setEnabled(idle)
        if self._running and (retryable or status is IngestStatus.NEEDS_PASSWORD):
            self.hint.setText("Available when the import is done.")
        elif row is None and any(
            r.outcome.status is IngestStatus.NEEDS_PASSWORD for r in self._rows
        ):
            self.hint.setText("Select a protected file to enter its password.")
        else:
            self.hint.setText("")
        self.action_row.setVisible(
            not self.password_button.isHidden()
            or not self.retry_button.isHidden()
            or bool(self.hint.text())
        )
        if row is None or status is not IngestStatus.NEEDS_PASSWORD:
            self._close_password()

    def _act_on_selection(self) -> None:
        row = self._selected()
        if row is None or self._running or self._busy:
            return
        if row.outcome.status is IngestStatus.NEEDS_PASSWORD:
            self._ask_password()
        elif row.outcome.status in (IngestStatus.FAILED, IngestStatus.CANCELLED):
            self._retry()

    def _ask_password(self) -> None:
        row = self._selected()
        if row is not None and row.outcome.status is IngestStatus.NEEDS_PASSWORD:
            self.password_panel.ask(row.name)

    def _close_password(self) -> None:
        if not self.password_panel.isHidden():
            self.password_panel.hide()

    def _unlock(self, password: str) -> None:
        row = self._selected()
        if row is None:
            return
        path, name = row.outcome.path, row.name
        self.password_panel.set_busy(True)

        def opened(outcome: FileOutcome) -> None:
            if outcome.status is IngestStatus.NEEDS_PASSWORD:
                self.password_panel.wrong_password(
                    "That password did not open it. Try again, or skip the file."
                )
                return
            self._close_password()
            Toast.show_in(self.window(), f"Imported “{isolate(name)}”.")

        self._try_again(path, password, opened)

    def _skip(self) -> None:
        row = self._selected()
        if row is None:
            return
        outcome = row.outcome.model_copy(
            update={"status": IngestStatus.SKIPPED, "reason": _LEFT_OUT}
        )
        self._put(ImportRow(outcome))
        self._close_password()
        self._sync_summary()
        self._sync_actions()

    def _retry(self) -> None:
        row = self._selected()
        if row is not None:
            self._try_again(row.outcome.path, None, lambda _: None)

    def _try_again(
        self, path: Path, password: str | None, then: Callable[[FileOutcome], None]
    ) -> None:
        """Import one file again off the UI thread; its row reads "Reading…" meanwhile."""
        index = self._index[path]
        before = self._rows[index]
        importer = self._services.importer
        self._busy = True
        reading = before.outcome.model_copy(update={"status": IngestStatus.IMPORTING})
        if password is None:
            self._put(ImportRow(reading))
        self._sync_actions()

        def done(outcome: object) -> None:
            self._busy = False
            if isinstance(outcome, FileOutcome):
                if outcome.status is IngestStatus.NEEDS_PASSWORD and password is not None:
                    self._put(before)  # a wrong password changes nothing on the row
                else:
                    self._put(ImportRow(outcome))
                self._sync_summary()
                then(outcome)
            self._sync_actions()

        def failed(error: Exception) -> None:
            self._busy = False
            self._put(before)
            self._sync_actions()
            problem = describe_error(error)
            if password is not None:
                self.password_panel.wrong_password(f"{problem.title}. {problem.cause}")
            else:
                Toast.show_in(self.window(), f"Could not import it: {problem.title}.")

        run_in_background(
            lambda: importer.retry(path, password=password),
            on_done=done,
            on_failed=failed,
            context=self,
        )

    # Cancel and state

    def _stop_run(self) -> None:
        self._cancelling = True
        self._cancel_run()
        self._sync_progress()

    def _sync_options(self) -> None:
        self.options.set_running(self._running, source=self._source)

    def empty_spec(self) -> EmptySpec:
        return EmptySpec(
            Icon.FOLDER_OPEN,
            "Nothing imported yet",
            "Choose a folder, or pick the files themselves, then Import. Files already "
            "in the library are skipped, and one unreadable file never stops the rest.",
            primary=Action("Choose folder…", self.choose),
            secondary=Action("Choose files…", self.choose_files),
        )

    def sample_error(self) -> BaseException:
        return PermissionError("D:\\Shared\\Legal\\2026 intake could not be opened")
