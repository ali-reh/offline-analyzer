"""The Search screen (OA-34), on the demo library through the real SearchService.

Done when: typing never blocks the window, Arabic results read right to left, and
opening a result lands on the right page with the match highlighted.
"""

from __future__ import annotations

import os
import threading
import time
from itertools import pairwise
from typing import Any

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QApplication

from offline_analyzer.core.errors import ModelNotAvailableError
from offline_analyzer.core.models import SearchMode
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.search import SearchScreen, snippet_spans
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.tokens import RAMP

MSA = "Master Services Agreement — Redline v4.pdf"
LEASE = "عقد إيجار المستودع الرئيسي — المراجعة الثانية.pdf"


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.show()
    qtbot.waitExposed(shell)
    shell.go(ScreenId.SEARCH)
    return shell


def _search(screen: SearchScreen, qtbot, text: str, mode: str = "Hybrid") -> None:  # type: ignore[no-untyped-def]
    screen.mode.blockSignals(True)
    screen.mode.set_current(mode)
    screen.mode.blockSignals(False)
    screen.search_for(text)
    qtbot.waitUntil(lambda: not screen.searching, timeout=5000)


def _open(screen: SearchScreen, qtbot, title: str) -> None:  # type: ignore[no-untyped-def]
    row = next(i for i, r in enumerate(screen._results) if r.title == title)
    screen.list.setCurrentRow(row)
    qtbot.waitUntil(lambda: screen.pane.title.text() == title)


def _slow(screen: SearchScreen, seconds: float) -> list[str]:
    """Make every search take `seconds`, and record the queries it was asked."""
    service = screen._services.search
    real = service.search
    asked: list[str] = []

    def slow(query: str, **kwargs: Any) -> Any:
        asked.append(query)
        time.sleep(seconds)
        return real(query, **kwargs)

    service.search = slow  # type: ignore[method-assign]
    return asked


# --- done when: typing never blocks the window --------------------------------------


def test_typing_never_blocks_while_searches_run(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    asked = _slow(screen, 1.0)
    ticks: list[float] = []
    heartbeat = QTimer()
    heartbeat.timeout.connect(lambda: ticks.append(time.monotonic()))
    heartbeat.start(50)

    screen.field.setFocus()
    for letter in "indemnity":
        qtbot.keyClicks(screen.field, letter)
        qtbot.wait(30)  # typing at speed, faster than the debounce
    qtbot.waitUntil(lambda: bool(asked))
    qtbot.waitUntil(lambda: not screen.searching, timeout=5000)
    heartbeat.stop()

    gaps = [later - earlier for earlier, later in pairwise(ticks)]
    assert max(gaps) < 0.25, f"the window stalled for {max(gaps):.2f}s"
    # One search for the word, not one per letter.
    assert asked == ["indemnity"]
    assert screen.state is ScreenState.READY


def test_previous_results_stay_while_a_new_search_runs(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Words")
    before = screen.list.count()
    assert before > 0
    _slow(screen, 0.6)
    screen.search_for("liability")
    assert screen.searching
    assert screen.state is ScreenState.READY
    assert screen.list.count() == before  # still there
    assert screen._busy.isVisibleTo(screen)
    qtbot.waitUntil(lambda: not screen.searching, timeout=5000)
    assert not screen._busy.isVisibleTo(screen)


def test_an_older_answer_never_replaces_a_newer_one(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    service = screen._services.search
    real = service.search
    release = threading.Event()

    def search(query: str, **kwargs: Any) -> Any:
        if query == "indemnity":
            release.wait(5)  # the first question answers last
        return real(query, **kwargs)

    service.search = search  # type: ignore[method-assign]
    screen.mode.set_current("Words")
    screen.search_for("indemnity")
    screen.search_for("liability")
    qtbot.waitUntil(lambda: not screen.searching, timeout=5000)
    release.set()
    qtbot.wait(300)
    assert screen._last is not None and screen._last.query == "liability"


def test_cancel_keeps_the_results_on_screen(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Words")
    before = screen.list.count()
    _slow(screen, 1.0)
    screen.search_for("cover")
    screen.cancel_search()
    assert not screen.searching
    qtbot.wait(1200)
    assert screen.list.count() == before
    assert screen._last is not None and screen._last.query == "indemnity"


# --- done when: opening a result lands on the right page, highlighted ----------------


def _format_at(screen: SearchScreen, position: int) -> QTextCharFormat:
    cursor = QTextCursor(screen.pane.reader.document())
    cursor.setPosition(position + 1)
    return cursor.charFormat()


def test_opening_a_result_lands_on_its_page_with_the_match_highlighted(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Words")
    _open(screen, qtbot, MSA)

    pane = screen.pane
    assert pane.page_label.text() == "Page 28 of 61"
    assert "12.3  The Supplier shall indemnify" in pane.reader.toPlainText()
    start, end = pane.current_hit() or (0, 0)
    assert pane.reader.toPlainText()[start:end].lower() == "indemnity"
    assert _format_at(screen, start).background().color() == QColor(RAMP.accent_300)
    assert not pane.reader.textCursor().hasSelection()


def test_stepping_through_the_hits_on_a_page(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Words")
    _open(screen, qtbot, MSA)
    pane = screen.pane
    assert pane.hit_label.text() == "Hit 1 of 2 on this page"
    assert not pane.previous.isEnabled()
    first = pane.current_hit()
    pane.next.click()
    assert pane.hit_label.text() == "Hit 2 of 2 on this page"
    assert not pane.next.isEnabled()
    assert first is not None
    # The one left behind is back to an ordinary match.
    assert _format_at(screen, first[0]).background().color() != QColor(RAMP.accent_300)


def test_a_meaning_only_hit_highlights_its_passage(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Meaning")
    _open(screen, qtbot, LEASE)
    assert screen.pane.hit_label.text() == "Found by meaning: passage highlighted"
    assert screen.pane.current_hit() is not None


def test_doubted_ocr_words_are_underlined(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Meaning")
    _open(screen, qtbot, "تقرير التدقيق الداخلي ٢٠٢٥ (نسخة ممسوحة).pdf")
    text = screen.pane.reader.toPlainText()
    fmt = _format_at(screen, text.index("إشعار"))
    assert fmt.underlineStyle() == QTextCharFormat.UnderlineStyle.WaveUnderline
    assert screen.pane.doubt_note.isVisibleTo(screen)


# --- done when: Arabic reads right to left --------------------------------------------


def test_arabic_results_read_right_to_left(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Meaning")
    row = next(i for i, r in enumerate(screen._results) if r.title == LEASE)
    snippets = [w for w in screen._rows[row].findChildren(type(screen.pane.title)) if w.wordWrap()]
    assert snippets[0].layoutDirection() == Qt.LayoutDirection.RightToLeft

    _open(screen, qtbot, LEASE)
    assert screen.pane.title.layoutDirection() == Qt.LayoutDirection.RightToLeft
    first = screen.pane.reader.document().begin()
    assert first.blockFormat().layoutDirection() == Qt.LayoutDirection.RightToLeft


# --- filters, empty, error --------------------------------------------------------------


def test_filters_narrow_the_search(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    qtbot.waitUntil(lambda: bool(screen.category_filter._options))  # from the library
    _search(screen, qtbot, "indemnity", "Meaning")
    screen.language_filter.set_selected(["Arabic"])
    qtbot.waitUntil(lambda: not screen.searching, timeout=5000)
    assert screen.filters().languages == ["ar"]
    assert screen._results and all(r.language == "ar" for r in screen._results)
    assert screen.clear_filters.isEnabled()

    screen.clear_filters.click()
    qtbot.waitUntil(lambda: not screen.searching, timeout=5000)
    assert screen.filters().languages == []
    assert not screen.clear_filters.isEnabled()
    assert any(r.language == "en" for r in screen._results)


def test_nothing_found_offers_search_by_meaning(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "zzqx", "Words")
    assert screen.state is ScreenState.EMPTY
    spec = screen._nothing_found()
    assert spec.primary is not None and spec.primary.label == "Search by meaning instead"
    spec.primary.run()
    assert screen.mode.current() == "Meaning"


def test_a_failed_search_explains_itself(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen

    def broken(query: str, **kwargs: Any) -> Any:
        raise ModelNotAvailableError("Embedding weights not found: models/qwen3-embed.gguf")

    screen._services.search.search = broken  # type: ignore[method-assign]
    screen.search_for("indemnity")
    qtbot.waitUntil(lambda: screen.state is ScreenState.ERROR, timeout=5000)
    assert screen.problem is not None and screen.problem.title == "A model is missing"


# --- the actions --------------------------------------------------------------------------


def test_open_in_documents_lands_on_the_page_with_the_match(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Words")
    _open(screen, qtbot, MSA)
    screen.pane.open_button.click()

    assert window.current_screen().screen_id is ScreenId.DOCUMENTS
    documents = window.documents_screen
    text = documents.text_tab
    qtbot.waitUntil(lambda: text.page_label.text() == "Page 28 of 61", timeout=5000)
    assert documents.tabs.current() == "Text"
    assert documents.title.text() == MSA
    start, end = text.page.current_hit() or (0, 0)
    assert text.page.page_text()[start:end].lower() == "indemnity"
    assert text.page.hit_count == 2


def test_save_this_search(window: MainWindow, qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Words")
    from PySide6.QtWidgets import QInputDialog

    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Indemnity review", True))
    screen._save.click()
    service = screen._services.search
    qtbot.waitUntil(lambda: any(s.name == "Indemnity review" for s in service.saved_searches()))
    saved = service.saved_search("Indemnity review")
    assert saved is not None and saved.query == "indemnity" and saved.mode is SearchMode.KEYWORD


def test_export_results_opens_export_scoped_to_exactly_the_results(
    window: MainWindow, qtbot
) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "indemnity", "Words")
    screen._export.click()

    export = window.export_screen
    assert window.current_screen() is export
    assert export.scope.current() == "Search results"
    assert export._results == list(dict.fromkeys(r.document_id for r in screen._results))
    assert "found for “indemnity”" in export.scope_note.text()


# --- snippets -------------------------------------------------------------------------------


def test_snippet_markers_become_spans() -> None:
    text, spans = snippet_spans("the [indemnity] clause and [Indemnity]", "x")
    assert text == "the indemnity clause and Indemnity"
    assert [text[s:e] for s, e in spans] == ["indemnity", "Indemnity"]


def test_unmarked_snippets_mark_the_query_words() -> None:
    text, spans = snippet_spans("Professional indemnity cover", "indemnity cover")
    assert [text[s:e] for s, e in spans] == ["indemnity", "cover"]


# --- Find-style matching: letters anywhere, match case, whole words ------------------

MINUTES = "Board Minutes — 14 May 2026.docx"


def _highlights(screen: SearchScreen) -> list[str]:
    text = screen.pane.reader.page_text()
    return [text[start:end] for start, end in screen.pane.reader._hits]


def test_letters_typed_match_inside_words(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "vend", "Words")
    assert MINUTES in [r.title for r in screen._results]
    _open(screen, qtbot, MINUTES)
    # "Vendor risk" and "vendor portfolio": exactly the letters typed are marked.
    assert _highlights(screen) == ["Vend", "vend"]


def test_match_case(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    screen.match_case.setChecked(True)
    _search(screen, qtbot, "Vend", "Words")
    _open(screen, qtbot, MINUTES)
    assert _highlights(screen) == ["Vend"]
    assert screen.count.text().endswith("· match case")


def test_match_whole_word(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    screen.whole_word.setChecked(True)
    _search(screen, qtbot, "vend", "Words")
    assert screen.state is ScreenState.EMPTY  # "vend" is not a word anywhere
    _search(screen, qtbot, "vendor", "Words")
    assert MINUTES in [r.title for r in screen._results]


def test_the_toggles_answer_to_their_shortcuts(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    screen.field.setFocus()
    qtbot.keyClick(screen.field, Qt.Key.Key_C, Qt.KeyboardModifier.AltModifier)
    qtbot.keyClick(screen.field, Qt.Key.Key_W, Qt.KeyboardModifier.AltModifier)
    assert screen.match_case.isChecked() and screen.whole_word.isChecked()
    assert screen.match_case.toolTip() == "Match case (Alt+C): on"


def test_meaning_search_does_not_use_the_toggles(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    # Clicked, as a person would: a click on a segment once changed nothing.
    segments = {segment.text(): segment for segment in screen.mode.segments()}
    qtbot.mouseClick(segments["Meaning"], Qt.MouseButton.LeftButton)
    assert not screen.match_case.isEnabled() and not screen.whole_word.isEnabled()
    assert "not used by Meaning search" in screen.whole_word.toolTip()
    qtbot.mouseClick(segments["Words"], Qt.MouseButton.LeftButton)
    assert screen.match_case.isEnabled()


def test_a_saved_search_keeps_its_toggles(window: MainWindow, qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QInputDialog

    screen = window.search_screen
    screen.match_case.setChecked(True)
    _search(screen, qtbot, "Vend", "Words")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Vendors", True))
    screen._save.click()
    service = screen._services.search
    qtbot.waitUntil(lambda: service.saved_search("Vendors") is not None)
    saved = service.saved_search("Vendors")
    assert saved is not None and saved.match.case_sensitive and not saved.match.whole_word


def test_a_file_found_by_name_says_so_and_marks_its_title(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.search_screen
    _search(screen, qtbot, "insurance", "Words")
    _open(screen, qtbot, "Insurance Renewal Schedule 2026.pdf")
    [result] = screen._results
    assert [(s.start, s.end) for s in result.title_matches] == [(0, 9)]
    assert screen.pane.hit_label.text() == "Found by its file name"
    assert screen.pane.current_hit() is None  # nothing tinted on the page
