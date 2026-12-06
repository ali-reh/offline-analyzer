"""Shift+Enter starts a new line in every field that takes sentences (Ali, 2026-11-05:
"make shift + enter work on EVERY text field in the app"); Enter still sends."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.widgets import MessageBox

#: The fields where people write sentences, by their accessible names.
#: The template designer's, the workspace's and the saved details' boxes went with the
#: old template logic (Ali, 2026-11-05): everything is written in the chat now.
WRITTEN = {
    "Your question",
    "Describe your style",
    "Text at the top of every page",
    "Text at the bottom of every page",
}


def _typed(box: QWidget, *keys: str | tuple[Qt.Key, Qt.KeyboardModifier]) -> None:
    for key in keys:
        if isinstance(key, str):
            QTest.keyClicks(box, key)
        else:
            QTest.keyClick(box, *key)


SHIFT_ENTER = (Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
ENTER = (Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)


def test_enter_sends_and_shift_enter_starts_a_new_line(qtbot) -> None:  # type: ignore[no-untyped-def]
    box = MessageBox()
    qtbot.addWidget(box)
    sent: list[str] = []
    box.returnPressed.connect(lambda: sent.append(box.text()))
    _typed(box, "Dear Rana,", SHIFT_ENTER, "thank you.", ENTER)
    assert sent == ["Dear Rana,\nthank you."]


def test_where_there_is_nothing_to_send_enter_starts_a_new_line_too(qtbot) -> None:  # type: ignore[no-untyped-def]
    box = MessageBox(sends=False, max_lines=3)
    qtbot.addWidget(box)
    sent: list[str] = []
    box.returnPressed.connect(lambda: sent.append("sent"))
    _typed(box, "Pinecrest Dental", ENTER, "12 Harbour Road", SHIFT_ENTER, "Beirut")
    assert box.text() == "Pinecrest Dental\n12 Harbour Road\nBeirut" and not sent


def test_every_written_field_in_the_window_takes_a_new_line(qapp: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(window)
    fields = [w for w in window.findChildren(QWidget) if w.accessibleName() in WRITTEN]
    assert len({f.accessibleName() for f in fields}) == len(WRITTEN), [
        f.accessibleName() for f in fields
    ]
    for field in fields:
        assert isinstance(field, MessageBox), field.accessibleName()
        assert not isinstance(field, QLineEdit)
        if not field.isEnabled():
            continue  # waits for a choice first (the house style's header: style "on")
        field.setReadOnly(False)
        field.setText("first")
        QTest.keyClick(field, *SHIFT_ENTER)
        QTest.keyClicks(field, "second")
        assert field.text() == "first\nsecond", field.accessibleName()
