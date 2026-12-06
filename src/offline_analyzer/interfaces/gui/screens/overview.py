"""The Overview screen (T9): the landing screen. It has to answer "what do I do next"
without anyone explaining the app.

Every card leads somewhere:

* Needs review -- the documents a person should check. A row opens one; Review all
  shows them in Documents.
* Health -- every check that is not working, with its fix and a link to Settings &
  health. The same list as Settings and the rail's badge: all three read one report
  (`HealthReport.problems`), handed out by the window.
* Last import -- how the last run ended, kept across restarts; leads to Import.
* By category -- how many documents in each. A row shows that category in Documents.
* Recent documents -- the latest by date. A row opens one.

Quick actions sit in the header: Search and Import documents. With nothing imported
the screen is one empty state pointing at Import.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from offline_analyzer.core.models import HealthReport, HealthState, ImportRun
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.base import EmptySpec, Screen
from offline_analyzer.interfaces.gui.screens.common import short_date
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.library import (
    DocumentRow,
    Go,
    document_rows,
    nothing_imported,
)
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE, TYPE, Tone
from offline_analyzer.interfaces.gui.widgets import (
    Button,
    Card,
    Column,
    DataTable,
    Icon,
    Label,
    LinkButton,
    Status,
    Tag,
    Variant,
    display_path,
)
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape

#: Documents in a category, or with a status: where a card's "show them all" leads.
ShowDocuments = Callable[[str | None, Status | None], None]
#: Rows a list card shows before "All documents" takes over.
_RECENT = 8
_STATE = {
    HealthState.WARNING: ("Warning", Tone.WARNING),
    HealthState.FAILED: ("Failed", Tone.DANGER),
}


@dataclass(frozen=True)
class _Library:
    rows: list[DocumentRow]
    last_import: ImportRun | None
    #: For "Start here": whether a question was ever asked, a document ever filled.
    asked: bool = False
    filled: bool = False


#: The three things the app is for, in the order a newcomer does them:
#: (title, what it means, the button, where it goes).
STEPS = (
    (
        "Add your documents",
        "Bring in your PDFs, Word files and scans. The app reads them and makes a summary of each.",
        "Import documents",
        ScreenId.IMPORT,
    ),
    (
        "Ask about them, or search",
        "Ask a question in your own words; the answer shows which pages it came from.",
        "Ask a question",
        ScreenId.CHAT,
    ),
    (
        "Make a document",
        "A CV, a letter, a report: say what you need in the chat, then change it by talking.",
        "Open the chat",
        ScreenId.CHAT,
    ),
)


def _trailing(*widgets: QWidget) -> QWidget:
    """A card header's right-hand side: a count, then where the card leads."""
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(SPACE.sm)
    for widget in widgets:
        row.addWidget(widget)
    return holder


def _plural(count: int, one: str, several: str | None = None) -> str:
    return f"{count} {one if count == 1 else several or one + 's'}"


class _ListCard(Card):
    """A card holding a table whose rows lead somewhere, and a line for when it is
    empty. A click or Enter on a row calls `open_row` with that row."""

    def __init__(
        self,
        title: str,
        columns: list[Column],
        *,
        label: str,
        empty: str,
        trailing: QWidget,
        open_row: Callable[[object], None],
    ) -> None:
        super().__init__(title, trailing=trailing, padded=False)
        self._rows: list[object] = []
        self._open_row = open_row
        self.table = DataTable(columns, label=label)
        self.table.clicked.connect(lambda index: self._open(index.row()))
        self.table.row_activated.connect(self._open)
        self.body.addWidget(self.table, 1)
        self.empty = Label(empty, TYPE.body, tone="secondary", wrap=True)
        self.empty.setContentsMargins(
            METRIC.card_padding, METRIC.card_padding, METRIC.card_padding, METRIC.card_padding
        )
        # Whichever of the two shows takes the card's height: no spacer to share it.
        self.body.addWidget(self.empty, 1, Qt.AlignmentFlag.AlignTop)

    def set_rows(self, rows: list[object]) -> None:
        self._rows = rows
        self.table.set_rows(rows)
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)

    def _open(self, row: int) -> None:
        if 0 <= row < len(self._rows):
            self._open_row(self._rows[row])


class OverviewScreen(Screen):
    loading_text = "Reading the library"
    loading_skeleton = ((Shape.CARDS, 4), (Shape.ROWS, 5))
    #: Refresh: the whole app reads everything again (the window does it).
    refresh_requested = Signal()

    def __init__(
        self,
        services: AppServices,
        go: Go,
        open_document: Callable[[str], None],
        show_documents: ShowDocuments,
    ) -> None:
        super().__init__(
            ScreenId.OVERVIEW, "What is in the library, what needs attention, and what next."
        )
        self._services, self._go = services, go
        self._open_document, self._show_documents = open_document, show_documents

        # Quick actions: what a person most often does next from here.
        self.refresh_button = Button("Refresh")
        self.refresh_button.setToolTip(
            "Read everything again: the library, every screen, and the health checks."
        )
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self.header.add_action(self.refresh_button)
        search = Button("Search", icon_name=Icon.SEARCH)
        search.clicked.connect(lambda: go(ScreenId.SEARCH))
        self.header.add_action(search)
        start = Button("Import documents", Variant.PRIMARY, icon_name=Icon.IMPORT)
        start.clicked.connect(lambda: go(ScreenId.IMPORT))
        self.header.add_action(start)

        # Needs review
        self.review_count = Label("", TYPE.small, tone="muted", tabular=True)
        review_all = LinkButton("Review all", small=True)
        review_all.clicked.connect(lambda: show_documents(None, Status.NEEDS_REVIEW))
        self.review = _ListCard(
            "Needs review",
            [
                Column("Document", lambda r: r.title),
                Column("Modified", lambda r: r.modified, numeric=True, width=METRIC.rail // 2),
            ],
            label="Documents needing review",
            empty="Nothing needs review. Documents whose scan or category the app was "
            "unsure of appear here.",
            trailing=_trailing(self.review_count, review_all),
            open_row=lambda r: open_document(r.id),  # type: ignore[attr-defined]
        )

        # Health
        self.health_count = Label("", TYPE.small, tone="muted", tabular=True)
        to_settings = LinkButton("Settings & health", small=True)
        to_settings.clicked.connect(lambda: go(ScreenId.SETTINGS))
        self.health = Card(
            "Health", trailing=_trailing(self.health_count, to_settings), padded=False
        )
        self._health_rows = QVBoxLayout()
        self._health_rows.setContentsMargins(0, 0, 0, 0)
        self._health_rows.setSpacing(0)
        self.health.body.addLayout(self._health_rows)
        self.health.body.addStretch(1)
        self._health_line("Checking this machine…")

        # Last import
        to_import = LinkButton("Import", small=True)
        to_import.clicked.connect(lambda: go(ScreenId.IMPORT))
        self.last_import = Card("Last import", trailing=to_import)
        self.import_when = Label("", TYPE.strong, tabular=True)
        self.import_source = Label("", TYPE.small, tone="muted", elide=True)
        self.import_counts = Label("", TYPE.body, tone="secondary", wrap=True)
        for widget in (self.import_when, self.import_source, self.import_counts):
            self.last_import.body.addWidget(widget)
        self.last_import.body.addStretch(1)

        # By category
        self.total = Label("", TYPE.small, tone="muted", tabular=True)
        all_documents = LinkButton("All documents", small=True)
        all_documents.clicked.connect(lambda: show_documents(None, None))
        self.categories = _ListCard(
            "By category",
            [
                Column("Category", lambda r: r[0]),
                Column("Documents", lambda r: r[1], numeric=True, width=METRIC.rail // 2),
            ],
            label="Documents by category",
            empty="No categories yet: documents get one when they are summarized.",
            trailing=_trailing(self.total, all_documents),
            open_row=self._open_category,
        )

        # Recent documents
        recent_all = LinkButton("All documents", small=True)
        recent_all.clicked.connect(lambda: show_documents(None, None))
        self.recent = _ListCard(
            "Recent documents",
            [
                Column("Document", lambda r: r.title),
                Column("Status", lambda r: r.status, pill=True, width=METRIC.rail * 2 // 3),
                Column("Modified", lambda r: r.modified, numeric=True, width=METRIC.rail // 2),
            ],
            label="The most recent documents",
            empty="",
            trailing=recent_all,
            open_row=lambda r: open_document(r.id),  # type: ignore[attr-defined]
        )

        grid = QGridLayout()
        grid.setSpacing(METRIC.section_gap)
        # What needs doing first, across the top; what is there, underneath.
        grid.addWidget(self.review, 0, 0)
        grid.addWidget(self.health, 0, 1)
        grid.addWidget(self.last_import, 0, 2)
        grid.addWidget(self.categories, 1, 0)
        grid.addWidget(self.recent, 1, 1, 1, 2)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        grid.setRowStretch(1, 1)
        self.body.addWidget(self._start_here(go))
        self.body.addLayout(grid, 1)

    def _start_here(self, go: Go) -> Card:
        """What to do first, for someone new: three steps, each ticked off when done,
        each with the button that does it. Hidden once all three are done."""
        self.start_card = Card("Start here")
        row = QHBoxLayout()
        row.setSpacing(METRIC.section_gap)
        self.step_marks: list[Label] = []
        self.step_buttons: list[Button] = []
        for number, (title, note, action, screen) in enumerate(STEPS, start=1):
            column = QVBoxLayout()
            column.setSpacing(SPACE.xxs)
            # The step's title in the interface language: "2. Ask ..." is in no catalog.
            mark = Label(f"{number}. {t(title)}", TYPE.strong, wrap=True)
            column.addWidget(mark)
            column.addWidget(Label(note, TYPE.small, tone="secondary", wrap=True))
            button = Button(action, Variant.SECONDARY)
            button.clicked.connect(lambda _=False, screen=screen: go(screen))
            column.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
            column.addStretch(1)
            row.addLayout(column, 1)
            self.step_marks.append(mark)
            self.step_buttons.append(button)
        self.start_card.body.addLayout(row)
        return self.start_card

    def _show_steps(self, library: _Library) -> None:
        done = [bool(library.rows), library.asked, library.filled]
        for number, ((title, *_rest), mark, finished) in enumerate(
            zip(STEPS, self.step_marks, done, strict=True), start=1
        ):
            mark.setText(f"\u2713 {title} (done)" if finished else f"{number}. {t(title)}")
            mark.setProperty("tone", "muted" if finished else None)
        # The first step not done yet is the one to do: its button stands out.
        next_step = next((i for i, finished in enumerate(done) if not finished), None)
        for index, button in enumerate(self.step_buttons):
            button.setProperty("variant", "primary" if index == next_step else "secondary")
            button.style().unpolish(button)
            button.style().polish(button)
        self.start_card.setVisible(next_step is not None)

    # The library

    def load(self) -> None:
        services, runs = self._services, self._services.import_runs

        def read(_: object) -> _Library:
            chats, projects = services.chats, services.projects
            return _Library(
                document_rows(services),
                runs.last(),
                asked=bool(chats.list_sessions(limit=1)) if chats else False,
                filled=bool(projects.list_projects()) if projects else False,
            )

        self.run(
            read,
            what=self.loading_text,
            on_result=self._show,
            empty_when=lambda library: not library.rows,
            empty=self.empty_spec(),
        )

    def _show(self, library: _Library) -> None:
        self._show_steps(library)
        rows = library.rows
        review = sorted(
            (row for row in rows if row.status is Status.NEEDS_REVIEW),
            key=lambda row: row.modified_at,
            reverse=True,
        )
        self.review.set_rows(list(review))
        self.review_count.setText(_plural(len(review), "document"))

        counts = Counter(row.category or "Uncategorized" for row in rows)
        self.categories.set_rows(list(counts.most_common()))
        self.total.setText(_plural(len(rows), "document"))

        recent = sorted(rows, key=lambda row: row.modified_at, reverse=True)[:_RECENT]
        self.recent.set_rows(list(recent))
        self._show_last_import(library.last_import)

    def _show_last_import(self, run: ImportRun | None) -> None:
        if run is None:
            self.import_when.setText("No import yet")
            self.import_source.setText("")
            self.import_counts.setText("Import a folder or files to start the library.")
            return
        self.import_when.setText(f"{short_date(run.finished_at)}, {run.finished_at:%H:%M}")
        self.import_source.setText(display_path(run.source))
        parts = [_plural(run.files, "file"), f"{run.imported} imported"]
        if run.skipped:
            parts.append(f"{run.skipped} skipped")
        if run.needs_password:
            parts.append(_plural(run.needs_password, "needs a password", "need a password"))
        if run.failed:
            parts.append(f"{run.failed} failed")
        counts = " · ".join(parts)
        self.import_counts.setText(f"Cancelled. {counts}" if run.cancelled else counts)

    def _open_category(self, row: object) -> None:
        category = str(cast(tuple[str, int], row)[0])
        self._show_documents(None if category == "Uncategorized" else category, None)

    # Health, from the window: the same report Settings and the rail show

    def show_health(self, report: HealthReport) -> None:
        self._clear_health()
        problems = report.problems
        self.health_count.setText(_plural(len(problems), "warning") if problems else "")
        if not problems:
            self._health_line("Everything the app needs is working.")
            return
        for check in problems:
            self._health_rows.addWidget(
                self._problem(check.name, check.state, check.fix or check.detail)
            )

    def show_health_failure(self) -> None:
        self._clear_health()
        self.health_count.setText("")
        self._health_line("The health checks could not run. Settings & health says why.")

    def _problem(self, name: str, state: HealthState, fix: str) -> QWidget:
        row = QFrame()
        row.setProperty("rule", "bottom")
        column = QVBoxLayout(row)
        pad = METRIC.card_padding
        column.setContentsMargins(pad, SPACE.sm, pad, SPACE.sm)
        column.setSpacing(SPACE.xxs)
        heading = QHBoxLayout()
        heading.setSpacing(SPACE.xs)
        label, tone = _STATE.get(state, ("Warning", Tone.WARNING))
        heading.addWidget(Tag(label, tone, filled=True))
        heading.addWidget(Label(name, TYPE.strong, elide=True), 1)
        column.addLayout(heading)
        column.addWidget(Label(fix, TYPE.small, tone="secondary", wrap=True))
        link = LinkButton("How to fix", small=True)
        link.setAccessibleName(f"How to fix: {name}")
        link.clicked.connect(lambda: self._go(ScreenId.SETTINGS))
        column.addWidget(link)
        return row

    def _health_line(self, text: str) -> None:
        line = Label(text, TYPE.body, tone="secondary", wrap=True)
        line.setContentsMargins(
            METRIC.card_padding, METRIC.card_padding, METRIC.card_padding, METRIC.card_padding
        )
        self._health_rows.addWidget(line)

    def _clear_health(self) -> None:
        while self._health_rows.count():
            item = self._health_rows.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def empty_spec(self) -> EmptySpec:
        return nothing_imported(self._go)
