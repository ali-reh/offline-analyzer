"""The period a question asks about -- "between 1 June 2010 and 31 July 2012", «سنة 2011»,
«من حزيران لأيلول 2026», "in March 2019" -- and the day a document is dated, read by rule
in the languages the app answers in.

By rule and not by the model: a range of dates is a fact about the words, the model is
not needed to read it, and the answers built on it (services/records.py) have to be the
same every time.
"""

# ruff: noqa: RUF001
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

from offline_analyzer.processing.cleaning import fold_name

_MONTH_NAMES: dict[int, tuple[str, ...]] = {
    1: ("كانون الثاني", "كانون التاني", "يناير", "جانفي", "january", "jan", "janvier"),
    2: ("شباط", "فبراير", "فيفري", "february", "feb", "février", "fevrier"),
    3: ("آذار", "مارس", "march", "mars"),
    4: ("نيسان", "أبريل", "أفريل", "april", "apr", "avril"),
    5: ("أيار", "مايو", "may", "mai"),
    6: ("حزيران", "يونيو", "يونيه", "جوان", "june", "jun", "juin"),
    7: ("تموز", "يوليو", "يوليه", "جويلية", "july", "jul", "juillet"),
    8: ("آب", "أغسطس", "august", "aug", "août", "aout"),
    9: ("أيلول", "سبتمبر", "september", "sept", "sep", "septembre"),
    10: ("تشرين الأول", "أكتوبر", "october", "oct", "octobre"),
    11: ("تشرين الثاني", "تشرين التاني", "نوفمبر", "november", "nov", "novembre"),
    12: ("كانون الأول", "ديسمبر", "december", "dec", "décembre", "decembre"),
}
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _fold(text: str) -> str:
    """`text` as the patterns below read it: folded like a name (so «أيّار», «ايار» and
    «أيار» are one), lower case, the digits Latin."""
    return fold_name(text).casefold().translate(_DIGITS)


_MONTH_OF: dict[str, int] = {
    " ".join(_fold(name).split()): number
    for number, names in _MONTH_NAMES.items()
    for name in names
}
_MONTH = (
    "(?P<month>"
    + "|".join(
        re.escape(name).replace(r"\ ", r"\s+") for name in sorted(_MONTH_OF, key=len, reverse=True)
    )
    + ")"
)
#: «سنة», «عام», "of", "de" between a month and its year.
_OF_YEAR = r"(?:\s*,)?\s+(?:(?:من\s+)?(?:سنه|عام|العام)\s+|of\s+|de\s+)?"
_YEAR = r"(?P<year>(?:1[5-9]|20)\d{2})(?!\d)"
#: A month takes the Arabic one-letter words written on to it: «بتموز», «وآب», «لحزيران».
_PREFIX = r"(?<![^\W\d_])(?P<prefix>[وبلف]?)"

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("day", re.compile(r"(?<!\d)(?P<year>\d{4})-(?P<m>\d{1,2})-(?P<day>\d{1,2})(?!\d)")),
    ("day", re.compile(r"(?<!\d)(?P<day>\d{1,2})[/.\-](?P<m>\d{1,2})[/.\-]" + _YEAR)),
    (
        "day",
        re.compile(
            r"(?<!\d)(?P<day>\d{1,2})(?:er|st|nd|rd|th)?\s+(?:(?:من\s+)?(?:شهر\s+)?|of\s+)?"
            + _MONTH
            + _OF_YEAR
            + _YEAR
        ),
    ),
    (
        "day",
        re.compile(
            r"(?<![^\W\d_])" + _MONTH + r"\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?\s*,?\s+" + _YEAR
        ),
    ),
    ("month", re.compile(_PREFIX + _MONTH + _OF_YEAR + _YEAR)),
    ("month", re.compile(r"(?<![\d/.\-])(?P<m>\d{1,2})/" + _YEAR)),
    ("year", re.compile(r"(?<![\d/.\-])" + _YEAR + r"(?![/.\-]\d)")),
)

#: What stands between the two ends of a range: «و», «إلى», «حتى», «لـ», "to", "and", "au".
_TO = (
    r"(?:(?:و|ل|الي|الى|حتي|حتى|لغايه|لغاية|to|and|until|till|through|thru|et|au|a|à"
    r"|jusqu.{0,2}au?|-|–|—)\s*)+"
)
_BETWEEN = re.compile(
    r"^\s*"
    + _TO
    + r"(?:بين\s*)?(?:(?:نهايه|اخر|end\s+of|fin)\s+)?"
    + r"(?:(?:ال)?(?:سنه|عام|شهر|تاريخ)|the|year|l.annee|le|du)?\s*$"
)
#: A range's first month, when only its last carries the year: «من حزيران لأيلول 2026».
_MONTH_BEFORE = re.compile(r"(?<![^\W\d_])[وبلف]?" + _MONTH + r"\s*(?P<to>" + _TO + r")?$")
_SINCE = re.compile(
    r"(?:منذ|من\s+بعد|بعد|since|after|depuis|apres|après)\s+(?:(?:ال)?(?:سنه|عام)\s+)?$"
)
_BEFORE = re.compile(r"(?:قبل|before|until|avant)\s+(?:(?:ال)?(?:سنه|عام)\s+)?$")
_YEAR_SPAN = re.compile(
    r"(?<![\d/.\-])((?:1[5-9]|20)\d{2})\s*[-–—]\s*((?:1[5-9]|20)\d{2})(?![\d/.\-])"
)


@dataclass(frozen=True, slots=True)
class Period:
    """Days, both ends included."""

    start: date
    end: date

    @property
    def whole_years(self) -> bool:
        return (self.start.month, self.start.day, self.end.month, self.end.day) == (1, 1, 12, 31)

    def holds(self, day: date) -> bool:
        return self.start <= day <= self.end


@dataclass(frozen=True, slots=True)
class _Found:
    start: int  # in the folded text
    end: int
    first: date
    last: date
    precision: str  # "day", "month" or "year"
    prefix: str = ""


def _dates(folded: str) -> list[_Found]:
    """Every date written in `folded`, in order, the fullest reading of each."""
    taken: list[_Found] = []
    for precision, pattern in _PATTERNS:
        for match in pattern.finditer(folded):
            if any(match.start() < t.end and t.start < match.end() for t in taken):
                continue
            groups = match.groupdict()
            year = int(groups["year"])
            month = 1
            if groups.get("month"):
                month = _MONTH_OF[" ".join(groups["month"].split())]
            elif groups.get("m"):
                month = int(groups["m"])
            if not 1 <= month <= 12 or not 1500 <= year <= 2099:
                continue
            if precision == "day":
                day = int(groups["day"])
                if not 1 <= day <= calendar.monthrange(year, month)[1]:
                    continue
                first = last = date(year, month, day)
            elif precision == "month":
                first = date(year, month, 1)
                last = date(year, month, calendar.monthrange(year, month)[1])
            else:
                first, last = date(year, 1, 1), date(year, 12, 31)
            taken.append(
                _Found(
                    match.start(), match.end(), first, last, precision, groups.get("prefix") or ""
                )
            )
    return sorted(taken, key=lambda found: found.start)


def find_period(text: str) -> Period | None:
    """The period `text` asks about, or None when it names none -- or names several
    dates that are not the two ends of one range, which is not one period to read."""
    folded = _fold(text)
    found = _dates(folded)
    if not found:
        # "2010-2015": two years with a dash are read as one number by the patterns.
        span = _YEAR_SPAN.search(folded)
        if span is None:
            return None
        years = sorted(int(year) for year in span.groups())
        return Period(date(years[0], 1, 1), date(years[1], 12, 31))
    first = found[0]
    if len(found) == 2 and _BETWEEN.match(folded[first.end : found[1].start]):
        second = found[1]
        return Period(min(first.first, second.first), max(first.last, second.last))
    if len(found) > 1:
        return None
    before = folded[: first.start]
    if first.precision == "month":
        # «من حزيران لأيلول 2026»: the year is written once, after the last month.
        earlier = _MONTH_BEFORE.search(before)
        if earlier and (earlier.group("to") or first.prefix in ("و", "ل")):
            month = _MONTH_OF[" ".join(earlier.group("month").split())]
            year = first.first.year if month <= first.first.month else first.first.year - 1
            return Period(date(year, month, 1), first.last)
    if _SINCE.search(before):
        return Period(first.first, date.max)
    if _BEFORE.search(before):
        return Period(date.min, first.first - timedelta(days=1))
    return Period(first.first, first.last)


def is_month(word: str) -> bool:
    """Whether `word` is a month's name, or a word of one («كانون», «الثاني»)."""
    folded = _fold(word)
    return any(folded in name.split() for name in _MONTH_OF)


def find_day(text: str) -> date | None:
    """The first whole date (day, month, year) written in `text`."""
    return next((f.first for f in _dates(_fold(text)) if f.precision == "day"), None)


def is_day(text: str) -> date | None:
    """`text` as one date and nothing else -- a table cell that is a date."""
    folded = _fold(text).strip()
    found = [f for f in _dates(folded) if f.precision == "day"]
    if len(found) != 1 or len(folded) - (found[0].end - found[0].start) > 12:
        return None
    return found[0].first


#: A line that says when the document is dated: «التاريخ: 4 شباط 2026», "Date: ...".
_DATED = re.compile(r"^\W*(?:ال)?(?:تاريخ|date|dated|datum|en\s+date|le)\b")
_HEAD_LINES = 15
_HEAD_CHARS = 800


def document_day(title: str, text: str) -> date | None:
    """The day a document is dated: its «التاريخ:» / "Date:" line near the top, else the
    first whole date in its opening lines, else the one in its title. None when it gives
    no whole date there -- a book that mentions a year is not dated that year."""
    lines = [line for line in text.splitlines() if line.strip()][:_HEAD_LINES]
    for line in lines:
        if _DATED.match(_fold(line)):
            day = find_day(line)
            if day is not None:
                return day
    return find_day("\n".join(lines)[:_HEAD_CHARS]) or find_day(title)
