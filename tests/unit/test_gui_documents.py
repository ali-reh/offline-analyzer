"""The Documents screen (OA-35), on the demo library through the real services.

Done when: a scanned page shows its OCR confidence and marks the words it doubted,
Arabic pages read right to left, and a correction saves and is searchable. Then the
review: a doubtful word is selected and asked about -- keep it or change it -- and
Review the text walks the words, with Go back and Done.
"""

from __future__ import annotations

import os
import re

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from offline_analyzer.core.models import SearchMode
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.documents import DocumentsScreen
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.tokens import COLOR
from offline_analyzer.interfaces.gui.widgets import InlineBanner, Status, StatusPill, Tag

AUDIT = "تقرير التدقيق الداخلي ٢٠٢٥ (نسخة ممسوحة).pdf"
LEASE = "عقد إيجار المستودع الرئيسي — المراجعة الثانية.pdf"
MSA = "Master Services Agreement — Redline v4.pdf"
DOUBTED, FIXED = "إشعارٍ", "إخطارٍ"
#: The signature letter, read at 61%: it needs review, for two doubtful words.
LETTER = "خطاب تفويض بالتوقيع (صورة ممسوحة).jpg"
FIRST, SECOND = "الحطاب", "يحوز"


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
    shell.go(ScreenId.DOCUMENTS)
    qtbot.waitUntil(lambda: bool(shell.documents_screen._rows), timeout=5000)
    return shell


def _open(screen: DocumentsScreen, qtbot, title: str, page: int = 1) -> None:  # type: ignore[no-untyped-def]
    document = next(r for r in screen._rows if r.title == title)
    screen.open_at(document.id, page, [])
    qtbot.waitUntil(lambda: screen.title.text() == title, timeout=5000)
    if page > 1:
        qtbot.waitUntil(
            lambda: screen.text_tab.page_label.text().startswith(f"Page {page} "), timeout=5000
        )


def _format_at(screen: DocumentsScreen, position: int) -> QTextCharFormat:
    cursor = QTextCursor(screen.text_tab.page.document())
    cursor.setPosition(position + 1)
    return cursor.charFormat()


def _tags(widget: object) -> list[str]:
    """Tags and pills are painted, not labels: they carry their text as a name."""
    return [tag.accessibleName() for tag in widget.findChildren(Tag)]  # type: ignore[attr-defined]


def _texts(widget: object) -> str:
    return " ".join(
        label.text()
        for label in widget.findChildren(QLabel)  # type: ignore[attr-defined]
        if label.isVisibleTo(widget)  # type: ignore[arg-type]
    )


# --- done when: a scanned page shows its OCR confidence and marks its doubts ------------


def test_a_scanned_page_marks_the_words_the_ocr_doubted(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    tab = screen.text_tab
    assert tab.ocr_label.text() == "OCR 84%"
    assert "OCR 84%" in _tags(screen)
    fmt = _format_at(screen, tab.page.page_text().index(DOUBTED))
    # A warning: tinted, and underlined so it does not rest on color alone.
    assert fmt.background().color().name().upper() == COLOR.doubt
    assert fmt.underlineStyle() == QTextCharFormat.UnderlineStyle.WaveUnderline
    assert "Marked words are ones the OCR was unsure of (1 on this page)" in tab.note.text()
    assert tab.review.text() == "Review 1 word"
    assert not tab.panel.isVisibleTo(screen)


def test_a_page_with_a_text_layer_says_so(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, MSA, page=28)
    assert screen.text_tab.ocr_label.text() == "No OCR needed"
    assert not screen.text_tab.review.isVisibleTo(screen)


# --- done when: Arabic pages read right to left -----------------------------------------


def test_arabic_pages_read_right_to_left(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, LEASE, page=3)
    first = screen.text_tab.page.document().begin()
    assert first.blockFormat().layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert screen.title.layoutDirection() == Qt.LayoutDirection.RightToLeft


# --- a word: select it, then keep it or change it ----------------------------------------


def _pick(screen: DocumentsScreen, word: str, *, by_keyboard: bool = False) -> None:
    start = screen.text_tab.page.page_text().index(word)
    screen.text_tab.page.word_picked.emit(start, start + len(word), word, by_keyboard)


def test_clicking_a_doubtful_word_selects_it_and_asks_about_it(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    tab = screen.text_tab
    _pick(screen, DOUBTED)

    panel = tab.panel
    assert panel.isVisibleTo(screen)
    assert panel.property("doubtful") is True
    assert panel.title.text() == "Is this word right?"
    assert f"The OCR read “{DOUBTED}” and was only 41% sure" in panel.question.text()
    assert panel.keep.isVisibleTo(screen) and panel.keep.isEnabled()
    assert panel.field.text() == DOUBTED
    assert not panel.change.isEnabled()  # nothing changed yet
    assert panel.hint.text() == "Type the right word to change it, or keep it as read."
    assert not tab.footer.isVisibleTo(screen)  # the panel takes the note's place
    # Selected: the strongest mark, over the warning.
    fmt = _format_at(screen, tab.page.page_text().index(DOUBTED))
    assert fmt.background().color().name().upper() == COLOR.accent


def test_changing_a_word_saves_and_is_searchable(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    search = window.services.search
    _open(screen, qtbot, AUDIT, page=41)
    assert not search.search(FIXED, mode=SearchMode.KEYWORD)
    tab = screen.text_tab

    _pick(screen, DOUBTED)
    tab.panel.field.setText(FIXED)
    assert tab.panel.change.isEnabled()
    assert tab.panel.hint.text() == f"Enter changes “{DOUBTED}” to “{FIXED}”."
    tab.panel.change.click()
    qtbot.waitUntil(lambda: FIXED in tab.page.page_text(), timeout=5000)

    page = window.services.documents.get_page("demo-audit", 41)
    assert page is not None and page.corrected and page.corrected_by == "Demo reviewer"
    assert DOUBTED not in page.text
    [hit] = search.search(FIXED, mode=SearchMode.KEYWORD)
    assert (hit.document_id, hit.page) == ("demo-audit", 41)
    assert not tab.panel.isVisibleTo(screen)
    assert tab.page.doubts == []  # the fixed word is no longer in doubt
    bar = tab.save_bar
    assert bar.isVisibleTo(screen)
    assert bar.status.text() == "Unsaved changes on page 41."
    assert bar.undo.isVisibleTo(screen) and bar.save.isVisibleTo(screen)

    bar.undo.click()
    qtbot.waitUntil(lambda: DOUBTED in tab.page.page_text(), timeout=5000)
    assert not search.search(FIXED, mode=SearchMode.KEYWORD)
    # Undo brings the doubt back with the word, and there is nothing left to save.
    assert len(tab.page.doubts) == 1
    assert not bar.isVisibleTo(screen)


# --- save: a checkpoint Undo goes back to, and not past ------------------------------------


def _change(screen: DocumentsScreen, qtbot, word: str, to: str) -> None:  # type: ignore[no-untyped-def]
    _pick(screen, word)
    screen.text_tab.panel.field.setText(to)
    screen.text_tab.panel.change.click()
    qtbot.waitUntil(lambda: to in screen.text_tab.page.page_text(), timeout=5000)


def test_save_asks_first_then_makes_the_changes_permanent(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    _change(screen, qtbot, DOUBTED, FIXED)
    bar = screen.text_tab.save_bar

    bar.save.click()
    assert bar.confirming
    assert bar.status.text() == "Save the changes on page 41? Once saved, they can't be undone."
    assert not bar.undo.isVisibleTo(screen)
    assert window.focusWidget() is bar.confirm
    page = window.services.documents.get_page("demo-audit", 41)
    assert page is not None and page.unsaved  # nothing saved until confirmed

    bar.confirm.click()
    qtbot.waitUntil(lambda: not bar.isVisibleTo(screen), timeout=5000)
    page = window.services.documents.get_page("demo-audit", 41)
    assert page is not None and not page.unsaved and page.saved_by == "Demo reviewer"
    assert FIXED in page.text
    assert screen.text_tab.note.text().endswith("Saved by Demo reviewer.")


def test_cancel_keeps_the_changes_unsaved(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    _change(screen, qtbot, DOUBTED, FIXED)
    bar = screen.text_tab.save_bar
    bar.save.click()
    bar.cancel.click()
    assert not bar.confirming and bar.undo.isVisibleTo(screen)
    bar.save.click()
    qtbot.keyClick(bar.confirm, Qt.Key.Key_Escape)
    assert not bar.confirming
    page = window.services.documents.get_page("demo-audit", 41)
    assert page is not None and page.unsaved


def test_undo_goes_back_to_the_last_save_not_past_it(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    tab = screen.text_tab
    _change(screen, qtbot, DOUBTED, FIXED)
    tab.save_bar.save.click()
    tab.save_bar.confirm.click()
    qtbot.waitUntil(lambda: not tab.save_bar.isVisibleTo(screen), timeout=5000)

    _change(screen, qtbot, "مسبق", "مسبقاً")
    assert tab.save_bar.isVisibleTo(screen)
    tab.save_bar.undo.click()
    qtbot.waitUntil(lambda: "مسبقاً" not in tab.page.page_text(), timeout=5000)

    # Back to the save: the saved fix stays, only the later change is gone.
    assert FIXED in tab.page.page_text()
    assert not tab.save_bar.isVisibleTo(screen)
    search = window.services.search
    assert search.search(FIXED, mode=SearchMode.KEYWORD)


def _reviewed(window: MainWindow) -> bool:
    summary = window.services.documents.get_summary("demo-authorisation")
    return summary is not None and not summary.needs_review


def test_saving_a_document_under_review_marks_it_reviewed(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, LETTER)  # needs review
    screen.tabs.set_current("Text")
    qtbot.waitUntil(lambda: screen.text_tab.page.doubts != [], timeout=5000)
    _change(screen, qtbot, SECOND, "يجوز")
    bar = screen.text_tab.save_bar

    assert bar.isVisibleTo(screen) and bar.save.isEnabled()  # never switched off
    assert bar.status.text() == "Unsaved changes on page 1."
    bar.save.click()
    assert bar.status.text() == (
        "Save the changes on page 1 and mark the document as reviewed? "
        "Once saved, they can't be undone."
    )
    bar.confirm.click()

    qtbot.waitUntil(lambda: _reviewed(window), timeout=5000)
    # The database first, then the screen: wait for the row, not just the record.
    qtbot.waitUntil(
        lambda: next(r for r in screen._shown if r.title == LETTER).status is Status.ANALYZED,
        timeout=5000,
    )
    qtbot.waitUntil(lambda: not bar.isVisibleTo(screen), timeout=5000)
    page = window.services.documents.get_page("demo-authorisation", 1)
    assert page is not None and not page.unsaved and "يجوز" in page.text


def test_save_in_the_middle_of_a_review_is_done_too(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _review_from_the_summary(screen, qtbot)
    tab = screen.text_tab
    tab.panel.keep.click()
    tab.panel.confirm.click()
    qtbot.waitUntil(lambda: tab.review_bar.progress.text() == "Word 1 of 1", timeout=5000)
    tab.panel.closed.emit()  # the panel away, the save bar in view

    tab.save_bar.save.click()
    tab.save_bar.confirm.click()
    qtbot.waitUntil(lambda: _reviewed(window), timeout=5000)
    qtbot.waitUntil(lambda: not tab.review_bar.isVisibleTo(screen), timeout=5000)
    assert screen.tabs.current() == "Summary"  # where Done would have gone


def test_unsaved_changes_are_still_there_after_leaving(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    _change(screen, qtbot, DOUBTED, FIXED)
    _open(screen, qtbot, MSA)
    _open(screen, qtbot, AUDIT, page=2)
    qtbot.waitUntil(lambda: screen.text_tab.save_bar.isVisibleTo(screen), timeout=5000)
    assert screen.text_tab.save_bar.status.text() == "Unsaved changes on page 41."


def test_keeping_a_word_stops_marking_it(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    tab = screen.text_tab
    before = tab.page.page_text()

    _pick(screen, DOUBTED)
    tab.panel.keep.click()
    tab.panel.confirm.click()
    qtbot.waitUntil(lambda: not tab.page.doubts, timeout=5000)

    assert tab.page.page_text() == before  # the text did not change
    fmt = _format_at(screen, before.index(DOUBTED))
    assert fmt.underlineStyle() == QTextCharFormat.UnderlineStyle.NoUnderline
    assert not tab.panel.isVisibleTo(screen)
    assert not tab.review.isVisibleTo(screen)  # nothing left to review
    page = window.services.documents.get_page("demo-audit", 41)
    assert page is not None and page.corrected_by == "Demo reviewer"


def test_its_correct_asks_to_confirm_before_saving(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    panel = screen.text_tab.panel
    _pick(screen, DOUBTED)
    panel.keep.click()

    assert panel.confirming
    assert panel.title.text() == "Keep this word as read?"
    assert (
        f"The word “{DOUBTED}” will be kept as read and no longer marked for review. "
        "You can undo this later."
    ) == panel.question.text()
    # An English sentence around an Arabic word still reads left to right.
    assert panel.question.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert panel.confirm.text() == "Keep word" and panel.cancel.text() == "Cancel"
    assert not panel.field.isVisibleTo(screen)
    assert window.focusWidget() is panel.confirm
    # Nothing is saved until it is confirmed.
    page = window.services.documents.get_page("demo-audit", 41)
    assert page is not None and not page.corrected


def test_cancel_goes_back_to_the_question(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    panel = screen.text_tab.panel
    _pick(screen, DOUBTED)

    panel.keep.click()
    panel.cancel.click()
    assert not panel.confirming
    assert panel.title.text() == "Is this word right?"
    assert panel.field.isVisibleTo(screen) and panel.field.text() == DOUBTED

    panel.keep.click()
    qtbot.keyClick(panel.confirm, Qt.Key.Key_Escape)  # Esc goes back, not away
    assert panel.isVisibleTo(screen) and not panel.confirming
    page = window.services.documents.get_page("demo-audit", 41)
    assert page is not None and not page.corrected


def test_enter_then_enter_keeps_an_unchanged_doubtful_word(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    tab = screen.text_tab
    _pick(screen, DOUBTED)
    qtbot.keyClick(tab.panel.field, Qt.Key.Key_Return)
    assert tab.panel.confirming  # the first Enter asks
    qtbot.keyClick(tab.panel.confirm, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: not tab.page.doubts, timeout=5000)


def test_escape_closes_the_panel_without_an_answer(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    tab = screen.text_tab
    _pick(screen, DOUBTED)
    qtbot.keyClick(tab.panel.field, Qt.Key.Key_Escape)

    assert not tab.panel.isVisibleTo(screen)
    assert tab.page.selected is None
    fmt = _format_at(screen, tab.page.page_text().index(DOUBTED))
    assert fmt.background().color().name().upper() == COLOR.doubt  # still in doubt
    page = window.services.documents.get_page("demo-audit", 41)
    assert page is not None and not page.corrected


def test_any_word_can_be_changed(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, MSA, page=28)
    panel = screen.text_tab.panel
    _pick(screen, "Supplier")
    assert panel.title.text() == "Change this word"
    assert panel.question.text() == "The text has “Supplier”. Type what the page shows instead."
    assert not panel.keep.isVisibleTo(screen)  # nothing was in doubt to keep


def test_a_word_can_be_picked_with_the_keyboard(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, AUDIT, page=41)
    tab = screen.text_tab
    page = tab.page
    cursor = QTextCursor(page.document())
    cursor.setPosition(page.page_text().index(DOUBTED) + 1)
    page.setTextCursor(cursor)
    assert not tab.panel.isVisibleTo(screen)  # moved by the program: not a pick
    page.setFocus()
    qtbot.keyClick(page, Qt.Key.Key_Right)
    assert tab.panel.isVisibleTo(screen)
    assert tab.panel.field.text() == DOUBTED
    assert window.focusWidget() is page  # the arrow keys keep moving through the page


# --- review the text: word by word, then Done or Go back ------------------------------------


def _review_from_the_summary(screen: DocumentsScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    _open(screen, qtbot, LETTER)
    banner = screen.summary_tab.findChild(InlineBanner)
    assert banner is not None
    [review] = [b for b in banner.findChildren(QPushButton) if b.text() == "Review the text"]
    review.click()
    qtbot.waitUntil(lambda: screen.text_tab.panel.isVisibleTo(screen), timeout=5000)


def test_a_doubtful_document_asks_to_be_checked(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, LETTER)
    text = _texts(screen.summary_tab)
    assert "Check this one" in text
    assert "The OCR was unsure of 2 words in this document" in text


def test_review_starts_at_the_first_doubtful_word(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _review_from_the_summary(screen, qtbot)
    tab = screen.text_tab
    assert screen.tabs.current() == "Text"
    assert tab.review_bar.isVisibleTo(screen)
    assert tab.review_bar.progress.text() == "Word 1 of 2"
    assert tab.panel.field.text() == FIRST
    assert window.focusWidget() is tab.panel.field  # type the fix, or Enter to keep it
    assert not tab.review.isVisibleTo(screen)


def test_each_answer_moves_on_and_done_takes_it_out_of_needs_review(
    window: MainWindow, qtbot
) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _review_from_the_summary(screen, qtbot)
    tab, bar = screen.text_tab, screen.text_tab.review_bar

    tab.panel.keep.click()  # read wrong -- but kept, for this test
    tab.panel.confirm.click()
    qtbot.waitUntil(lambda: bar.progress.text() == "Word 1 of 1", timeout=5000)
    assert tab.panel.field.text() == SECOND

    tab.panel.field.setText("يجوز")
    qtbot.keyClick(tab.panel.field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bar.progress.text() == "All words checked", timeout=5000)
    assert "يجوز" in tab.page.page_text()
    assert not tab.panel.isVisibleTo(screen)

    bar.done.click()
    qtbot.waitUntil(lambda: not bar.isVisibleTo(screen), timeout=5000)
    # The changes are not saved yet: Done stays on the text, where Save is -- and
    # now can be pressed.
    assert screen.tabs.current() == "Text"
    assert tab.save_bar.isVisibleTo(screen) and tab.save_bar.save.isEnabled()
    assert "Check this one" not in _texts(screen.summary_tab)
    # The header's pill (an earlier one may linger until Qt deletes it).
    assert any(p.status is Status.ANALYZED for p in screen.findChildren(StatusPill))
    row = next(r for r in screen._shown if r.title == LETTER)
    assert row.status is Status.ANALYZED
    assert screen.table.selected_row() == screen._shown.index(row)  # still selected
    summary = window.services.documents.get_summary("demo-authorisation")
    assert summary is not None and not summary.needs_review


def test_next_and_previous_word_go_round_the_document(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _review_from_the_summary(screen, qtbot)
    bar, panel = screen.text_tab.review_bar, screen.text_tab.panel
    bar.next.click()
    assert (panel.field.text(), bar.progress.text()) == (SECOND, "Word 2 of 2")
    bar.next.click()
    assert panel.field.text() == FIRST
    bar.previous.click()
    assert panel.field.text() == SECOND


def test_go_back_leaves_the_review_without_finishing_it(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _review_from_the_summary(screen, qtbot)
    screen.text_tab.review_bar.back.click()

    assert screen.tabs.current() == "Summary"
    assert not screen.text_tab.review_bar.isVisibleTo(screen)
    assert "Check this one" in _texts(screen.summary_tab)
    summary = window.services.documents.get_summary("demo-authorisation")
    assert summary is not None and summary.needs_review


# --- the Summary and Entities tabs ----------------------------------------------------------


def test_clicking_a_tab_shows_it(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    # The bug this guards: a click lit the segment up but never switched the tab.
    screen = window.documents_screen
    _open(screen, qtbot, LEASE)
    segments = {segment.text(): segment for segment in screen.tabs.segments()}
    for name, tab in (
        ("Text", screen.text_tab),
        ("Entities", screen.people_tab),
        ("Summary", screen.summary_tab),
    ):
        qtbot.mouseClick(segments[name], Qt.MouseButton.LeftButton)
        assert screen.tabs.current() == name
        assert screen._tab_pages.currentWidget() is tab


def test_the_summary_tab(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, MSA)
    text = _texts(screen.summary_tab)
    assert "A redlined services agreement" in text
    assert "Liability capped at twelve months of fees" in text
    assert "Contracts · 92% sure" in text
    assert "liability cap" in _tags(screen.summary_tab)


def test_the_people_tab_opens_the_entities_screen(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot, LEASE)
    screen.tabs.set_current("Entities")
    people = screen.people_tab
    names = [people._people[i].entity.canonical_name for i in range(len(people._people))]
    assert "Al-Mutawa Trading Company" in names
    people.table.select_row(names.index("Al-Mutawa Trading Company"))
    people.open_button.click()
    assert window.current_screen().screen_id is ScreenId.ENTITIES
    entities = window.entities_screen
    qtbot.waitUntil(lambda: entities.table.selected_row() is not None, timeout=5000)
    assert entities._rows[entities.table.selected_row() or 0].name == "Al-Mutawa Trading Company"


# --- filters ---------------------------------------------------------------------------------


def test_filters_narrow_the_table(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    everything = len(screen._shown)
    screen.type_filter.set_selected(["Word"])
    assert screen._shown and all(r.kind == "Word" for r in screen._shown)
    assert re.fullmatch(rf"{len(screen._shown)} of {everything} documents", screen.count.text())
    screen.status_filter.set_selected(["Needs review"])
    assert screen._shown == []
    screen.clear_filters.click()
    assert len(screen._shown) == everything
    assert not screen.clear_filters.isEnabled()


# --- refresh ------------------------------------------------------------------------------------


def test_double_clicking_documents_in_the_rail_starts_it_over(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    """No filters, the top of the list, and the library read again."""
    from datetime import UTC, datetime
    from pathlib import Path

    from offline_analyzer.core.models import Document, FileType

    screen = window.documents_screen
    everything = len(screen._rows)
    screen.type_filter.set_selected(["Word"])
    assert len(screen._shown) < everything
    window.services.documents.save_document(
        Document(
            path=Path("C:/intake/Fresh import.pdf"),
            sha256="fresh-import",
            file_type=FileType.PDF,
            size_bytes=1,
            modified_at=datetime(2026, 9, 29, tzinfo=UTC),
            title="Fresh import.pdf",
        )
    )
    window.go(ScreenId.SEARCH)  # from anywhere

    # Documents → All documents: every document, filters cleared.
    window.run_command("documents")

    assert window.current_screen() is screen
    qtbot.waitUntil(lambda: len(screen._rows) == everything + 1, timeout=5000)
    assert len(screen._shown) == everything + 1  # no filter left
    assert not screen.clear_filters.isEnabled()
    assert screen.table.verticalScrollBar().value() == 0


def test_going_back_with_ctrl_2_keeps_the_filters(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    screen.type_filter.set_selected(["Word"])
    shown = len(screen._shown)
    window.go(ScreenId.SEARCH)
    window.go(ScreenId.DOCUMENTS)  # Ctrl+2
    assert window.current_screen() is screen and len(screen._shown) == shown


def test_refresh_reads_the_library_again_and_keeps_the_open_document(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    from datetime import UTC, datetime
    from pathlib import Path

    from offline_analyzer.core.models import Document, FileType

    screen = window.documents_screen
    _open(screen, qtbot, MSA)
    before = len(screen._rows)
    # Imported while the screen was open.
    window.services.documents.save_document(
        Document(
            path=Path("C:/intake/Fresh import.pdf"),
            sha256="fresh-import",
            file_type=FileType.PDF,
            size_bytes=1,
            modified_at=datetime(2026, 9, 29, tzinfo=UTC),
            title="Fresh import.pdf",
        )
    )
    assert "Fresh import.pdf" not in {r.title for r in screen._rows}

    screen.refresh_button.click()
    qtbot.waitUntil(lambda: len(screen._rows) == before + 1, timeout=5000)
    assert "Fresh import.pdf" in {r.title for r in screen._rows}
    qtbot.waitUntil(lambda: screen.table.selected_row() is not None, timeout=5000)
    assert screen._shown[screen.table.selected_row() or 0].title == MSA  # still open
    assert screen.title.text() == MSA
