"""The chat message box: Enter sends, Shift+Enter starts a new line, in every chat."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt

from offline_analyzer.interfaces.gui.widgets import MessageBox


def test_shift_enter_is_a_new_line_and_enter_sends(qapp, qtbot) -> None:  # type: ignore[no-untyped-def]
    box = MessageBox()
    qtbot.addWidget(box)
    sent: list[str] = []
    box.returnPressed.connect(lambda: sent.append(box.text()))
    one_line = box.height()

    qtbot.keyClicks(box, "First line")
    qtbot.keyClick(box, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    qtbot.keyClicks(box, "second line")

    assert sent == [] and box.text() == "First line\nsecond line"
    assert box.height() > one_line  # it grows with the lines

    qtbot.keyClick(box, Qt.Key.Key_Return)

    assert sent == ["First line\nsecond line"]


def test_it_stops_growing_at_five_lines(qapp, qtbot) -> None:  # type: ignore[no-untyped-def]
    box = MessageBox()
    qtbot.addWidget(box)
    box.setText("\n".join(["line"] * 5))
    five = box.height()
    box.setText("\n".join(["line"] * 12))
    assert box.height() == five
