"""Nothing is cut off at the smallest window the app allows.

A button or a one-line label narrower than its own text shows it cropped mid-letter:
"Undo chan", "view the te". This walks every screen, and the Documents states that
crowd the most into its half-window detail pane, at the minimum window size, and
lists every such widget. A label that elides ("…", the whole text as its tooltip)
may be narrower on purpose, and is left out.

It measures text, so it needs the app's real fonts. Without them the offscreen
platform draws each letter as a placeholder box of a different width, and the test
is skipped rather than measure boxes.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFontInfo
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel

from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.fonts import font
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, TYPE


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    if QFontInfo(font(TYPE.body)).family() not in TYPE.body.family.value:
        pytest.skip("the app's fonts are not installed: text cannot be measured")
    return qapp


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.resize(METRIC.window_min_width, METRIC.window_min_height)
    shell.show()
    qtbot.waitExposed(shell)
    return shell


def _cut_off(window: MainWindow) -> list[str]:
    """Every visible widget shorter or narrower than its text needs. A pixel of
    rounding either way is not a crop."""
    found = []
    for widget in [*window.findChildren(QAbstractButton), *window.findChildren(QLabel)]:
        if not widget.isVisible() or not widget.text():
            continue
        wraps = isinstance(widget, QLabel) and widget.wordWrap()
        # Squeezed short: a wrapped label losing lines, a button sliced through.
        tall = widget.heightForWidth(widget.width()) if wraps else widget.sizeHint().height()
        capped = widget.minimumHeight() == widget.maximumHeight()  # e.g. two-line snippets
        if not capped and widget.height() + 1 < tall:
            found.append(f"{widget.text()[:40]!r}: {widget.height()} of {tall}px tall")
        # Squeezed narrow: one line cropped mid-letter.
        if wraps or getattr(widget, "elides", False):
            continue
        if widget.width() + 1 < widget.sizeHint().width():
            found.append(f"{widget.text()!r}: {widget.width()} of {widget.sizeHint().width()}px")
    return sorted(set(found))


def _go(window: MainWindow, qtbot, screen: ScreenId) -> None:  # type: ignore[no-untyped-def]
    window.go(screen)
    qtbot.waitUntil(lambda: window.current_screen().state is not ScreenState.LOADING)
    qtbot.wait(50)  # the layout settles after the state lands


@pytest.mark.parametrize("screen", list(ScreenId), ids=lambda s: s.name.lower())
def test_no_screen_cuts_text_off(window: MainWindow, qtbot, screen: ScreenId) -> None:  # type: ignore[no-untyped-def]
    _go(window, qtbot, screen)
    assert _cut_off(window) == []


def test_search_with_a_result_open(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _go(window, qtbot, ScreenId.SEARCH)
    search = window.search_screen
    search.search_for("indemnity")
    qtbot.waitUntil(lambda: not search.searching and bool(search._results))
    search.list.setCurrentRow(0)
    qtbot.waitUntil(lambda: bool(search.pane.title.text()))
    qtbot.wait(50)
    assert _cut_off(window) == []


def test_the_documents_text_tab_at_its_most_crowded(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _go(window, qtbot, ScreenId.DOCUMENTS)
    documents = window.documents_screen
    documents.open_at("demo-authorisation", 1, [])
    qtbot.waitUntil(lambda: documents.text_tab.page.doubts != [])
    tab = documents.text_tab
    documents.tabs.set_current("Text")
    assert tab.isVisible()  # only what is on screen is measured

    # The page toolbar with Review, and the word panel open on a doubtful word.
    start, end = tab.page.doubts[0]
    word = tab.page.page_text()[start:end]
    tab.page.word_picked.emit(start, end, word, False)
    qtbot.wait(50)
    assert _cut_off(window) == []

    # Asked to confirm; then kept, which brings in the save bar under the note.
    tab.panel.keep.click()
    qtbot.wait(50)
    assert _cut_off(window) == []
    tab.panel.confirm.click()
    qtbot.waitUntil(lambda: tab.save_bar.isVisible())
    assert tab.review.isVisible()  # Review with Undo and Save: the most there is
    assert _cut_off(window) == []
    # And Save asking to be confirmed.
    tab.save_bar.save.click()
    qtbot.wait(50)
    assert _cut_off(window) == []


def test_the_import_screen_during_and_after_a_run(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _go(window, qtbot, ScreenId.IMPORT)
    screen = window.import_screen
    window.services.importer._pause = 0.2  # type: ignore[attr-defined]  (time to look)
    screen.choose()
    screen.import_now()
    # Under way: the progress over the table as it fills.
    qtbot.waitUntil(lambda: len(screen.rows()) == 10 and screen.progress.isVisible())
    qtbot.wait(50)
    assert _cut_off(window) == []
    window.cancel_import()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)

    window.services.importer._pause = 0.001  # type: ignore[attr-defined]
    screen.import_now()
    qtbot.waitUntil(lambda: not screen.running, timeout=10_000)
    qtbot.wait(50)
    assert _cut_off(window) == []  # the summary, the table, the actions
    locked = next(
        i for i, r in enumerate(screen.rows()) if r.outcome.status.value == "needs_password"
    )
    screen.table.select_row(locked)
    screen.password_button.click()
    qtbot.wait(50)
    assert _cut_off(window) == []  # and the password question open under it


def test_the_review_bar_on_a_long_document(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _go(window, qtbot, ScreenId.DOCUMENTS)
    documents = window.documents_screen
    documents.open_at("demo-audit", 41, [])
    qtbot.waitUntil(lambda: documents.text_tab.page_label.text() == "Page 41 of 96")
    documents.start_review(back_to="Text")
    panel = documents.text_tab.panel
    qtbot.waitUntil(lambda: panel.isVisible())
    qtbot.wait(50)
    assert _cut_off(window) == []
    # The tallest the panel gets, under the review bar: asking to confirm a keep.
    panel.keep.click()
    qtbot.wait(50)
    assert _cut_off(window) == []
