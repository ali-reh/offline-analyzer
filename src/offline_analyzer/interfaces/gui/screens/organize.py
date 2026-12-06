"""The Organize screen (T10): people must see exactly what will happen to their files
before it happens, and be able to take it back.

The plan is only a plan. Building it, ticking rows, changing a row's category: none of
it touches the disk, and the line above the table says so. Apply copies or moves the
ticked rows as one run -- Move after asking, since it takes files out of the folders
people know them in. Undo last run takes that run back, file by file. Rows whose
category is a guess are tinted and come first: those are the rows to look at.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QWidget

from offline_analyzer.core.models import (
    ApplyReport,
    OrganizePlan,
    OrganizeStrategy,
    PlanItem,
    PlanItemStatus,
    UndoReport,
)
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.base import EmptySpec, Screen
from offline_analyzer.interfaces.gui.screens.common import percent
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.fonts import set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import ICON, METRIC, SPACE, TYPE, Tone
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    Button,
    Card,
    Column,
    DataTable,
    Icon,
    IconLabel,
    Label,
    SegmentedControl,
    Variant,
    display_path,
    isolate,
)
from offline_analyzer.interfaces.gui.workers import WorkContext

_MODES = {"Copy": OrganizeStrategy.COPY, "Move": OrganizeStrategy.MOVE}
_UNCHANGED = "This is a plan. Nothing on disk has changed, and nothing will until you Apply."


@dataclass
class _Row:
    item: PlanItem
    include: bool = True


@dataclass(frozen=True)
class _Loaded:
    plan: OrganizePlan
    can_undo: bool


def _files(count: int) -> str:
    return f"{count} file" if count == 1 else f"{count} files"


class OrganizeScreen(Screen):
    loading_text = "Working out where each document belongs"

    def __init__(self, services: AppServices) -> None:
        super().__init__(
            ScreenId.ORGANIZE,
            "File documents into folders by category and year. Nothing moves until you apply.",
        )
        self._services = services
        self._plan: OrganizePlan | None = None
        self._rows: list[_Row] = []

        self.undo_button = Button("Undo last run", Variant.GHOST, icon_name=Icon.UNDO)
        self.undo_button.setToolTip("Put every file of the last run back where it was.")
        self.undo_button.clicked.connect(self.undo_last)
        self.undo_button.setEnabled(False)
        self.header.add_action(self.undo_button)
        self.done_button = Button("Done", icon_name=Icon.CHECK)
        self.done_button.setToolTip(
            "Keep the organized files where they are, for good. Undo will no longer be available."
        )
        self.done_button.clicked.connect(lambda: self._finishing(True))
        self.done_button.setEnabled(False)
        self.header.add_action(self.done_button)

        # Copy or Move, and Apply.
        how = QHBoxLayout()
        how.setSpacing(SPACE.sm)
        self.mode = SegmentedControl(list(_MODES), label="Organize by", current="Copy")
        self.mode.changed.connect(lambda _: self._sync())
        how.addWidget(self.mode)
        self.move_icon = IconLabel(Icon.WARNING, Tone.WARNING.foreground, ICON.control)
        how.addWidget(self.move_icon)
        self.mode_note = Label("", TYPE.body, tone="secondary", wrap=True)
        how.addWidget(self.mode_note, 1)
        self.apply_button = Button("", Variant.PRIMARY)
        self.apply_button.clicked.connect(self._apply_clicked)
        how.addWidget(self.apply_button)
        self.controls.addLayout(how)

        # Asking before a Move.
        self.confirm_row = QWidget()
        confirm = QHBoxLayout(self.confirm_row)
        confirm.setContentsMargins(0, 0, 0, 0)
        confirm.setSpacing(SPACE.sm)
        self.confirm_text = Label("", TYPE.body, tone="warning", wrap=True)
        confirm.addWidget(self.confirm_text, 1)
        self.cancel_button = Button("Cancel")
        self.cancel_button.clicked.connect(lambda: self._confirming(False))
        self.confirm_button = Button("Move files", Variant.PRIMARY)
        self.confirm_button.clicked.connect(self.apply_now)
        confirm.addWidget(self.cancel_button)
        confirm.addWidget(self.confirm_button)
        self.confirm_row.hide()
        self.controls.addWidget(self.confirm_row)

        # Asking before Done, which cannot be taken back.
        self.finish_row = QWidget()
        finish = QHBoxLayout(self.finish_row)
        finish.setContentsMargins(0, 0, 0, 0)
        finish.setSpacing(SPACE.sm)
        finish.addWidget(IconLabel(Icon.WARNING, Tone.WARNING.foreground, ICON.control))
        self.finish_text = Label(
            "Finalize the organized files? They will stay where they are now, and Undo "
            "last run will no longer be available. This cannot be reversed.",
            TYPE.body,
            tone="warning",
            wrap=True,
        )
        finish.addWidget(self.finish_text, 1)
        self.keep_cancel = Button("Cancel")
        self.keep_cancel.clicked.connect(lambda: self._finishing(False))
        self.keep_button = Button("Finalize", Variant.PRIMARY, icon_name=Icon.CHECK)
        self.keep_button.clicked.connect(self.finalize)
        finish.addWidget(self.keep_cancel)
        finish.addWidget(self.keep_button)
        self.finish_row.hide()
        self.controls.addWidget(self.finish_row)

        # What has (and has not) happened.
        self.notice = Label(_UNCHANGED, TYPE.body, tone="secondary", wrap=True)
        self.controls.addWidget(self.notice)
        self.last_run = Label("", TYPE.small, tone="muted", wrap=True)
        self.last_run.hide()
        self.controls.addWidget(self.last_run)

        card = Card(padded=False)
        self.table = DataTable(
            [
                Column(
                    "",
                    lambda r: "Included" if r.include else "Left out",
                    width=METRIC.table_row,
                    check=lambda r: r.include,
                    on_check=self._tick,
                ),
                Column("File", lambda r: display_path(r.item.source)),
                Column("Goes to", lambda r: self._folder(r.item)),
                Column("Category", lambda r: r.item.category or "", width=METRIC.rail * 2 // 3),
                Column(
                    "Confidence",
                    lambda r: percent(r.item.confidence) or "—",
                    numeric=True,
                    width=METRIC.rail // 2,
                ),
            ],
            label="Organize plan",
            warn=lambda r: self._unsure(r.item),
        )
        # Paths share their start; cut in the middle, the file name stays in view.
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._sync_editor())
        card.body.addWidget(self.table, 1)

        editor = QHBoxLayout()
        pad = METRIC.card_padding
        editor.setContentsMargins(pad, SPACE.sm, pad, SPACE.sm)
        editor.setSpacing(SPACE.sm)
        self.editor_label = Label("Select a row to change its category.", TYPE.small, tone="muted")
        editor.addWidget(self.editor_label, 1)
        self.category = QComboBox()
        self.category.setEditable(True)
        set_text_style(self.category, TYPE.body)
        self.category.setAccessibleName("Category for the selected file")
        self.category.setMinimumWidth(METRIC.rail)
        self.category.activated.connect(lambda _: self._recategorize())
        line = self.category.lineEdit()
        if line is not None:
            line.returnPressed.connect(self._recategorize)
        editor.addWidget(self.category)
        card.body.addLayout(editor)
        self.body.addWidget(card, 1)
        self._sync()
        self._sync_editor()

    # The plan

    def load(self) -> None:
        organize = self._services.organize

        def read(_: WorkContext) -> _Loaded:
            return _Loaded(organize.plan(), organize.can_undo())

        self.run(
            read,
            what=self.loading_text,
            on_result=self._show,
            empty_when=lambda loaded: not loaded.plan.ready,
            empty=self.empty_spec(),
        )

    def _show(self, loaded: _Loaded) -> None:
        self._plan = loaded.plan
        self.undo_button.setEnabled(loaded.can_undo)
        self.done_button.setEnabled(loaded.can_undo)
        # Least sure first: those are the rows a person should look at. A category
        # with no score recorded is not a guess, only unscored: it goes last.
        ready = sorted(
            loaded.plan.ready,
            key=lambda item: (item.confidence is None, item.confidence or 0.0),
        )
        self._rows = [_Row(item) for item in ready]
        self.table.set_rows(self._rows)
        self._sync()
        self._sync_editor()

    def _folder(self, item: PlanItem) -> str:
        destination = item.destination
        if destination is None:
            return ""
        base = self._plan.base if self._plan is not None else None
        if base is not None and destination.is_relative_to(base):
            return str(destination.parent.relative_to(base))
        return str(destination.parent)

    def _unsure(self, item: PlanItem) -> bool:
        low = self._services.organize.low_confidence
        return item.confidence is not None and item.confidence < low

    def _tick(self, row: object, included: bool) -> None:
        if isinstance(row, _Row):
            row.include = included
            self._sync()

    # Categories

    def _sync_editor(self) -> None:
        row = self._selected()
        self.category.setEnabled(row is not None)
        if row is None:
            self.editor_label.setText("Select a row to change its category.")
            return
        self.editor_label.setText(f"Category for {isolate(row.item.source.name)}:")
        known = sorted({r.item.category for r in self._rows if r.item.category})
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItems(known)
        self.category.setCurrentText(row.item.category or "")
        self.category.blockSignals(False)

    def _recategorize(self) -> None:
        """File the selected row under the category chosen. Only the plan changes."""
        row, plan = self._selected(), self._plan
        category = self.category.currentText().strip()
        if row is None or plan is None or not category or category == row.item.category:
            return
        document_id = row.item.document_id
        plan = self._services.organize.recategorize(plan, document_id, category)
        self._plan = plan
        items = {item.document_id: item for item in plan.items}
        for each in self._rows:
            each.item = items.get(each.item.document_id, each.item)
        index = next(i for i, r in enumerate(self._rows) if r.item.document_id == document_id)
        self.table.set_rows(self._rows)
        self.table.select_row(index)
        self._sync()

    def _selected(self) -> _Row | None:
        index = self.table.selected_row()
        return self._rows[index] if index is not None and index < len(self._rows) else None

    # Apply and Undo

    def _ticked(self) -> list[PlanItem]:
        return [
            row.item
            for row in self._rows
            if row.include and row.item.status is not PlanItemStatus.SKIPPED
        ]

    def _strategy(self) -> OrganizeStrategy:
        return _MODES[self.mode.current()]

    def _apply_clicked(self) -> None:
        if self._strategy() is OrganizeStrategy.MOVE:
            self._confirming(True)
        else:
            self.apply_now()

    def _confirming(self, asking: bool) -> None:
        if asking:
            base = self._plan.base if self._plan is not None else ""
            self.confirm_text.setText(
                f"Move {_files(len(self._ticked()))} out of their folders into {base}? "
                "They will no longer be where people find them now. Undo last run can "
                "put them back."
            )
        self.confirm_row.setVisible(asking)
        self.apply_button.setVisible(not asking)
        if asking:
            self.confirm_button.setFocus()

    def _finishing(self, asking: bool) -> None:
        self.finish_row.setVisible(asking)
        if asking:
            self.keep_button.setFocus()

    def finalize(self) -> None:
        """Done: the files stay where the runs put them, and Undo is no longer offered."""
        self._finishing(False)
        organize = self._services.organize

        def finalized(count: int) -> None:
            self._show_last_run(
                f"Finalized: {_files(count)} stay where they are. Undo is no longer "
                "available for them."
            )
            QTimer.singleShot(0, self.load)

        self.run(lambda _: organize.finalize(), what="Finalizing", on_result=finalized)

    def apply_now(self) -> None:
        """Copy or move the ticked rows, as one run Undo can take back."""
        plan, items = self._plan, self._ticked()
        self._confirming(False)
        if plan is None or not items:
            return
        strategy, organize = self._strategy(), self._services.organize
        to_apply = OrganizePlan(base=plan.base, items=items)
        doing = "Copying" if strategy is OrganizeStrategy.COPY else "Moving"
        self.run(
            lambda _: organize.apply(to_apply, strategy),
            what=f"{doing} {_files(len(items))}",
            on_result=lambda report: self._applied(report, strategy, plan.base),
        )

    def _applied(self, report: ApplyReport, strategy: OrganizeStrategy, base: Path) -> None:
        done = "Copied" if strategy is OrganizeStrategy.COPY else "Moved"
        # A sentence at a time in the interface language: together they are in no catalog.
        text = t(f"{done} {_files(len(report.placed))} into {base}.")
        if report.skipped:
            reasons = Counter(skip.reason for skip in report.skipped)
            left = "; ".join(f"{count} {t(reason)}" for reason, count in reasons.items())
            text += " " + t(f"{_files(len(report.skipped))} left alone: {left}.")
        if report.placed:
            text += " " + t("Undo last run puts them back.")
        self._show_last_run(text)
        # After this run has finished landing (it still marks the screen ready), or
        # the new plan would show under a stale table.
        QTimer.singleShot(0, self.load)

    def undo_last(self) -> None:
        self._finishing(False)  # undoing answers the Finalize question: no
        organize = self._services.organize
        self.run(
            lambda _: organize.undo_last(),
            what="Putting the last run back",
            on_result=self._undone,
        )

    def _undone(self, report: UndoReport) -> None:
        if report.run_id is None:
            text = "There was no run to undo."
        else:
            text = t(f"Put back {_files(len(report.restored))} from the last run.")
            if report.skipped:
                reasons = Counter(skip.reason for skip in report.skipped)
                left = "; ".join(f"{count} {t(reason)}" for reason, count in reasons.items())
                text += " " + t(f"{_files(len(report.skipped))} left where they are: {left}.")
        self._show_last_run(text)
        # After this run has finished landing (it still marks the screen ready), or
        # the new plan would show under a stale table.
        QTimer.singleShot(0, self.load)

    def _show_last_run(self, text: str) -> None:
        self.last_run.setText(text)
        self.last_run.show()

    # State

    def _sync(self) -> None:
        move = self._strategy() is OrganizeStrategy.MOVE
        count = len(self._ticked())
        self.apply_button.setText(f"{'Move' if move else 'Copy'} {_files(count)}")
        self.apply_button.setEnabled(count > 0)
        self.move_icon.setVisible(move)
        if move:
            self.mode_note.setText(
                "Move takes each file out of the folder it is in now. It will no longer "
                "be where people find it today."
            )
            self.mode_note.setProperty("tone", "warning")
        else:
            self.mode_note.setText("Copy leaves every original where it is.")
            self.mode_note.setProperty("tone", "secondary")
        self.mode_note.style().unpolish(self.mode_note)
        self.mode_note.style().polish(self.mode_note)

        plan = self._plan
        # A sentence at a time in the interface language: together they are in no catalog.
        notice = t(_UNCHANGED)
        if plan is not None:
            notice += " " + t(f"Files go into {plan.base}.")
            ticked, total = count, len(self._rows)
            if ticked < total:
                notice += " " + t(f"{ticked} of {total} ticked.")
            unsure = sum(1 for row in self._rows if self._unsure(row.item))
            if unsure:
                guesses = "category is" if unsure == 1 else "categories are"
                notice += " " + t(f"{unsure} {guesses} a guess: tinted, and listed first.")
            staying = Counter(item.reason for item in plan.items if item.reason)
            if staying:
                why = ", ".join(f"{n} {t(reason)}" for reason, n in staying.items())
                notice += " " + t(f"Staying where they are: {why}.")
        self.notice.setText(notice)

    def empty_spec(self) -> EmptySpec:
        return EmptySpec(
            Icon.FOLDER,
            "Nothing to organize",
            "Every document is already filed where its category says, or none has been "
            "imported yet.",
            primary=Action("Import documents", self.open_screen(ScreenId.IMPORT)),
        )

    def sample_error(self) -> BaseException:
        return PermissionError("The organized folder is read-only")
