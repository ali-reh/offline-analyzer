"""The Export screen (T11): results leave the app here, and the preview is what stops
people exporting the wrong thing.

Choose what (all documents, one category, or the current search results), how (TXT,
JSONL, CSV or SQLite; with the full text or without) and where. The preview below is
the export service's own rendering of the file -- the same code that writes it -- so
what it shows is what the file holds, Arabic and all. A CSV is written with the
byte-order mark Excel needs to read UTF-8, or Arabic comes out as mojibake.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QTextBrowser,
    QVBoxLayout,
)

from offline_analyzer.core.models import ExportFormat, ExportOptions, ExportReport, ExportScope
from offline_analyzer.interfaces.gui.screens.base import EmptySpec, Screen
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.selection import DocumentSelection, documents_count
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
    SegmentedControl,
    Toast,
    Variant,
    display_path,
)
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, SkeletonCover
from offline_analyzer.interfaces.gui.workers import run_in_background

_ALL, _CATEGORY, _RESULTS = "All documents", "One category", "Search results"
#: Documents picked by hand in Documents and Search (selection.py).
_SELECTED = "Selected documents"
_TEXT = {"With full text": True, "Without full text": False}
#: Rows the preview renders: the file's shape, instantly, for any library size.
_PREVIEW_ROWS = 20

_FORMATS = [
    (ExportFormat.TXT, "TXT", "One text file per document, for reading or another tool."),
    (ExportFormat.JSONL, "JSONL", "One JSON object per line: every field, for programs."),
    (ExportFormat.CSV, "CSV", "A table for Excel. Arabic stays intact (UTF-8 with BOM)."),
    (ExportFormat.SQLITE, "SQLite", "A database file with documents, summaries and chunks."),
]


def _documents(count: int) -> str:
    return f"{count} document" if count == 1 else f"{count} documents"


class _FormatCard(QFrame):
    """One format, chosen by click, Space or Enter."""

    chosen = Signal(object)  # ExportFormat

    def __init__(self, fmt: ExportFormat, title: str, description: str) -> None:
        super().__init__()
        self.format = fmt
        self.setProperty("formatCard", True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{title}: {description}")
        column = QVBoxLayout(self)
        pad = METRIC.card_padding
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(SPACE.xxs)
        column.addWidget(Label(title, TYPE.strong))
        column.addWidget(Label(description, TYPE.small, tone="secondary", wrap=True))

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", selected)
        self.setAccessibleDescription("selected" if selected else "")
        self.style().unpolish(self)
        self.style().polish(self)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.chosen.emit(self.format)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.chosen.emit(self.format)
            return
        super().keyPressEvent(event)


@dataclass(frozen=True)
class _Preview:
    text: str
    count: int


@dataclass(frozen=True)
class _Picked:
    id: str
    title: str


class ExportScreen(Screen):
    loading_text = "Preparing the preview"
    loading_skeleton = ((Shape.LINES, 6),)

    def __init__(self, services: AppServices, selection: DocumentSelection | None = None) -> None:
        super().__init__(
            ScreenId.EXPORT, "Write documents and summaries out as TXT, JSONL, CSV or SQLite."
        )
        self._services = services
        self._format = ExportFormat.CSV
        self._destination: Path = services.export.out_dir
        self._results: list[str] = []
        self._query = ""
        self._count = 0
        self._ticket = 0
        #: The ticket of the preview on show: equal to `_ticket` once the newest landed.
        self.shown_ticket = 0
        #: What the last Export wrote.
        self.last_files: list[Path] = []

        # What
        what = QHBoxLayout()
        what.setSpacing(SPACE.sm)
        what.addWidget(Label("Export", TYPE.strong))
        self.selection = selection if selection is not None else DocumentSelection(self)
        self.selection.changed.connect(self._selection_changed)
        self.scope = SegmentedControl(
            [_ALL, _CATEGORY, _RESULTS, _SELECTED], label="Export", current=_ALL
        )
        self.scope.changed.connect(self._scope_changed)
        what.addWidget(self.scope)
        self.category = QComboBox()
        set_text_style(self.category, TYPE.body)
        self.category.setAccessibleName("Category to export")
        self.category.setMinimumWidth(METRIC.rail)
        self.category.currentTextChanged.connect(lambda _: self._changed())
        what.addWidget(self.category)
        self.scope_note = Label("", TYPE.small, tone="secondary", elide=True)
        what.addWidget(self.scope_note, 1)
        self.controls.addLayout(what)

        # How: the formats, and the text
        cards = QHBoxLayout()
        cards.setSpacing(SPACE.sm)
        self.cards: dict[ExportFormat, _FormatCard] = {}
        for fmt, title, description in _FORMATS:
            card = _FormatCard(fmt, title, description)
            card.chosen.connect(self.choose_format)
            self.cards[fmt] = card
            cards.addWidget(card, 1)
        self.controls.addLayout(cards)

        where = QHBoxLayout()
        where.setSpacing(SPACE.sm)
        self.text_option = SegmentedControl(
            list(_TEXT), label="Full text", current="With full text"
        )
        self.text_option.setToolTip(
            "The full text is what makes an export large; summaries, keywords and "
            "categories always go."
        )
        self.text_option.changed.connect(lambda _: self._changed())
        where.addWidget(self.text_option)
        where.addSpacing(SPACE.md)
        where.addWidget(Label("To", TYPE.strong))
        self.destination = Label(
            display_path(self._destination),
            TYPE.body,
            tone="secondary",
            elide=True,
            elide_mode=Qt.TextElideMode.ElideMiddle,
        )
        where.addWidget(self.destination, 1)
        change = Button("Change…", icon_name=Icon.FOLDER_OPEN)
        change.clicked.connect(self.choose_destination)
        where.addWidget(change)
        self.export_button = Button("", Variant.PRIMARY, icon_name=Icon.EXPORT)
        self.export_button.clicked.connect(self.export_now)
        where.addWidget(self.export_button)
        self.controls.addLayout(where)
        self.written = Label("", TYPE.small, tone="muted", elide=True)
        self.written.hide()
        self.controls.addWidget(self.written)

        # The selection, when that is the scope: what will be written, and a way to drop
        # one before writing.
        self.selected_card = Card("Selected for export", padded=False)
        self.selected_table = DataTable(
            [
                Column(
                    "",
                    lambda r: "Selected",
                    width=METRIC.table_row,
                    check=lambda r: r.id in self.selection,
                    on_check=lambda r, picked: self.selection.set(r.id, r.title, picked),
                ),
                Column("Document", lambda r: r.title),
            ],
            label="Documents selected for export",
        )
        self.selected_table.setMaximumHeight(METRIC.column_header + 4 * METRIC.table_row)
        self.selected_card.body.addWidget(self.selected_table)
        self.selected_card.hide()
        self.controls.addWidget(self.selected_card)

        # The preview
        self.preview_card = Card("Preview")
        self.preview = QTextBrowser()
        self.preview.setAccessibleName("Preview of the file")
        self.preview.setLineWrapMode(QTextBrowser.LineWrapMode.NoWrap)
        set_text_style(self.preview, TYPE.mono)
        self.preview_card.body.addWidget(self.preview)
        self._preview_cover = SkeletonCover(self.preview, Shape.LINES, 10)
        self.body.addWidget(self.preview_card, 1)
        self._sync_cards()

    # The choices

    def load(self) -> None:
        """Categories from the library; then the preview."""
        documents = self._services.documents

        def categories() -> list[str]:
            return sorted({d.category for d in documents.list_all() if d.category})

        def show(names: object) -> None:
            self.category.blockSignals(True)
            current = self.category.currentText()
            self.category.clear()
            self.category.addItems(list(names))  # type: ignore[call-overload]
            if current:
                self.category.setCurrentText(current)
            self.category.blockSignals(False)
            self._changed()

        run_in_background(categories, on_done=show, context=self)

    def use_search_results(self, query: str, document_ids: list[str]) -> None:
        """Search's results, as they stand: what "Search results" exports."""
        self._query, self._results = query, list(dict.fromkeys(document_ids))
        if self.scope.current() == _RESULTS:
            self._changed()

    def export_results(self, query: str, document_ids: list[str]) -> None:
        """Search's Export results: this screen, scoped to them."""
        self.use_search_results(query, document_ids)
        self.scope.set_current(_RESULTS)
        self._changed()

    def _scope_changed(self, _: str) -> None:
        self._show_selected()
        self._changed()

    def export_selected(self) -> None:
        """Documents' or Search's Export selected: this screen, scoped to the selection."""
        self.scope.set_current(_SELECTED)
        self._changed()

    def _selection_changed(self) -> None:
        self._show_selected()
        if self.scope.current() == _SELECTED:
            self._changed()

    def _show_selected(self) -> None:
        """The picked documents, each with a way to drop it, while the scope is them."""
        showing = self.scope.current() == _SELECTED and len(self.selection) > 0
        self.selected_table.set_rows(
            [_Picked(document_id, title) for document_id, title in self.selection.items()]
        )
        self.selected_card.setVisible(showing)

    def choose_format(self, fmt: object) -> None:
        if isinstance(fmt, ExportFormat):
            self._format = fmt
            self._sync_cards()
            self._changed()

    def choose_destination(self) -> None:
        folder = self._services.choose_destination(self)
        if folder is not None:
            self._destination = folder
            self.destination.setText(display_path(folder))

    def _scope(self) -> ExportScope | None:
        """None: nothing to export yet (no category, no search)."""
        chosen = self.scope.current()
        if chosen == _CATEGORY:
            name = self.category.currentText()
            return ExportScope(category=name) if name else None
        if chosen == _RESULTS:
            return ExportScope(document_ids=self._results) if self._results else None
        if chosen == _SELECTED:
            picked = self.selection.ids()
            return ExportScope(document_ids=picked) if picked else None
        return ExportScope()

    def _options(self) -> ExportOptions:
        return ExportOptions(include_text=_TEXT[self.text_option.current()])

    def _sync_cards(self) -> None:
        for fmt, card in self.cards.items():
            card.set_selected(fmt is self._format)

    # The preview, live

    def _changed(self) -> None:
        chosen = self.scope.current()
        self.category.setVisible(chosen == _CATEGORY)
        scope = self._scope()
        if chosen == _RESULTS:
            self.scope_note.setText(
                f"{_documents(len(self._results))} found for “{self._query}”"
                if self._results
                else "Search first: the documents it finds are what this exports."
            )
        elif chosen == _SELECTED:
            self.scope_note.setText(
                f"Only the {documents_count(len(self.selection))} you selected"
                if len(self.selection)
                else "Select documents in Documents or Search: only those are exported."
            )
        else:
            self.scope_note.setText("")
        if scope is None:
            self._count = 0
            self._sync_button()
            self._preview_cover.stop()
            self.preview.setPlainText("")
            self.preview_card_title("Nothing to preview yet")
            return
        self._ticket += 1
        ticket = self._ticket
        export, fmt, options = self._services.export, self._format, self._options()

        def render() -> _Preview:
            text = export.preview(fmt, scope=scope, options=options, limit=_PREVIEW_ROWS)
            return _Preview(text, export.count(scope))

        def show(preview: object) -> None:
            if ticket == self._ticket and isinstance(preview, _Preview):
                self._preview_cover.stop()
                self._show_preview(preview)
                self.shown_ticket = ticket

        def failed(_error: Exception) -> None:
            if ticket == self._ticket:
                self._preview_cover.stop()

        self._preview_cover.start()
        run_in_background(render, on_done=show, on_failed=failed, context=self)

    def _show_preview(self, preview: _Preview) -> None:
        self._count = preview.count
        self.preview.setPlainText(preview.text)
        shown = min(preview.count, _PREVIEW_ROWS)
        scope = "all of it" if shown == preview.count else f"the first {_documents(shown)}"
        self.preview_card_title(f"Preview: exactly what the file will hold, {scope}")
        self._sync_button()

    def preview_card_title(self, text: str) -> None:
        self.preview.setAccessibleDescription(text)
        self.preview_card.setToolTip(text)
        title = self.preview_card.findChild(Label)
        if title is not None:
            title.setText(text)

    def _sync_button(self) -> None:
        label = next(title for fmt, title, _ in _FORMATS if fmt is self._format)
        self.export_button.setText(f"Export {_documents(self._count)} as {label}")
        self.export_button.setEnabled(self._count > 0)

    # Writing

    def export_now(self) -> None:
        scope = self._scope()
        if scope is None or not self._count:
            return
        chosen = self.scope.current()
        export, fmt, options, out = (
            self._services.export,
            self._format,
            self._options(),
            self._destination,
        )

        def written(report: object) -> None:
            if not isinstance(report, ExportReport):
                return
            files = ", ".join(str(path) for path in report.files) or str(out)
            self.written.setText(f"Wrote {_documents(report.documents)}: {files}")
            self.last_files = list(report.files)
            self.written.show()
            if chosen == _SELECTED:
                # Written: the selection has done its job. A new one starts empty.
                self.selection.clear()
                Toast.show_in(
                    self.window(),
                    f"Exported {_documents(report.documents)}. Selection cleared.",
                )
            else:
                Toast.show_in(self.window(), f"Exported {_documents(report.documents)}.")

        self.run(
            lambda _: export.export(fmt, scope=scope, options=options, out_dir=out),
            what=f"Exporting {_documents(self._count)}",
            on_result=written,
        )

    def empty_spec(self) -> EmptySpec:
        return EmptySpec(
            Icon.EXPORT,
            "Nothing to export",
            "Import documents first; their text and summaries can then be written out in "
            "any of the four formats.",
            primary=Action("Import documents", self.open_screen(ScreenId.IMPORT)),
        )

    def sample_error(self) -> BaseException:
        return PermissionError("The export folder is read-only")
