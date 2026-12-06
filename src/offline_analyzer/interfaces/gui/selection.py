"""Documents picked by hand for export, from Documents and Search together.

One `DocumentSelection` belongs to the window and is handed to Documents, Search and
Export, so a document ticked in one is ticked in the others, and a selection built up
across both survives moving between them. Export's "Selected documents" writes exactly
these, and clears the selection once it has.

`SelectionBar` is the line both Documents and Search show while anything is picked:
how many, a way to Export them, and Clear.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from offline_analyzer.interfaces.gui.theme.tokens import SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import Button, Icon, Label, Variant


def documents_count(count: int) -> str:
    return f"{count:,} document" if count == 1 else f"{count:,} documents"


class DocumentSelection(QObject):
    """Document ids, in the order they were picked, with each one's title."""

    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._picked: dict[str, str] = {}

    def __len__(self) -> int:
        return len(self._picked)

    def __contains__(self, document_id: object) -> bool:
        return document_id in self._picked

    def ids(self) -> list[str]:
        return list(self._picked)

    def titles(self) -> list[str]:
        return list(self._picked.values())

    def items(self) -> list[tuple[str, str]]:
        """(id, title) for each, in the order they were picked."""
        return list(self._picked.items())

    def set(self, document_id: str, title: str, picked: bool) -> None:
        """Pick or unpick one document."""
        if picked and document_id not in self._picked:
            self._picked[document_id] = title
        elif not picked and document_id in self._picked:
            del self._picked[document_id]
        else:
            return
        self.changed.emit()

    def set_many(self, items: Sequence[tuple[str, str]], picked: bool) -> None:
        """Pick or unpick several documents, (id, title) each, as one change: Select all
        over a thousand rows is one repaint, not a thousand."""
        changed = False
        for document_id, title in items:
            if picked and document_id not in self._picked:
                self._picked[document_id] = title
                changed = True
            elif not picked and document_id in self._picked:
                del self._picked[document_id]
                changed = True
        if changed:
            self.changed.emit()

    def add(self, document_id: str, title: str) -> None:
        self.set(document_id, title, True)

    def remove(self, document_id: str) -> None:
        self.set(document_id, "", False)

    def clear(self) -> None:
        if self._picked:
            self._picked.clear()
            self.changed.emit()


class SelectionBar(QWidget):
    """The count ("3 documents selected for export"), Export selected and Clear.
    Hidden while nothing is picked: the count is the reminder that a selection is
    building."""

    def __init__(
        self,
        selection: DocumentSelection,
        on_export: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._selection = selection
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE.sm)
        self.count = Label("", TYPE.strong)
        row.addWidget(self.count)
        self.export_button = Button("Export selected", Variant.PRIMARY, icon_name=Icon.EXPORT)
        self.export_button.clicked.connect(on_export)
        row.addWidget(self.export_button)
        self.clear_button = Button("Clear selection", Variant.GHOST)
        self.clear_button.clicked.connect(selection.clear)
        row.addWidget(self.clear_button)
        row.addStretch(1)
        selection.changed.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        count = len(self._selection)
        self.count.setText(f"{documents_count(count)} selected for export")
        self.count.setToolTip("\n".join(self._selection.titles()))
        self.setVisible(count > 0)
