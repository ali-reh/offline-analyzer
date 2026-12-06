"""The period a question asks about and the day a document is dated, read by rule
(nlp/periods.py), for the answers read from every row of a period (services/records.py)."""

# ruff: noqa: RUF001
from __future__ import annotations

from datetime import date

import pytest

from offline_analyzer.nlp.periods import Period, document_day, find_period, is_day


@pytest.mark.parametrize(
    ("question", "start", "end"),
    [
        ("مين نظّم تحركات بين 1 حزيران 2026 و31 تموز 2026؟", date(2026, 6, 1), date(2026, 7, 31)),
        ("مين شارك بين 2010 و2015؟", date(2010, 1, 1), date(2015, 12, 31)),
        ("من شارك من سنة 2010 إلى سنة 2015؟", date(2010, 1, 1), date(2015, 12, 31)),
        ("من شارك بين ٢٠١٠ و٢٠١٥؟", date(2010, 1, 1), date(2015, 12, 31)),
        ("من شارك في 2010-2015؟", date(2010, 1, 1), date(2015, 12, 31)),
        ("مين شارك بالتحركات سنة 2011؟", date(2011, 1, 1), date(2011, 12, 31)),
        # The year written once, after the last month.
        ("شو صار بطرابلس من حزيران لأيلول 2026؟", date(2026, 6, 1), date(2026, 9, 30)),
        ("شو التحركات اللي صارت بين آذار وحزيران 2011؟", date(2011, 3, 1), date(2011, 6, 30)),
        ("مين حضر بشهر تموز 2026؟", date(2026, 7, 1), date(2026, 7, 31)),
        ("مين شارك بالمسيرة بتاريخ 4 شباط 2026؟", date(2026, 2, 4), date(2026, 2, 4)),
        ("من شارك في 12/03/2011؟", date(2011, 3, 12), date(2011, 3, 12)),
        ("من حضر في يناير 2019؟", date(2019, 1, 1), date(2019, 1, 31)),
        (
            "who attended between 1 March 2011 and June 30, 2012?",
            date(2011, 3, 1),
            date(2012, 6, 30),
        ),
        (
            "qui a participé entre janvier 2010 et décembre 2012 ?",
            date(2010, 1, 1),
            date(2012, 12, 31),
        ),
        ("شو صار منذ 2020؟", date(2020, 1, 1), date.max),
        ("شو صار قبل سنة 2008؟", date.min, date(2007, 12, 31)),
    ],
)
def test_the_period_of_a_question(question: str, start: date, end: date) -> None:
    assert find_period(question) == Period(start, end)


@pytest.mark.parametrize(
    "question",
    [
        "كم كلّف الحكم عبد الله باشا؟",
        "hello",
        "",
        # Two days that are not the two ends of a range: not one period.
        "من شارك في 4 شباط 2026 وفي 13 آذار 2026؟",
        # Not dates: a number that is no year, a day that no month has.
        "ما قيمة الفاتورة رقم 3200؟",
        "من حضر في 31/02/2011؟",
    ],
)
def test_a_question_with_no_one_period(question: str) -> None:
    assert find_period(question) is None


def test_a_document_is_dated_by_its_date_line_then_its_opening_then_its_title() -> None:
    lines = "كشف بأسماء المشاركين في مسيرة 12 آذار 2011\nالتاريخ: 13 آذار 2011\nنص"
    assert document_day("x", lines) == date(2011, 3, 13)
    assert document_day("x", "Report\nHeld on March 5, 2019 in Saida.") == date(2019, 3, 5)
    assert document_day("minutes 5 أيار 2019", "no date in here") == date(2019, 5, 5)


def test_a_document_that_only_mentions_a_year_is_not_dated() -> None:
    """A history book is not dated 1526 for saying it on its first page."""
    assert document_day("تاريخ الدولة العثمانية", "في سنة 1526 سار السلطان إلى المجر.") is None


def test_a_cell_that_is_a_date_and_one_that_only_holds_a_date() -> None:
    assert is_day("12 آذار 2011") == date(2011, 3, 12)
    assert is_day("2011-03-12") == date(2011, 3, 12)
    assert is_day("تقرير 12 آذار 2011 عن التحركات الكبيرة في المدينة") is None
    assert is_day("150") is None
