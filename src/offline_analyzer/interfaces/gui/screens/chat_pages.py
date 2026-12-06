"""The chat's pages besides the conversation, as Claude has them (Ali, 2026-11-05):

- Projects: every project as a card -- its name, the start of its instructions, its
  chats, files and last change -- pinned first; New project.
- A project: its chats, its instructions, its files (documents of the library); a new
  chat in it answers from those files and follows those instructions.
- Artifacts: what chats made -- templates designed or changed, documents, reports --
  and the template drafts being worked on; each opens again.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.core.models import ChatProject
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.common import short_date
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.fonts import set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import (
    Button,
    Card,
    Icon,
    IconLabel,
    Label,
    MessageBox,
    Variant,
    dialogs,
)
from offline_analyzer.interfaces.gui.widgets.flow import FlowLayout

#: A project card's width: three to a row on a laptop screen, beside the sidebar.
PROJECT_CARD_WIDTH = 300


def _page() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    column = QVBoxLayout(page)
    column.setContentsMargins(SPACE.lg, SPACE.md, SPACE.lg, SPACE.md)
    column.setSpacing(SPACE.md)
    return page, column


def _when(project_or_artifact: Any) -> str:
    stamp = getattr(project_or_artifact, "updated_at", None) or project_or_artifact.created_at
    return short_date(stamp.astimezone())  # the month in the interface language


# --- Projects -------------------------------------------------------------------------


class _ProjectCard(QFrame):
    """One project: its name (pinned or not), the start of its instructions, its chats
    and files and when it last changed; a click opens it."""

    opened = Signal(str)

    def __init__(self, project: ChatProject, chats: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.project_id = project.id
        self.setProperty("artifactCard", True)  # the gallery's card, so the two match
        self.setFixedWidth(PROJECT_CARD_WIDTH)
        self.setMinimumHeight(METRIC.table_row * 3)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        files = len(project.document_ids)
        self.setAccessibleName(
            f"{project.name}, {chats} chat{'s' if chats != 1 else ''}, "
            f"{files} file{'s' if files != 1 else ''}"
        )
        column = QVBoxLayout(self)
        column.setContentsMargins(SPACE.md, SPACE.md, SPACE.md, SPACE.sm)
        column.setSpacing(SPACE.xs)
        top = QHBoxLayout()
        top.setSpacing(SPACE.xs)
        top.addWidget(IconLabel(Icon.FOLDER, COLOR.accent, ICON.inline), 0)
        self.name = Label(project.name, TYPE.strong, elide=True)
        top.addWidget(self.name, 1)
        if project.pinned:
            # Pinned: said quietly, beside the name.
            pinned = QHBoxLayout()
            pinned.setSpacing(SPACE.xxs)
            pinned.addWidget(Label("Pinned", TYPE.small, tone="muted"), 0)
            top.addLayout(pinned, 0)
        column.addLayout(top)
        said = " ".join(project.instructions.split())
        self.about = Label(
            (said[:110].rsplit(" ", 1)[0] + "\u2026")
            if len(said) > 110
            else said or "No instructions yet.",
            TYPE.small,
            tone="secondary" if said else "muted",
            wrap=True,
        )
        column.addWidget(self.about)
        column.addStretch(1)
        self.meta = Label(
            f"{chats} chat{'s' if chats != 1 else ''} · {files} file{'s' if files != 1 else ''}"
            f" · {_when(project)}",
            TYPE.small,
            tone="muted",
            elide=True,
        )
        column.addWidget(self.meta)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.opened.emit(self.project_id)
        super().mousePressEvent(event)


class ProjectsPage(QWidget):
    open_project = Signal(str)
    #: A project was added, pinned or unpinned: the sidebar's pinned list follows.
    changed = Signal()

    def __init__(self, services: AppServices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._services = services
        self.setAccessibleName("Projects")
        self.cards: list[_ProjectCard] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        page, column = _page()
        outer.addWidget(page)
        head = QHBoxLayout()
        head.setSpacing(SPACE.sm)
        words = QVBoxLayout()
        words.setSpacing(SPACE.xxs)
        words.addWidget(Label("Projects", TYPE.title))
        words.addWidget(
            Label(
                "A project keeps chats together with the documents they are about and "
                "instructions they follow.",
                TYPE.small,
                tone="muted",
                wrap=True,
            )
        )
        head.addLayout(words, 1)
        self.new_button = Button("New project", Variant.PRIMARY, icon_name=Icon.ADD)
        self.new_button.clicked.connect(self.new_project)
        head.addWidget(self.new_button, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(head)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Search projects")
        self.filter.setAccessibleName("Search projects")
        self.filter.setClearButtonEnabled(True)
        self.filter.setMaximumWidth(METRIC.chat_column)
        set_text_style(self.filter, TYPE.body)
        self.filter.textChanged.connect(lambda _t: self.load())
        column.addWidget(self.filter)

        grid = QWidget()
        self._grid = FlowLayout(grid, spacing=SPACE.md)
        self.grid_area = QScrollArea()
        self.grid_area.setWidgetResizable(True)
        self.grid_area.setFrameShape(QFrame.Shape.NoFrame)
        self.grid_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.grid_area.setWidget(grid)
        column.addWidget(self.grid_area, 1)

        # Nothing yet: what a project is for, and the way to start one.
        self.empty = QWidget()
        empty = QVBoxLayout(self.empty)
        empty.setContentsMargins(0, SPACE.xl, 0, SPACE.xl)
        empty.setSpacing(SPACE.sm)
        empty.addWidget(
            IconLabel(Icon.FOLDER, COLOR.text_muted, ICON.empty), 0, Qt.AlignmentFlag.AlignHCenter
        )
        self.empty_title = Label("No projects yet", TYPE.subtitle)
        empty.addWidget(self.empty_title, 0, Qt.AlignmentFlag.AlignHCenter)
        self.empty_words = Label(
            "Start one for a piece of work -- a lease, a job search -- and its chats will "
            "share its documents and instructions.",
            TYPE.body,
            tone="secondary",
            wrap=True,
            max_ch=METRIC.message_column_ch,
        )
        self.empty_words.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        centred = QHBoxLayout()
        centred.addStretch(1)
        centred.addWidget(self.empty_words, 3)
        centred.addStretch(1)
        empty.addLayout(centred)
        start = Button("New project", Variant.SECONDARY, icon_name=Icon.ADD)
        start.clicked.connect(self.new_project)
        empty.addWidget(start, 0, Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch(1)
        column.addWidget(self.empty, 1)

    def load(self) -> None:
        store, chats = self._services.chat_projects, self._services.chats
        while self._grid.count():
            taken = self._grid.takeAt(0)
            widget = taken.widget() if taken is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self.cards = []
        if store is None:
            return
        wanted = self.filter.text().strip().casefold()
        everything = store.listed()
        projects = [p for p in everything if wanted in p.name.casefold()]
        # Pinned first, then the one changed last.
        projects.sort(key=lambda p: (not p.pinned, -_stamp(p)))
        for project in projects:
            count = len(chats.list_sessions(500, project_id=project.id)) if chats else 0
            card = _ProjectCard(project, count)
            card.opened.connect(self.open_project.emit)
            self._grid.addWidget(card)
            self.cards.append(card)
        self.grid_area.setVisible(bool(projects))
        self.empty.setVisible(not projects)
        if everything and not projects:
            self.empty_title.setText("No project matches")
            self.empty_words.setText("Try other words, or clear the search.")
        else:
            self.empty_title.setText("No projects yet")
            self.empty_words.setText(
                "Start one for a piece of work -- a lease, a job search -- and its chats "
                "will share its documents and instructions."
            )
        self.empty_words.setAlignment(Qt.AlignmentFlag.AlignHCenter)

    def new_project(self) -> None:
        store = self._services.chat_projects
        if store is None:
            return
        name, ok = QInputDialog.getText(self, t("New project"), t("Name of the project:"))
        if not ok or not name.strip():
            return
        project = store.create(name)
        self.changed.emit()
        self.open_project.emit(project.id)


def _stamp(project: Any) -> float:
    when = getattr(project, "updated_at", None) or project.created_at
    return float(when.timestamp())


# --- one project ----------------------------------------------------------------------


class ProjectPage(QWidget):
    back = Signal()
    #: A new chat in this project (its id).
    start_chat = Signal(str)
    open_chat = Signal(str)
    changed = Signal()

    def __init__(self, services: AppServices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._services = services
        self.project: ChatProject | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        page, column = _page()
        outer.addWidget(page)
        self.back_button = Button(
            "Projects", Variant.GHOST, icon_name=Icon.CHEVRON_LEFT, compact=True
        )
        self.back_button.clicked.connect(self.back.emit)
        column.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)
        head = QHBoxLayout()
        head.setSpacing(SPACE.xs)
        self.title = Label("", TYPE.title, elide=True)
        head.addWidget(self.title, 1)
        self.pin_button = Button("Pin", Variant.SECONDARY, compact=True)
        self.pin_button.clicked.connect(self.toggle_pin)
        head.addWidget(self.pin_button)
        self.rename_button = Button("Rename", Variant.GHOST, compact=True)
        self.rename_button.clicked.connect(self.rename)
        head.addWidget(self.rename_button)
        self.delete_button = Button("Delete", Variant.GHOST, compact=True)
        self.delete_button.clicked.connect(self.delete)
        head.addWidget(self.delete_button)
        column.addLayout(head)
        self.new_chat_button = Button(
            "New chat in this project", Variant.PRIMARY, icon_name=Icon.ADD
        )
        self.new_chat_button.clicked.connect(self._start)
        column.addWidget(self.new_chat_button, 0, Qt.AlignmentFlag.AlignLeft)

        sides = QHBoxLayout()
        sides.setSpacing(SPACE.md)
        chats_card = Card("Chats")
        self.chats = QListWidget()
        self.chats.setAccessibleName("The project's chats")
        self.chats.setProperty("results", True)
        self.chats.setWordWrap(True)
        self.chats.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chats.itemClicked.connect(
            lambda item: self.open_chat.emit(str(item.data(Qt.ItemDataRole.UserRole)))
        )
        chats_card.body.addWidget(self.chats, 1)
        sides.addWidget(chats_card, 3)
        knowledge = QVBoxLayout()
        knowledge.setSpacing(SPACE.md)
        told = Card("Instructions")
        self.instructions = MessageBox(sends=False, max_lines=8, min_lines=3)
        self.instructions.setAccessibleName("The project's instructions")
        self.instructions.setPlaceholderText(
            'How chats in this project answer: "Answer in French", "Cite the clause number"'
        )
        set_text_style(self.instructions, TYPE.body)
        told.body.addWidget(self.instructions)
        self.save_instructions = Button("Save instructions", compact=True)
        self.save_instructions.clicked.connect(self._save_instructions)
        told.body.addWidget(self.save_instructions, 0, Qt.AlignmentFlag.AlignRight)
        knowledge.addWidget(told)
        files = Card("Files")
        self.files = QListWidget()
        self.files.setAccessibleName("The project's files")
        self.files.setProperty("results", True)
        files.body.addWidget(self.files, 1)
        row = QHBoxLayout()
        self.add_files_button = Button("Add documents", compact=True, icon_name=Icon.ADD)
        self.add_files_button.clicked.connect(self.add_documents)
        row.addWidget(self.add_files_button)
        self.remove_file_button = Button("Remove", Variant.GHOST, compact=True)
        self.remove_file_button.clicked.connect(self.remove_document)
        row.addWidget(self.remove_file_button)
        row.addStretch(1)
        files.body.addLayout(row)
        knowledge.addWidget(files, 1)
        sides.addLayout(knowledge, 2)
        column.addLayout(sides, 1)

    def show_project(self, project_id: str) -> None:
        store = self._services.chat_projects
        project = store.get(project_id) if store is not None else None
        self.project = project
        if project is None:
            self.back.emit()
            return
        self.title.setText(project.name)
        self.pin_button.setText("Unpin" if project.pinned else "Pin")
        self.instructions.setText(project.instructions)
        self.chats.clear()
        chats = self._services.chats
        for session in chats.list_sessions(500, project_id=project.id) if chats else []:
            item = QListWidgetItem(f"{session.label}  ·  {_when(session)}")
            item.setData(Qt.ItemDataRole.UserRole, session.id)
            self.chats.addItem(item)
        if not self.chats.count():
            self.chats.addItem("No chats yet: New chat in this project starts one.")
        self._show_files(project)

    def _show_files(self, project: ChatProject) -> None:
        self.files.clear()
        documents = self._services.documents
        for document_id in project.document_ids:
            document = documents.get(document_id)
            name = (document.title or document.path.name) if document is not None else document_id
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, document_id)
            self.files.addItem(item)
        self.remove_file_button.setEnabled(bool(project.document_ids))

    def toggle_pin(self) -> None:
        store, project = self._services.chat_projects, self.project
        if store is None or project is None:
            return
        store.set_pinned(project.id, not project.pinned)
        self.show_project(project.id)
        self.changed.emit()

    def rename(self) -> None:
        store, project = self._services.chat_projects, self.project
        if store is None or project is None:
            return
        name, ok = QInputDialog.getText(
            self, t("Rename the project"), t("Name:"), text=project.name
        )
        if ok and name.strip():
            store.rename(project.id, name)
            self.show_project(project.id)
            self.changed.emit()

    def delete(self) -> None:
        store, project = self._services.chat_projects, self.project
        if store is None or project is None:
            return
        if not dialogs.ask(
            self,
            f"Delete the project {project.name}?",
            "Its chats stay, in Recents; its files stay in the library.",
            yes="Yes, delete it",
            danger=True,
        ):
            return
        store.delete(project.id)
        self.changed.emit()
        self.back.emit()

    def add_documents(self) -> None:
        store, project = self._services.chat_projects, self.project
        if store is None or project is None:
            return
        picker = DocumentPicker(self._services, exclude=set(project.document_ids), parent=self)
        if picker.exec() == QDialog.DialogCode.Accepted and picker.chosen():
            store.add_documents(project.id, picker.chosen())
            self.show_project(project.id)

    def remove_document(self) -> None:
        store, project = self._services.chat_projects, self.project
        item = self.files.currentItem()
        if store is None or project is None or item is None:
            return
        store.remove_document(project.id, str(item.data(Qt.ItemDataRole.UserRole)))
        self.show_project(project.id)

    def _save_instructions(self) -> None:
        store, project = self._services.chat_projects, self.project
        if store is not None and project is not None:
            store.set_instructions(project.id, self.instructions.text())
            self.show_project(project.id)

    def _start(self) -> None:
        if self.project is not None:
            self.start_chat.emit(self.project.id)


class DocumentPicker(QDialog):
    """Documents of the library to add to a project, picked by ticking them."""

    def __init__(
        self, services: AppServices, *, exclude: set[str], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add documents to the project")
        self.resize(METRIC.popover_width * 2, METRIC.popover_width * 2)
        column = QVBoxLayout(self)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Find a document")
        self.filter.setAccessibleName("Find a document")
        self.filter.textChanged.connect(self._filter)
        column.addWidget(self.filter)
        self.list = QListWidget()
        self.list.setAccessibleName("The library's documents")
        for document in services.documents.list_all():
            if document.id in exclude:
                continue
            item = QListWidgetItem(document.title or document.path.name)
            item.setData(Qt.ItemDataRole.UserRole, document.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.list.addItem(item)
        column.addWidget(self.list, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)

    def chosen(self) -> list[str]:
        return [
            str(self.list.item(n).data(Qt.ItemDataRole.UserRole))
            for n in range(self.list.count())
            if self.list.item(n).checkState() == Qt.CheckState.Checked
        ]

    def _filter(self, text: str) -> None:
        wanted = text.strip().casefold()
        for n in range(self.list.count()):
            item = self.list.item(n)
            item.setHidden(wanted not in item.text().casefold())


# --- Artifacts ------------------------------------------------------------------------
