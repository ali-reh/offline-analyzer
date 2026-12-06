"""What the window needs from the application, and nothing more.

The shell and its screens are written against `AppServices`, never against the
container or an adapter. `from_container` builds it from the real application;
`demo_data.demo_services` builds it from the same service classes over an in-memory
library. A screen cannot tell which one it got -- it is handed the same types either
way -- which is what lets `gui --demo` show every screen without models, OCR or a
database on disk.
"""

from __future__ import annotations

import getpass
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QWidget

from offline_analyzer.config.preferences import LocalTomlPreferences, Preferences, PreferenceStore
from offline_analyzer.core.models import (
    FileOutcome,
    HealthCheck,
    HealthReport,
    IngestReport,
)
from offline_analyzer.core.ports import (
    ChatRepository,
    DocumentRepository,
    EntityRepository,
    ImportRunRepository,
)
from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.memory import PlaceMemory
from offline_analyzer.pipeline.events import ProgressPublisher
from offline_analyzer.services.assistant import Assistant
from offline_analyzer.services.batch_service import BatchService
from offline_analyzer.services.chat_attachments import ChatAttachments
from offline_analyzer.services.chat_naming import ChatNamer
from offline_analyzer.services.chat_service import ChatService
from offline_analyzer.services.export_service import ExportService
from offline_analyzer.services.file_delivery import FileDelivery
from offline_analyzer.services.fill_chat_service import FillChatService
from offline_analyzer.services.fill_guide import FillGuide
from offline_analyzer.services.house_style import HouseStyles
from offline_analyzer.services.organize_service import OrganizeService
from offline_analyzer.services.project_service import ProjectService
from offline_analyzer.services.review_service import ReviewService
from offline_analyzer.services.revision_service import RevisionService
from offline_analyzer.services.search_service import SearchService
from offline_analyzer.services.suggestion_service import SuggestionService
from offline_analyzer.services.template_generation import TemplateGenerator
from offline_analyzer.services.template_service import TEMPLATE_TYPES, TemplateService
from offline_analyzer.services.user_profile import UserProfileService
from offline_analyzer.services.workflow_service import WorkflowService
from offline_analyzer.storage.sqlite.chat_project_repository import SqliteChatProjects
from offline_analyzer.templates.pdf_converter import LibreOfficeConverter

if TYPE_CHECKING:
    from offline_analyzer.bootstrap import Container
    from offline_analyzer.search.semantic import SemanticSearch


class HealthSource(Protocol):
    def check_all(self) -> HealthReport: ...
    def check(self, name: str) -> HealthCheck: ...


class Importer(Protocol):
    """An import that publishes its progress, tells each file's outcome as it goes,
    and can be cancelled from the UI thread while it runs on another. IngestService
    is one."""

    @property
    def events(self) -> ProgressPublisher: ...
    def cancel(self) -> None: ...
    def ingest(
        self,
        folder: Path,
        *,
        password: str | None = None,
        subfolders: bool = True,
        on_file: Callable[[FileOutcome], None] | None = None,
    ) -> IngestReport: ...
    def ingest_files(
        self,
        paths: Iterable[Path],
        *,
        password: str | None = None,
        on_file: Callable[[FileOutcome], None] | None = None,
    ) -> IngestReport: ...
    def retry(self, path: Path, *, password: str | None = None) -> FileOutcome: ...


@dataclass(frozen=True)
class LibraryCounts:
    documents: int
    categories: int


#: Asks where to import from; None when the person changed their mind.
FolderPicker = Callable[[QWidget], Path | None]


#: Asks which files to import; empty when the person changed their mind.
FilesPicker = Callable[[QWidget], list[Path]]


def pick_folder(parent: QWidget) -> Path | None:
    # A native dialog's title never passes the patched setters: given translated.
    chosen = QFileDialog.getExistingDirectory(parent, t("Import a folder"))
    return Path(chosen) if chosen else None


def pick_destination(parent: QWidget) -> Path | None:
    chosen = QFileDialog.getExistingDirectory(parent, t("Export to"))
    return Path(chosen) if chosen else None


def files_picker(extensions: Sequence[str]) -> FilesPicker:
    """A picker for the files themselves, showing the types an import reads first.
    (Windows' folder picker shows folders only: a folder of documents looks empty.)"""
    patterns = " ".join(f"*{extension}" for extension in extensions)

    def pick(parent: QWidget) -> list[Path]:
        chosen, _ = QFileDialog.getOpenFileNames(
            parent, t("Import files"), "", t(f"Documents ({patterns});;All files (*)")
        )
        return [Path(path) for path in chosen]

    return pick


def pick_templates(parent: QWidget) -> list[Path]:
    """Which template files to add: DOCX to fill, PDF to keep as a reference (D1)."""
    patterns = " ".join(f"*{extension}" for extension in TEMPLATE_TYPES)
    chosen, _ = QFileDialog.getOpenFileNames(parent, "Add templates", "", f"Templates ({patterns})")
    return [Path(path) for path in chosen]


def pick_template(parent: QWidget, names: list[str]) -> str | None:
    """Which template to fill next from the same facts."""
    from PySide6.QtWidgets import QInputDialog

    chosen, ok = QInputDialog.getItem(parent, "Fill another template", "Template", names, 0, False)
    return chosen if ok and chosen else None


def pick_records(parent: QWidget) -> Path | None:
    """The CSV or spreadsheet a template is filled from, one document per row."""
    chosen, _ = QFileDialog.getOpenFileName(
        parent, "Fill from a list", "", "Records (*.csv *.xlsx);;All files (*)"
    )
    return Path(chosen) if chosen else None


def open_file(path: Path) -> bool:
    """Open a document in the program Windows has for it. False when it is not there."""
    if not path.is_file():
        return False
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def show_in_folder(path: Path) -> bool:
    """Open the folder a document is in, with the file selected where the system can
    select it (Explorer's /select). False when the file is not there."""
    if not path.is_file():
        return False
    if sys.platform == "win32":
        # Explorer takes /select and the path as one argument, comma and all.
        subprocess.Popen(["explorer", f"/select,{path}"])
        return True
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


def remove_from(
    documents: DocumentRepository, semantic: SemanticSearch | None
) -> Callable[[str], None]:
    """Removing a document: its vectors first, while its chunks still say which they
    are, then the document and everything that cascades from it."""

    def remove(document_id: str) -> None:
        if semantic is not None:
            semantic.remove_document(document_id)
        documents.delete(document_id)

    return remove


@dataclass(frozen=True)
class AppServices:
    health: HealthSource
    importer: Importer
    documents: DocumentRepository
    search: SearchService
    organize: OrganizeService
    export: ExportService
    entities: EntityRepository
    #: Each import as it ended, for the Overview's "last import".
    import_runs: ImportRunRepository
    #: The words OCR doubted, and a person's answers about them.
    review: ReviewService
    count_library: Callable[[], LibraryCounts]
    choose_folder: FolderPicker
    #: Asks where an export should be written.
    choose_destination: FolderPicker
    choose_files: FilesPicker
    #: Shown in the title bar: which library this window is working on.
    workspace: str
    #: Who is at the keyboard, for "corrected by".
    user: str
    #: What the Settings screen's Preferences read and save.
    preferences: PreferenceStore
    #: Questions answered from the documents. None on a machine with no language
    #: model, where the Ask screen says so and points to Settings & health.
    chat: ChatService | None = None
    #: Where conversations are kept between runs. None on a set of services that does
    #: not save them: the Ask screen then works as it always did, without the list.
    chats: ChatRepository | None = None
    #: The chat's projects and artifacts. None: the sidebar shows neither.
    chat_projects: SqliteChatProjects | None = None
    #: Names each chat from its first exchange. None: a chat keeps its first question.
    namer: ChatNamer | None = None
    #: Files attached to one chat only (never imported). None: the Ask screen's
    #: attach button is hidden.
    chat_attachments: ChatAttachments | None = None
    #: Reads a chat message: a question for ChatService, or something to do (import,
    #: organize, export, a template ...). None: the chat only answers questions.
    assistant: Assistant | None = None
    #: Opens a document's file, and shows it in its folder. False when the file is not
    #: where the library says.
    open_file: Callable[[Path], bool] = open_file
    show_in_folder: Callable[[Path], bool] = show_in_folder
    #: Takes a document out of the library -- text, summary, entities, both indexes --
    #: leaving the file on disk. None on services with nothing to remove it from.
    remove_document: Callable[[str], None] | None = None
    #: Writes one document's summary again, keeping the category it has. None with no
    #: summary model, where Documents says so instead.
    #: (document id, check): check raises to stop, and nothing is saved then.
    summarize_again: Callable[[str, Callable[[], None]], None] | None = None
    #: Puts saved preferences to use in the running app. Returns what has to wait for
    #: the next start (a new data folder while work runs), or None when all of it is in
    #: use. None on services with no settings behind them -- the demo and tests.
    apply_preferences: Callable[[Preferences], str | None] | None = None
    #: The template library and the projects filled from it (template filler).
    #: None on services without them: the Templates screen then says so.
    templates: TemplateService | None = None
    projects: ProjectService | None = None
    #: The guided conversation in a project (TF10). None with no language model.
    fill_chat: FillChatService | None = None
    #: Targeted revisions (TF25). None with no language model.
    revisions: RevisionService | None = None
    #: One template filled from a list of records (TF28).
    batch: BatchService | None = None
    #: Templates drafted from a description (TF34). None with no language model.
    generator: TemplateGenerator | None = None
    #: The user's saved facts (TF29): offered to new documents, edited in Settings.
    user_profile: UserProfileService | None = None
    #: The person's house style (Settings), given to every document made.
    house_style: HouseStyles | None = None
    #: Documents handed back in the chat ("send me the lease as PDF"). None: the
    #: chat says it cannot.
    delivery: FileDelivery | None = None
    #: Where the chat saves a file it hands over, unless a folder is chosen.
    downloads: Path = field(default_factory=lambda: Path.home() / "Downloads")
    #: Where the files the chat makes are kept, shown beside it and downloaded from
    #: (Ali, 2026-11-05: "show it on the right with a top button for download").
    chat_files: Path = field(default_factory=lambda: Path.home() / ".offline-analyzer-chat-files")
    #: Filling a template one question at a time.
    fill_guide: FillGuide | None = None
    #: Several templates filled from one set of facts (TF31).
    workflows: WorkflowService | None = None
    #: The model's suggestions for a document (TF32). None with no language model.
    suggestions: SuggestionService | None = None
    #: Asks which of these template names to fill next; None when cancelled.
    choose_template: Callable[[QWidget, list[str]], str | None] = lambda parent, names: (
        pick_template(parent, names)
    )
    #: Asks which CSV or spreadsheet holds the records; None when cancelled.
    choose_records: Callable[[QWidget], Path | None] = lambda parent: pick_records(parent)
    #: Asks which template files to add, or which file is a template's new version.
    choose_templates: FilesPicker = pick_templates
    #: The document and field the person was on, so a restart goes back there (TF19).
    #: In memory unless the real app gives it a file.
    places: PlaceMemory = field(default_factory=PlaceMemory)
    #: For the shell only (it adds commands to preview each screen's states). Screens
    #: never read it: they must behave the same on either set of services.
    demo: bool = False


def count_library(documents: DocumentRepository) -> Callable[[], LibraryCounts]:
    def count() -> LibraryCounts:
        stored = documents.list_all()
        categories = {d.category for d in stored if d.category}
        return LibraryCounts(documents=len(stored), categories=len(categories))

    return count


def from_container(
    container: Container,
    apply_preferences: Callable[[Preferences], str | None] | None = None,
) -> AppServices:
    return AppServices(
        chat_files=container.settings.paths.data / "chat_files",
        health=container.health,
        importer=container.ingest,
        documents=container.documents,
        search=container.search,
        organize=container.organize,
        export=container.export,
        entities=container.entity_store,
        import_runs=container.import_runs,
        review=container.review,
        count_library=count_library(container.documents),
        choose_folder=pick_folder,
        choose_destination=pick_destination,
        choose_files=files_picker(container.settings.ingestion.include_extensions),
        workspace=str(container.settings.paths.data),
        user=getpass.getuser(),
        preferences=LocalTomlPreferences(container.settings),
        chat=container.chat,
        chats=container.chats,
        chat_projects=container.chat_projects,
        namer=container.namer,
        chat_attachments=container.chat_attachments,
        assistant=container.assistant,
        apply_preferences=apply_preferences,
        remove_document=remove_from(container.documents, container.semantic_search),
        summarize_again=_summarize_again(container),
        templates=container.templates,
        projects=container.projects,
        fill_chat=container.fill_chat,
        revisions=container.revisions,
        batch=container.batch,
        generator=container.generator,
        user_profile=container.user_profile,
        house_style=container.house_style,
        delivery=FileDelivery(
            container.documents,
            container.projects,
            LibreOfficeConverter(container.settings.templates.soffice_path),
            rewriter=container.rewrite,
            styler=container.house_style.apply if container.house_style else None,
            maker=container.maker,
            correlation=container.correlation,
            editor=container.editor,
            house_styler=container.house_style.put_on if container.house_style else None,
            builder=container.builder,
        ),
        fill_guide=container.fill_guide,
        workflows=container.workflows,
        suggestions=container.suggestions,
        places=PlaceMemory(container.settings.paths.data / "ui" / "last_place.json"),
    )


def _summarize_again(container: Container) -> Callable[[str, Callable[[], None]], None] | None:
    summarize = container.summarize
    if summarize is None:
        return None
    documents = container.documents

    def again(document_id: str, check: Callable[[], None]) -> None:
        document = documents.get(document_id)
        if document is None:
            return
        # The summarizer classifies too; a category someone chose is not its to undo.
        kept = document.category
        summarize(document, check=check)
        if kept is not None and document.category != kept:
            document.category = kept
            documents.upsert(document)
        documents.touch(document_id)

    return again
