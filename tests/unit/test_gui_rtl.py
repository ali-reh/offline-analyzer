"""The Arabic and right-to-left pass (OA-42), on the Arabic demo documents.

Done when: every screen is reviewed with the Arabic demo documents, with no clipped or
mis-aligned text. The screenshots are in docs/ui/rtl/ (scripts/rtl_screenshots.py);
this is the part a machine can hold the screens to, every run:

* every visible piece of Arabic reads right to left, aligned to its leading edge,
  and is either whole or cut with "…" and the whole text in its tooltip;
* an Arabic file name is laid out the same way wherever it appears: alone, in a
  table cell, or inside an English sentence ("Reading …", "…, page 3");
* a path stays a left-to-right path, with its Arabic folders in order.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QTextCharFormat, QTextLayout, QTextOption
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem, QWidget

from offline_analyzer.interfaces.gui.demo_data import DEMO_FOLDER, demo_services
from offline_analyzer.interfaces.gui.screens.entities import initials
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.fonts import font
from offline_analyzer.interfaces.gui.theme.tokens import TYPE
from offline_analyzer.interfaces.gui.widgets import (
    Column,
    DataTable,
    Label,
    LinkButton,
    display_path,
    is_rtl,
    isolate,
)
from offline_analyzer.interfaces.gui.widgets.text import FSI, PDI, has_rtl

LEASE = "demo-lease"
LEASE_NAME = "عقد إيجار المستودع الرئيسي — المراجعة الثانية.pdf"


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


# --- where the parts of a line land -----------------------------------------------------------

_COLOURS = (QColor(255, 0, 0), QColor(0, 160, 0), QColor(0, 0, 255))


def _left_to_right(text: str, parts: list[str], direction: Qt.LayoutDirection) -> list[str]:
    """`parts` in the order they are drawn, left to right: each is drawn in its own
    colour and found again in the pixels, so this is what a person would see."""
    layout = QTextLayout(text, font(TYPE.title))
    option = QTextOption()
    option.setTextDirection(direction)
    layout.setTextOption(option)
    ranges = []
    for part, colour in zip(parts, _COLOURS, strict=False):
        r = QTextLayout.FormatRange()
        r.start, r.length = text.index(part), len(part)
        fmt = QTextCharFormat()
        fmt.setForeground(colour)
        r.format = fmt
        ranges.append(r)
    layout.setFormats(ranges)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(2000)
    layout.endLayout()
    image = QImage(2000, 60, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    layout.draw(painter, QPointF(0, 0))
    painter.end()
    xs: dict[str, list[int]] = {part: [] for part in parts}
    for y in range(0, image.height(), 2):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            for part, colour in zip(parts, _COLOURS, strict=False):
                close = abs(c.red() - colour.red()) + abs(c.green() - colour.green())
                if close + abs(c.blue() - colour.blue()) < 90:
                    xs[part].append(x)
    return sorted(parts, key=lambda part: sum(xs[part]) / max(len(xs[part]), 1))


FIRST, LAST, EXT = "عقد", "الثانية", ".pdf"
NAME = f"{FIRST} إيجار — المراجعة {LAST}{EXT}"


def test_an_arabic_name_alone_ends_on_the_left(themed: QApplication) -> None:
    # Read right to left: the first word on the right, ".pdf" where the name ends.
    order = _left_to_right(NAME, [FIRST, LAST, EXT], Qt.LayoutDirection.RightToLeft)
    assert order == [EXT, LAST, FIRST]


def test_in_an_english_sentence_it_reads_the_same(themed: QApplication) -> None:
    plain = f"Reading {NAME}, page 3"
    isolated = f"Reading {isolate(NAME)}, page 3"
    ltr = Qt.LayoutDirection.LeftToRight
    # Without isolation ".pdf" lands beside the first word -- the bug this pass fixed.
    assert _left_to_right(plain, [FIRST, LAST, EXT], ltr) != [EXT, LAST, FIRST]
    assert _left_to_right(isolated, [FIRST, LAST, EXT], ltr) == [EXT, LAST, FIRST]


def test_a_path_keeps_its_arabic_folders_in_order(themed: QApplication) -> None:
    folder, file = "العقود", "إيجار.pdf"
    raw = f"C:\\Docs\\{folder}\\{file}"
    shown = display_path(raw)
    assert shown.replace(FSI, "").replace(PDI, "") == raw  # the same path, only marked
    order = _left_to_right(shown, ["Docs", folder, file], Qt.LayoutDirection.LeftToRight)
    assert order == ["Docs", folder, file]


def test_english_is_left_untouched() -> None:
    assert isolate("Board pack.pdf") == "Board pack.pdf"
    assert display_path("C:/Shared/Legal/lease.pdf") == "C:/Shared/Legal/lease.pdf"


def test_a_line_takes_its_direction_from_its_first_letter_outside_isolates() -> None:
    assert is_rtl("عقد.pdf")
    assert not is_rtl(f"{isolate('عقد.pdf')}, page 3")  # an English line with a name in it
    assert not is_rtl("Reading عقد.pdf")


# --- table cells ---------------------------------------------------------------------------------


@dataclass
class _Row:
    name: str


def _cell(table: DataTable, row: int) -> QStyleOptionViewItem:
    option = QStyleOptionViewItem()
    index = table.model().index(row, 0)
    table.itemDelegate().initStyleOption(option, index)
    return option


def test_an_arabic_cell_is_laid_out_right_to_left(themed: QApplication) -> None:
    table = DataTable([Column("Name", lambda r: r.name)], label="Names")
    table.set_rows([_Row(LEASE_NAME), _Row("Master Services Agreement.pdf")])

    arabic, english = _cell(table, 0), _cell(table, 1)

    assert arabic.direction is Qt.LayoutDirection.RightToLeft
    assert english.direction is Qt.LayoutDirection.LeftToRight
    # Leading alignment for both: Qt mirrors it, so the Arabic sits on the right.
    assert arabic.displayAlignment & Qt.AlignmentFlag.AlignLeft
    assert english.displayAlignment & Qt.AlignmentFlag.AlignLeft


# --- every screen, with the Arabic demo ------------------------------------------------------


def _arabic_texts(window: QWidget) -> list[QWidget]:
    found: list[QWidget] = []
    for widget in [*window.findChildren(Label), *window.findChildren(LinkButton)]:
        if widget.isVisibleTo(window) and widget.width() > 0 and has_rtl(widget.text()):
            found.append(widget)
    return found


def _ink_on_bottom_edge(widget: QWidget) -> bool:
    image = widget.grab().toImage()
    y = image.height() - 1
    background = image.pixelColor(0, y).lightness()
    return any(
        abs(image.pixelColor(x, y).lightness() - background) > 60 for x in range(image.width())
    )


def _problems(widgets: list[QWidget]) -> list[str]:
    """Each widget's text checked for direction, alignment and clipping."""
    problems = []
    for widget in widgets:
        text = widget.text()
        rtl = is_rtl(text)
        expected = Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight
        if widget.layoutDirection() != expected:
            problems.append(f"{text!r}: laid out {widget.layoutDirection().name}")
        if isinstance(widget, Label):
            if not widget.alignment() & Qt.AlignmentFlag.AlignLeft:
                problems.append(f"{text!r}: not aligned to its leading edge")
            if widget.wordWrap():
                need = widget.heightForWidth(widget.width())
                if need > widget.height() + 1:
                    problems.append(f"{text!r}: wrapped to {need}px in {widget.height()}px")
                elif _ink_on_bottom_edge(widget):
                    # Arabic reaches lower than Latin: a box sized from Latin metrics
                    # cuts its last line, which only the pixels show.
                    problems.append(f"{text!r}: glyphs cut at the bottom edge")
            elif widget.elides:
                cut = widget.toolTip() == text
                fits = widget.fontMetrics().horizontalAdvance(text) <= widget.contentsRect().width()
                if not (cut or fits):
                    problems.append(f"{text!r}: cut short with no tooltip")
            else:
                need = widget.fontMetrics().horizontalAdvance(text)
                if need > widget.contentsRect().width() + 1:
                    room = widget.contentsRect().width()
                    problems.append(f"{text!r}: needs {need}px, has {room}")
    return problems


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.resize(1440, 900)
    shell.show()
    qtbot.waitExposed(shell)
    return shell


def _open_documents(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.open_document(LEASE, 3)
    qtbot.waitUntil(lambda: window.documents_screen.title.text() == LEASE_NAME, timeout=5000)


def _search(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.SEARCH)
    search = window.search_screen
    search.search_for("المستودع")
    qtbot.waitUntil(lambda: not search.searching and bool(search._results), timeout=5000)


def _import(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.IMPORT)
    window.start_import(DEMO_FOLDER)
    qtbot.waitUntil(lambda: not window._importing(), timeout=20_000)


def _entities(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.go(ScreenId.ENTITIES)
    entities = window.entities_screen
    qtbot.waitUntil(lambda: bool(entities._all), timeout=5000)
    ministry = next(r.id for r in entities._all if r.name == "وزارة التجارة")
    entities.select_entity(ministry)
    qtbot.waitUntil(
        lambda: entities.profile is not None and entities.profile.picture.entity.id == ministry,
        timeout=5000,
    )


def _go(screen: ScreenId) -> Callable[[MainWindow, object], None]:
    def go(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
        window.go(screen)
        qtbot.wait(600)

    return go


SCREENS: dict[str, Callable[..., None]] = {
    "overview": _go(ScreenId.OVERVIEW),
    "documents": _open_documents,
    "search": _search,
    "import": _import,
    "organize": _go(ScreenId.ORGANIZE),
    "export": _go(ScreenId.EXPORT),
    "entities": _entities,
}


@pytest.mark.parametrize("screen", list(SCREENS))
def test_arabic_on_every_screen_is_whole_and_reads_right_to_left(
    window: MainWindow,
    qtbot,
    screen: str,  # type: ignore[no-untyped-def]
) -> None:
    SCREENS[screen](window, qtbot)
    qtbot.wait(200)  # let layouts settle at their final widths

    arabic = _arabic_texts(window.current_screen())
    if screen not in ("overview", "import", "organize", "export"):
        # These show Arabic only inside tables once settled, which the cell test covers.
        assert arabic, f"no Arabic on the {screen} screen: the walk did not reach it"
    assert _problems(arabic) == []


def test_the_documents_tabs_with_arabic(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    _open_documents(window, qtbot)
    documents = window.documents_screen
    for tab in ("Text", "Summary", "Entities"):
        documents.tabs.set_current(tab)
        qtbot.wait(200)
        assert _problems(_arabic_texts(documents)) == [], tab


def test_a_timeline_source_reads_as_an_english_line_with_an_arabic_name(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    _entities(window, qtbot)
    timeline = window.entities_screen.timeline
    assert timeline is not None
    links = timeline.findChildren(LinkButton)
    assert links
    for link in links:
        assert link.text().endswith(", page 1")
        assert FSI in link.text()  # the file name is isolated
        assert link.layoutDirection() is Qt.LayoutDirection.LeftToRight


def test_a_path_with_arabic_is_cut_in_the_middle(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QLabel

    _open_documents(window, qtbot)
    path = window.documents_screen.path
    full = path.text()
    assert has_rtl(full) and not is_rtl(full)  # a left-to-right path with Arabic in it
    shown = QLabel.text(path)  # what is drawn, which may be cut
    if shown != full:
        # The drive and the file name both survive the cut.
        assert shown.startswith("C:") or shown.startswith(full[:2])
        assert shown.rstrip(PDI).endswith(".pdf")


# --- the initials badge ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "letters"),
    [
        ("وزارة التجارة", "و\u200cت"),  # the article skipped, the two letters kept apart
        ("نورة الصباح", "ن\u200cص"),
        ("الكويت", "ك"),
        ("Noura Al-Sabah", "NS"),
    ],
)
def test_initials(name: str, letters: str) -> None:
    assert initials(name) == letters


# --- which edge Arabic sits against ----------------------------------------------
# At the left, like every other line, read right to left inside it. In chat, an Arabic
# message sits on the right, as a conversation in Arabic reads, with or without English
# or French words in it (Ali, 2026-11-11).


def _absolute_left(alignment: Qt.AlignmentFlag) -> bool:
    return bool(alignment & Qt.AlignmentFlag.AlignLeft) and bool(
        alignment & Qt.AlignmentFlag.AlignAbsolute
    )


def test_arabic_in_a_label_reads_right_to_left_from_the_left_edge(themed: QApplication) -> None:
    label = Label("عقد إيجار المستودع الرئيسي")
    assert label.layoutDirection() is Qt.LayoutDirection.RightToLeft  # still reads RTL
    assert _absolute_left(label.alignment())


def test_an_arabic_chat_message_sits_on_the_right(themed: QApplication) -> None:
    from offline_analyzer.interfaces.gui.screens.chat import _Turn

    pure = _Turn("Answer", "الأجرة الشهرية في عقد الإيجار رقم 91 هي 3200 دولار [1].")
    mixed = _Turn("Answer", "ثلاثة أشخاص يدفعون الإيجار: سارة خليل [1] و Ali Haddad [2].")
    assert not _absolute_left(pure.text.alignment())  # mirrored AlignLeft: the right edge
    assert not _absolute_left(mixed.text.alignment()), "a Latin name in it changes nothing"


def test_an_arabic_link_reads_as_one_unit_from_the_left(themed: QApplication) -> None:
    from offline_analyzer.interfaces.gui.widgets import LinkButton

    name = "عقد إيجار المستودع الرئيسي.pdf"
    link = LinkButton(name)
    assert link.layoutDirection() is Qt.LayoutDirection.LeftToRight
    assert link.text() == name  # the isolate marks are only in what is drawn


def test_every_line_of_an_arabic_answer_runs_right_to_left(themed: QApplication) -> None:
    """A list of files in an Arabic answer was laid out as English lines, its bullets on
    the left: each item starts with a file name in Latin letters (Ali, 2026-11-11)."""
    import re

    from offline_analyzer.interfaces.gui.theme.rich import markdown_html
    from offline_analyzer.interfaces.gui.widgets.text import mostly_rtl

    arabic = chr(10).join(
        [
            "إيلي كرم (شخص) مذكور في 3 مستندات:",
            "- t01-d10 arabic — 2 إشارات",
            "- t01-a01 مذكرة — 1 إشارة",
        ]
    )
    english = chr(10).join(
        ["Elie Karam is mentioned in 2 documents:", "- t01-a01 مذكرة — 1 mention", "- t01-d10"]
    )
    marked = re.compile("dir=.rtl.")

    assert mostly_rtl(arabic) and not mostly_rtl(english)
    assert len(marked.findall(markdown_html(arabic, rtl=True))) >= 3, "the heading and both items"
    assert not marked.search(markdown_html(english))
