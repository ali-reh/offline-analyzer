"""Settings & health: the support desk of an offline machine.

Every health check from the health service, with its state, what it found, the exact
fix and a Check again of its own; then the few preferences a person changes here --
summary language, GPU use, OCR languages, the data folder and the theme.

The count of checks needing attention is `HealthReport.problems`, the same list the
rail's badge and the Overview count, so the three cannot disagree. A Check again here
sends the whole report as it now stands back to the window, which hands it to all of
them.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.config.languages import SUPPORTED_LANGUAGES
from offline_analyzer.config.paths import resolve
from offline_analyzer.config.preferences import OTHER, SAME, Preferences
from offline_analyzer.core.models import HealthCheck, HealthReport
from offline_analyzer.interfaces.gui.i18n import LANGUAGES, t
from offline_analyzer.interfaces.gui.screens.base import EmptySpec, Screen
from offline_analyzer.interfaces.gui.screens.house_style_card import HouseStyleCard
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.fonts import set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, METRIC, SPACE, TYPE
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    Button,
    Card,
    FilterChip,
    HealthRow,
    Icon,
    IconButton,
    IconLabel,
    Label,
    SegmentedControl,
    Toast,
    Variant,
)
from offline_analyzer.interfaces.gui.workers import run_in_background

#: A rule's "keep the document's language", as the pop-up shows it.
SAME_SHOWN = "Same as the document"
#: Offered in the summary-language pop-up, as a document's language and as the
#: language to write in: the languages this app supports.
SUMMARY_LANGUAGES = list(SUPPORTED_LANGUAGES)
GPU, CPU = "Use the GPU", "CPU only"
#: The theme as stored (gui.theme) -> as the segmented control shows it.
THEMES = {"system": "Match Windows", "light": "Light", "dark": "Dark"}
#: Offered for OCR (a hint in its prompt, not a pack): the supported languages.
OCR_LANGUAGES = list(SUPPORTED_LANGUAGES)


def attention(report: HealthReport) -> str:
    """The health card's count, in the words the Overview uses."""
    problems = len(report.problems)
    if not problems:
        return "No warnings: everything is working"
    return f"{problems} {'warning' if problems == 1 else 'warnings'}"


class SettingsScreen(Screen):
    """Every health check with its fix and a Check again of its own, and preferences."""

    loading_text = "Checking this machine"
    #: One check was run again from here: the whole report as it now stands, for the
    #: rail's badge and the Overview to show the same thing as this screen.
    report_changed = Signal(object)

    def __init__(self, services: AppServices, recheck_all: Callable[[], None]) -> None:
        super().__init__(
            ScreenId.SETTINGS, "What this machine has, what it is missing, and how to fix it."
        )
        self._services = services
        self._recheck_all = recheck_all
        again = Button("Check everything again")
        again.clicked.connect(recheck_all)
        self.header.add_action(again)

        # Tabs instead of one long page (the redesign): each part on its own page.
        self._tab_pages: dict[str, QScrollArea] = {}
        self._tab_stack = QStackedWidget()

        def tab(name: str, *cards: QWidget) -> None:
            page = QWidget()
            column = QVBoxLayout(page)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(METRIC.section_gap)
            for card in cards:
                column.addWidget(card)
            column.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setAccessibleName(name)
            scroll.setWidget(page)
            self._tab_pages[name] = scroll
            self._tab_stack.addWidget(scroll)

        self._card = Card("Health checks", padded=False)
        self.summary = Label("", TYPE.small, tone="secondary")
        self.summary.setContentsMargins(METRIC.card_padding, SPACE.xs, METRIC.card_padding, 0)
        self._card.body.addWidget(self.summary)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(0)
        self._card.body.addLayout(self._rows)
        tab("Health", self._card)
        tab("Preferences", self._preferences_card())
        # Memory (Ali, 2026-11-09): what the assistant remembers about the person, added
        # and deleted one by one, and the answers it recorded, forgotten one by one --
        # in place of the Answers tab's one "Forget it".
        memory = [self._remembered_card()] if services.user_profile is not None else []
        if services.chats is not None:
            memory.append(self._recorded_card())
        if memory:
            tab("Memory", *memory)
        if services.house_style is not None:
            # The look every document gets (Ali, 2026-11-03).
            self.house_style_card = HouseStyleCard(services)
            self.house_style_card.work_started.connect(self.work_started.emit)
            tab("House style", self.house_style_card)
        self.tabs = SegmentedControl(list(self._tab_pages), label="Settings", current="Health")
        self.tabs.changed.connect(self.show_tab)
        self.body.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        self.body.addSpacing(SPACE.sm)
        self.body.addWidget(self._tab_stack, 1)

        self._checks: list[HealthCheck] = []
        #: The checks running again right now, by name, so a row rebuilt while one is
        #: still out comes back still saying so.
        self._checking: set[str] = set()
        self.rows: list[HealthRow] = []
        self.show_loading(
            "Checking this machine",
            "Models, OCR, Neo4j, the data folder and the network. A second or two.",
        )

    # --- health -------------------------------------------------------------

    def set_preference(self, setting: str, value: str) -> None:
        """A preference the chat was asked to change ("use the dark theme"): set as if
        chosen here, saved, and the theme used at once."""
        if setting == "theme" and value in THEMES:
            self.theme.set_current(THEMES[value])
            app = QApplication.instance()
            if isinstance(app, QApplication):
                apply_theme(app, value)
        elif setting == "language" and value in LANGUAGES:
            self.language.set_current(LANGUAGES[value])
        else:
            return
        self.save()

    def show_tab(self, name: str) -> None:
        """One of Settings' tabs: Health, Preferences, Memory, House style."""
        page = self._tab_pages.get(name)
        if page is None:
            return
        self._tab_stack.setCurrentWidget(page)
        if self.tabs.current() != name:
            self.tabs.set_current(name)

    def restyle(self) -> None:
        """Tools → Restyle a Word file: the house style card's restyle."""
        card = getattr(self, "house_style_card", None)
        if card is not None:
            card.restyle()

    def show_report(self, report: HealthReport) -> None:
        self._checks = list(report.checks)
        self._render()
        self.show_ready()

    def show_failure(self, error: Exception) -> None:
        self.show_error(error, fix=Action("Check again", self._recheck_all))

    def _render(self) -> None:
        while self._rows.count():
            item = self._rows.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self.rows = []
        for check in self._checks:
            row = HealthRow(check)
            row.check_requested.connect(self._recheck)
            row.set_checking(check.name in self._checking)
            self._rows.addWidget(row)
            self.rows.append(row)
        self.summary.setText(attention(HealthReport(checks=self._checks)))

    def _recheck(self, name: str) -> None:
        def replace_check(check: object) -> None:
            assert isinstance(check, HealthCheck)
            self._checking.discard(name)
            self._checks = [check if c.name == name else c for c in self._checks]
            self._render()
            self.report_changed.emit(HealthReport(checks=list(self._checks)))

        def failed(error: Exception) -> None:
            self._checking.discard(name)
            self._render()
            self.show_failure(error)

        self._checking.add(name)
        self._render()  # the row says so before the wait, not after it
        run_in_background(
            lambda: self._services.health.check(name),
            on_done=replace_check,
            on_failed=failed,
            context=self,
        )

    def load(self) -> None:
        self._recheck_all()
        self.show_recorded()

    def empty_spec(self) -> EmptySpec:
        return EmptySpec(
            Icon.SETTINGS,
            "No health report yet",
            "The checks have not run. They look at the models, OCR, Neo4j, the data "
            "folder and the network, and take a second or two.",
            primary=Action("Check everything again", self._recheck_all),
        )

    # --- preferences --------------------------------------------------------

    def _preferences_card(self) -> Card:
        saved = self._services.preferences.read()
        self._saved = saved
        self._folder = saved.data_folder
        card = Card("Preferences")
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE.md)
        grid.setVerticalSpacing(SPACE.sm)
        grid.setColumnStretch(1, 1)

        def row(line: int, name: str, control: QWidget | QHBoxLayout, note: str) -> None:
            grid.addWidget(Label(name, TYPE.strong), line, 0, Qt.AlignmentFlag.AlignTop)
            cell = QVBoxLayout()
            cell.setSpacing(SPACE.xxs)
            if isinstance(control, QWidget):
                cell.addWidget(control, 0, Qt.AlignmentFlag.AlignLeft)
            else:
                cell.addLayout(control)
            cell.addWidget(Label(note, TYPE.small, tone="muted", wrap=True))
            grid.addLayout(cell, line, 1)

        self._rules = dict(saved.summary_languages)
        language = QHBoxLayout()
        language.setSpacing(SPACE.sm)
        self.rules_text = Label(describe_rules(self._rules), TYPE.body, wrap=True)
        language.addWidget(self.rules_text, 1)
        edit = Button("Edit…")
        edit.setAccessibleName("Edit summary languages")
        edit.clicked.connect(self.edit_summary_languages)
        language.addWidget(edit, 0, Qt.AlignmentFlag.AlignTop)
        row(
            0,
            "Summary language",
            language,
            "The language each summary is written in, by the language of its document.",
        )

        self.gpu = SegmentedControl(
            [GPU, CPU], label="GPU use", current=GPU if saved.use_gpu else CPU
        )
        self.gpu.changed.connect(lambda _: self._changed())
        row(1, "GPU use", self.gpu, "CPU only is slower, and leaves the graphics card free.")

        self.ocr = FilterChip(
            "Reads",
            list(dict.fromkeys([*OCR_LANGUAGES, *saved.ocr_languages])),
            any_label="all three",
        )
        self.ocr.set_selected(saved.ocr_languages)
        self.ocr.selection_changed.connect(lambda _: self._changed())
        row(2, "OCR languages", self.ocr, "The languages scanned pages are read in.")

        folder = QHBoxLayout()
        folder.setSpacing(SPACE.sm)
        # The whole path: "data" alone does not say where on this machine it is.
        self.folder = Label(str(resolve(self._folder)), TYPE.mono, tone="secondary", elide=True)
        folder.addWidget(self.folder, 1)
        change = Button("Change…", icon_name=Icon.FOLDER_OPEN)
        change.clicked.connect(self.choose_folder)
        folder.addWidget(change)
        row(
            3,
            "Data folder",
            folder,
            "Where the library is kept. A new folder starts an empty library; the "
            "current one stays where it is.",
        )

        self.theme = SegmentedControl(
            list(THEMES.values()),
            label="Theme",
            current=THEMES.get(saved.theme, THEMES["system"]),
        )
        self.theme.changed.connect(lambda _: self._changed())
        row(4, "Theme", self.theme, "Match Windows uses Windows' own light or dark setting.")
        self.language = SegmentedControl(
            list(LANGUAGES.values()),
            label="Interface language",
            current=LANGUAGES.get(saved.language, LANGUAGES["en"]),
        )
        self.language.changed.connect(lambda _: self._changed())
        row(
            5,
            "Interface language",
            self.language,
            "Arabic lays the whole window out right to left. Used from the next start.",
        )
        card.body.addLayout(grid)

        actions = QHBoxLayout()
        actions.setSpacing(SPACE.sm)
        self.save_button = Button("Save preferences", Variant.PRIMARY)
        self.save_button.clicked.connect(self.save)
        actions.addWidget(self.save_button)
        self.saved_note = Label("", TYPE.small, tone="secondary", wrap=True)
        actions.addWidget(self.saved_note, 1)
        card.body.addSpacing(SPACE.xs)
        card.body.addLayout(actions)
        self._changed()
        return card

    def preferences(self) -> Preferences:
        """What the controls say now."""
        return replace(
            self._saved,
            summary_languages=dict(self._rules),
            use_gpu=self.gpu.current() == GPU,
            ocr_languages=self._ocr_choice(),
            data_folder=self._folder,
            theme=next(key for key, shown in THEMES.items() if shown == self.theme.current()),
            language=next(
                code for code, shown in LANGUAGES.items() if shown == self.language.current()
            ),
        )

    def _ocr_choice(self) -> list[str]:
        """The ticked languages, in the order already saved when they are the same
        ones: the menu lists them in its own order, which is not a change."""
        chosen = self.ocr.selected()
        saved = self._saved.ocr_languages
        return list(saved) if sorted(chosen) == sorted(saved) else chosen

    def edit_summary_languages(self) -> None:
        """The pop-up: one rule per language, and one for every other language."""
        dialog = SummaryLanguageDialog(self._rules, self)
        self.summary_dialog = dialog  # for tests, which answer it instead of a person
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.set_summary_languages(dialog.rules())

    def set_summary_languages(self, rules: dict[str, str]) -> None:
        self._rules = dict(rules)
        self.rules_text.setText(describe_rules(self._rules))
        self._changed()

    def choose_folder(self) -> None:
        chosen = self._services.choose_folder(self)
        if chosen is not None:
            self._folder = str(chosen)
            self.folder.setText(str(resolve(self._folder)))
            self._changed()

    def _changed(self) -> None:
        changed = self.preferences() != self._saved
        self.save_button.setEnabled(changed)
        if changed:
            self.saved_note.setText("")

    def save(self) -> None:
        preferences = self.preferences()
        try:
            self._services.preferences.save(preferences)
        except OSError as error:
            self.saved_note.setText(
                f"Not saved: {error}. Check that config/local.toml can be written."
            )
            return
        self._saved = preferences
        self._changed()
        apply = self._services.apply_preferences
        if apply is None:
            self.saved_note.setText("Saved. Restart Offline Analyzer to use them.")
            return
        waiting = apply(preferences)
        self.saved_note.setText(f"Saved. {waiting}" if waiting else "Saved and in use.")

    # --- what answers record (trainplan.md Phases 6 and 7) ------------------------

    # --- memory ------------------------------------------------------------------------

    def _remembered_card(self) -> Card:
        card = Card("What the assistant remembers about you")
        card.body.addWidget(
            Label(
                "Only what matters about you -- your name and personal details (email, phone, "
                "address, links) -- used when a document needs them, so you are not asked "
                "again. Add, change or delete anything.",
                TYPE.body,
                tone="secondary",
                wrap=True,
                max_ch=METRIC.message_column_ch,
            )
        )
        self._memory_rows = QVBoxLayout()
        self._memory_rows.setSpacing(SPACE.xxs)
        card.body.addSpacing(SPACE.xs)
        card.body.addLayout(self._memory_rows)
        adding = QHBoxLayout()
        adding.setSpacing(SPACE.sm)
        self.memory_what = QLineEdit()
        set_text_style(self.memory_what, TYPE.body)
        self.memory_what.setPlaceholderText("What (Email, Phone, LinkedIn\u2026)")
        self.memory_what.setAccessibleName("What to remember")
        adding.addWidget(self.memory_what, 1)
        self.memory_value = QLineEdit()
        set_text_style(self.memory_value, TYPE.body)
        self.memory_value.setPlaceholderText("Its value")
        self.memory_value.setAccessibleName("Its value")
        self.memory_value.returnPressed.connect(self.remember)
        adding.addWidget(self.memory_value, 2)
        self.remember_button = Button("Remember", Variant.PRIMARY, icon_name=Icon.CHECK)
        self.remember_button.clicked.connect(self.remember)
        adding.addWidget(self.remember_button)
        card.body.addSpacing(SPACE.xs)
        card.body.addLayout(adding)
        self.show_remembered()
        return card

    def show_remembered(self) -> None:
        """Each thing remembered, with its own Delete."""
        profile = self._services.user_profile
        if profile is None:
            return
        _clear(self._memory_rows)
        entries = profile.entries()
        if not entries:
            self._memory_rows.addWidget(Label("Nothing remembered yet.", TYPE.small, tone="muted"))
        for entry in entries:
            row = QHBoxLayout()
            row.setSpacing(SPACE.sm)
            row.addWidget(Label(entry.label, TYPE.strong), 0)
            value = (
                entry.value
                if isinstance(entry.value, str)
                else ", ".join(str(v) for v in entry.value)
            )
            row.addWidget(Label(value, TYPE.body, tone="secondary", elide=True), 1)
            forget = Button("Delete", Variant.GHOST, compact=True)
            forget.setAccessibleName(f"Delete {entry.label}")
            forget.clicked.connect(lambda _=False, key=entry.key: self.forget_remembered(key))
            row.addWidget(forget)
            holder = QWidget()
            holder.setLayout(row)
            self._memory_rows.addWidget(holder)

    def remember(self) -> None:
        profile = self._services.user_profile
        what, value = self.memory_what.text().strip(), self.memory_value.text().strip()
        if profile is None or not what or not value:
            return
        profile.set(what, what, value)
        self.memory_what.clear()
        self.memory_value.clear()
        self.show_remembered()
        Toast.show_in(self.window(), f"Remembered: {what}.")

    def forget_remembered(self, key: str) -> None:
        profile = self._services.user_profile
        if profile is None:
            return
        profile.delete(key)
        self.show_remembered()

    def _recorded_card(self) -> Card:
        card = Card("Answers it recorded")
        card.body.addWidget(
            Label(
                "Each answer in Ask is kept with how it was made — the passages it was "
                "given, the route it took, how long it took — and the thumbs you give "
                "it. It stays on this machine, to measure the app and one day improve "
                "it. Forgetting it keeps every chat.",
                TYPE.body,
                tone="secondary",
                wrap=True,
                max_ch=METRIC.message_column_ch,
            )
        )
        row = QHBoxLayout()
        row.setSpacing(SPACE.sm)
        self.recorded = Label("", TYPE.small, tone="muted")
        row.addWidget(self.recorded, 1)
        self.forget_button = Button("Forget all…")
        self.forget_button.clicked.connect(self.forget_recorded)
        row.addWidget(self.forget_button)
        card.body.addSpacing(SPACE.xs)
        card.body.addLayout(row)
        self.show_recorded()
        return card

    def show_recorded(self) -> None:
        """How many answers are recorded and how many were rated: what Forget forgets."""
        chats = self._services.chats
        if chats is None:
            return
        answers, rated = chats.signal_counts()
        noun = "answer" if answers == 1 else "answers"
        self.recorded.setText(f"{answers:,} {noun} recorded, {rated:,} rated.")
        self.forget_button.setEnabled(answers > 0)

    def forget_one(self, message_seq: int) -> None:
        """One recorded answer forgotten: how it was made and its thumbs; the chat
        keeps the question and the answer."""
        chats = self._services.chats
        if chats is None:
            return
        chats.forget_signal(message_seq)
        self.show_recorded()

    def confirm_forget(self, answers: int) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Forget what answers recorded")
        noun = "answer" if answers == 1 else "answers"
        box.setText(f"Forget what {answers:,} {noun} recorded, and every rating?")
        box.setInformativeText(
            "The chats stay as they are, questions and answers both. What goes is how "
            "each answer was made and the thumbs given to it, and it cannot be undone."
        )
        forget = box.addButton("Forget it", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("Keep it", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        return box.clickedButton() is forget

    def forget_recorded(self) -> None:
        chats = self._services.chats
        if chats is None:
            return
        answers, _ = chats.signal_counts()
        if answers == 0 or not self.confirm_forget(answers):
            return
        forgotten = chats.forget_signals()
        self.show_recorded()
        noun = "answer" if forgotten == 1 else "answers"
        Toast.show_in(self.window(), f"Forgot what {forgotten:,} {noun} recorded.")


def describe_rules(rules: dict[str, str]) -> str:
    """The rules in a line: "English → English · French → English · Other languages
    → English"."""

    def target(language: str, written: str) -> str:
        return language if written == SAME else written

    # Each name in the interface language, and the arrow pointing the way it reads.
    arrow = t("→")
    parts = [
        f"{t(lang)} {arrow} {t(target(lang, out))}" for lang, out in rules.items() if lang != OTHER
    ]
    other = rules.get(OTHER, SAME)
    parts.append(f"{t('Other languages')} {arrow} {t('their own' if other == SAME else other)}")
    return " · ".join(parts)


class SummaryLanguageDialog(QDialog):
    """Which language each summary is written in, by the language of its document.

    One row per language listed, each with the language to write in -- the same
    one, or another -- and a last row for every language not listed. Nothing is
    kept until Save: Cancel leaves the rules as they were.
    """

    def __init__(self, rules: dict[str, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Summary language")
        self.setModal(True)
        self.setMinimumWidth(METRIC.palette_width)
        column = QVBoxLayout(self)
        pad = METRIC.screen_padding
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(SPACE.md)
        column.addWidget(Label("Summary language", TYPE.title))
        column.addWidget(
            Label(
                "Choose the language each summary is written in, by the language of "
                "the document. The model recognises the document's language as it reads.",
                TYPE.body,
                tone="secondary",
                wrap=True,
            )
        )

        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(SPACE.sm)
        self._grid.setVerticalSpacing(SPACE.xs)
        self._grid.setColumnStretch(2, 1)
        self._grid.addWidget(Label("Document in", TYPE.small_strong, tone="muted"), 0, 0)
        self._grid.addWidget(Label("Summary in", TYPE.small_strong, tone="muted"), 0, 2)
        column.addLayout(self._grid)
        #: Language -> its "Summary in" box, in the order shown.
        self.targets: dict[str, QComboBox] = {}
        self._rows: dict[str, list[QWidget]] = {}
        for language, written in rules.items():
            if language != OTHER:
                self.targets[language] = self._target_box(language, written, removable=True)
        self.other = self._target_box("Every other language", rules.get(OTHER, SAME))

        add = QHBoxLayout()
        add.setSpacing(SPACE.sm)
        self.new_language = QComboBox()
        set_text_style(self.new_language, TYPE.body)
        self.new_language.setAccessibleName("Language to add")
        add.addWidget(self.new_language, 1)
        self.add_button = Button("Add a language", icon_name=Icon.ADD)
        self.add_button.clicked.connect(self._add_chosen)
        add.addWidget(self.add_button)
        column.addLayout(add)
        self._refresh_choices()

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = Button("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.save_button = Button("Save", Variant.PRIMARY)
        self.save_button.clicked.connect(self.accept)
        buttons.addWidget(self.save_button)
        column.addLayout(buttons)

    def rules(self) -> dict[str, str]:
        """The rules as the boxes say now, the other-languages rule last."""
        chosen = {lang: _stored(str(box.currentData())) for lang, box in self.targets.items()}
        chosen[OTHER] = _stored(str(self.other.currentData()))
        return chosen

    def add_language(self, language: str, written: str = SAME) -> None:
        """A row for one more language, above the other-languages row."""
        language = language.strip()
        if not language or language in self.targets or language.casefold() == OTHER:
            return
        # The other-languages row stays last: take it out, add this one, put it back.
        other = str(self.other.currentData())
        for widget in self._rows.pop("Every other language", []):
            self._grid.removeWidget(widget)
            widget.hide()  # gone now, not when Qt gets round to deleting it
            widget.deleteLater()
        self.targets[language] = self._target_box(language, written, removable=True)
        self.other = self._target_box("Every other language", _stored(other))
        self._refresh_choices()

    def remove_language(self, language: str) -> None:
        self.targets.pop(language, None)
        for widget in self._rows.pop(language, []):
            self._grid.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        self._refresh_choices()

    def _target_box(self, language: str, written: str, *, removable: bool = False) -> QComboBox:
        line = self._grid.rowCount()
        name = Label(language, TYPE.body)
        # The arrow icon, not a "→" character: at body size the character is a hairline
        # that draws far lighter than its colour, under the contrast it needs.
        arrow = IconLabel(Icon.ARROW_RIGHT, COLOR.text_secondary, ICON.inline)
        arrow.setAccessibleName("becomes")
        box = QComboBox()
        set_text_style(box, TYPE.body)
        box.setAccessibleName(f"Summary language for {language}")
        # Each choice shown in the interface language (addItem), its English kept as data.
        for choice in [SAME_SHOWN, *SUMMARY_LANGUAGES]:
            box.addItem(choice, choice)
        shown = SAME_SHOWN if written == SAME else written
        if box.findData(shown) < 0:  # written into local.toml by hand
            box.addItem(shown, shown)
        box.setCurrentIndex(box.findData(shown))
        widgets: list[QWidget] = [name, arrow, box]
        self._grid.addWidget(name, line, 0)
        self._grid.addWidget(arrow, line, 1)
        self._grid.addWidget(box, line, 2)
        if removable:
            remove = IconButton(Icon.CLOSE, f"Remove {language}", compact=True)
            remove.clicked.connect(lambda _=False, lang=language: self.remove_language(lang))
            self._grid.addWidget(remove, line, 3)
            widgets.append(remove)
        self._rows[language] = widgets
        return box

    def _add_chosen(self) -> None:
        self.add_language(str(self.new_language.currentData() or ""))

    def _refresh_choices(self) -> None:
        self.new_language.clear()
        left = [lang for lang in SUMMARY_LANGUAGES if lang not in self.targets]
        for lang in left:
            self.new_language.addItem(lang, lang)
        # Every supported language has its row: nothing left to add.
        self.new_language.setEnabled(bool(left))
        self.add_button.setEnabled(bool(left))


def _stored(shown: str) -> str:
    return SAME if shown == SAME_SHOWN else shown


def _detail(value: object) -> str:
    """A saved detail as one line: text as it is, a list or rows as JSON."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _clear(layout: QVBoxLayout) -> None:
    """Every row taken out of `layout`."""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget() if item is not None else None
        if widget is not None:
            widget.hide()
            widget.deleteLater()
