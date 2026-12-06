"""A file the chat made, shown beside it with Download at the top (Ali, 2026-11-05:
"when creating a document or anything show it on the right with a top button for
download", as Claude shows a document it made), and the chip under the answer that
made it -- kept with the chat, so after a restart it is still there, and a click shows
the file on the right again."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import Button, IconButton, Label, Toast, Variant
from offline_analyzer.interfaces.gui.widgets.icons import Icon, IconLabel
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, Skeleton
from offline_analyzer.interfaces.gui.workers import Worker
from offline_analyzer.services.file_delivery import Preview, free_path, preview

#: What each kind of file is called on its chip and over the panel.
KINDS: dict[str, str] = {
    ".docx": "Document",
    ".doc": "Document",
    ".pdf": "PDF",
    ".pptx": "Presentation",
    ".xlsx": "Spreadsheet",
    ".csv": "Table",
    ".md": "Markdown",
    ".txt": "Text",
    ".html": "Web page",
}


def kind_of(path: Path) -> str:
    """ "Document · DOCX", "PDF", "Markdown · MD"."""
    suffix = path.suffix.lower()
    name = KINDS.get(suffix, "File")
    extension = suffix.lstrip(".").upper()
    return name if name == extension else f"{name} · {extension}"


def download(services: AppServices, path: Path, parent: QWidget) -> Path | None:
    """A copy of `path` in Downloads, under a name that overwrites nothing there."""
    if not path.is_file():
        Toast.show_in(parent, f"{path.name} is not there any more.")
        return None
    folder = services.downloads
    folder.mkdir(parents=True, exist_ok=True)
    target = free_path(folder / path.name)
    shutil.copyfile(path, target)
    Toast.show_in(parent, f"Saved {target.name} in Downloads.")
    return target


class FileChip(QFrame):
    """A file the chat made, under the answer: its name and kind, Download; a click
    shows it beside the chat."""

    opened = Signal(object)

    def __init__(self, services: AppServices, path: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._services, self.path = services, path
        self.setProperty("fileChip", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{path.name}, {kind_of(path)}. Click to show it beside the chat")
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE.sm, SPACE.xs, SPACE.sm, SPACE.xs)
        row.setSpacing(SPACE.sm)
        row.addWidget(IconLabel(Icon.DOCUMENT, COLOR.accent, ICON.banner), 0)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.name = Label(path.stem, TYPE.strong, elide=True)
        words.addWidget(self.name)
        words.addWidget(Label(kind_of(path), TYPE.small, tone="muted"))
        row.addLayout(words, 1)
        self.download_button = Button("Download", Variant.GHOST, compact=True)
        self.download_button.clicked.connect(lambda: download(self._services, self.path, self))
        row.addWidget(self.download_button, 0)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.opened.emit(self.path)
        super().mousePressEvent(event)


class FilePanel(QFrame):
    """The file beside the chat: its name and kind, Download, Save in…, Open, Close;
    its pages, or its words."""

    closed = Signal()
    work_started = Signal(object)

    def __init__(self, services: AppServices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._services = services
        self.path: Path | None = None
        self._pictures: list[QPixmap] = []
        self._worker: Worker | None = None
        self.setProperty("card", True)
        self.setAccessibleName("The file beside the chat")
        column = QVBoxLayout(self)
        column.setContentsMargins(*([METRIC.card_padding] * 4))
        column.setSpacing(SPACE.sm)
        head = QHBoxLayout()
        head.setSpacing(SPACE.xs)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = Label("", TYPE.strong, elide=True)
        words.addWidget(self.title)
        self.kind = Label("", TYPE.small, tone="muted")
        words.addWidget(self.kind)
        head.addLayout(words, 1)
        self.download_button = Button("Download", Variant.PRIMARY, compact=True)
        self.download_button.clicked.connect(self.download)
        head.addWidget(self.download_button, 0)
        self.save_button = Button("Save in…", Variant.GHOST, compact=True)
        self.save_button.clicked.connect(self.save_in)
        head.addWidget(self.save_button, 0)
        self.open_button = Button("Open", Variant.GHOST, compact=True)
        self.open_button.setToolTip("Open it in its own app")
        self.open_button.clicked.connect(self.open_file)
        head.addWidget(self.open_button, 0)
        self.close_button = IconButton(Icon.CLOSE, "Close the file (it is kept in the chat)")
        self.close_button.clicked.connect(self.close_panel)
        head.addWidget(self.close_button, 0)
        column.addLayout(head)
        self.body = QStackedWidget()
        self.skeleton = Skeleton(Shape.PAGES, 2)
        self.body.addWidget(self.skeleton)
        self.pages = QScrollArea()
        self.pages.setWidgetResizable(True)
        self.pages.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        self._pages_column = QVBoxLayout(holder)
        self._pages_column.setContentsMargins(0, 0, 0, 0)
        self._pages_column.setSpacing(SPACE.sm)
        self._pages_column.addStretch(1)
        self.pages.setWidget(holder)
        self.body.addWidget(self.pages)
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(False)
        self.body.addWidget(self.text)
        self.note = Label("", TYPE.body, tone="secondary", wrap=True)
        self.note.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.body.addWidget(self.note)
        column.addWidget(self.body, 1)
        self.hide()

    def show_file(self, path: object) -> None:
        """`path` beside the chat: its name at once, its pages once they are drawn."""
        if not isinstance(path, Path):
            return
        self.path = path
        self.title.setText(path.stem)
        self.title.setToolTip(path.name)
        self.kind.setText(kind_of(path))
        self._pictures = []
        self._clear_pages()
        self.body.setCurrentWidget(self.skeleton)
        self.show()
        converter = self._services.delivery.converter if self._services.delivery else None

        def drawn(shown: object) -> None:
            if self.path == path and isinstance(shown, Preview):
                self._show(shown)

        worker = Worker(
            lambda _c: preview(path, converter), title=f"Showing {path.name}", parent=self
        )
        worker.result.connect(drawn)
        worker.error.connect(
            lambda error: self._show(Preview(note=f"It could not be shown: {error}"))
        )
        worker.quiet = True
        self._worker = worker
        self.work_started.emit(worker)
        worker.start()

    def _show(self, shown: Preview) -> None:
        if shown.pages:
            self._pictures = [QPixmap(str(page)) for page in shown.pages]
            for number in range(1, len(self._pictures) + 1):
                page = QLabel()
                page.setProperty("pagePicture", True)
                page.setAccessibleName(f"Page {number}")
                page.setAlignment(Qt.AlignmentFlag.AlignHCenter)
                self._pages_column.insertWidget(self._pages_column.count() - 1, page)
            self.body.setCurrentWidget(self.pages)
            self._fit_pages()
        elif shown.text:
            if shown.text_kind == "markdown":
                self.text.setMarkdown(shown.text)
            elif shown.text_kind == "html":
                self.text.setHtml(shown.text)
            else:
                self.text.setPlainText(shown.text)
            self.body.setCurrentWidget(self.text)
        else:
            self.note.setText(shown.note)
            self.body.setCurrentWidget(self.note)

    def _clear_pages(self) -> None:
        while self._pages_column.count() > 1:
            item = self._pages_column.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def _fit_pages(self) -> None:
        width = max(self.pages.viewport().width() - SPACE.sm, 120)
        items = [self._pages_column.itemAt(n) for n in range(self._pages_column.count() - 1)]
        labels = [item.widget() for item in items if item is not None]
        for label, picture in zip(labels, self._pictures, strict=False):
            if isinstance(label, QLabel) and not picture.isNull():
                label.setPixmap(
                    picture.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
                )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._pictures:
            self._fit_pages()

    def download(self) -> None:
        if self.path is not None:
            download(self._services, self.path, self.window())

    def save_in(self) -> None:
        if self.path is None or not self.path.is_file():
            return
        folder = self._services.choose_destination(self)
        if folder is None:
            return
        target = free_path(folder / self.path.name)
        shutil.copyfile(self.path, target)
        Toast.show_in(self.window(), f"Saved {target.name} in {folder}.")

    def open_file(self) -> None:
        if self.path is not None:
            self._services.open_file(self.path)

    def close_panel(self) -> None:
        self.hide()
        self.closed.emit()
