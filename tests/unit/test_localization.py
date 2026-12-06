"""The chats in Arabic and English (Localization of the app.txt): each turn sits on a
side by the primary language of the request -- in English the question on the right
and the answer on the left, in Arabic the other way round -- documents can be added
from the chat, and Documents refresh by themselves while an import runs."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt

from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.chat import _Turn, arabic_request, on_the_right
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import Toast

ARABIC = "ما هي مدة العقد؟"


def test_the_primary_language_decides_the_sides() -> None:
    assert not arabic_request("What does the contract say?")
    assert arabic_request(ARABIC)
    assert not arabic_request(f"what does {ARABIC} say about the fee and the dates")
    assert on_the_right(question=True, arabic=False) and not on_the_right(
        question=False, arabic=False
    )
    assert not on_the_right(question=True, arabic=True) and on_the_right(
        question=False, arabic=True
    )


@pytest.fixture
def window(qapp, qtbot):  # type: ignore[no-untyped-def]
    apply_theme(qapp)
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.resize(1440, 900)
    shell.show()
    qtbot.waitExposed(shell)
    return shell


def _ask(window: MainWindow, qtbot, question: str) -> list[_Turn]:  # type: ignore[no-untyped-def]
    window.go(ScreenId.CHAT)
    screen = window.chat_screen
    qtbot.waitUntil(lambda: screen.state is not ScreenState.LOADING, timeout=5000)
    screen.field.setText(question)
    qtbot.keyClick(screen.field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: not screen.answering, timeout=10000)
    return screen.findChildren(_Turn)


def test_an_english_question_is_on_the_right_and_its_answer_on_the_left(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    question, answer = _ask(window, qtbot, "What is the notice period?")[-2:]

    assert question.right and not answer.right
    assert answer.layoutDirection() is Qt.LayoutDirection.LeftToRight
    assert question.geometry().center().x() > answer.geometry().center().x()


def test_an_arabic_question_is_on_the_left_and_its_answer_on_the_right(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    question, answer = _ask(window, qtbot, ARABIC)[-2:]

    assert not question.right and answer.right
    assert answer.layoutDirection() is Qt.LayoutDirection.RightToLeft


def test_files_are_attached_from_the_chat_not_imported(
    window, qtbot, monkeypatch, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    """The chat's button attaches files to that chat only (Ali, 2026-11-03); importing
    them is "Add to my library too" on the file's chip."""
    picked = [tmp_path / "contract.txt"]
    picked[0].write_text("Rent: 900 USD.", encoding="utf-8")
    started: list[object] = []
    screen = window.chat_screen
    monkeypatch.setattr(
        screen,
        "_services",
        screen._services.__class__(
            **{**screen._services.__dict__, "choose_files": lambda _p: picked}
        ),
    )
    monkeypatch.setattr(
        window, "start_import", lambda folder=None, **kw: started.append(kw["files"])
    )
    window.chat_screen.import_files.disconnect()
    window.chat_screen.import_files.connect(lambda paths: window.start_import(files=paths))
    monkeypatch.setattr(Toast, "show_in", classmethod(lambda cls, *_a, **_k: None))

    screen.upload_button.click()
    qtbot.waitUntil(lambda: bool(screen._attachments), timeout=5000)

    assert started == []
    screen.add_to_library(screen._attachments[0])
    assert started == [picked]


def test_documents_refresh_while_an_import_runs(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.DOCUMENTS)
    screen = window.documents_screen
    qtbot.waitUntil(lambda: screen.state is not ScreenState.LOADING, timeout=5000)
    loads: list[int] = []
    original = screen.load
    screen.load = lambda: (loads.append(1), original())[1]  # type: ignore[method-assign]

    for _ in range(3):  # a burst of files read: one refresh, a moment later
        window._files.forward.emit(object())
    qtbot.waitUntil(lambda: bool(loads), timeout=5000)
    qtbot.wait(100)

    assert loads == [1]
