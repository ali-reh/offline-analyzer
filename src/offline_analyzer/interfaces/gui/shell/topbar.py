"""The menus across the top (the 2026-11 redesign, replacing the left rail).

Four menus -- File, Chat, Documents, Tools -- the way desktop apps lay theirs out,
and on the right: search (Ctrl+K), tasks running, health and settings. The Templates
menu went with the old template logic (Ali, 2026-11-05): everything is made in the
chat and kept in its Artifacts.

A menu opens the way people expect from a desktop app (docs/design/ui-review/refactor.html):
- after the pointer rests on it for MENU_OPEN_MS, so passing over the bar on the way
  to something else opens nothing (Baymard: 300-500 ms);
- at once on a click;
- from the keyboard: Alt and the menu's first letter, or Tab to it and Down/Enter;
  arrows move through the entries and across to the next menu, Esc closes.
With one menu open, moving across the bar switches at once; leaving closes after
MENU_CLOSE_MS, so a diagonal move from the title down to an entry keeps it open.

Every entry is a command name; the window runs it (MainWindow.run_command), so a menu
entry, the command palette and the chat all do the same thing the same way.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QEnterEvent, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import Label
from offline_analyzer.interfaces.gui.widgets.icons import Icon, IconLabel

#: How long the pointer rests on a menu title before it opens, and how long after it
#: leaves the menu closes.
MENU_OPEN_MS = 300
MENU_CLOSE_MS = 350


@dataclass(frozen=True)
class Entry:
    """One menu entry: the command it runs, what it is called and does, its icon."""

    command: str
    title: str
    description: str
    icon: Icon
    shortcut: str = ""
    #: Shows the number of documents needing review, when there are any.
    review_badge: bool = False


#: Ctrl and a number goes to each screen: Ctrl+1 the library overview ... Ctrl+0
#: Settings. The window binds these, and the menus show them. Each screen keeps the key
#: it had when Templates was Ctrl+7 (gone with the old template logic, 2026-11-05), so
#: the keys people learned still work.
SCREEN_KEYS = {
    ScreenId.OVERVIEW: "Ctrl+1",
    ScreenId.DOCUMENTS: "Ctrl+2",
    ScreenId.SEARCH: "Ctrl+3",
    ScreenId.IMPORT: "Ctrl+4",
    ScreenId.ORGANIZE: "Ctrl+5",
    ScreenId.EXPORT: "Ctrl+6",
    ScreenId.ENTITIES: "Ctrl+8",
    ScreenId.CHAT: "Ctrl+9",
    ScreenId.SETTINGS: "Ctrl+0",
}

#: The menus, in order. None is a separator.
MENUS: tuple[tuple[str, tuple[Entry | None, ...]], ...] = (
    (
        "File",
        (
            Entry(
                "import",
                "Import…",
                "Files or a folder: PDF, Word, slides, images, scans",
                Icon.IMPORT,
                "Ctrl+O",
            ),
            Entry(
                "organize",
                "Organize into folders…",
                "A plan first; nothing moves until you apply",
                Icon.FOLDER,
                SCREEN_KEYS[ScreenId.ORGANIZE],
            ),
            Entry(
                "export",
                "Export…",
                "CSV, JSONL, text, or a copy of the library",
                Icon.EXPORT,
                "Ctrl+E",
            ),
            None,
            Entry(
                "undo_organize",
                "Undo last organize",
                "Puts the files back where they were",
                Icon.UNDO,
            ),
        ),
    ),
    (
        "Chat",
        (
            Entry(
                "new_chat",
                "New chat",
                "Ask about your documents, or say what to do",
                Icon.CHAT,
                "Ctrl+N",
            ),
            Entry("chats", "Recent chats", "Pick up a conversation where you left it", Icon.CLOCK),
            Entry(
                "artifacts",
                "Artifacts",
                "Everything the chat made: open one and keep changing it",
                Icon.SPARKLE,
            ),
        ),
    ),
    (
        "Documents",
        (
            Entry(
                "documents",
                "All documents",
                "Every document, its summary, text and people",
                Icon.DOCUMENT,
                SCREEN_KEYS[ScreenId.DOCUMENTS],
            ),
            Entry(
                "search", "Search", "By words or by meaning, with filters", Icon.SEARCH, "Ctrl+F"
            ),
            Entry(
                "saved_searches", "Saved searches", "Searches you kept, one click away", Icon.CLOCK
            ),
            Entry(
                "entities",
                "People & places",
                "Who and what your documents mention",
                Icon.ENTITIES,
                SCREEN_KEYS[ScreenId.ENTITIES],
            ),
            Entry(
                "needs_review",
                "Needs review",
                "Scans to check, pages to correct",
                Icon.WARNING,
                review_badge=True,
            ),
            Entry(
                "overview",
                "Library overview",
                "Counts by category, the last import, health",
                Icon.OVERVIEW,
                SCREEN_KEYS[ScreenId.OVERVIEW],
            ),
        ),
    ),
    (
        "Tools",
        (
            Entry(
                "house_style",
                "House style",
                "The look every document gets: fonts, colours, logo",
                Icon.BRUSH,
            ),
            Entry(
                "restyle",
                "Restyle a Word file…",
                "A copy in your house style, and its PDF",
                Icon.DOCUMENT,
            ),
            Entry(
                "memory",
                "Memory",
                "What the assistant remembers about you; forget anything",
                Icon.CLOCK,
            ),
            None,
            Entry(
                "settings",
                "Settings & health",
                "Models, language, theme, preferences",
                Icon.SETTINGS,
                "Ctrl+,",
            ),
        ),
    ),
)

#: Alt and this letter opens each menu. Not every first letter: Tools keeps O, and
#: Search keeps Alt+C (match case) and Alt+W (whole word) as editors do.
MNEMONICS = {"File": "F", "Chat": "H", "Documents": "D", "Tools": "O"}

#: Which menu a screen belongs to: its title is underlined while that screen is on show.
SCREEN_MENU = {
    ScreenId.CHAT: "Chat",
    ScreenId.OVERVIEW: "Documents",
    ScreenId.DOCUMENTS: "Documents",
    ScreenId.SEARCH: "Documents",
    ScreenId.ENTITIES: "Documents",
    ScreenId.IMPORT: "File",
    ScreenId.ORGANIZE: "File",
    ScreenId.EXPORT: "File",
    ScreenId.SETTINGS: "Tools",
}


def kbd(keys: str) -> Label:
    """A shortcut shown as a small key cap."""
    label = Label(keys, TYPE.small, tone="muted")
    label.setProperty("kbd", True)
    label.setFixedHeight(METRIC.badge + SPACE.xxs)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return label


class _EntryButton(QPushButton):
    """An entry: its icon in a tinted square, its title over a one-line description,
    and its shortcut on the right."""

    def __init__(self, entry: Entry) -> None:
        super().__init__()
        self.entry = entry
        self.setProperty("menuEntry", True)
        self.setAccessibleName(t(entry.title))
        self.setAccessibleDescription(t(entry.description))
        self.setMinimumHeight(METRIC.menu_item)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE.sm, SPACE.xs, SPACE.sm, SPACE.xs)
        row.setSpacing(SPACE.sm)
        self.icon_box = QFrame()
        self.icon_box.setProperty("menuIcon", True)
        self.icon_box.setFixedSize(METRIC.menu_icon, METRIC.menu_icon)
        box = QHBoxLayout(self.icon_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(
            IconLabel(entry.icon, COLOR.text_muted, ICON.control), 0, Qt.AlignmentFlag.AlignCenter
        )
        row.addWidget(self.icon_box)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(Label(entry.title, TYPE.strong))
        words.addWidget(Label(entry.description, TYPE.small, tone="muted"))
        row.addLayout(words, 1)
        self.badge = Label("", TYPE.small_strong)
        self.badge.setProperty("menuBadge", True)
        self.badge.hide()
        row.addWidget(self.badge)
        if entry.shortcut:
            row.addWidget(kbd(entry.shortcut), 0, Qt.AlignmentFlag.AlignVCenter)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class _Dropdown(QFrame):
    """A menu's entries, floating under its title in the window."""

    picked = Signal(str)
    hover = Signal(bool)
    key = Signal(object)

    def __init__(self, entries: tuple[Entry | None, ...], parent: QWidget) -> None:
        super().__init__(parent)
        self.setProperty("menuDrop", True)
        self.setFixedWidth(METRIC.menu_width)
        column = QVBoxLayout(self)
        column.setContentsMargins(SPACE.xs, SPACE.xs, SPACE.xs, SPACE.xs)
        column.setSpacing(0)
        self.entries: list[_EntryButton] = []
        for entry in entries:
            if entry is None:
                line = QFrame()
                line.setProperty("menuSeparator", True)
                line.setFixedHeight(METRIC.border)
                column.addWidget(line)
                continue
            button = _EntryButton(entry)
            button.clicked.connect(lambda _=False, c=entry.command: self.picked.emit(c))
            button.installEventFilter(self)
            self.entries.append(button)
            column.addWidget(button)
        self.hide()

    def enterEvent(self, event: QEnterEvent) -> None:
        self.hover.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.hover.emit(False)
        super().leaveEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                at = self.entries.index(watched) if watched in self.entries else 0
                step = 1 if event.key() == Qt.Key.Key_Down else -1
                self.entries[(at + step) % len(self.entries)].setFocus(
                    Qt.FocusReason.TabFocusReason
                )
                return True
            if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Escape):
                self.key.emit(event.key())
                return True
        return super().eventFilter(watched, event)


class TopBar(QFrame):
    """The menus across the top, and search, tasks, health and settings on the right."""

    #: A menu entry or a right-hand button: the command's name (see MENUS).
    command = Signal(str)
    #: A menu's title clicked: go to that menu's place (the window decides where).
    title_clicked = Signal(str)
    palette_requested = Signal()
    activity_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("topBar", True)
        self.setFixedHeight(METRIC.top_bar)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE.md, 0, SPACE.md, 0)
        row.setSpacing(SPACE.xxs)
        mark = QFrame()
        mark.setProperty("appMark", True)
        mark.setFixedSize(METRIC.menu_icon - SPACE.xs, METRIC.menu_icon - SPACE.xs)
        inner = QHBoxLayout(mark)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(
            IconLabel(Icon.DOCUMENT, COLOR.text_on_accent, ICON.control),
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        mark.setAccessibleName("Offline Analyzer")
        row.addWidget(mark)
        row.addSpacing(SPACE.sm)

        self.titles: dict[str, QPushButton] = {}
        self.drops: dict[str, _Dropdown] = {}
        self._order = [name for name, _ in MENUS]
        self._entries = dict(MENUS)
        for name, _entries in MENUS:
            title = QPushButton(name)
            title.setProperty("topMenu", True)
            title.setAccessibleName(f"{t(name)} menu")
            title.setToolTip(f"Alt+{MNEMONICS[name]}")
            title.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            title.installEventFilter(self)
            # Hovering shows the menu; a click goes (Ali, 2026-11-09): File to Import or
            # the File screen used last, Chat to the chat, Documents, Tools to Settings.
            title.clicked.connect(lambda _=False, n=name: self._title_clicked(n))
            self.titles[name] = title
            row.addWidget(title)
        row.addStretch(1)

        self.search = QPushButton()
        self.search.setProperty("topSearch", True)
        self.search.setAccessibleName("Search or run a command (Ctrl+K)")
        self.search.setFixedWidth(METRIC.top_search_width)
        pill = QHBoxLayout(self.search)
        pill.setContentsMargins(SPACE.sm, 0, SPACE.xs, 0)
        pill.setSpacing(SPACE.xs)
        pill.addWidget(IconLabel(Icon.SEARCH, COLOR.text_muted, ICON.control))
        pill.addWidget(Label("Search or run a command", TYPE.body, tone="muted"), 1)
        pill.addWidget(kbd("Ctrl K"), 0, Qt.AlignmentFlag.AlignVCenter)
        for child in self.search.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.search.clicked.connect(self.palette_requested.emit)
        row.addWidget(self.search)
        row.addSpacing(SPACE.xs)

        self.tasks = self._icon_button(Icon.ACTIVITY, "Tasks running")
        self.tasks_count = Label("", TYPE.small_strong)
        self.tasks_count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.tasks.layout().addWidget(self.tasks_count)  # type: ignore[union-attr]
        self.tasks_count.hide()
        self.tasks.clicked.connect(self.activity_requested.emit)
        row.addWidget(self.tasks)
        self.health = self._icon_button(Icon.WARNING, "Health")
        self.health_count = Label("", TYPE.small_strong)
        self.health_count.setProperty("healthCount", True)
        self.health_count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.health.layout().addWidget(self.health_count)  # type: ignore[union-attr]
        self.health.clicked.connect(lambda: self.command.emit("health"))
        row.addWidget(self.health)
        self.settings = self._icon_button(Icon.SETTINGS, "Settings (Ctrl+,)")
        self.settings.clicked.connect(lambda: self.command.emit("settings"))
        row.addWidget(self.settings)
        self.set_warnings(0)

        self._open: str | None = None
        self._open_timer = QTimer(self)
        self._open_timer.setSingleShot(True)
        self._open_timer.setInterval(MENU_OPEN_MS)
        self._close_timer = QTimer(self)
        self._close_timer.setSingleShot(True)
        self._close_timer.setInterval(MENU_CLOSE_MS)
        self._close_timer.timeout.connect(self.close_menu)
        self._pending: str | None = None
        self._open_timer.timeout.connect(lambda: self._pending and self.open_menu(self._pending))
        self._current: str | None = None
        self._watching = False
        self._review_count = 0

    def _icon_button(self, name: Icon, label: str) -> QPushButton:
        button = QPushButton()
        button.setProperty("topIcon", True)
        button.setAccessibleName(label)
        button.setToolTip(label)
        inner = QHBoxLayout(button)
        inner.setContentsMargins(SPACE.xs, 0, SPACE.xs, 0)
        inner.setSpacing(SPACE.xxs)
        icon = IconLabel(name, COLOR.text_muted, ICON.control)
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        inner.addWidget(icon)
        return button

    # --- what the window tells it -----------------------------------------------------

    def set_current(self, screen: ScreenId) -> None:
        """Underline the menu the screen on show belongs to."""
        self._current = SCREEN_MENU.get(screen)
        for name, title in self.titles.items():
            title.setProperty("current", name == self._current)
            title.style().unpolish(title)
            title.style().polish(title)

    def set_warnings(self, count: int) -> None:
        """The health icon: a count when something needs fixing, plain when not."""
        self.health_count.setText(str(count) if count else "")
        self.health_count.setVisible(bool(count))
        self.health.setProperty("warn", bool(count))
        said = (
            f"Health: {count} thing{'s' if count != 1 else ''} to fix"
            if count
            else "Health: all good"
        )
        self.health.setToolTip(said)
        self.health.setAccessibleName(said)
        self.health.style().unpolish(self.health)
        self.health.style().polish(self.health)

    def set_running(self, count: int) -> None:
        self.tasks_count.setText(str(count) if count else "")
        self.tasks_count.setVisible(bool(count))
        self.tasks.setToolTip(f"Tasks running: {count}" if count else "No tasks running")

    def set_review_count(self, count: int) -> None:
        """How many documents need review: the Needs review entry's badge, kept for
        the menus not opened yet too."""
        self._review_count = count
        for drop in self.drops.values():
            self._show_review_count(drop)

    def _show_review_count(self, drop: _Dropdown) -> None:
        count = self._review_count
        for button in drop.entries:
            if button.entry.review_badge:
                button.badge.setText(str(count) if count else "")
                button.badge.setVisible(bool(count))

    def install_shortcuts(self, window: QWidget) -> None:
        """Alt and a menu's letter (MNEMONICS) opens it, as in desktop apps."""
        for name in self._order:
            QShortcut(
                QKeySequence(f"Alt+{MNEMONICS[name]}"),
                window,
                lambda n=name: self.open_menu(n, focus=True),
                context=Qt.ShortcutContext.WindowShortcut,
            )

    # --- opening and closing ------------------------------------------------------------

    def _drop(self, name: str) -> _Dropdown:
        if name not in self.drops:
            host = self.window()
            drop = _Dropdown(self._entries[name], host)
            drop.picked.connect(self._picked)
            drop.hover.connect(
                lambda inside: self._close_timer.stop() if inside else self._close_timer.start()
            )
            drop.key.connect(lambda key, n=name: self._drop_key(n, key))
            self._show_review_count(drop)
            self.drops[name] = drop
        return self.drops[name]

    def _title_clicked(self, name: str) -> None:
        self.close_menu()
        self.title_clicked.emit(name)

    def toggle(self, name: str) -> None:
        if self._open == name:
            self.close_menu()
        else:
            self.open_menu(name)

    def open_menu(self, name: str, *, focus: bool = False) -> None:
        self._open_timer.stop()
        self._close_timer.stop()
        for other, drop in self.drops.items():
            if other != name:
                drop.hide()
        drop = self._drop(name)
        title = self.titles[name]
        host = drop.parentWidget()
        assert host is not None
        below = title.mapTo(host, QPoint(0, title.height() + SPACE.xs))
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            below.setX(below.x() + title.width() - drop.width())
        drop.adjustSize()
        drop.move(below)
        drop.raise_()
        drop.show()
        for other, button in self.titles.items():
            button.setProperty("open", other == name)
            button.style().unpolish(button)
            button.style().polish(button)
        self._open = name
        if focus and drop.entries:
            drop.entries[0].setFocus(Qt.FocusReason.TabFocusReason)
        if not self._watching:
            QApplication.instance().installEventFilter(self)  # type: ignore[union-attr]
            self._watching = True

    def close_menu(self) -> None:
        self._open_timer.stop()
        self._close_timer.stop()
        for drop in self.drops.values():
            drop.hide()
        for button in self.titles.values():
            button.setProperty("open", False)
            button.style().unpolish(button)
            button.style().polish(button)
        self._open = None
        if self._watching:
            QApplication.instance().removeEventFilter(self)  # type: ignore[union-attr]
            self._watching = False

    @property
    def open_name(self) -> str | None:
        return self._open

    def _picked(self, command: str) -> None:
        self.close_menu()
        self.command.emit(command)

    def _drop_key(self, name: str, key: int) -> None:
        if key == Qt.Key.Key_Escape:
            self.close_menu()
            self.titles[name].setFocus()
            return
        at = self._order.index(name)
        step = 1 if key == Qt.Key.Key_Right else -1
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            step = -step
        self.open_menu(self._order[(at + step) % len(self._order)], focus=True)

    # --- the pointer and the keyboard -----------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        kind = event.type()
        names = {button: name for name, button in self.titles.items()}
        if watched in names:
            name = names[watched]
            if kind == QEvent.Type.Enter:
                self._close_timer.stop()
                if self._open is not None and self._open != name:
                    self.open_menu(name)  # moving across an open bar switches at once
                elif self._open is None:
                    self._pending = name
                    self._open_timer.start()
            elif kind == QEvent.Type.Leave:
                self._open_timer.stop()
                if self._open is not None:
                    self._close_timer.start()
            elif kind == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                if event.key() in (
                    Qt.Key.Key_Down,
                    Qt.Key.Key_Return,
                    Qt.Key.Key_Enter,
                    Qt.Key.Key_Space,
                ):
                    self.open_menu(name, focus=True)
                    return True
        elif kind == QEvent.Type.MouseButtonPress and self._open is not None:
            # A click anywhere outside the bar and the open menu closes it.
            drop = self.drops.get(self._open)
            if isinstance(watched, QWidget) and not (
                self.isAncestorOf(watched)
                or watched is self
                or (drop is not None and (drop.isAncestorOf(watched) or watched is drop))
            ):
                self.close_menu()
        return super().eventFilter(watched, event)
