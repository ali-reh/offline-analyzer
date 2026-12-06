"""The Ask screen (task 8), on the demo library with its scripted model."""

from __future__ import annotations

import json
import os
from dataclasses import replace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import QApplication, QLabel

from offline_analyzer.core.models import DocumentStatus
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.chat import SELECTED, ChatScreen, _SessionRow, _Turn
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import (
    Button,
    IconButton,
    InlineBanner,
    Label,
    LinkButton,
    Toast,
)


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


def _window(qtbot, services: AppServices) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(services)
    qtbot.addWidget(shell)
    shell.resize(1440, 900)
    shell.show()
    qtbot.waitExposed(shell)
    return shell


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    return _window(qtbot, demo_services(seconds_per_stage=0.01))


def _ask_screen(window: MainWindow, qtbot) -> ChatScreen:  # type: ignore[no-untyped-def]
    window.go(ScreenId.CHAT)
    screen = window.chat_screen
    qtbot.waitUntil(lambda: screen.state is not ScreenState.LOADING, timeout=5000)
    return screen


def _ask(screen: ChatScreen, qtbot, question: str) -> None:  # type: ignore[no-untyped-def]
    screen.field.setText(question)
    qtbot.keyClick(screen.field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: not screen.answering, timeout=10000)
    qtbot.wait(50)  # the last queued words land


def _sources(screen: ChatScreen) -> list[LinkButton]:
    # Not the start page's own link (what needs review).
    return [
        link
        for link in screen.findChildren(LinkButton)
        if link.isVisibleTo(screen) and not screen.intro.isAncestorOf(link)
    ]


def _saved(screen: ChatScreen) -> list[str]:
    """The chats in the list, as the sidebar names them, newest first."""
    return [session.label for session in screen._sessions]


def _rows(screen: ChatScreen) -> list[_SessionRow]:
    return screen._rows


QUESTION = "What does the indemnity clause say?"


def test_an_answer_streams_in_and_cites_pages_that_open(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _ask_screen(window, qtbot)
    threads: list[object] = []
    original = screen._on_piece

    def on_piece(answer_id: int, piece: str) -> None:
        threads.append(QThread.currentThread())
        original(answer_id, piece)

    screen._on_piece = on_piece  # type: ignore[method-assign]
    screen._relay.piece.disconnect()
    screen._relay.piece.connect(on_piece, Qt.ConnectionType.QueuedConnection)

    _ask(screen, qtbot, "What does the indemnity clause say?")

    assert len(threads) > 1, "the answer arrives word by word"
    assert set(threads) == {QApplication.instance().thread()}  # widgets touched on one thread
    answer = screen._answer
    assert answer is not None and "[1]" in answer.text.text()
    [source, *_] = _sources(screen)
    assert source.text().startswith("[1] ")

    source.click()
    assert window.current_screen().screen_id is ScreenId.DOCUMENTS


def test_the_newest_answer_stays_in_view_with_no_toast_over_the_field(
    window: MainWindow, qtbot
) -> None:  # type: ignore[no-untyped-def]
    window.resize(1180, 700)  # small enough that three exchanges overflow
    screen = _ask_screen(window, qtbot)
    for question in ("What does the indemnity clause say?", "Who signed it?", "And when?"):
        _ask(screen, qtbot, question)
    qtbot.wait(100)

    bar = screen.conversation.verticalScrollBar()
    assert bar.maximum() > 0 and bar.value() == bar.maximum()
    assert window.activity.tasks() == []  # answers are not tracked, so nothing toasts


def test_a_follow_up_carries_the_conversation(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _ask_screen(window, qtbot)

    _ask(screen, qtbot, "What does the indemnity clause say?")
    _ask(screen, qtbot, "Who signed it?")

    assert [m["role"] for m in screen._history] == ["user", "assistant", "user", "assistant"]
    assert screen._history[2]["content"] == "Who signed it?"


def test_stop_ends_the_answer_and_it_is_not_remembered(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, demo_services(seconds_per_stage=4.0))  # 0.2 s a word
    screen = _ask_screen(window, qtbot)
    screen.field.setText("What does the indemnity clause say?")
    screen.ask()
    assert screen.stop_button.isVisible() and not screen.ask_button.isVisible()
    qtbot.waitUntil(lambda: bool(screen._answer and screen._answer.text.text()), timeout=5000)

    screen.stop_button.click()
    qtbot.waitUntil(lambda: not screen.answering, timeout=5000)

    assert screen._history == []
    assert screen.ask_button.isVisible() and not screen.stop_button.isVisible()
    notes = [label.text() for label in screen._answer.findChildren(Label)]  # type: ignore[union-attr]
    assert any(text.startswith("Stopped.") for text in notes)


def test_new_chat_forgets_the_conversation(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, "What does the indemnity clause say?")

    screen.new_chat_button.click()
    qtbot.wait(50)

    assert screen._history == []
    assert _sources(screen) == []
    assert screen.intro.isVisible()


def test_scope_narrows_to_the_selection_or_a_category(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _ask_screen(window, qtbot)
    assert screen._filters().is_empty  # type: ignore[union-attr]  # all documents

    screen.scope.set_selected([SELECTED])
    assert screen._filters() is None  # nothing is ticked: says so, asks nothing
    first = window.services.documents.list_all()[0]
    window.selection.add(first.id, first.title or "")
    assert screen._filters().document_ids == [first.id]  # type: ignore[union-attr]

    category = next(d.category for d in window.services.documents.list_all() if d.category)
    screen.scope.set_selected([category])
    assert screen._filters().categories == [category]  # type: ignore[union-attr]


def test_documents_not_indexed_yet_are_warned_about(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    services = demo_services(seconds_per_stage=0.01)
    document = services.documents.list_all()[0]
    services.documents.upsert(document.model_copy(update={"status": DocumentStatus.CHUNKED}))
    window = _window(qtbot, services)

    screen = _ask_screen(window, qtbot)

    [banner] = [b for b in screen.findChildren(InlineBanner) if b.isVisibleTo(screen)]
    assert "not ready to ask about yet" in banner.accessibleName()


def test_without_a_model_ask_points_to_settings(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, replace(demo_services(seconds_per_stage=0.01), chat=None))

    screen = _ask_screen(window, qtbot)

    assert screen.state is ScreenState.EMPTY
    action = next(
        b
        for b in screen.findChildren(type(screen.ask_button))
        if b.isVisibleTo(screen) and b.text() == "Open Settings & health"
    )
    action.click()
    assert window.current_screen().screen_id is ScreenId.SETTINGS


# --- saved chats (task 13) -------------------------------------------------------


def test_a_question_and_its_answer_are_saved_under_the_question(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    """The chat has to be in the list before the answer lands: a question whose answer
    fails was still asked."""
    screen = _ask_screen(window, qtbot)
    assert _saved(screen) == []

    _ask(screen, qtbot, QUESTION)

    assert _saved(screen) == [QUESTION]
    stored = window.services.chats.load(screen._session_id)
    assert [(t.role, bool(t.citations)) for t in stored.messages] == [
        ("user", False),
        ("assistant", True),
    ]


def test_two_questions_stay_in_one_chat(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """A follow-up is the same conversation, not a second row in the list."""
    screen = _ask_screen(window, qtbot)

    _ask(screen, qtbot, QUESTION)
    _ask(screen, qtbot, "Who signed it?")

    assert len(_saved(screen)) == 1
    assert len(window.services.chats.load(screen._session_id).messages) == 4


def test_new_chat_keeps_the_old_one_in_the_list(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """It used to forget the conversation outright. Now it is saved and the screen is
    cleared for the next one."""
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, QUESTION)
    first = screen._session_id

    screen.new_chat_button.click()
    qtbot.wait(50)

    assert screen._session_id is None and screen._history == []
    assert _saved(screen) == [QUESTION]
    _ask(screen, qtbot, "Who signed it?")
    assert screen._session_id != first
    assert _saved(screen) == ["Who signed it?", QUESTION]  # most recently used first


def test_reopening_a_chat_brings_back_its_answers_and_their_pages(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    """The point of saving one: the answer, and the sources to check it with, exactly
    as they were."""
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, QUESTION)
    answer = screen._answer.text.text()
    sources = [link.text() for link in _sources(screen)]
    assert sources, "the demo's answer cites pages"
    screen.new_chat_button.click()
    qtbot.wait(50)
    assert _sources(screen) == []

    screen.chats.setCurrentRow(0)  # what a click, and an arrow key, both do
    qtbot.wait(50)

    shown = [turn.text.text() for turn in screen.findChildren(_Turn)]
    assert answer in shown
    assert [link.text() for link in _sources(screen)] == sources
    _sources(screen)[0].click()
    assert window.current_screen().screen_id is ScreenId.DOCUMENTS


def test_a_reopened_chat_takes_a_follow_up(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """A conversation read back out of the database has to carry its history, or the
    first follow-up in it has nothing to resolve "it" against."""
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, QUESTION)
    reopened = screen._session_id
    screen.new_chat_button.click()
    qtbot.wait(50)

    screen.chats.setCurrentRow(0)
    qtbot.wait(50)

    assert screen._session_id == reopened
    assert [m["role"] for m in screen._history] == ["user", "assistant"]
    _ask(screen, qtbot, "Who signed it?")
    assert len(window.services.chats.load(reopened).messages) == 4
    assert len(_saved(screen)) == 1


def test_the_open_chat_is_marked_in_the_list(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, QUESTION)

    assert [row.property("current") for row in _rows(screen)] == [True]

    screen.new_chat_button.click()
    qtbot.wait(50)
    assert [row.property("current") for row in _rows(screen)] == [False]


def test_a_chat_can_be_renamed(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _ask_screen(window, qtbot)
    assert not screen.rename_button.isEnabled()  # nothing asked yet, nothing to name
    _ask(screen, qtbot, QUESTION)

    screen.rename_button.click()
    screen.rename_field.setText("  Indemnity  ")
    qtbot.keyClick(screen.rename_field, Qt.Key.Key_Return)
    qtbot.wait(50)

    assert _saved(screen) == ["Indemnity"]
    assert screen._renaming.isHidden()


def test_escape_leaves_the_name_alone(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, QUESTION)

    screen.rename_button.click()
    screen.rename_field.setText("Not this")
    qtbot.keyClick(screen.rename_field, Qt.Key.Key_Escape)
    qtbot.wait(50)

    assert screen._renaming.isHidden()
    assert _saved(screen) == [QUESTION]


def test_deleting_a_chat_can_be_undone(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """A conversation is work; the button that removes one sits beside every row."""
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, QUESTION)
    [row] = _rows(screen)
    [delete] = row.findChildren(IconButton)

    delete.click()
    qtbot.wait(50)

    assert _saved(screen) == []
    assert screen._session_id is None and _sources(screen) == []  # the open one was cleared
    undo = next(
        button
        for toast in screen.findChildren(Toast)
        for button in toast.findChildren(Button)
        if button.text() == "Undo"
    )
    undo.click()
    qtbot.wait(50)

    assert _saved(screen) == [QUESTION]
    restored = window.services.chats.load(screen._sessions[0].id)
    assert [turn.role for turn in restored.messages] == ["user", "assistant"]
    assert restored.messages[1].citations, "the sources came back with it"


def test_deleting_one_chat_leaves_the_one_that_is_open(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, QUESTION)
    screen.new_chat_button.click()
    _ask(screen, qtbot, "Who signed it?")
    open_chat = screen._session_id

    older = next(row for row in _rows(screen) if row.session_id != open_chat)
    older.findChildren(IconButton)[0].click()
    qtbot.wait(50)

    assert _saved(screen) == ["Who signed it?"]
    assert screen._session_id == open_chat  # still open, still answering follow-ups
    assert [row.property("current") for row in _rows(screen)] == [True]


def test_without_a_place_to_save_them_asking_still_works(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    """The list is the only thing a set of services without a chat repository loses."""
    window = _window(qtbot, replace(demo_services(seconds_per_stage=0.01), chats=None))
    screen = _ask_screen(window, qtbot)

    _ask(screen, qtbot, QUESTION)

    assert screen._saved.isHidden()
    assert screen._session_id is None
    assert screen._answer is not None and screen._answer.text.text()


# --- asking while an answer is still being written ---------------------------


def test_a_question_sent_while_answering_says_so(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    """It used to be dropped in silence: Enter did nothing, with the question still
    sitting in the field and no reason given."""
    window = _window(qtbot, demo_services(seconds_per_stage=4.0))  # 0.2 s a word
    screen = _ask_screen(window, qtbot)
    screen.field.setText(QUESTION)
    screen.ask()
    qtbot.waitUntil(lambda: screen.answering)

    screen.field.setText("And the notice period?")
    screen.ask()

    shown = [toast.accessibleName() for toast in screen.findChildren(Toast) if toast.isVisible()]
    assert any("still answering" in name.lower() for name in shown)
    assert screen.field.text() == "And the notice period?", "the question was thrown away"
    screen.stop()


# --- the "cites no page" warning ---------------------------------------------


def _notes(screen: ChatScreen) -> list[str]:
    turn = screen._answer
    assert turn is not None
    return [
        label.text()
        for label in turn.findChildren(Label)
        if label.text().startswith("This answer cites")
    ]


def test_an_uncited_answer_to_a_question_about_the_documents_is_flagged(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    screen = _ask_screen(window, qtbot)
    turn = _Turn("Answer", "The rent is 4500 USD.")
    screen._add(turn)
    screen._answer = turn

    screen._show_sources(turn, "The rent is 4500 USD.", [], offered=3)

    assert _notes(screen) == [
        "This answer cites no page of your documents; check it before relying on it."
    ]


def test_a_greeting_is_not_flagged_for_citing_nothing(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Retrieval hands back passages for "hello" too -- weak ones -- so the number of
    passages was never the question to ask. Nothing matched well enough for this to be
    about the documents, and a warning on a greeting teaches people to ignore it."""
    screen = _ask_screen(window, qtbot)
    turn = _Turn("Answer", "Hello! How can I help?")
    screen._add(turn)
    screen._answer = turn

    screen._show_sources(turn, "Hello! How can I help?", [], offered=0)

    assert _notes(screen) == []


# --- an answer belongs to its chat, not to the screen ------------------------


def test_leaving_a_chat_lets_its_answer_finish_and_saves_it(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Switching chats used to cancel the answer: the question stayed in the list
    with nothing under it, and nothing brought it back."""
    window = _window(qtbot, demo_services(seconds_per_stage=2.0))  # 0.1 s a word
    screen = _ask_screen(window, qtbot)
    screen.field.setText(QUESTION)
    screen.ask()
    qtbot.waitUntil(lambda: screen.answering)
    asked_in = screen._session_id

    screen.new_chat_button.click()  # walk away while it is still being written
    qtbot.wait(50)
    assert screen._session_id != asked_in
    qtbot.waitUntil(lambda: not screen._running, timeout=20000)

    saved = window.services.chats.load(asked_in)
    assert [turn.role for turn in saved.messages] == ["user", "assistant"]
    assert saved.messages[1].content, "the answer was lost"


def test_coming_back_shows_the_answer_that_kept_being_written(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, demo_services(seconds_per_stage=2.0))
    screen = _ask_screen(window, qtbot)
    screen.field.setText(QUESTION)
    screen.ask()
    qtbot.waitUntil(lambda: screen.answering)
    asked_in = screen._session_id
    screen.new_chat_button.click()
    qtbot.wait(50)

    # Back to it while the answer is still arriving.
    screen.chats.setCurrentRow(next(i for i, s in enumerate(screen._sessions) if s.id == asked_in))
    qtbot.wait(100)

    assert screen._session_id == asked_in
    assert screen.answering, "the chat should still show itself as answering"
    assert screen.stop_button.isVisible() and not screen.ask_button.isVisible()
    qtbot.waitUntil(lambda: not screen.answering, timeout=20000)
    qtbot.wait(100)
    assert screen._answer is not None and screen._answer.text.text()


def test_another_chat_can_be_asked_while_one_is_still_answering(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    """One answer at a time per chat, not one at a time for the whole screen."""
    window = _window(qtbot, demo_services(seconds_per_stage=2.0))
    screen = _ask_screen(window, qtbot)
    screen.field.setText(QUESTION)
    screen.ask()
    qtbot.waitUntil(lambda: screen.answering)
    first = screen._session_id

    screen.new_chat_button.click()
    qtbot.wait(50)
    assert not screen.answering, "a new chat is not the one that is busy"
    screen.field.setText("Who signed it?")
    screen.ask()
    qtbot.wait(50)
    second = screen._session_id

    assert screen.answering and first != second
    assert len(screen._running) == 2
    qtbot.waitUntil(lambda: not screen._running, timeout=30000)
    for session_id in (first, second):
        saved = window.services.chats.load(session_id)
        assert [turn.role for turn in saved.messages] == ["user", "assistant"]


def test_deleting_a_chat_stops_the_answer_it_was_waiting_for(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    """There would be nowhere to save it, and appending to a deleted chat breaks the
    foreign key."""
    window = _window(qtbot, demo_services(seconds_per_stage=2.0))
    screen = _ask_screen(window, qtbot)
    screen.field.setText(QUESTION)
    screen.ask()
    qtbot.waitUntil(lambda: screen.answering)
    asked_in = screen._session_id

    screen.delete_session(asked_in)
    qtbot.waitUntil(lambda: not screen._running, timeout=20000)

    assert window.services.chats.load(asked_in) is None
    assert [session.id for session in screen._sessions] == []


def _signals(window: MainWindow) -> list:  # type: ignore[type-arg]
    chats = window.services.chats
    return chats._database.connection.execute(  # type: ignore[union-attr]
        "SELECT * FROM chat_signals"
    ).fetchall()


def test_an_answer_is_saved_with_what_it_did(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """trainplan.md Phase 6: the route, the passages, the calls and their cost go with
    the answer they belong to, for measuring and one day training."""
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, "What does the indemnity clause say?")

    (signal,) = _signals(window)
    assert signal["question"] == "What does the indemnity clause say?"
    assert signal["answer_path"] == "document"
    assert signal["latency_ms"] > 0
    assert json.loads(signal["calls"]), "the answer's model calls were not kept"


def test_a_stopped_answer_leaves_no_signal(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Only answers that arrived are kept: a stopped one is not saved as a message, so
    there is nothing for a signal to belong to."""
    window = _window(qtbot, demo_services(seconds_per_stage=4.0))
    screen = _ask_screen(window, qtbot)
    screen.field.setText("What does the indemnity clause say?")
    screen.ask()
    qtbot.waitUntil(lambda: bool(screen._answer and screen._answer.text.text()), timeout=5000)
    screen.stop_button.click()
    qtbot.waitUntil(lambda: not screen.answering, timeout=5000)

    assert _signals(window) == []


# --- thumbs (trainplan.md Phase 7) ---------------------------------------------------


def _ratings(window: MainWindow) -> list[object]:
    return [row["rating"] for row in _signals(window)]


def test_an_answer_gets_thumbs_and_a_second_click_takes_it_back(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """The only negative signal there is: a stopped or failed answer is never saved."""
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, "What does the indemnity clause say?")
    answer = screen._answer
    assert answer is not None

    answer.thumbs_down.click()
    assert _ratings(window) == [-1] and answer.thumbs_down.isChecked()

    answer.thumbs_up.click()  # changing one's mind
    assert _ratings(window) == [1]
    assert answer.thumbs_up.isChecked() and not answer.thumbs_down.isChecked()

    answer.thumbs_up.click()  # and taking it back
    assert _ratings(window) == [None] and not answer.thumbs_up.isChecked()


def test_a_reopened_chat_shows_the_thumbs_it_was_given(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, "What does the indemnity clause say?")
    screen._answer.thumbs_up.click()  # type: ignore[union-attr]

    screen.new_chat_button.click()
    screen.chats.setCurrentRow(0)  # the chat just asked in, top of the list
    qtbot.wait(50)

    from offline_analyzer.interfaces.gui.screens.chat import _Turn

    rated = [turn for turn in screen.findChildren(_Turn) if hasattr(turn, "thumbs_up")]
    assert rated and rated[-1].thumbs_up.isChecked()


# --- while an answer is on its way (Task 43) ----------------------------------------


def test_the_wait_says_what_is_happening_and_gives_way_to_the_answer(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, demo_services(seconds_per_stage=4.0))  # slow words
    screen = _ask_screen(window, qtbot)
    screen.field.setText("What does the indemnity clause say?")
    screen.ask()
    turn = screen._answer
    assert turn is not None and turn.waiting
    assert turn.status.isVisibleTo(turn) and " s" in turn.status.text()

    qtbot.waitUntil(lambda: bool(turn.text.text()), timeout=10000)  # the first word
    assert not turn.waiting and not turn.status.isVisibleTo(turn)
    screen.stop_button.click()
    qtbot.waitUntil(lambda: not screen.answering, timeout=5000)


def test_the_waiting_line_follows_the_steps_and_offers_a_tip(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    import time

    from offline_analyzer.interfaces.gui.screens.chat import TIP_SECONDS, TIPS, step_text

    turn = _Turn("Answer")
    qtbot.addWidget(turn)
    turn.show()
    turn.wait()
    assert turn.status.text().startswith("Understanding your question · 0 s")
    assert not turn.tip.isVisibleTo(turn)  # not in the first seconds

    turn.show_step(step_text("reading", ("lease_en", "invoices_q3", "contrat_fr", "handbook")))
    assert turn.status.text().startswith(
        "Reading 4 documents: lease_en, invoices_q3, contrat_fr and 1 more · "
    )
    turn._since = time.monotonic() - TIP_SECONDS  # as if it had been a while
    turn._tick()
    assert turn.tip.isVisibleTo(turn)
    assert turn.tip.text().removeprefix("While you wait: ") in TIPS

    turn.add("The ")
    assert not turn.waiting and not turn.tip.isVisibleTo(turn)


def test_the_steps_read_as_words() -> None:
    from offline_analyzer.interfaces.gui.screens.chat import step_text

    assert step_text("searching") == "Searching your documents"
    assert step_text("reading", ("lease_en",)) == "Reading 1 document: lease_en"
    assert step_text("reading", ()).startswith("Nothing in your documents matched")
    assert step_text("thinking") == "Thinking it through, passage by passage"
    assert step_text("writing") == "Writing the answer"


# --- answers laid out from Markdown (chat-bot-work.md Task 48) ----------------------------

TABLE = "Rows:\n\n| Document | Rent |\n|---|---|\n| **lease_en** | 4500 USD [1] |"


def test_an_answer_written_as_a_table_is_shown_as_a_table(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    turn = _Turn("Answer")
    qtbot.addWidget(turn)

    turn.finish(TABLE)

    assert turn.text.textFormat() is Qt.TextFormat.RichText
    shown = QLabel.text(turn.text)
    assert "<table" in shown and "|---|" not in shown and "**" not in shown
    assert "4500 USD [1]" in shown  # the citation stays readable
    assert turn.text.text() == TABLE  # what was written is kept as written


def test_an_answer_streams_into_the_same_layout(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    turn = _Turn("Answer")
    qtbot.addWidget(turn)

    for piece in ("Rows:\n\n| A | B |\n", "|---|---|\n", "| one | two |"):
        turn.add(piece)

    assert "<table" in QLabel.text(turn.text)


def test_what_the_person_typed_is_shown_exactly_as_typed(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    turn = _Turn("You", "make it a table | with pipes | and **stars**")
    qtbot.addWidget(turn)

    assert QLabel.text(turn.text) == "make it a table | with pipes | and **stars**"


def test_an_arabic_answer_with_a_table_still_reads_right_to_left(
    themed: QApplication, qtbot
) -> None:  # type: ignore[no-untyped-def]
    turn = _Turn("Answer")
    qtbot.addWidget(turn)

    turn.finish("| المستند | الإيجار |\n|---|---|\n| عقد الإيجار | 4500 دولار |")

    assert turn.text.layoutDirection() is Qt.LayoutDirection.RightToLeft
    assert "<table" in QLabel.text(turn.text)


def test_a_table_follows_a_change_of_theme(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.theme.apply import apply_theme
    from offline_analyzer.interfaces.gui.theme.tokens import COLOR

    turn = _Turn("Answer")
    qtbot.addWidget(turn)
    apply_theme(themed, "light")
    turn.finish(TABLE)
    light_header = str(COLOR.header).lower()
    assert light_header in QLabel.text(turn.text).lower()

    apply_theme(themed, "dark")
    turn.text.retheme()

    assert str(COLOR.header).lower() in QLabel.text(turn.text).lower()
    assert str(COLOR.header).lower() != light_header
    apply_theme(themed, "light")


def test_plain_text_after_markdown_is_plain_again(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    turn = _Turn("Answer")
    qtbot.addWidget(turn)
    turn.finish(TABLE)

    turn.text.setText("<b>not bold</b>")

    assert (
        turn.text.textFormat() is Qt.TextFormat.AutoText and turn.text.text() == "<b>not bold</b>"
    )


def _chips(screen: ChatScreen) -> list[str]:
    """The files waiting over the question box."""
    QApplication.processEvents()
    return [
        b.text()
        for b in screen.attached_bar.findChildren(Button)
        if b.isVisibleTo(screen) and b.text()
    ]


def _in_messages(screen: ChatScreen) -> list[str]:
    """The files shown in the conversation's messages."""
    QApplication.processEvents()
    return [
        b.text()
        for turn in screen.findChildren(_Turn)
        for b in turn.findChildren(Button)
        if b.isVisibleTo(screen) and b.text().endswith((".txt", ".md"))
    ]


def test_a_file_attached_to_a_chat_is_for_that_chat_only(themed, qtbot, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Ali, 2026-11-03: a file added in the chat is for that chat, not imported into
    the library for the whole app."""
    notes = tmp_path / "trip notes.txt"
    notes.write_text("The trip to Byblos is on 12 May and costs 80 USD.", encoding="utf-8")
    imported: list[object] = []
    services = replace(demo_services(seconds_per_stage=0.01), choose_files=lambda _p: [notes])
    window = _window(qtbot, services)
    window.start_import = lambda *a, **k: imported.append(k)  # type: ignore[method-assign]
    screen = _ask_screen(window, qtbot)

    screen.upload_button.click()
    qtbot.waitUntil(lambda: "trip notes.txt" in _chips(screen), timeout=5000)
    _ask(screen, qtbot, "When is the trip?")

    (signal,) = _signals(window)
    assert signal["answer_path"] == "attached"  # answered from the chat's own file
    assert imported == []  # nothing went into the library
    # It went with that message: shown in it, and the box is clear again.
    assert _chips(screen) == [] and _in_messages(screen) == ["trip notes.txt"]
    _ask(screen, qtbot, "How much does it cost?")
    assert _signals(window)[-1]["answer_path"] == "attached"  # still there to talk about
    first = screen._session_id

    screen.new_chat()
    assert _chips(screen) == [] and not screen.attached_bar.isVisibleTo(screen)
    _ask(screen, qtbot, "When is the trip?")
    assert _signals(window)[-1]["answer_path"] != "attached"  # another chat never sees it

    screen._select_row(first)
    screen._open_session(next(i for i, s in enumerate(screen._sessions) if s.id == first))
    assert _in_messages(screen) == ["trip notes.txt"]  # back in its message, once
    assert _chips(screen) == []


def test_an_attached_file_can_be_removed_or_added_to_the_library(themed, qtbot, tmp_path) -> None:  # type: ignore[no-untyped-def]
    notes = tmp_path / "notes.txt"
    notes.write_text("Room 4B.", encoding="utf-8")
    services = replace(demo_services(seconds_per_stage=0.01), choose_files=lambda _p: [notes])
    window = _window(qtbot, services)
    screen = _ask_screen(window, qtbot)
    added: list[list[object]] = []
    screen.import_files.connect(added.append)
    screen.upload_button.click()
    qtbot.waitUntil(lambda: bool(screen._attachments), timeout=5000)
    (attached,) = screen._attachments

    screen.add_to_library(attached)
    screen.remove_attachment(attached)

    assert added == [[notes]]  # imported only when asked, and still a file on disk
    assert screen._attachments == [] and _chips(screen) == []
