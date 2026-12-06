"""A list answer in the chat is a table of its own -- searched, sorted, copied, saved as a
spreadsheet -- not thousands of lines of text: those froze the window (Ali's test of the
archive, 2026-11-11)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from openpyxl import load_workbook
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from offline_analyzer.core.models import AnswerTable, ChatTurn, ContextChunk
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.chat import (
    _PAGE_LINES,
    ChatScreen,
    _page_of,
    _SourceLink,
    _Turn,
)
from offline_analyzer.interfaces.gui.screens.chat_result import ResultTable
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import LinkButton
from offline_analyzer.services.table_sheet import write_table

TABLE = AnswerTable(
    count=3,
    caption="قيمة مختلفة في عمود «الاسم» · 6 سطرًا · 2 مستندًا · من 2010 إلى 2011",
    conditions=["المستند يذكر «صيدا»"],
    columns=["الاسم", "عدد المرات", "أول مرة", "آخر مرة"],
    rows=[
        ["سامر خليل الحلبي", "2", "2010-03-12", "2011-05-05"],
        ["إيلي نادر شاهين", "12", "2010-03-12", "2010-03-12"],
        ["رنا طارق بدران", "1", "2011-05-05", "2011-05-05"],
    ],
    numeric=[1],
)


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture
def screen(themed: QApplication, qtbot) -> ChatScreen:  # type: ignore[no-untyped-def]
    window = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    window.go(ScreenId.CHAT)
    chat = window.chat_screen
    qtbot.waitUntil(lambda: chat.state is not ScreenState.LOADING, timeout=5000)
    return chat


def test_the_figure_first_then_every_row(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    result = ResultTable(TABLE)
    qtbot.addWidget(result)

    assert result.count.text() == "3" and result.caption.text() == TABLE.caption
    assert result.rows() == TABLE.rows
    assert result.shown.text() == "Showing 3 of 3"


def test_a_long_list_is_as_quick_as_a_short_one(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Only the rows in view are drawn: the table is ten rows tall, whatever it holds."""
    rows = [[f"اسم رقم {n}", str(n % 9), "2010-01-01", "2015-12-31"] for n in range(50_000)]
    long_list = TABLE.model_copy(update={"count": len(rows), "rows": rows})

    result = ResultTable(long_list)
    qtbot.addWidget(result)

    assert result.count.text() == "50,000"
    assert (
        result.view.height()
        == ResultTable(TABLE.model_copy(update={"rows": rows[:10]})).view.height()
    )


def test_search_finds_a_name_however_it_is_typed(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    result = ResultTable(TABLE)
    qtbot.addWidget(result)

    result.search.setText("ايلي")  # typed without the hamza the list writes

    assert [row[0] for row in result.rows()] == ["إيلي نادر شاهين"]
    assert result.shown.text() == "Showing 1 of 3"
    result.search.setText("")
    assert len(result.rows()) == 3


def test_a_click_on_a_column_sorts_by_it_and_again_the_other_way(
    themed: QApplication,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    result = ResultTable(TABLE)
    qtbot.addWidget(result)

    result._sort(1)  # how many times: a number, the largest first -- 12 before 2
    assert [row[1] for row in result.rows()] == ["12", "2", "1"]
    result._sort(1)
    assert [row[1] for row in result.rows()] == ["1", "2", "12"]
    result._sort(2)  # a day: the first first
    assert [row[2] for row in result.rows()] == ["2010-03-12", "2010-03-12", "2011-05-05"]


def test_copy_takes_the_rows_shown_and_save_asks_for_the_file(
    themed: QApplication,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    result = ResultTable(TABLE)
    qtbot.addWidget(result)
    result.search.setText("رنا")

    result.copy.click()
    copied = QApplication.clipboard().text().splitlines()
    assert copied == [
        "الاسم\tعدد المرات\tأول مرة\tآخر مرة",
        "رنا طارق بدران\t1\t2011-05-05\t2011-05-05",
    ]

    with qtbot.waitSignal(result.save_requested, timeout=1000):
        result.save.click()


def test_the_spreadsheet_holds_every_row_with_numbers_as_numbers(tmp_path: Path) -> None:
    made = write_table(TABLE, tmp_path / "list.xlsx", right_to_left=True)

    book = load_workbook(made)
    sheet = book["List"]
    assert [cell.value for cell in sheet[1]] == TABLE.columns
    assert [cell.value for cell in sheet[3]] == ["إيلي نادر شاهين", 12, "2010-03-12", "2010-03-12"]
    assert sheet.max_row == 4 and sheet.sheet_view.rightToLeft and sheet.freeze_panes == "A2"
    about = book["About"]
    assert (about["A1"].value, about["B1"].value) == (3, TABLE.caption)
    assert about["B2"].value == "المستند يذكر «صيدا»"


def test_in_the_chat_the_table_stands_for_the_text_and_folds_its_sources(
    screen: ChatScreen,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    turn = _Turn("Answer")
    screen._add_turn(turn, "من شارك بين 2010 و2011؟")
    turn.finish("**3** قيمة مختلفة\n\n1. سامر خليل الحلبي (2)")
    screen._show_table(turn, TABLE, "من شارك بين 2010 و2011؟", None, None)
    before = turn.body.count()
    cited = [
        ContextChunk(
            n=n, document_id=f"d{n}", title=f"كشف {n}", page_start=1, page_end=1, text="x", tokens=1
        )
        for n in (1, 2)
    ]
    screen._show_sources(turn, "x [1] [2]", cited)
    screen._fold_sources(turn, before)
    qtbot.wait(20)

    assert turn.findChild(ResultTable) is not None and turn.text.isHidden()
    links = turn.findChildren(_SourceLink)
    assert len(links) == 2 and all(link.isHidden() for link in links)
    toggle = next(b for b in turn.findChildren(LinkButton) if not isinstance(b, _SourceLink))
    assert toggle.text() == "Show the sources"
    toggle.click()
    assert not any(link.isHidden() for link in links) and toggle.text() == "Hide the sources"


def test_a_reopened_chat_shows_the_table_it_showed(screen: ChatScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    chats = screen._services.chats
    assert chats is not None
    session = chats.create_session("من شارك بين 2010 و2011؟")
    chats.append(session.id, ChatTurn(role="user", content="من شارك بين 2010 و2011؟"))
    chats.append(session.id, ChatTurn(role="assistant", content="**3** قيمة مختلفة", table=TABLE))
    screen._refresh_sessions()

    screen._open_session(next(i for i, s in enumerate(screen._sessions) if s.id == session.id))
    qtbot.wait(50)

    result = screen.findChild(ResultTable)
    assert result is not None and result.rows() == TABLE.rows


def test_an_answer_of_thousands_of_lines_is_drawn_to_a_page_of_them() -> None:
    """One saved before lists came as tables: drawn whole it took three seconds, at every
    resize and every new message."""
    long_answer = "\n".join(f"{n}. اسم {n} (1)" for n in range(1, 4379))

    shown = _page_of(long_answer).splitlines()

    assert len(shown) == _PAGE_LINES + 2
    assert shown[-1] == f"... {4378 - _PAGE_LINES} more lines are not shown here."
    assert _page_of("a short answer") == "a short answer"
    _ = Qt  # the import the screen fixture needs


def test_save_as_excel_makes_the_file_and_shows_its_card(screen: ChatScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    services = screen._services
    if services.delivery is None or services.chat_files is None:
        pytest.skip("this build of the demo keeps no files")
    turn = _Turn("Answer")
    screen._add_turn(turn, "who took part between 2010 and 2011?")
    turn.finish("**3** different values")
    screen._show_table(turn, TABLE, "who took part between 2010 and 2011?", None, None)
    result = turn.findChild(ResultTable)
    assert result is not None

    result.save.click()

    folder = Path(services.chat_files)
    qtbot.waitUntil(lambda: any(folder.rglob("*.xlsx")), timeout=15000)
    made = next(folder.rglob("*.xlsx"))
    assert load_workbook(made)["List"].max_row == len(TABLE.rows) + 1


def test_a_table_that_goes_with_the_text_leaves_the_text_shown(screen: ChatScreen, qtbot) -> None:  # type: ignore[no-untyped-def]
    """«لماذا اعتصموا؟ ومن هم المشاركون»: the reason in words, the names in the table
    under them -- the table does not stand for the text there."""
    turn = _Turn("Answer")
    screen._add_turn(turn, "لماذا اعتصموا؟ ومن هم المشاركون")
    turn.finish("اعتصموا احتجاجًا على ارتفاع سعر الوقود [1].")

    beside = TABLE.model_copy(update={"beside_text": True})
    screen._show_table(turn, beside, "لماذا اعتصموا؟ ومن هم المشاركون", None, None)
    qtbot.wait(20)

    assert turn.findChild(ResultTable) is not None
    assert not turn.text.isHidden()


def test_the_table_s_place_beside_the_text_is_kept_with_the_message(screen: ChatScreen) -> None:
    chats = screen._services.chats
    assert chats is not None
    session = chats.create_session("لماذا اعتصموا؟ ومن هم المشاركون")
    beside = TABLE.model_copy(update={"beside_text": True})
    chats.append(session.id, ChatTurn(role="assistant", content="السبب [1].", table=beside))

    kept = chats.load(session.id).messages[-1].table  # type: ignore[union-attr]

    assert kept is not None and kept.beside_text
