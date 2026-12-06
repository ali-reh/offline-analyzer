"""The chat's sidebar, as Claude has it (Ali, 2026-11-05: "the same design ... add
projects, pinned projects, new and search, make the left sidebar font smaller"):

    + New chat
    Search          (the chats' names and words)
    Projects
    Artifacts
    Pinned          (the projects pinned, each a click away)
    Recents         (the chats, newest first)

The chat screen owns the recents list (its rows, opening, renaming, deleting); the
sidebar holds it and the ways to every page of the chat.
"""

from __future__ import annotations

import time
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.core.models import ChatProject
from offline_analyzer.interfaces.gui.theme.fonts import set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import Label
from offline_analyzer.interfaces.gui.widgets.icons import Icon, icon

#: The pages of the chat the sidebar leads to.
PAGES = ("chat", "projects", "artifacts")


class _Nav(QPushButton):
    """One line of the sidebar: an icon and a word, flat, the page it opens."""

    def __init__(self, glyph: Icon, text: str, tip: str = "") -> None:
        super().__init__(text)
        self.setProperty("sideNav", True)
        self.setIcon(icon(glyph))
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tip or text)
        self.setAccessibleName(text)
        set_text_style(self, TYPE.small)


class ChatSidebar(QFrame):
    new_chat = Signal()
    #: A page of the chat: "projects" or "artifacts".
    open_page = Signal(str)
    open_project = Signal(str)
    #: What is typed in Search ("" when it is closed).
    searched = Signal(str)
    #: A template picked to fill: "library:<key>", or a template file's path.
    template_chosen = Signal(str)

    def __init__(
        self, recents: QWidget, *, projects: bool = True, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setProperty("chatSidebar", True)
        self.setFixedWidth(METRIC.rail)
        self.setAccessibleName("Chats, projects and artifacts")
        column = QVBoxLayout(self)
        column.setContentsMargins(SPACE.xs, SPACE.sm, SPACE.xs, SPACE.sm)
        column.setSpacing(SPACE.xxs)

        self.new_button = _Nav(
            Icon.ADD, "New chat", "Start another conversation. This one is saved."
        )
        self.new_button.setCheckable(False)
        self.new_button.clicked.connect(self.new_chat.emit)
        column.addWidget(self.new_button)
        self.search_button = _Nav(Icon.SEARCH, "Search", "Find a chat by its name or its words.")
        self.search_button.toggled.connect(self._search_toggled)
        column.addWidget(self.search_button)
        self.search_field = QLineEdit()
        self.search_field.setAccessibleName("Search the chats")
        self.search_field.setPlaceholderText("Search chats")
        set_text_style(self.search_field, TYPE.small)
        self.search_field.textChanged.connect(self.searched.emit)
        self.search_field.hide()
        column.addWidget(self.search_field)
        self.projects_button = _Nav(
            Icon.FOLDER, "Projects", "Chats with files and instructions of their own."
        )
        self.projects_button.clicked.connect(lambda: self.open_page.emit("projects"))
        column.addWidget(self.projects_button)
        self.artifacts_button = _Nav(
            Icon.SPARKLE, "Artifacts", "What the chats made: templates, documents, reports."
        )
        self.artifacts_button.clicked.connect(lambda: self.open_page.emit("artifacts"))
        column.addWidget(self.artifacts_button)
        for button in (self.projects_button, self.artifacts_button):
            button.setVisible(projects)

        # Templates: picked, one opens blank beside the chat, its fields asked for
        # under it (Ali, 2026-11-10). Shut until asked for, so Recents keep the room.
        self.templates_button = _Nav(
            Icon.TEMPLATE,
            "Templates",
            "Pick one: the assistant asks a few questions, then writes it for you.",
        )
        self.templates_button.toggled.connect(self._templates_toggled)
        column.addWidget(self.templates_button)
        self.templates_list = QListWidget()
        self.templates_list.setProperty("results", True)
        self.templates_list.setProperty("recents", True)
        self.templates_list.setAccessibleName("Templates to fill")
        self.templates_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.templates_list.setMaximumHeight(METRIC.rail_item * 6)  # six, then it scrolls
        self.templates_list.itemClicked.connect(self._template_clicked)
        self.templates_list.hide()
        column.addWidget(self.templates_list)
        self._template_titles: dict[str, str] = {}
        self._last_pick: tuple[str, float] = ("", 0.0)

        self.pinned_title = _section("Pinned")
        column.addWidget(self.pinned_title)
        self._pinned = QVBoxLayout()
        self._pinned.setContentsMargins(0, 0, 0, 0)
        self._pinned.setSpacing(0)
        column.addLayout(self._pinned)
        self.pinned_buttons: list[_Nav] = []
        self.pinned_title.hide()

        column.addWidget(_section("Recents"))
        column.addWidget(recents, 1)

    def show_pinned(self, projects: Sequence[ChatProject]) -> None:
        """The pinned projects, each a click from its page."""
        for button in self.pinned_buttons:
            button.hide()
            button.deleteLater()
        self.pinned_buttons = []
        for project in projects:
            if not project.pinned:
                continue
            button = _Nav(Icon.FOLDER_OPEN, project.name, f"Open the project {project.name}")
            button.setCheckable(False)
            button.clicked.connect(lambda _=False, i=project.id: self.open_project.emit(i))
            self._pinned.addWidget(button)
            self.pinned_buttons.append(button)
        self.pinned_title.setVisible(bool(self.pinned_buttons))

    def show_templates(self, templates: Sequence[tuple[str, str]]) -> None:
        """The templates to pick from: (source, title), the library's then the person's."""
        self.templates_list.clear()
        self._template_titles = dict(templates)
        from offline_analyzer.interfaces.gui.i18n import t

        for source, title in templates:
            # A list item's text never passes the translating setters: «فاتورة», not
            # "Invoice", in an Arabic window (Ali, 2026-11-10).
            item = QListWidgetItem(icon(Icon.TEMPLATE), t(title))
            item.setData(Qt.ItemDataRole.UserRole, source)
            item.setToolTip(t(title))
            self.templates_list.addItem(item)
        self.templates_button.setVisible(bool(templates))
        if not templates:
            self.templates_list.hide()

    def template_title(self, source: str) -> str:
        return self._template_titles.get(source, source)

    def _templates_toggled(self, on: bool) -> None:
        self.templates_list.setVisible(on)

    def _template_clicked(self, item: QListWidgetItem) -> None:
        """Picked: asked once -- a second click while the first is still going made a
        second copy (2026-11-10) -- and the list shut, so the chat shows what follows."""
        source = item.data(Qt.ItemDataRole.UserRole)
        now = time.monotonic()
        if (
            isinstance(source, str)
            and source
            and not (source == self._last_pick[0] and now - self._last_pick[1] < 5)
        ):
            self._last_pick = (source, now)
            self.template_chosen.emit(source)
        self.templates_list.clearSelection()
        self.templates_button.setChecked(False)

    def set_page(self, page: str) -> None:
        """Mark the page on show (none for a chat)."""
        for name, button in (
            ("projects", self.projects_button),
            ("artifacts", self.artifacts_button),
        ):
            button.setChecked(name == page)

    def _search_toggled(self, on: bool) -> None:
        self.search_field.setVisible(on)
        if on:
            self.search_field.setFocus()
        else:
            self.search_field.clear()


def _section(text: str) -> Label:
    label = Label(text, TYPE.small_strong, tone="muted")
    label.setContentsMargins(SPACE.xs, SPACE.sm, 0, SPACE.xxs)
    return label
