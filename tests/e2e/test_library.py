"""Use cases of the library: what used to be the Overview, Documents and Search screens.

Each test reaches its screen through the menus across the top (or the chat, or a
starting card) on the demo library, does the thing, and checks what a person sees.
"""

from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QInputDialog, QLabel, QPushButton, QWidget

from offline_analyzer.core.models import Document, FileType, SearchMode
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.documents import DocumentsScreen
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.search import SearchScreen
from offline_analyzer.interfaces.gui.widgets import InlineBanner, LinkButton, Status
from tests.e2e.conftest import App, MakeApp

pytestmark = pytest.mark.e2e

MSA = "Master Services Agreement — Redline v4.pdf"
LEASE = "عقد إيجار المستودع الرئيسي — المراجعة الثانية.pdf"
AUDIT = "تقرير التدقيق الداخلي ٢٠٢٥ (نسخة ممسوحة).pdf"
MINUTES = "Board Minutes — 14 May 2026.docx"
#: The signature letter, read at 61%: the one document that needs review.
LETTER = "خطاب تفويض بالتوقيع (صورة ممسوحة).jpg"
FIRST, SECOND = "الحطاب", "يحوز"  # its two doubtful words


# --- helpers ------------------------------------------------------------------------


def _button(widget: QWidget, text: str) -> QPushButton:
    """A button showing `text` that a person can see on `widget`."""
    QApplication.processEvents()
    found = [b for b in widget.findChildren(QPushButton) if b.text() == text]
    shown = [b for b in found if b.isVisibleTo(widget)]
    assert shown, f"no {text!r} button showing"
    return shown[-1]


def _texts(widget: QWidget) -> str:
    return " ".join(
        label.text() for label in widget.findChildren(QLabel) if label.isVisibleTo(widget)
    )


def _documents(app: App) -> DocumentsScreen:
    """Documents → All documents, read."""
    app.menu("Documents", "documents")
    screen = app.window.documents_screen
    app.wait_for(lambda: bool(screen._rows))
    return screen


def _open(app: App, title: str) -> DocumentsScreen:
    """A document opened from the list, as a click on its row does."""
    screen = app.window.documents_screen
    if app.screen is not ScreenId.DOCUMENTS:
        screen = _documents(app)
    screen.table.select_row(next(i for i, r in enumerate(screen._shown) if r.title == title))
    app.wait_for(lambda: screen.title.text() == title)
    return screen


def _tab(app: App, screen: DocumentsScreen, name: str) -> None:
    segment = next(s for s in screen.tabs.segments() if s.text() == name)
    app.qtbot.mouseClick(segment, Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]
    assert screen.tabs.current() == name


def _fresh(app: App) -> str:
    """A document that arrived after the list was read (an import elsewhere)."""
    app.services.documents.save_document(
        Document(
            path=Path("C:/intake/Fresh import.pdf"),
            sha256="fresh-import",
            file_type=FileType.PDF,
            size_bytes=1,
            modified_at=datetime(2026, 10, 1, tzinfo=UTC),
            title="Fresh import.pdf",
        )
    )
    return "Fresh import.pdf"


def _search_screen(app: App) -> SearchScreen:
    """Documents → Search."""
    app.menu("Documents", "search")
    assert app.screen is ScreenId.SEARCH
    return app.window.search_screen


def _search(app: App, text: str, mode: str = "Hybrid") -> SearchScreen:
    screen = app.window.search_screen
    if app.screen is not ScreenId.SEARCH:
        screen = _search_screen(app)
    segment = next(s for s in screen.mode.segments() if s.text() == mode)
    if screen.mode.current() != mode:
        app.qtbot.mouseClick(segment, Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]
    screen.field.setText(text)
    app.qtbot.keyClick(screen.field, Qt.Key.Key_Return)  # type: ignore[attr-defined]
    app.wait_for(lambda: not screen.searching and screen._last is not None)
    app.wait_for(lambda: screen._last is not None and screen._last.query == text)
    return screen


def _open_result(app: App, screen: SearchScreen, title: str) -> None:
    screen.list.setCurrentRow(next(i for i, r in enumerate(screen._results) if r.title == title))
    app.wait_for(lambda: screen.pane.title.text() == title)


def _titles(app: App, screen: SearchScreen) -> list[str]:
    return [r.title for r in screen._results]


def _sources(app: App) -> list[LinkButton]:
    chat = app.window.chat_screen
    return [link for link in chat.findChildren(LinkButton) if link.isVisibleTo(chat)]


# --- Overview -----------------------------------------------------------------------


def test_see_how_many_documents_by_category_on_the_start_page_and_in_documents(app: App) -> None:
    # The chat start page counts the library.
    assert app.screen is ScreenId.CHAT
    intro = app.window.chat_screen.intro
    app.wait_for(lambda: intro.library.text().startswith("16 documents in 7 categories"))

    # Documents → filter by category.
    screen = _documents(app)
    screen.category_filter.set_selected(["Contracts"])
    assert screen._shown and {row.category for row in screen._shown} == {"Contracts"}
    assert screen.count.text() == f"{len(screen._shown)} of 16 documents"


def test_ask_the_chat_how_many_documents_there_are(app: App) -> None:
    app.ask("How many documents do I have?")
    answer = app.answer_text()
    assert answer and MSA.split(" —")[0] in answer  # the library's own rows, named


def test_see_what_needs_review_and_review_all(app: App) -> None:
    app.menu("Documents", "needs_review")
    screen = app.window.documents_screen
    assert app.screen is ScreenId.DOCUMENTS
    app.wait_for(lambda: bool(screen._shown))
    assert [row.title for row in screen._shown] == [LETTER]
    assert screen.status_filter.selected() == ["Needs review"]

    # Review all, from the library overview.
    screen.clear_filters.click()
    app.menu("Documents", "overview")
    overview = app.window.overview_screen
    app.wait_for(lambda: overview.state is ScreenState.READY)
    next(b for b in overview.review.findChildren(LinkButton) if b.text() == "Review all").click()
    app.wait_for(lambda: [row.title for row in screen._shown] == [LETTER])
    assert {row.status for row in screen._shown} == {Status.NEEDS_REVIEW}


def test_the_needs_review_menu_entry_shows_how_many(app: App) -> None:
    bar = app.window.topbar
    bar.open_menu("Documents")  # as resting the pointer on it does
    entry = next(e for e in bar.drops["Documents"].entries if e.entry.command == "needs_review")
    app.wait_for(lambda: entry.badge.isVisibleTo(entry) and entry.badge.text() == "1", 3000)


def test_the_start_page_links_to_what_needs_review(app: App) -> None:
    intro = app.window.chat_screen.intro
    links = [b for b in intro.findChildren(QPushButton) if b.isVisibleTo(intro)]
    review = [b for b in links if "review" in b.text().lower()]
    assert review, [b.text() for b in links]
    review[0].click()
    screen = app.window.documents_screen
    assert app.screen is ScreenId.DOCUMENTS
    app.wait_for(lambda: [row.title for row in screen._shown] == [LETTER])


def test_ask_the_chat_for_the_documents_that_need_review(app: App) -> None:
    app.ask("Show the documents that need review")
    screen = app.window.documents_screen
    assert app.screen is ScreenId.DOCUMENTS
    app.wait_for(lambda: [row.title for row in screen._shown] == [LETTER], 3000)


def test_see_health_warnings_and_how_to_fix(app: App) -> None:
    # The health icon, top right, counts what needs fixing and leads to it.
    health = app.window.topbar.health
    app.wait_for(lambda: health.accessibleName() == "Health: 1 thing to fix")
    health.click()
    settings = app.window.settings_screen
    assert app.screen is ScreenId.SETTINGS and settings.tabs.current() == "Health"
    app.wait_for(lambda: bool(settings.rows))
    ocr = next(row for row in settings.rows if row.check.name == "OCR")
    assert "ollama pull qwen2.5vl:7b" in _texts(ocr)

    # How to fix, on the library overview, leads there too.
    app.menu("Documents", "overview")
    overview = app.window.overview_screen
    app.wait_for(lambda: bool(overview.health_count.text()))
    next(b for b in overview.health.findChildren(LinkButton) if b.text() == "How to fix").click()
    assert app.screen is ScreenId.SETTINGS


def test_see_the_last_import_on_the_library_overview(app: App) -> None:
    app.menu("Documents", "overview")
    overview = app.window.overview_screen
    app.wait_for(lambda: overview.state is ScreenState.READY)
    assert overview.import_when.text() == "14 Sep 2026, 09:30"
    assert overview.import_counts.text() == (
        "10 files · 6 imported · 2 skipped · 1 needs a password · 1 failed"
    )


def test_file_import_shows_the_last_run(app: App) -> None:
    app.menu("File", "import")
    screen = app.window.import_screen
    assert app.screen is ScreenId.IMPORT
    assert screen.state is not ScreenState.EMPTY
    assert "6 imported" in _texts(screen)


def test_the_start_page_says_when_the_last_import_was(app: App) -> None:
    intro = app.window.chat_screen.intro
    app.wait_for(lambda: intro.library.text().startswith("16 documents"))
    assert "14 Sep 2026" in _texts(intro) or "import" in intro.library.text().lower()


def test_see_recent_documents_on_the_library_overview(app: App) -> None:
    app.menu("Documents", "overview")
    recent = app.window.overview_screen.recent
    app.wait_for(lambda: bool(recent._rows))
    dates = [row.modified_at for row in recent._rows]
    assert dates == sorted(dates, reverse=True) and recent._rows[0].title == MSA

    recent.table.clicked.emit(recent.table.model().index(0, 0))  # opens it
    screen = app.window.documents_screen
    assert app.screen is ScreenId.DOCUMENTS
    app.wait_for(lambda: screen.title.text() == MSA)


def test_documents_lists_the_newest_first(app: App) -> None:
    screen = _documents(app)
    dates = [row.modified_at for row in screen._shown]
    assert dates == sorted(dates, reverse=True)


def test_the_search_box_lists_recent_documents(app: App) -> None:
    app.window.topbar.search.click()
    palette = app.window.command_palette
    assert palette.isVisible()
    assert any(MSA in command.label for command in palette._shown)


def test_start_here_with_the_four_starting_cards(make_app: MakeApp, tmp_path: Path) -> None:
    from offline_analyzer.services.document_maker import DocumentMaker
    from offline_analyzer.services.file_delivery import FileDelivery
    from tests.fakes import FakeChatModel

    writer = FakeChatModel()
    app = make_app(
        chat_files=tmp_path / "chat",
        extra=lambda s: {
            "delivery": FileDelivery(
                s.documents,
                s.projects,
                None,
                maker=DocumentMaker(writer, polish=False),  # type: ignore[arg-type]
            )
        },
    )
    home = app.window.chat_screen.intro
    assert [card.accessibleName() for card in home.cards] == [
        "Import files",
        "Organize into folders",
        "Export",
        "Write a document",
    ]
    by_name = {card.accessibleName(): card for card in home.cards}
    chat = app.window.chat_screen

    by_name["Import files"].click()
    app.wait_for(lambda: not chat.answering)
    assert app.card_text().startswith("Import files")
    assert app.card_button("Choose a folder…").isEnabled()

    # Written by the model, not from a template (Ali, 2026-11-05: "i want the old logic
    # COMPLETELY GONE"), at once -- never asked styled or plain first (Ali, 2026-11-06).
    chat.new_chat()
    by_name["Write a document"].click()
    app.wait_for(lambda: not chat.answering)
    assert app.card_text().startswith("Writing a")
    assert not app.answer_text().startswith("Should I style it")

    chat.new_chat()
    by_name["Export"].click()
    app.wait_for(lambda: not chat.answering)
    assert app.card_text().startswith("Export all documents")


def test_refresh_reads_the_library_again(app: App) -> None:
    screen = _documents(app)
    title = _fresh(app)
    assert title not in [row.title for row in screen._rows]
    screen.refresh_button.click()
    app.wait_for(lambda: title in [row.title for row in screen._rows])
    assert screen.count.text() == "17 of 17 documents"


def test_f5_refreshes_documents(app: App) -> None:
    screen = _documents(app)
    title = _fresh(app)
    app.activate()
    screen.table.setFocus()
    app.qtbot.keyClick(screen.table, Qt.Key.Key_F5)  # type: ignore[attr-defined]
    app.wait_for(lambda: title in [row.title for row in screen._rows], 3000)


# --- Documents ----------------------------------------------------------------------


def test_filter_documents_by_type_status_date_and_category_then_clear(app: App) -> None:
    screen = _documents(app)
    everything = len(screen._shown)
    screen.type_filter.set_selected(["Word"])
    assert screen._shown and {row.kind for row in screen._shown} == {"Word"}
    screen.type_filter.set_selected([])
    screen.status_filter.set_selected(["Needs review"])
    assert [row.title for row in screen._shown] == [LETTER]
    screen.status_filter.set_selected([])
    screen.category_filter.set_selected(["Policy"])
    assert {row.category for row in screen._shown} == {"Policy"}
    screen.date_filter.set_selected(["Last 3 years"])
    assert screen.clear_filters.isEnabled()

    screen.clear_filters.click()
    assert len(screen._shown) == everything
    assert not screen.clear_filters.isEnabled()


def _tick(app: App, screen: DocumentsScreen, row: int) -> None:
    """A click in the row's checkbox cell."""
    table = screen.table
    cell = table.visualRect(table.model().index(row, 0)).center()
    app.qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=cell)  # type: ignore[attr-defined]


def test_select_documents_select_all_with_ctrl_a_and_deselect(app: App) -> None:
    screen = _documents(app)
    selection = app.window.selection
    _tick(app, screen, 0)
    _tick(app, screen, 1)
    assert selection.ids() == [screen._shown[0].id, screen._shown[1].id]
    assert screen.selection_bar.isVisibleTo(screen)
    _tick(app, screen, 1)  # deselected
    assert selection.ids() == [screen._shown[0].id]

    app.activate()
    screen.table.setFocus()
    app.qtbot.keyClick(screen.table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)  # type: ignore[attr-defined]
    assert len(selection) == len(screen._shown) == 16
    assert screen.select_all_button.text() == "Deselect all"
    app.qtbot.keyClick(screen.table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)  # type: ignore[attr-defined]
    assert len(selection) == 0


def test_select_documents_for_export_and_export_them(app: App) -> None:
    screen = _documents(app)
    picked = [screen._shown[0], screen._shown[1]]
    _tick(app, screen, 0)
    _tick(app, screen, 1)

    _button(screen.selection_bar, "Export selected").click()
    export = app.window.export_screen
    assert app.screen is ScreenId.EXPORT
    assert export.scope.current() == "Selected documents"
    assert export.scope_note.text() == "Only the 2 documents you selected"
    app.wait_for(lambda: export.export_button.text() == "Export 2 documents as CSV")
    _button(export, "Change…").click()  # where it goes: the folder picker answers
    export.export_button.click()
    app.wait_for(lambda: bool(export.last_files))

    [written] = export.last_files
    assert written.is_relative_to(app.folder) and written.suffix == ".csv"
    text = written.read_text(encoding="utf-8-sig")
    assert all(row.title in text for row in picked)
    assert len(app.window.selection) == 0  # written: the selection is cleared

    # File → Export… offers the selection too.
    app.window.selection.add(picked[0].id, picked[0].title)
    app.menu("File", "export")
    export.scope.set_current("Selected documents")
    app.wait_for(lambda: export.export_button.text() == "Export 1 document as CSV")


def test_export_the_selected_documents_by_asking_the_chat(app: App) -> None:
    screen = _documents(app)
    _tick(app, screen, 0)
    _tick(app, screen, 1)
    app.ask("Export the selected documents")
    assert "all documents" not in app.card_text()
    app.press("Export…")
    said = app.wait_card("Saved")
    assert "(2 documents)" in said


def test_open_a_document_and_read_its_summary_text_and_entities(app: App) -> None:
    screen = _open(app, MSA)
    assert screen.tabs.current() == "Summary"
    summary = _texts(screen.summary_tab)
    assert "A redlined services agreement" in summary
    assert "Liability capped at twelve months of fees" in summary

    _tab(app, screen, "Text")
    app.wait_for(lambda: screen.text_tab.page_label.text().startswith("Page "))

    _open(app, LEASE)
    _tab(app, screen, "Entities")
    people = screen.people_tab
    names = [people._people[i].entity.canonical_name for i in range(len(people._people))]
    assert "Al-Mutawa Trading Company" in names


def test_open_a_document_by_asking_the_chat(app: App) -> None:
    app.ask("Open the board minutes")
    screen = app.window.documents_screen
    assert app.screen is ScreenId.DOCUMENTS
    app.wait_for(lambda: screen.title.text().startswith("Board Minutes"))
    assert "Opened Board Minutes" in app.answer_text() or app.window.chat_screen._history


def test_turn_the_pages_of_a_document(app: App) -> None:
    screen = _open(app, MSA)
    _tab(app, screen, "Text")
    tab = screen.text_tab
    app.wait_for(lambda: tab.page_label.text() == "Page 1 of 61")
    assert not tab.previous.isEnabled()
    tab.next.click()
    app.wait_for(lambda: tab.page_label.text() == "Page 2 of 61")
    tab.previous.click()
    app.wait_for(lambda: tab.page_label.text() == "Page 1 of 61")


def test_open_the_file_and_show_it_in_its_folder(app: App) -> None:
    screen = _open(app, MSA)
    path = app.services.documents.get("demo-msa").path  # type: ignore[union-attr]
    screen.open_button.click()
    assert app.opened == [path]
    screen.folder_action.trigger()  # More → Show in folder
    assert app.shown == [path]

    # A right-click on a row offers both too.
    row = next(r for r in screen._shown if r.title == MINUTES)
    menu = screen.row_menu(row)
    actions = {action.text(): action for action in menu.actions()}
    actions["Open"].trigger()
    actions["Show in folder"].trigger()
    minutes = app.services.documents.get(row.id).path  # type: ignore[union-attr]
    assert app.opened[-1] == minutes and app.shown[-1] == minutes
    menu.deleteLater()


def test_ask_about_this_document(app: App) -> None:
    screen = _open(app, MSA)
    screen.ask_button.click()
    chat = app.window.chat_screen
    assert app.screen is ScreenId.CHAT
    [scope] = chat.scope.selected()
    assert scope.startswith("Only") and "Master Services Agreement" in scope

    app.ask("What does it say about liability?")
    sources = _sources(app)
    assert sources and all("Master Services Agreement" in s.text() for s in sources)


def test_change_the_category_of_a_document(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    screen = _open(app, MINUTES)
    asked: list[str | None] = []

    def choose(title: str, current: str | None, options: list[str]) -> str:
        asked.append(current)
        return "Policy"

    monkeypatch.setattr(screen, "choose_category", choose)
    screen.category_action.trigger()  # More → Change category…
    assert asked == ["Minutes"]
    assert "is in Policy now" in app.wait_toast("is in Policy now")
    app.wait_for(lambda: next(r for r in screen._rows if r.title == MINUTES).category == "Policy")

    # And a right-click offers it too.
    monkeypatch.setattr(screen, "choose_category", lambda *_: "Minutes")
    menu = screen.row_menu(next(r for r in screen._rows if r.title == MINUTES))
    next(a for a in menu.actions() if a.text() == "Change category…").trigger()
    app.wait_for(lambda: next(r for r in screen._rows if r.title == MINUTES).category == "Minutes")
    menu.deleteLater()


def test_summarize_a_document_again(make_app: MakeApp) -> None:
    def again_for(services):  # type: ignore[no-untyped-def]
        def again(document_id: str, check) -> None:  # type: ignore[no-untyped-def]
            check()
            old = services.documents.get_summary(document_id)
            services.documents.save_summary(
                old.model_copy(update={"short": "Written again: a shorter summary."})
            )

        return {"summarize_again": again}

    app = make_app(extra=again_for)
    screen = _open(app, MSA)
    assert screen.summarize_action.isEnabled()
    screen.summarize_action.trigger()  # More → Summarize again (asks first)
    app.wait_for(lambda: "Written again: a shorter summary." in _texts(screen.summary_tab))


def test_summarize_again_says_it_needs_the_summary_model(app: App) -> None:
    screen = _open(app, MSA)
    assert not screen.summarize_action.isEnabled()
    assert screen.summarize_action.toolTip() == "Needs the summary model: see Settings & health"


def test_remove_a_document_from_the_library_with_undo(app: App) -> None:
    screen = _open(app, MINUTES)
    screen.remove_action.trigger()  # More → Remove from library (asks first)
    said = app.wait_toast("Removed")
    assert "The file is not touched" in said
    assert MINUTES not in [row.title for row in screen._shown]

    app.toast_button("Undo").click()
    assert MINUTES in [row.title for row in screen._shown]

    # Removed again, and the window closed before Undo ran out: gone for good.
    row = next(r for r in screen._shown if r.title == MINUTES)
    menu = screen.row_menu(row)
    next(a for a in menu.actions() if a.text() == "Remove from library").trigger()
    menu.deleteLater()
    assert MINUTES not in [r.title for r in screen._shown]
    services = app.services
    app.window.close()
    assert services.documents.get(row.id) is None


def test_open_a_person_or_place_in_people_and_places(app: App) -> None:
    screen = _open(app, LEASE)
    _tab(app, screen, "Entities")
    people = screen.people_tab
    names = [people._people[i].entity.canonical_name for i in range(len(people._people))]
    people.table.select_row(names.index("Al-Mutawa Trading Company"))
    people.open_button.click()

    entities = app.window.entities_screen
    assert app.screen is ScreenId.ENTITIES
    app.wait_for(lambda: entities.table.selected_row() is not None)
    row = entities.table.selected_row() or 0
    assert entities._rows[row].name == "Al-Mutawa Trading Company"


def test_review_the_text_of_a_scan_word_by_word(app: App) -> None:
    screen = _open(app, LETTER)
    banner = screen.summary_tab.findChild(InlineBanner)
    assert banner is not None and "Check this one" in _texts(screen.summary_tab)
    _button(banner, "Review the text").click()
    tab, bar = screen.text_tab, screen.text_tab.review_bar
    app.wait_for(lambda: tab.panel.isVisibleTo(screen))
    assert bar.progress.text() == "Word 1 of 2" and tab.panel.field.text() == FIRST

    bar.next.click()  # next word
    assert (tab.panel.field.text(), bar.progress.text()) == (SECOND, "Word 2 of 2")
    bar.previous.click()  # previous word
    assert tab.panel.field.text() == FIRST

    tab.panel.keep.click()  # it's correct
    tab.panel.confirm.click()  # keep word
    app.wait_for(lambda: bar.progress.text() == "Word 1 of 1")
    assert tab.panel.field.text() == SECOND

    tab.panel.field.setText("يجوز")  # change word
    tab.panel.change.click()
    app.wait_for(lambda: bar.progress.text() == "All words checked")
    assert "يجوز" in tab.page.page_text()

    bar.done.click()
    app.wait_for(lambda: not bar.isVisibleTo(screen))
    assert next(r for r in screen._shown if r.title == LETTER).status is Status.ANALYZED


def test_click_any_word_to_change_it_save_the_changes_or_undo_them(app: App) -> None:
    found = _search(app, "indemnity", "Words")  # to its page 28, by way of Search
    _open_result(app, found, MSA)
    found.pane.open_button.click()
    screen = app.window.documents_screen
    tab = screen.text_tab
    app.wait_for(lambda: tab.page_label.text() == "Page 28 of 61")

    def change(word: str, to: str) -> None:
        start = tab.page.page_text().index(word)
        tab.page.word_picked.emit(start, start + len(word), word, False)  # a click on it
        assert tab.panel.title.text() == "Change this word"
        tab.panel.field.setText(to)
        tab.panel.change.click()
        app.wait_for(lambda: to in tab.page.page_text())

    change("Supplier", "Provider")
    bar = tab.save_bar
    assert bar.status.text() == "Unsaved changes on page 28."
    bar.save.click()
    bar.confirm.click()  # "Save the changes on page 28?"
    app.wait_for(lambda: not bar.isVisibleTo(screen))
    page = app.services.documents.get_page("demo-msa", 28)
    assert page is not None and not page.unsaved and "Provider" in page.text
    assert app.services.search.search("Provider", mode=SearchMode.KEYWORD)

    change("Client", "Customer")
    bar.undo.click()  # undo changes
    app.wait_for(lambda: "Customer" not in tab.page.page_text())
    assert "Provider" in tab.page.page_text()  # the saved change stays


# --- Search -------------------------------------------------------------------------


def test_search_by_words_by_meaning_or_both(app: App) -> None:
    screen = _search(app, "indemnity", "Words")
    assert MSA in _titles(app, screen)
    words = set(_titles(app, screen))

    _search(app, "indemnity", "Meaning")
    assert LEASE in _titles(app, screen)  # found by meaning, not by the word

    _search(app, "indemnity", "Hybrid")
    assert words <= set(_titles(app, screen))


def test_search_by_asking_the_chat(app: App) -> None:
    app.ask("Search for indemnity")
    screen = app.window.search_screen
    assert app.screen is ScreenId.SEARCH
    app.wait_for(lambda: not screen.searching and bool(screen._results))
    assert screen.field.text() == "indemnity"
    assert MSA in _titles(app, screen)


def test_filter_the_search_by_type_status_date_category_and_language(app: App) -> None:
    screen = _search_screen(app)
    app.wait_for(lambda: bool(screen.category_filter._options))  # read from the library
    _search(app, "indemnity", "Meaning")
    screen.language_filter.set_selected(["Arabic"])
    app.wait_for(lambda: not screen.searching)
    assert screen._results and {r.language for r in screen._results} == {"ar"}
    screen.language_filter.set_selected([])
    screen.type_filter.set_selected(["PDF"])
    screen.category_filter.set_selected(["Contracts"])
    screen.status_filter.set_selected(["Analyzed"])
    screen.date_filter.set_selected(["Last 3 years"])
    app.wait_for(lambda: not screen.searching)
    assert screen.filters().categories == ["Contracts"]
    assert {r.title for r in screen._results} <= {MSA, LEASE}

    screen.clear_filters.click()
    app.wait_for(lambda: not screen.searching)
    assert not screen.clear_filters.isEnabled() and screen.filters().categories == []


def test_match_case_and_whole_word(app: App) -> None:
    screen = _search_screen(app)
    screen.match_case.click()  # Aa
    _search(app, "Vend", "Words")
    _open_result(app, screen, MINUTES)
    text = screen.pane.reader.page_text()
    assert [text[a:b] for a, b in screen.pane.reader._hits] == ["Vend"]
    assert screen.count.text().endswith("· match case")

    screen.match_case.click()
    screen.whole_word.click()  # ab
    _search(app, "vend", "Words")
    assert screen.state is ScreenState.EMPTY  # "vend" is not a whole word anywhere
    _search(app, "vendor", "Words")
    assert MINUTES in _titles(app, screen)


def test_previous_and_next_hit_then_open_in_documents(app: App) -> None:
    screen = _search(app, "indemnity", "Words")
    _open_result(app, screen, MSA)
    pane = screen.pane
    assert pane.hit_label.text() == "Hit 1 of 2 on this page"
    pane.next.click()
    assert pane.hit_label.text() == "Hit 2 of 2 on this page"
    pane.previous.click()
    assert pane.hit_label.text() == "Hit 1 of 2 on this page"

    pane.open_button.click()
    documents = app.window.documents_screen
    assert app.screen is ScreenId.DOCUMENTS
    app.wait_for(lambda: documents.text_tab.page_label.text() == "Page 28 of 61")
    assert documents.title.text() == MSA and documents.tabs.current() == "Text"


def test_open_in_documents_turns_to_the_hit_in_a_document_already_open(app: App) -> None:
    documents = _open(app, MSA)  # open on its first page
    app.wait_for(lambda: documents.text_tab.page_label.text() == "Page 1 of 61")
    screen = _search(app, "indemnity", "Words")
    _open_result(app, screen, MSA)
    screen.pane.open_button.click()
    assert app.screen is ScreenId.DOCUMENTS
    app.wait_for(lambda: documents.text_tab.page_label.text() == "Page 28 of 61", 3000)


def test_save_this_search_and_reuse_it_from_saved_searches(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    screen = _search(app, "indemnity", "Words")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Indemnity review", True))
    screen._save.click()  # Save this search
    assert "Saved “Indemnity review”" in app.wait_toast("Saved")

    _search(app, "liability", "Hybrid")
    app.menu("Documents", "saved_searches")
    menu = screen.saved_menu
    [kept] = [a for a in menu.actions() if a.text().startswith("Indemnity review")]
    kept.trigger()
    menu.close()
    app.wait_for(lambda: screen._last is not None and screen._last.query == "indemnity")
    assert screen.mode.current() == "Words" and screen.field.text() == "indemnity"
    app.wait_for(lambda: not screen.searching)
    assert MSA in _titles(app, screen)


def test_export_the_search_results(app: App) -> None:
    screen = _search(app, "indemnity", "Words")
    found = list(dict.fromkeys(r.document_id for r in screen._results))
    screen._export.click()  # Export results
    export = app.window.export_screen
    assert app.screen is ScreenId.EXPORT and export.scope.current() == "Search results"
    assert "found for “indemnity”" in export.scope_note.text()
    app.wait_for(lambda: export._count == len(found))
    _button(export, "Change…").click()
    export.export_button.click()
    app.wait_for(lambda: bool(export.last_files))
    [written] = export.last_files
    assert written.is_relative_to(app.folder)
    with written.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == len(found)  # exactly the documents found
    assert any(MSA in " ".join(row.values()) for row in rows)


def test_export_the_search_results_by_asking_the_chat(app: App) -> None:
    screen = _search(app, "indemnity", "Words")
    found = len(set(r.document_id for r in screen._results))
    app.ask("Export the search results")
    assert "all documents" not in app.card_text()
    app.press("Export…")
    assert f"({found} documents)" in app.wait_card("Saved")


def test_search_by_meaning_instead_and_try_again(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    screen = _search(app, "zzqx", "Words")
    assert screen.state is ScreenState.EMPTY
    _button(screen, "Search by meaning instead").click()
    assert screen.mode.current() == "Meaning"
    app.wait_for(lambda: not screen.searching and screen.state is not ScreenState.LOADING)

    service = app.services.search
    real = service.search
    failures = [RuntimeError("the index was busy")]

    def once(query: str, **kwargs: object) -> object:
        if failures:
            raise failures.pop()
        return real(query, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(service, "search", once)
    screen.field.setText("indemnity")
    screen.search_now()
    app.wait_for(lambda: screen.state is ScreenState.ERROR)
    _button(screen, "Try again").click()
    app.wait_for(lambda: screen.state is ScreenState.READY and bool(screen._results))
    assert MSA in _titles(app, screen)
