"""Use cases of asking: what used to be the Ask screen, now the chat and start page.

Questions go to the demo's chat model (DemoChatModel), which answers with the first
line of the best passage it was given and cites it; everything around it --
retrieval, citations, saved chats, ratings, attached files -- is the real app.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QWidget

from offline_analyzer.core.models import DocumentStatus
from offline_analyzer.interfaces.gui.screens.chat import SELECTED, ChatScreen, _Turn
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.widgets import Button, IconButton, InlineBanner, LinkButton
from tests.e2e.conftest import App, MakeApp

pytestmark = pytest.mark.e2e

QUESTION = "What does the indemnity clause say?"
#: Answered from the services agreement, page 28.
ON_MSA = "What is the indemnity in the services agreement?"
MSA = "Master Services Agreement — Redline v4.pdf"


def _chat(app: App) -> ChatScreen:
    return app.window.chat_screen


def _sources(app: App) -> list[LinkButton]:
    chat = _chat(app)
    # Not the start page's own link (what needs review).
    return [
        link
        for link in chat.findChildren(LinkButton)
        if link.isVisibleTo(chat) and not chat.intro.isAncestorOf(link)
    ]


def _saved(app: App) -> list[str]:
    """The chats in the list, newest first, as it names them."""
    return [session.label for session in _chat(app)._sessions]


def _signals(app: App) -> list[object]:
    chats = app.services.chats
    return chats._database.connection.execute("SELECT * FROM chat_signals").fetchall()  # type: ignore[union-attr]


def _button(widget: QWidget, text: str) -> QPushButton:
    QApplication.processEvents()
    shown = [b for b in widget.findChildren(QPushButton) if b.text() == text]
    shown = [b for b in shown if b.isVisibleTo(widget)]
    assert shown, f"no {text!r} button showing"
    return shown[-1]


# --- Ask ----------------------------------------------------------------------------


def test_ask_a_question_and_get_an_answer_that_cites_its_page(app: App) -> None:
    assert app.screen is ScreenId.CHAT  # the start page
    app.ask(QUESTION)
    answer = app.answer_text()
    assert "says:" in answer and "[1]" in answer
    [first, *_] = _sources(app)
    assert first.text().startswith("[1] ") and ", page" in first.text()
    assert not _chat(app).intro.isVisible()


def test_stop_an_answer_and_ask_again_after_an_error(
    make_app: MakeApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app(pace=4.0)  # 0.2 s a word: time to press Stop
    chat = _chat(app)
    chat.field.setText(QUESTION)
    app.qtbot.keyClick(chat.field, Qt.Key.Key_Return)  # type: ignore[attr-defined]
    assert chat.stop_button.isVisible() and not chat.ask_button.isVisible()
    app.wait_for(lambda: bool(chat._answer and chat._answer.text.text()))
    chat.stop_button.click()
    app.wait_for(lambda: not chat.answering)
    notes = [label.text() for label in chat._answer.findChildren(type(chat.intro.library))]  # type: ignore[union-attr]
    assert any(text.startswith("Stopped.") for text in notes)
    assert chat.ask_button.isVisible()

    service = app.services.chat
    real = service.ask  # type: ignore[union-attr]
    failures = [ConnectionError("Could not connect to Ollama at http://127.0.0.1:11434")]

    def once(*args: object, **kwargs: object) -> object:
        if failures:
            raise failures.pop()
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(service, "ask", once)
    chat.new_chat()
    app.ask("Who signed the agreement?")
    [banner] = [b for b in chat.findChildren(InlineBanner) if b.isVisibleTo(chat)]
    _button(banner, "Ask again").click()
    app.wait_for(lambda: not chat.answering and chat._answer is not None)
    app.wait_for(lambda: bool(chat._answer and chat._answer.text.text()))


def test_new_chat_and_open_a_saved_one_from_recent_chats(app: App) -> None:
    chat = _chat(app)
    app.ask(QUESTION)
    answer = app.answer_text()
    sources = [link.text() for link in _sources(app)]

    app.menu("Chat", "new_chat")  # Chat → New chat
    assert app.screen is ScreenId.CHAT
    assert chat._history == [] and _sources(app) == [] and chat.intro.isVisible()

    app.menu("Chat", "chats")  # Chat → Recent chats
    assert chat._saved.isVisible() and chat.chats.isVisible()
    assert _saved(app) == [QUESTION]
    chat.chats.setCurrentRow(0)  # a click on it
    QApplication.processEvents()
    assert answer in [turn.text.text() for turn in chat.findChildren(_Turn)]
    assert [link.text() for link in _sources(app)] == sources


def test_rename_a_chat_and_delete_it_with_undo(app: App) -> None:
    chat = _chat(app)
    assert not chat.rename_button.isEnabled()  # nothing asked yet
    app.ask(QUESTION)
    chat.rename_button.click()
    chat.rename_field.setText("Indemnity")
    app.qtbot.keyClick(chat.rename_field, Qt.Key.Key_Return)  # type: ignore[attr-defined]
    assert _saved(app) == ["Indemnity"]

    [row] = chat._rows
    [delete] = row.findChildren(IconButton)
    delete.click()  # asks first: answered yes
    assert _saved(app) == [] and chat._session_id is None
    app.wait_toast("Chat deleted.")
    app.toast_button("Undo").click()
    assert _saved(app) == ["Indemnity"]


def _pick_from_next_menu(choice: str, offered: list[str]) -> None:
    """Whatever menu pops up next (within two seconds): note what it offers, and pick
    `choice` with the arrow and Enter keys, as a person would."""
    tries = [100]

    def pick() -> None:
        menu = QApplication.activePopupWidget()
        if not isinstance(menu, QMenu):
            tries[0] -= 1
            if tries[0] > 0:
                QTimer.singleShot(20, pick)
            return
        offered.extend(action.text() for action in menu.actions())
        wanted = next((a for a in menu.actions() if a.text() == choice), None)
        if wanted is None:
            menu.close()
            return
        menu.setActiveAction(wanted)
        QTest.keyClick(menu, Qt.Key.Key_Return)

    QTimer.singleShot(0, pick)


def test_rename_or_delete_a_chat_from_a_right_click(app: App) -> None:
    chat = _chat(app)
    app.ask(QUESTION)
    chat.new_chat()
    chats = chat.chats
    spot = chats.visualItemRect(chats.item(0)).center()

    def right_click(choice: str) -> None:
        """A right-click on the first saved chat, and `choice` picked from its menu."""
        offered: list[str] = []
        _pick_from_next_menu(choice, offered)
        chats.customContextMenuRequested.emit(spot)  # what a right-click there sends
        app.qtbot.wait(100)  # type: ignore[attr-defined]
        assert choice in offered, f"a right-click offered {offered}"

    right_click("Rename")
    assert chat.rename_field.isVisible()
    chat.rename_field.setText("Indemnity")
    app.qtbot.keyClick(chat.rename_field, Qt.Key.Key_Return)  # type: ignore[attr-defined]
    assert _saved(app) == ["Indemnity"]

    right_click("Delete")  # asks first: answered yes
    assert _saved(app) == []


def test_scope_all_documents_a_category_or_one_document(app: App) -> None:
    chat = _chat(app)
    assert chat.scope.selected() == []  # all documents
    app.ask(ON_MSA)
    assert any("Master Services Agreement" in s.text() for s in _sources(app))

    chat.new_chat()
    chat.scope.set_selected(["Finance"])  # one category
    app.ask("What does the insurance renewal say?")
    titles = {d.title for d in app.services.documents.list_all() if d.category == "Finance"}
    assert _sources(app) and all(
        any(title[:20] in s.text() for title in titles) for s in _sources(app)
    )

    # The documents ticked in Documents.
    chat.new_chat()
    app.window.selection.add("demo-msa", MSA)
    chat.scope.set_selected([SELECTED])
    app.ask("What is the liability cap?")
    assert _sources(app) and all("Master Services Agreement" in s.text() for s in _sources(app))


def test_open_a_cited_page(app: App) -> None:
    app.ask(ON_MSA)
    source = next(s for s in _sources(app) if "Master Services Agreement" in s.text())
    assert "page 28" in source.text()
    source.click()
    documents = app.window.documents_screen
    assert app.screen is ScreenId.DOCUMENTS
    app.wait_for(lambda: documents.text_tab.page_label.text() == "Page 28 of 61")
    assert documents.title.text() == MSA


def test_thumbs_up_or_down_on_an_answer(app: App) -> None:
    app.ask(QUESTION)
    answer = _chat(app)._answer
    assert answer is not None
    answer.thumbs_down.click()
    assert [row["rating"] for row in _signals(app)] == [-1]  # type: ignore[index]
    answer.thumbs_up.click()
    assert [row["rating"] for row in _signals(app)] == [1]  # type: ignore[index]
    assert answer.thumbs_up.isChecked() and not answer.thumbs_down.isChecked()
    answer.thumbs_up.click()  # taken back
    assert [row["rating"] for row in _signals(app)] == [None]  # type: ignore[index]


def _chip_menu(chat: ChatScreen, name: str) -> dict[str, object]:
    """The menu behind a file's chip in a message: Open, Add to my library, Remove."""
    QApplication.processEvents()
    chip = next(
        b
        for turn in chat.findChildren(_Turn)
        for b in turn.findChildren(Button)
        if b.text() == name and b.isVisibleTo(chat)
    )
    menu = chip.findChild(QMenu)
    assert menu is not None
    return {action.text(): action for action in menu.actions() if action.text()}


def test_attach_files_to_a_message_open_add_to_my_library_and_remove(
    app: App, tmp_path: Path
) -> None:
    notes = tmp_path / "trip notes.txt"
    notes.write_text("The trip to Byblos is on 12 May and costs 80 USD.", encoding="utf-8")
    chat = _chat(app)
    app.files = [notes]
    chat.upload_button.click()  # the paperclip
    app.wait_for(lambda: bool(chat._attachments) and chat.attached_bar.isVisible())
    assert app.wait_toast("Attached to this chat: trip notes.txt")

    app.ask("When is the trip?")
    attached = [s for s in _sources(app) if "(attached)" in s.text()]
    assert attached and "12 May" in app.answer_text()
    assert not chat.attached_bar.isVisible()  # it went with the message

    actions = _chip_menu(chat, "trip notes.txt")
    actions["Open the file"].trigger()  # type: ignore[attr-defined]
    assert app.opened == [notes]
    actions["Add to my library too"].trigger()  # type: ignore[attr-defined]
    assert app.wait_toast("Adding trip notes.txt to your library")
    actions["Remove from this chat"].trigger()  # type: ignore[attr-defined]
    app.wait_for(lambda: chat._attachments == [])
    assert notes.exists()  # the file itself is not touched


def _one_still_being_read(services):  # type: ignore[no-untyped-def]
    document = services.documents.get("demo-msa")
    services.documents.upsert(document.model_copy(update={"status": DocumentStatus.CHUNKED}))
    return {}


def test_see_the_import_that_is_still_running(make_app: MakeApp) -> None:
    app = make_app(pace=0.2, extra=_one_still_being_read)
    app.ask("Import files")
    app.press("Choose a folder…")
    top = app.window.topbar
    app.wait_for(lambda: top.tasks_count.text() == "1")  # the Tasks icon, top right
    top.tasks.click()
    assert app.window.popover.isVisible()
    assert any(
        task.kind == "import" and task.title.startswith("Importing")
        for task in app.window.activity.tasks()
    )
    app.window.popover.hide()

    # The chat says some documents are not ready yet, with a way to the import.
    chat = _chat(app)
    [banner] = [b for b in chat.findChildren(InlineBanner) if b.isVisibleTo(chat)]
    assert "1 document not ready to ask about yet" in banner.accessibleName()
    _button(banner, "See the import").click()
    assert app.screen is ScreenId.IMPORT and app.window.import_screen.running
    app.window.cancel_import()
    app.wait_for(lambda: not app.window.import_screen.running, 20000)
