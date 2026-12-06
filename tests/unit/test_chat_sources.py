"""The sources under a chat answer. In Ali's hand test (2026-11-11, Arabic interface) each
one stayed cut at "[1] a…" in a column with room for all of it, sat at the left of an
Arabic conversation, and was worded in English ("page 296")."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

from offline_analyzer.core.models import ContextChunk
from offline_analyzer.interfaces.gui import i18n
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.chat import _SourceLink, _Turn
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme

ARABIC_TITLE = "ar-05 بيروت ولبنان منذ قرن ونصف القرن"
ARABIC_LINE = f"[1] {ARABIC_TITLE}, page 295"
ENGLISH_LINE = "[3] en-01 A History of Modern Lebanon, page 63"
#: Right-to-left isolate and its end: what a right-to-left line is drawn between.
RLI, PDI = chr(0x2067), chr(0x2069)
RTL, LTR = Qt.LayoutDirection.RightToLeft, Qt.LayoutDirection.LeftToRight


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture
def arabic(monkeypatch: pytest.MonkeyPatch) -> None:
    """The interface's words in Arabic (the window itself is not mirrored here)."""
    monkeypatch.setattr(i18n, "_language", "ar")


def _drawn(link: _SourceLink) -> str:
    """What the button draws, without the marks that set its direction."""
    return QPushButton.text(link).removeprefix(RLI).removesuffix(PDI)


def _column(qtbot, link: _SourceLink, width: int) -> QWidget:  # type: ignore[no-untyped-def]
    column = QWidget()
    QVBoxLayout(column).addWidget(link, 0, Qt.AlignmentFlag.AlignLeft)
    column.resize(width, 80)
    qtbot.addWidget(column)
    column.show()
    qtbot.wait(50)
    return column


def test_a_source_cut_in_a_narrow_column_is_whole_again_when_there_is_room(
    themed: QApplication,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    """Once cut, it asked for the width of the cut text and never got its own back."""
    link = _SourceLink(ENGLISH_LINE)
    column = _column(qtbot, link, 150)

    assert _drawn(link).endswith("…")
    assert link.text() == ENGLISH_LINE, "the whole line stays its text"

    column.resize(1200, 80)
    qtbot.wait(50)

    assert _drawn(link) == ENGLISH_LINE
    assert link.width() < 1200, "as wide as its line, not stretched across the column"


def test_a_source_with_arabic_in_it_reads_right_to_left(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    link = _SourceLink(ARABIC_LINE)
    qtbot.addWidget(link)

    assert link.layoutDirection() is RTL
    drawn = QPushButton.text(link)
    assert drawn.startswith(RLI) and drawn.endswith(PDI), "right to left whatever it starts with"
    assert link.text() == ARABIC_LINE


def test_an_all_latin_source_is_left_as_it_was(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    link = _SourceLink(ENGLISH_LINE)
    qtbot.addWidget(link)

    assert link.layoutDirection() is LTR
    assert QPushButton.text(link) == ENGLISH_LINE


def test_in_the_arabic_interface_a_source_is_worded_in_arabic(
    themed: QApplication,
    qtbot,  # type: ignore[no-untyped-def]
    arabic: None,
) -> None:
    one = _SourceLink(ENGLISH_LINE)
    several = _SourceLink(f"[2] {ARABIC_TITLE}, pages 295-296")
    attached = _SourceLink("[4] notes.pdf (attached), page 2")
    for link in (one, several, attached):
        qtbot.addWidget(link)

    assert _drawn(one) == "[3] en-01 A History of Modern Lebanon، صفحة 63"
    assert one.layoutDirection() is RTL, "«صفحة» makes it an Arabic line"
    assert _drawn(several) == f"[2] {ARABIC_TITLE}، الصفحات 295-296"
    assert _drawn(attached) == "[4] notes.pdf (مرفق)، صفحة 2"
    assert one.text() == ENGLISH_LINE, "what was set is still what it answers to"


def _chunk(n: int, title: str) -> ContextChunk:
    return ContextChunk(
        n=n, document_id=f"d{n}", title=title, page_start=295, page_end=295, text="x", tokens=1
    )


@pytest.mark.parametrize(
    ("request_text", "at_the_right"),
    [("ما هي الضريبة القديمة؟", True), ("What was the old tax?", False)],
)
def test_sources_sit_at_the_leading_edge_of_their_turn(
    themed: QApplication,
    qtbot,  # type: ignore[no-untyped-def]
    request_text: str,
    at_the_right: bool,
) -> None:
    window = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    window.go(ScreenId.CHAT)
    screen = window.chat_screen
    qtbot.waitUntil(lambda: screen.state is not ScreenState.LOADING, timeout=5000)
    turn = _Turn("Answer", "The old tax, three times over [1].")
    screen._add_turn(turn, request_text)

    screen._show_sources(turn, "The old tax, three times over [1].", [_chunk(1, ARABIC_TITLE)])
    qtbot.wait(100)

    link = turn.findChildren(_SourceLink)[0]
    alignment = turn.body.itemAt(turn.body.indexOf(link)).alignment()
    assert alignment & Qt.AlignmentFlag.AlignAbsolute
    assert bool(alignment & Qt.AlignmentFlag.AlignRight) is at_the_right
    middle = link.geometry().center().x()
    assert (middle > turn.width() / 2) is at_the_right
    assert not _drawn(link).endswith("…"), "whole: the column has room for it"


def test_a_title_with_an_ampersand_keeps_its_page(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Measured as it stands, the "&" was taken for a mnemonic mark and left out: the
    line came out a letter short and the page number was what got cut."""
    line = "[1] Terms & Conditions of Sale.pdf, page 296"
    link = _SourceLink(line)
    column = _column(qtbot, link, 1200)

    assert column.width() == 1200
    assert _drawn(link).replace("&&", "&") == line
