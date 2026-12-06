"""The main window: the menus across the top, the current screen, the status bar, and
what floats over them (the menus' entries, activity popover, command palette, toasts).

The 2026-11 redesign (docs/design/ui-review/refactor.html) put the menus across the top in place
of the left rail, and made the chat the start page. Every menu entry, palette command
and chat action is one named command run here (`run_command`), so they all do the same
thing the same way.

Everything the window shows about the application comes through `AppServices`, and
everything slow runs in the background: health checks, counting the library, imports.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import cast

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QKeySequence, QResizeEvent, QShortcut
from PySide6.QtWidgets import (
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.core.models import HealthReport, IngestReport
from offline_analyzer.interfaces.gui.screens.base import Screen, ScreenState
from offline_analyzer.interfaces.gui.screens.chat import ChatScreen
from offline_analyzer.interfaces.gui.screens.documents import DocumentsScreen
from offline_analyzer.interfaces.gui.screens.entities import EntitiesScreen
from offline_analyzer.interfaces.gui.screens.export import ExportScreen
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.import_screen import ImportRequest, ImportScreen
from offline_analyzer.interfaces.gui.screens.library import DocumentRow, document_rows
from offline_analyzer.interfaces.gui.screens.organize import OrganizeScreen
from offline_analyzer.interfaces.gui.screens.overview import OverviewScreen
from offline_analyzer.interfaces.gui.screens.search import SearchScreen
from offline_analyzer.interfaces.gui.screens.settings import SettingsScreen
from offline_analyzer.interfaces.gui.selection import DocumentSelection
from offline_analyzer.interfaces.gui.services import AppServices, LibraryCounts
from offline_analyzer.interfaces.gui.shell.activity import ActivityCenter, ActivityPopover, Task
from offline_analyzer.interfaces.gui.shell.palette import Command, CommandPalette
from offline_analyzer.interfaces.gui.shell.status_bar import StatusBar
from offline_analyzer.interfaces.gui.shell.topbar import MENUS, SCREEN_KEYS, SCREEN_MENU, TopBar
from offline_analyzer.interfaces.gui.theme.tokens import METRIC
from offline_analyzer.interfaces.gui.widgets import Status, Toast, dialogs
from offline_analyzer.interfaces.gui.workers import run_in_background

#: Screen work that took at least this long gets a toast when it ends: long enough
#: that the person may have moved on. A screen that loads in a moment says nothing.
LONG_TASK_SECONDS = 2.0

#: How often the status bar re-reads health on its own. Checks are cheap, but a
#: socket check can take its full timeout; there is no reason to poll hard.
HEALTH_EVERY_MS = 5 * 60 * 1000


#: How long after a file is imported the Documents list is read again.
IMPORT_REFRESH_MS = 1500

#: How many of the newest documents Ctrl+K lists before anything is typed.
RECENT_DOCUMENTS = 5


class _FileRelay(QObject):
    """Each file's outcome, from the import's worker threads to the UI thread."""

    forward = Signal(object)


class MainWindow(QMainWindow):
    def __init__(self, services: AppServices) -> None:
        super().__init__()
        self.services = services
        # The native title bar, carrying what the design's title bar says.
        self.setWindowTitle(f"Offline Analyzer — {services.workspace} — no network")
        self.setMinimumSize(METRIC.window_min_width, METRIC.window_min_height)
        self.resize(METRIC.window_width, METRIC.window_height)

        self.activity = ActivityCenter(self)
        self._unsubscribe = self.activity.watch(
            services.importer.events, title="Importing", cancel=services.importer.cancel
        )
        self.activity.changed.connect(self._on_activity)
        self.activity.finished.connect(self._on_run_finished)

        central = QWidget(self)
        self._central = central
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.topbar = TopBar(central)
        self.topbar.command.connect(self.run_command)
        self.topbar.title_clicked.connect(self.go_menu)
        self.topbar.palette_requested.connect(self.open_palette)
        self.topbar.activity_requested.connect(self.toggle_activity_from_top)
        column.addWidget(self.topbar)
        self.stack = QStackedWidget()
        column.addWidget(self.stack, 1)
        self.status_bar = StatusBar()
        self.status_bar.activity_requested.connect(self.toggle_activity)
        column.addWidget(self.status_bar)
        self.setCentralWidget(central)

        # Documents picked for export in Documents and Search, written by Export.
        self.selection = DocumentSelection(self)
        self.search_screen = SearchScreen(services, self.selection)
        self.documents_screen = DocumentsScreen(services, self.go, self.selection)
        self.search_screen.open_document.connect(self.open_document)
        self.export_screen = ExportScreen(services, self.selection)
        self.search_screen.export_selected.connect(self.export_selection)
        self.documents_screen.export_selected.connect(self.export_selection)
        self.search_screen.results_changed.connect(self.export_screen.use_search_results)
        self.search_screen.export_requested.connect(self.export_results)
        self.entities_screen = EntitiesScreen(services)
        self.entities_screen.open_document.connect(self.open_document)
        self.entities_screen.health_check_requested.connect(self.refresh_health)
        # Ask's scope reads the same selection: "the documents I picked".
        self.chat_screen = ChatScreen(services, self.selection)
        self.chat_screen.open_document.connect(self.open_document)
        self.chat_screen.import_files.connect(lambda paths: self.start_import(files=paths))
        self.chat_screen.action_requested.connect(self.chat_action)
        # The chat can run any of the app's commands by name (Ali, 2026-11-05: "full
        # access onto actions"): the ones Ctrl+K lists, named once here -- the
        # assistant reads them from a worker thread, never the window itself.
        if services.assistant is not None:
            labels = tuple(c.label for c in self.commands())
            services.assistant.set_commands(lambda: labels)
        self.search_screen.results_changed.connect(self.chat_screen.chat_actions.use_search_results)
        self.documents_screen.open_entity.connect(self.open_entity)
        self.documents_screen.ask_about.connect(self.ask_about)
        # A document gone: counts, results and the other screens' rows are out of date.
        self.documents_screen.removed.connect(self.refresh_all)
        self.documents_screen.review_count.connect(self.topbar.set_review_count)
        self.import_screen = ImportScreen(services, self._start_request, self.cancel_import)
        self._files = _FileRelay(self)
        self._files.forward.connect(
            self.import_screen.show_file, Qt.ConnectionType.QueuedConnection
        )
        # Documents refresh by themselves while an import runs: a moment after each
        # file is read (one read for a burst of files), and once more at the end.
        self._import_refresh = QTimer(self)
        self._import_refresh.setSingleShot(True)
        self._import_refresh.setInterval(IMPORT_REFRESH_MS)
        self._import_refresh.timeout.connect(self._refresh_after_import)
        self._files.forward.connect(
            lambda _outcome: self._import_refresh.start(), Qt.ConnectionType.QueuedConnection
        )
        self.settings_screen = SettingsScreen(services, self.refresh_health)
        self.settings_screen.report_changed.connect(self._show_health)
        self.overview_screen = OverviewScreen(
            services,
            self.go,
            lambda document_id: self.open_document(document_id, 1),
            self.show_documents,
        )
        self.overview_screen.refresh_requested.connect(self.refresh_all)
        self.screens: dict[ScreenId, Screen] = {}
        self._loaded: set[ScreenId] = set()
        #: The screen each menu led to last (go_menu: a title click goes back there).
        self._menu_screens: dict[str, ScreenId] = {}
        self.organize_screen = OrganizeScreen(services)
        for screen in (
            self.overview_screen,
            self.documents_screen,
            self.search_screen,
            self.import_screen,
            self.organize_screen,
            self.export_screen,
            self.entities_screen,
            self.chat_screen,
            self.settings_screen,
        ):
            self.screens[screen.screen_id] = screen
            self.stack.addWidget(screen)
            # Work a screen starts is listed in Activity, where it can be cancelled.
            screen.work_started.connect(self.activity.track)
            # An empty state's action leads to the screen that fills it.
            screen.navigate.connect(self.go)

        self.popover = ActivityPopover(self.activity, self)
        self.command_palette = CommandPalette(central)
        self._shortcuts()

        self._health_timer = QTimer(self)
        self._health_timer.timeout.connect(self.refresh_health)
        self._health_timer.start(HEALTH_EVERY_MS)
        self.refresh_health()
        self.refresh_counts()
        # The chat is the start page (the redesign): it greets with the library at a
        # glance and the four ways to start.
        self.go(ScreenId.CHAT)

    # Navigation

    def go_menu(self, name: str) -> None:
        """A menu's title clicked: its screen used last, else its first -- File to Import,
        Documents to All documents, Tools to Settings & health; Chat to the chat open
        (a new one when none was used since the app opened)."""
        if name == "Chat":
            if self.chat_screen.has_chat():
                self.go(ScreenId.CHAT)
            else:
                self.run_command("new_chat")
            return
        first = {
            "File": ScreenId.IMPORT,
            "Documents": ScreenId.DOCUMENTS,
            "Tools": ScreenId.SETTINGS,
        }
        screen = self._menu_screens.get(name, first.get(name))
        if screen is not None:
            self.go(screen)

    def go(self, screen: ScreenId) -> None:
        menu = SCREEN_MENU.get(screen)
        if menu is not None:
            self._menu_screens[menu] = screen
        self.stack.setCurrentWidget(self.screens[screen])
        self.topbar.set_current(screen)
        # Content is fetched the first time a screen is opened, not all at start-up.
        if screen not in self._loaded:
            self._loaded.add(screen)
            self.screens[screen].load()

    def restart(self, screen: ScreenId) -> None:
        """The screen, started over (the palette's "Go" entries do it)."""
        self.go(screen)
        self.screens[screen].restart()

    def toast_clearance(self) -> int:
        """How much of the window's bottom a toast keeps clear of: what the screen on
        show keeps there (Toast places itself above it)."""
        clearance = getattr(self.current_screen(), "toast_clearance", None)
        return int(clearance()) if callable(clearance) else 0

    def current_screen(self) -> Screen:
        widget = self.stack.currentWidget()
        assert isinstance(widget, Screen)
        return widget

    def focus_search(self) -> None:
        """Ctrl+F: the current screen's search, or the Search screen's."""
        if not self.current_screen().focus_search():
            self.go(ScreenId.SEARCH)
            self.search_screen.focus_search()

    def open_document(self, document_id: str, page: int, spans: object = ()) -> None:
        """Open in Documents: the document's Text tab, at the page, matches marked."""
        self.go(ScreenId.DOCUMENTS)
        self.documents_screen.open_at(document_id, page, list(spans))  # type: ignore[call-overload]

    def show_documents(self, category: str | None = None, status: Status | None = None) -> None:
        """Documents, narrowed to a category or a status: where Overview cards lead."""
        self.go(ScreenId.DOCUMENTS)
        self.documents_screen.show_filtered(category, status)

    def export_results(self, query: str, document_ids: object) -> None:
        """Search's Export results: the Export screen, scoped to them."""
        self.go(ScreenId.EXPORT)
        self.export_screen.export_results(query, list(document_ids))  # type: ignore[call-overload]

    def export_selection(self) -> None:
        """Export selected, from Documents or Search: Export, scoped to the selection."""
        self.go(ScreenId.EXPORT)
        self.export_screen.export_selected()

    def open_entity(self, entity_id: str) -> None:
        """From a document's Entities tab to that entity's profile."""
        self.go(ScreenId.ENTITIES)
        self.entities_screen.select_entity(entity_id)

    def ask_about(self, document_id: str, title: str) -> None:
        """Documents' Ask about it: a new chat about that one document."""
        self.go(ScreenId.CHAT)
        self.chat_screen.ask_about(document_id, title)

    def search_documents(self, text: str) -> None:
        self.go(ScreenId.SEARCH)
        self.search_screen.search_for(text)

    def ask_chat(self, text: str) -> None:
        """The search box's "Ask …": the chat, asked as if it was typed there."""
        self.go(ScreenId.CHAT)
        self.chat_screen.ask(text)

    def open_palette(self) -> None:
        if self.command_palette.isVisible():
            self.command_palette.close_palette()
        else:
            self.command_palette.open(self.commands(), self.search_documents, self.ask_chat)

    def commands(self) -> list[Command]:
        """Every menu entry, then the screens and a few more: Ctrl+K finds any of them."""
        entries = [
            Command(menu, entry.title, partial(self.run_command, entry.command), entry.shortcut)
            for menu, items in MENUS
            for entry in items
            if entry is not None
        ]
        go = [
            Command("Go", screen.label, partial(self.go, screen), SCREEN_KEYS[screen])
            for screen in ScreenId
        ]
        return [
            *entries,
            *go,
            Command("Action", "Show tasks running", self.toggle_activity),
            Command("Action", "Check health again", self.refresh_health),
            *self._demo_commands(),
        ]

    def chat_action(self, what: str, detail: object) -> None:
        """What a chat card confirmed (ChatActions.requested), carried out here."""
        if what == "import":
            folder, files = cast(tuple[Path | None, tuple[Path, ...]], detail)
            self.start_import(folder, files=files, confirmed=True)
        elif what == "search":
            self.search_documents(str(detail))
        elif what == "open_document":
            self.open_document(str(detail), 1)
        elif what == "screen":
            screens = {screen.name.lower(): screen for screen in ScreenId}
            self.go(screens.get(str(detail), ScreenId.OVERVIEW))
        elif what == "setting":
            setting, value = cast(tuple[str, str], detail)
            self.settings_screen.set_preference(str(setting), str(value))
        elif what == "restyle":
            self.run_command("restyle")
        elif what == "command":
            self.run_command(str(detail))
        elif what == "palette":  # one of the app's commands, by its name
            command = next((c for c in self.commands() if c.label == detail), None)
            if command is not None:
                command.run()
        elif what == "library_edited":
            # Documents removed or renamed from the chat: no longer picked when removed,
            # and every screen that lists them reads them again when it opens.
            ids, removed = cast(tuple[list[str], bool], detail)
            if removed:
                self.selection.set_many([(document_id, "") for document_id in ids], False)
            self._loaded -= {ScreenId.DOCUMENTS, ScreenId.SEARCH, ScreenId.OVERVIEW}
            self.refresh_counts()

    def run_command(self, command: str) -> None:
        """One named command, from a menu entry, the palette or the chat: the screen it
        belongs to, then what to do there."""
        settings = self.settings_screen
        screen_of = {
            "import": ScreenId.IMPORT,
            "organize": ScreenId.ORGANIZE,
            "undo_organize": ScreenId.ORGANIZE,
            "export": ScreenId.EXPORT,
            "new_chat": ScreenId.CHAT,
            "chats": ScreenId.CHAT,
            "documents": ScreenId.DOCUMENTS,
            "saved_searches": ScreenId.SEARCH,
            "entities": ScreenId.ENTITIES,
            "overview": ScreenId.OVERVIEW,
            # Everything made is in the chat's Artifacts (Ali, 2026-11-05: the
            # templates tab gone); "templates" is an old name for it.
            "artifacts": ScreenId.CHAT,
            "templates": ScreenId.CHAT,
            "settings": ScreenId.SETTINGS,
            "health": ScreenId.SETTINGS,
            "house_style": ScreenId.SETTINGS,
            "restyle": ScreenId.SETTINGS,
            "memory": ScreenId.SETTINGS,
        }
        then: dict[str, Callable[[], None]] = {
            "undo_organize": self.organize_screen.undo_last,
            "new_chat": self.chat_screen.new_chat,
            # "All documents": every one, filters cleared (the rail's double-click did it).
            "documents": self.documents_screen.restart,
            "chats": self.chat_screen.show_chats,
            "search": self.focus_search,
            "saved_searches": self.search_screen.show_saved,
            "needs_review": lambda: self.show_documents(status=Status.NEEDS_REVIEW),
            "artifacts": lambda: self.chat_screen.show_page("artifacts"),
            "templates": lambda: self.chat_screen.show_page("artifacts"),
            "settings": lambda: settings.show_tab("Health"),
            "health": lambda: settings.show_tab("Health"),
            "house_style": lambda: settings.show_tab("House style"),
            "memory": lambda: settings.show_tab("Memory"),
            "restyle": settings.restyle,
        }
        if command in screen_of:
            self.go(screen_of[command])
        if command in ("house_style", "restyle") or command in then:
            if command == "restyle":
                settings.show_tab("House style")
            then[command]()

    def _demo_commands(self) -> list[Command]:
        """In demo mode only: put the current screen in any of its four states, so
        every state of every screen can be reviewed without arranging it."""
        if not self.services.demo:
            return []
        return [
            Command(
                "Demo",
                f"Preview this screen's {state.value} state",
                partial(self._preview, state),
            )
            for state in ScreenState
        ]

    def _preview(self, state: ScreenState) -> None:
        self.current_screen().preview_state(state)

    def _shortcuts(self) -> None:
        context = Qt.ShortcutContext.WindowShortcut
        QShortcut(QKeySequence("Ctrl+K"), self, self.open_palette, context=context)
        # The menus' own shortcuts, shown beside their entries.
        for keys, command in (
            ("Ctrl+N", "new_chat"),
            ("Ctrl+O", "import"),
            ("Ctrl+E", "export"),
            ("Ctrl+,", "settings"),
        ):
            QShortcut(QKeySequence(keys), self, partial(self.run_command, command), context=context)
        self.topbar.install_shortcuts(self)
        QShortcut(QKeySequence.StandardKey.Find, self, self.focus_search, context=context)
        # The screens' own (shown beside their menu entries too).
        for screen, keys in SCREEN_KEYS.items():
            QShortcut(QKeySequence(keys), self, partial(self.go, screen), context=context)

    # State from the services

    def refresh_health(self) -> None:
        run_in_background(
            self.services.health.check_all,
            on_done=self._show_health,
            on_failed=self._health_failed,
            context=self,
        )

    def refresh_all(self) -> None:
        """Read everything again: health (and so the rail badge), the status bar's
        counts, the screen on show now, and every other opened screen the next time
        it opens. Import keeps its run on screen; Settings is the health check."""
        self.refresh_health()
        self.refresh_counts()
        current = self.current_screen().screen_id
        self._loaded &= {current, ScreenId.IMPORT, ScreenId.SETTINGS}
        if current not in (ScreenId.IMPORT, ScreenId.SETTINGS):
            self.screens[current].load()

    def library_changed(self, workspace: str) -> None:
        """The data folder moved in Settings: the same window, on another library.
        Everything shown is read again from it, the screens not on show the next time
        they open, and documents picked for export belonged to the old one."""
        self.setWindowTitle(f"Offline Analyzer — {workspace} — no network")
        self.selection.clear()
        self.refresh_health()
        self.refresh_counts()
        current = self.current_screen().screen_id
        self._loaded = {current}
        self.screens[current].load()

    def refresh_counts(self) -> None:
        run_in_background(self.services.count_library, on_done=self._show_counts, context=self)
        # And what needs review (the menu's badge) and the newest documents (Ctrl+K).
        run_in_background(
            partial(document_rows, self.services), on_done=self._show_rows, context=self
        )

    def _show_health(self, report: object) -> None:
        """One report to every place that shows health, so none can disagree."""
        assert isinstance(report, HealthReport)
        self.status_bar.show_health(report)
        self.topbar.set_warnings(len(report.problems))
        self.settings_screen.show_report(report)
        self.overview_screen.show_health(report)
        self.entities_screen.show_health(report)

    def _health_failed(self, error: Exception) -> None:
        self.settings_screen.show_failure(error)
        self.overview_screen.show_health_failure()

    def _show_counts(self, counts: object) -> None:
        assert isinstance(counts, LibraryCounts)
        self.status_bar.show_counts(counts)

    def _show_rows(self, rows: object) -> None:
        listed = cast(list[DocumentRow], rows)  # the newest first
        self.topbar.set_review_count(sum(row.status is Status.NEEDS_REVIEW for row in listed))
        self.command_palette.set_documents(
            [
                Command("Recent", row.title, partial(self.open_document, row.id, 1))
                for row in listed[:RECENT_DOCUMENTS]
            ]
        )

    # Imports and activity

    def busy(self) -> bool:
        """Whether work is running that replacing this window would cut short."""
        return bool(self.activity.tasks()) or self.import_screen.running

    def _importing(self) -> bool:
        return any(task.kind == "import" for task in self.activity.tasks())

    def start_import(
        self,
        folder: Path | None = None,
        *,
        files: Sequence[Path] = (),
        password: str | None = None,
        subfolders: bool = True,
        confirmed: bool = False,
    ) -> None:
        """Import a folder, or the files picked. `confirmed`: already agreed to (a
        chat card's Import), so it is not asked again."""
        if self._importing() or self.import_screen.running:
            Toast.show_in(
                self, "An import is already running. See Tasks running at the bottom right."
            )
            return
        what = (
            f"everything in {folder}" + (" and its folders" if subfolders else "")
            if folder is not None
            else f"{len(files)} file{'s' if len(files) != 1 else ''}"
        )
        if not confirmed and not dialogs.ask(
            self,
            f"Import {what}?",
            "Each document is read, and its summary and search entries are made. This can "
            "take a while; you can keep working and follow it under Tasks running. Your "
            "files are not changed.",
            yes="Yes, import",
        ):
            return
        request = ImportRequest(folder, tuple(files), password, subfolders)
        # Shown at once: looking through a large folder takes a while.
        self.import_screen.begin(request)
        importer, tell = self.services.importer, self._files.forward.emit

        def run() -> IngestReport:
            if folder is not None:
                return importer.ingest(
                    folder, password=password, subfolders=subfolders, on_file=tell
                )
            return importer.ingest_files(files, password=password, on_file=tell)

        run_in_background(
            run, on_done=self._on_import_done, on_failed=self._on_import_failed, context=self
        )

    def _start_request(self, request: ImportRequest) -> None:
        self.start_import(
            request.folder,
            files=request.files,
            password=request.password,
            subfolders=request.subfolders,
        )

    def cancel_import(self) -> None:
        """Cancel from the Import screen: through Activity when it lists the run, so
        both say it is stopping; straight to the importer while it is still looking
        through the folder."""
        running = [task for task in self.activity.tasks() if task.kind == "import"]
        if running:
            self.activity.request_cancel(running[0])
        else:
            self.services.importer.cancel()

    def toggle_activity(self) -> None:
        if self.popover.isVisible():
            self.popover.hide()
        else:
            self.popover.open_above(self.status_bar.activity)

    def _on_activity(self) -> None:
        running = len(self.activity.tasks())
        self.status_bar.show_running(running)
        self.topbar.set_running(running)

    def toggle_activity_from_top(self) -> None:
        """The Tasks icon in the top bar: the same popover, opening downward."""
        if self.popover.isVisible():
            self.popover.hide()
        else:
            self.popover.open_below(self.topbar.tasks)

    def _on_run_finished(self, task: object) -> None:
        assert isinstance(task, Task)
        # A failure is news however quick: Ollama not running fails in a moment.
        loud = task.kind == "import" or task.seconds >= LONG_TASK_SECONDS
        if task.failed_with or (loud and not task.quiet):
            Toast.show_in(self, task.summary())
        if task.kind == "import":
            self._refresh_after_import()

    def _refresh_after_import(self) -> None:
        """What an import changes, read again: the counts, the Overview's "last
        import", and the Documents list -- at once if it is on show, else the next
        time it opens. Search, Organize and Entities read again when next opened."""
        self._import_refresh.stop()
        self.refresh_counts()
        if ScreenId.OVERVIEW in self._loaded:
            self.overview_screen.load()
        for screen in (ScreenId.DOCUMENTS, ScreenId.SEARCH, ScreenId.ORGANIZE, ScreenId.ENTITIES):
            if screen not in self._loaded:
                continue
            if self.current_screen().screen_id is screen:
                self.screens[screen].load()
            else:
                self._loaded.discard(screen)

    def _on_import_done(self, report: object) -> None:
        assert isinstance(report, IngestReport)
        self.import_screen.finish(report)
        # An import a chat card started: the card says how it went.
        self.chat_screen.chat_actions.import_finished(report)

    def _on_import_failed(self, error: Exception) -> None:
        self.import_screen.fail(error)
        self.chat_screen.chat_actions.import_failed(str(error))

    # Window

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.command_palette.isVisible():
            self.command_palette.setGeometry(self._central.rect())

    def confirm_quit(self) -> bool:
        """Asked before closing while an import runs. Stopping is safe -- the import
        resumes where it stopped next time -- but it should not happen by surprise."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Import running")
        box.setText("An import is running. Stop it and quit?")
        box.setInformativeText(
            "What has been imported so far is kept. Import the same folder again to "
            "continue where it stopped."
        )
        stop = box.addButton("Stop and quit", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("Keep importing", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        return box.clickedButton() is stop

    def closeEvent(self, event: QCloseEvent) -> None:
        if (self._importing() or self.import_screen.running) and not self.confirm_quit():
            event.ignore()
            return
        running = [t for t in self.activity.tasks() if t.kind != "import"]
        if running and not dialogs.ask(
            self,
            "Something is still working. Close anyway?",
            "Still running: "
            + "; ".join(t.title for t in running)
            + ". It stops if you close now; what is already saved is kept.",
            yes="Close anyway",
            no="Keep the app open",
            danger=True,
        ):
            event.ignore()
            return
        # Anything still running stops: work at its next check, an import after its
        # current file, leaving it resumable.
        for task in self.activity.tasks():
            task.cancel()
        # A removal still waiting for its Undo to run out happens now, not never.
        self.documents_screen.flush_removals()
        self._unsubscribe()
        super().closeEvent(event)
