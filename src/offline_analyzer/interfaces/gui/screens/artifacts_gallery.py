"""Artifacts: every document the chat made, in one gallery (Ali, 2026-11-05: "put every
document made in the artifacts ... the templates should be shown this way as claude";
"i want the old logic COMPLETELY GONE ... everything is saved in the artifacts").

Each file the chat made -- its newest version -- is a card with a picture of its first
page, its name and when it was made; newest first, filtered by kind, searched by name.
"Make something new" starts a document in the chat. A card's ⋯ renames or deletes it;
a click opens it beside the chat, where what is said next changes it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.common import short_date
from offline_analyzer.interfaces.gui.screens.file_panel import kind_of
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import IconButton, Label, Toast, dialogs
from offline_analyzer.interfaces.gui.widgets.flow import FlowLayout
from offline_analyzer.interfaces.gui.widgets.icons import Icon, IconLabel
from offline_analyzer.interfaces.gui.workers import WorkContext, Worker
from offline_analyzer.services.file_delivery import free_path
from offline_analyzer.services.thumbnails import snippet, thumbnail

Kind = Literal["file"]
#: The filters, and the files' suffixes each shows (None: every one).
FILTERS: dict[str, frozenset[str] | None] = {
    "All": None,
    "Documents": frozenset({".docx", ".pdf", ".md", ".txt", ".html"}),
    "Presentations": frozenset({".pptx"}),
    "Spreadsheets": frozenset({".xlsx", ".csv"}),
}
#: "Make something new": (what, title, icon) -- a chat begun with that request.
MAKE: tuple[tuple[str, str, Icon], ...] = (
    ("docx", "Word document", Icon.DOCUMENT),
    ("pptx", "Presentation", Icon.SPARKLE),
    ("pdf", "PDF", Icon.EXPORT),
)
#: A card's size: a picture over two lines, three or four to a row.
CARD_WIDTH = 248
PICTURE_HEIGHT = 140


@dataclass(frozen=True)
class Item:
    """One card: what it is, its id in its own store, its name, when it last changed,
    and the file it shows (None: a document with no file made yet)."""

    kind: Kind
    id: str
    title: str
    when: datetime
    path: Path | None
    #: Under its name: "Template", "Document from CV (modern)", "Document · DOCX".
    label: str
    template_id: str | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}"


def gallery_items(services: AppServices) -> list[Item]:
    """Every file the chat made, its newest version, the last made first."""
    store = services.chat_projects
    if store is None:
        return []
    items = [
        Item("file", a.id, a.title, a.created_at, a.path, kind_of(a.path))
        for a in store.artifacts()
        # "evaluation": a test run's files, shown in its chats (evaluation/app_chats.py).
        if a.path is not None and a.kind not in ("template", "superseded", "edit", "evaluation")
    ]
    return sorted(items, key=lambda item: _aware(item.when), reverse=True)


def item_for_path(services: AppServices, path: Path) -> Item:
    """The card a file shown beside the chat belongs to; a file of its own when none."""
    for item in gallery_items(services):
        if item.path is not None and item.path == path:
            return item
    return Item("file", "", path.stem, datetime.now(UTC), path, kind_of(path))


def rename(services: AppServices, item: Item, name: str) -> Item:
    """`item` under a new name: its file renamed on disk too, so Download gives it that
    name."""
    name = " ".join(name.split())
    if not name or name == item.title or services.chat_projects is None or not item.id:
        return item
    path = item.path
    if path is not None and path.is_file():
        from offline_analyzer.services.file_delivery import _file_name, move_made

        moved = free_path(path.with_name(f"{_file_name(name)}{path.suffix}"))
        path.rename(moved)
        move_made(path, moved)  # its state, history and log go with it
        services.chat_projects.repath(path, moved)  # and the chips under the answers
        path = moved
    services.chat_projects.rename_artifact(item.id, name, path)
    return Item(item.kind, item.id, name, item.when, path, item.label, item.template_id)


def delete(services: AppServices, item: Item) -> None:
    """`item` gone: off the list, and its file out of the chat's folder (copies you
    downloaded stay where they are)."""
    if services.chat_projects is None:
        return
    if item.id:
        services.chat_projects.delete_artifact(item.id)
    path = item.path
    kept = services.chat_files.resolve()
    if path is not None and path.is_file() and kept in path.resolve().parents:
        path.unlink()


def ago(when: datetime) -> str:
    """ "just now", "5 min ago", "3 h ago", "yesterday", "4 Nov 2026"."""
    seconds = (datetime.now(UTC) - _aware(when)).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    if seconds < 2 * 86400:
        return "yesterday"
    return short_date(_aware(when).astimezone())


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


class _Card(QFrame):
    """One artifact: the picture of its first page (or its first words), its name, what
    it is and when it changed; ⋯ for Rename and Delete; a click opens it."""

    opened = Signal(object)
    asked = Signal(object, str)  # the item, "rename" or "delete"

    def __init__(self, item: Item, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.item = item
        self.setProperty("artifactCard", True)
        self.setFixedWidth(CARD_WIDTH)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{item.title}, {item.label}, {ago(item.when)}")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, SPACE.sm)
        column.setSpacing(SPACE.xs)
        self.picture = QLabel()
        self.picture.setProperty("artifactPicture", True)
        self.picture.setFixedHeight(PICTURE_HEIGHT)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.picture.setWordWrap(True)
        column.addWidget(self.picture)
        row = QHBoxLayout()
        row.setContentsMargins(SPACE.sm, 0, SPACE.xs, 0)
        row.setSpacing(SPACE.xs)
        row.addWidget(IconLabel(_ICONS[item.kind], COLOR.accent, ICON.inline), 0)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = Label(item.title, TYPE.strong, elide=True)
        words.addWidget(self.title)
        # Each part in the interface language: the line as a whole is in no catalog.
        meta = f"{t(item.label)} · {t(ago(item.when))}"
        self.meta = Label(meta, TYPE.small, tone="muted", elide=True)
        words.addWidget(self.meta)
        row.addLayout(words, 1)
        self.more = IconButton(Icon.MORE, f"More for {item.title}: rename, delete")
        self.more.clicked.connect(self._menu)
        row.addWidget(self.more, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(row)

    def show_picture(self, picture: Path | None, words: str) -> None:
        image = QPixmap(str(picture)) if picture is not None else QPixmap()
        if not image.isNull():
            width = CARD_WIDTH - 2 * SPACE.md
            self.picture.setPixmap(
                image.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
            )
        elif words:
            self.picture.setText(words)
            self.picture.setProperty("artifactWords", True)
            self.picture.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            self.picture.style().unpolish(self.picture)
            self.picture.style().polish(self.picture)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.opened.emit(self.item)
        super().mousePressEvent(event)

    def _menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("Rename…", lambda: self.asked.emit(self.item, "rename"))
        menu.addAction("Delete…", lambda: self.asked.emit(self.item, "delete"))
        menu.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))


_ICONS: dict[str, Icon] = {"file": Icon.DOCUMENT}


class ArtifactsPage(QWidget):
    """The gallery (see the module's docstring)."""

    #: An Item to open beside the chat.
    open_item = Signal(object)
    #: "docx", "pptx" or "pdf": a chat begun with that request.
    make = Signal(str)
    #: Something was renamed or deleted: what shows it reads it again.
    changed = Signal(object)
    work_started = Signal(object)

    def __init__(self, services: AppServices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._services = services
        self.setAccessibleName("Artifacts")
        self.items: list[Item] = []
        self.cards: list[_Card] = []
        self._filter = "All"
        self._worker: Worker | None = None
        #: Each card's picture (or first words) once drawn, by the item's key.
        self._pictures: dict[str, tuple[Path | None, str]] = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setProperty("conversation", True)  # the chat's own see-through scroll
        outer.addWidget(scroll)
        holder = QWidget()
        scroll.setWidget(holder)
        page = QHBoxLayout(holder)
        page.addStretch(1)
        body = QWidget()
        body.setMaximumWidth(METRIC.chat_column + 2 * CARD_WIDTH // 3)
        column = QVBoxLayout(body)
        column.setContentsMargins(SPACE.lg, SPACE.lg, SPACE.lg, SPACE.lg)
        column.setSpacing(SPACE.md)
        page.addWidget(body, 8)
        page.addStretch(1)
        head = QHBoxLayout()
        head.addWidget(Label("Artifacts", TYPE.title), 1)
        self.search_button = IconButton(Icon.SEARCH, "Search your artifacts")
        self.search_button.clicked.connect(self._toggle_search)
        head.addWidget(self.search_button, 0)
        column.addLayout(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by name")
        self.search.setAccessibleName("Search your artifacts")
        self.search.textChanged.connect(lambda _t: self._show())
        self.search.hide()
        column.addWidget(self.search)
        tabs = QHBoxLayout()
        tabs.setSpacing(SPACE.xxs)
        self.filter_buttons: dict[str, QPushButton] = {}
        for name in FILTERS:
            button = QPushButton(name)
            button.setProperty("choice", True)
            button.setCheckable(True)
            button.setChecked(name == self._filter)
            button.clicked.connect(lambda _=False, chosen=name: self.set_filter(chosen))
            self.filter_buttons[name] = button
            tabs.addWidget(button)
        tabs.addStretch(1)
        column.addLayout(tabs)
        column.addWidget(Label("Make something new", TYPE.small, tone="muted"))
        tiles = QWidget()
        tile_row = FlowLayout(tiles, spacing=SPACE.sm)
        self.make_buttons: dict[str, QPushButton] = {}
        for command, title, _icon in MAKE:
            tile = QPushButton(title)
            tile.setProperty("makeTile", True)
            tile.clicked.connect(lambda _=False, c=command: self.make.emit(c))
            self.make_buttons[command] = tile
            tile_row.addWidget(tile)
        column.addWidget(tiles)
        grid = QWidget()
        self._grid = FlowLayout(grid, spacing=SPACE.md)
        column.addWidget(grid)
        self.empty = Label(
            "Nothing here yet. Ask the chat to create a Word document, make a presentation, "
            "or send you a document as PDF: what it makes is kept here, and changed by "
            "asking.",
            TYPE.body,
            tone="secondary",
            wrap=True,
        )
        column.addWidget(self.empty)
        column.addStretch(1)

    # --- reading ------------------------------------------------------------------------

    def load(self) -> None:
        """Everything made, read again; the pictures drawn after, in the background."""
        self.items = gallery_items(self._services)
        self._show()
        self._draw_pictures()

    def set_filter(self, name: str) -> None:
        self._filter = name if name in FILTERS else "All"
        for other, button in self.filter_buttons.items():
            button.setChecked(other == self._filter)
        self._show()

    def shown(self) -> list[Item]:
        """The items the cards show now: the filter's kinds, the search's words."""
        suffixes = FILTERS[self._filter]
        words = self.search.text().casefold().split()
        return [
            item
            for item in self.items
            if (
                suffixes is None or (item.path is not None and item.path.suffix.lower() in suffixes)
            )
            and all(word in item.title.casefold() for word in words)
        ]

    def _show(self) -> None:
        while self._grid.count():
            taken = self._grid.takeAt(0)
            widget = taken.widget() if taken is not None else None
            if widget is not None:
                widget.deleteLater()
        self.cards = []
        for item in self.shown():
            card = _Card(item)
            card.opened.connect(self.open_item.emit)
            card.asked.connect(self._asked)
            self._grid.addWidget(card)
            self.cards.append(card)
        self.empty.setVisible(not self.cards)
        self._show_known_pictures()

    def _toggle_search(self) -> None:
        showing = not self.search.isVisible()
        self.search.setVisible(showing)
        if showing:
            self.search.setFocus()
        else:
            self.search.clear()

    # --- pictures -----------------------------------------------------------------------

    def _cache(self) -> Path:
        return self._services.chat_files / ".pictures"

    def _show_known_pictures(self) -> None:
        for card in self.cards:
            known = self._pictures.get(card.item.key)
            if known is not None:
                card.show_picture(*known)

    def _draw_pictures(self) -> None:
        """Each card's first page drawn, one after another, in the background; each
        shown as soon as it is drawn."""
        self._pictures = {}
        wanted = [item for item in self.items if item.path is not None]
        if not wanted:
            return
        converter = self._services.delivery.converter if self._services.delivery else None
        cache = self._cache()

        def draw(context: WorkContext) -> None:
            for done, item in enumerate(wanted, 1):
                context.check()
                assert item.path is not None
                picture = thumbnail(item.path, cache, converter)
                words = "" if picture is not None else snippet(item.path)
                said = json.dumps({"key": item.key, "picture": str(picture or ""), "words": words})
                context.report(done, len(wanted), said)

        def drawn(_done: int, _total: int, said: str) -> None:
            try:
                got = json.loads(said)
            except ValueError:
                return
            picture = Path(got["picture"]) if got.get("picture") else None
            self._pictures[got["key"]] = (picture, str(got.get("words") or ""))
            for card in self.cards:
                if card.item.key == got["key"]:
                    card.show_picture(picture, str(got.get("words") or ""))

        if self._worker is not None:
            self._worker.cancel()
        worker = Worker(draw, title="Drawing the artifacts", parent=self)
        worker.progress.connect(drawn)
        worker.quiet = True
        self._worker = worker
        self.work_started.emit(worker)
        worker.start()

    # --- rename, delete -----------------------------------------------------------------

    def _asked(self, item: object, what: str) -> None:
        if not isinstance(item, Item):
            return
        if what == "rename":
            self.rename(item)
        elif what == "delete":
            self.delete(item)

    def rename(self, item: Item) -> Item | None:
        name, ok = QInputDialog.getText(self, t("Rename"), t("New name:"), text=item.title)
        if not ok or not name.strip():
            return None
        try:
            renamed = rename(self._services, item, name)
        except Exception as error:  # said, not raised: the gallery stays as it was
            Toast.show_in(self.window(), f"It could not be renamed: {error}")
            return None
        self.load()
        self.changed.emit(renamed)
        return renamed

    def delete(self, item: Item) -> bool:
        if not dialogs.ask(
            self,
            f'Delete "{item.title}"?',
            "Copies you downloaded stay where they are.",
            yes="Yes, delete it",
            danger=True,
        ):
            return False
        try:
            delete(self._services, item)
        except Exception as error:  # said, not raised
            Toast.show_in(self.window(), f"It could not be deleted: {error}")
            return False
        self.load()
        self.changed.emit(None)
        return True


__all__ = ["ArtifactsPage", "Item", "ago", "delete", "gallery_items", "item_for_path", "rename"]
