"""Suite: FIT-TO-PAGES -- "make it a one page cv" and every way of saying it (Task 28).

The page count is measured, never guessed; the steps go spacing -> short lists on one
line -> margins -> font size (never under 9 pt) -> shorter wording; nothing is deleted.
The LibreOffice tests measure real pages and are skipped where LibreOffice is not.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.builder import rules
from offline_analyzer.builder.fit import fit
from offline_analyzer.builder.measure import EstimatedPages, LibreOfficePages
from offline_analyzer.builder.state import MIN_BODY_SIZE, DocState
from offline_analyzer.builder.store import Record, save
from tests.builder_support import ScriptedModel, builder, lina_cv, long_cv

ONE_PAGE = [
    "make it a one page cv",
    "make it one page",
    "one page",
    "one page please",
    "fit it on a single page",
    "fit everything on one page",
    "too long, shorten to 1 page",
    "can you make it fit on one page?",
    "I need it on 1 page",
    "it should be a single page",
    "squeeze it into one page",
    "keep it to one page",
    "make the cv one page only",
    "one-pager please",
    "turn it into a one-pager",
    "make it fit one page",
    "reduce it to a single page",
    "get it down to one page",
    "max 1 page",
    "no more than one page",
    "condense it to one page",
    "trim it to 1 page",
    "make it a single-page resume",
    "one paeg cv pls",
    "make it 1 pg",
    "اجعلها صفحة واحدة",
    "بدي ياها صفحة واحدة",
    "make it one page, it's way too long",
    "shorten the cv to one page",
    "the cv must fit on one page",
]
TWO_PAGES = [
    "fit on 2 pages",
    "make it two pages",
    "keep it to two pages max",
    "no more than 2 pages",
    "two-page cv",
    "صفحتين",
]


@pytest.mark.parametrize("request_text", ONE_PAGE)
def test_one_page_said_any_way(request_text: str) -> None:
    reading = rules.read(request_text, lina_cv())
    assert [(o.op, o.pages) for o in reading.ops] == [("fit_pages", 1)], reading
    assert not reading.unknown


@pytest.mark.parametrize("request_text", TWO_PAGES)
def test_two_pages_said_any_way(request_text: str) -> None:
    assert rules.pages_asked(request_text) == 2


@pytest.mark.parametrize(
    "request_text",
    [
        "page size A4",
        "add a page break",
        "add a new page",
        "make the page landscape",
        "page numbers please",
        "a blank page at the end",
    ],
)
def test_page_words_that_are_not_a_fit(request_text: str) -> None:
    assert rules.pages_asked(request_text) is None


class _Counter:
    """Pages from the estimate, counting how often it was asked."""

    def __init__(self) -> None:
        self.calls = 0
        self._estimate = EstimatedPages()

    def pages(self, state: DocState) -> int:
        self.calls += 1
        return self._estimate.pages(state)


def test_the_long_cv_starts_on_more_than_one_page() -> None:
    assert EstimatedPages().pages(long_cv()) >= 2


def test_fit_one_page_keeps_every_word() -> None:
    before = long_cv()
    after, report = fit(before, 1, _Counter())
    assert report.before >= 2
    assert set(before.texts()) <= set(after.texts())
    assert after.page_target == 1


def test_fit_goes_spacing_then_lists_then_margins_then_font() -> None:
    _, report = fit(long_cv(), 1, _Counter())
    order = ["spacing", "entries", "short lists", "margins", "font"]
    seen = [
        next(i for i, word in enumerate(order) if step.startswith(word))
        for step in report.steps
        if not step.startswith("wording")
    ]
    assert seen == sorted(seen)


def test_fit_stops_as_soon_as_it_fits() -> None:
    state = lina_cv()
    state.typography.paragraph_spacing = 30  # a little too long, only from spacing
    counter = _Counter()
    if counter.pages(state) < 2:
        pytest.skip("the estimate fits it already")
    after, report = fit(state, 1, counter)
    assert report.fits
    assert after.typography.body_size == state.typography.body_size  # the font untouched


def test_fit_never_goes_under_nine_points() -> None:
    huge = long_cv()
    experience = huge.section("experience")
    assert experience is not None
    experience.entries = experience.entries * 6
    after, report = fit(huge, 1, _Counter())
    assert after.typography.body_size >= MIN_BODY_SIZE
    assert not report.fits
    assert "without removing content" in report.summary()
    assert len(after.section("experience").entries) == len(experience.entries)  # type: ignore[union-attr]


def test_fit_when_it_already_fits_changes_nothing() -> None:
    state = lina_cv()
    after, report = fit(state, 3, _Counter())
    assert report.before <= 3 and after.typography == state.typography
    assert "already fits" in report.summary()


def test_fit_asks_the_model_to_shorten_only_when_the_layout_is_not_enough() -> None:
    huge = long_cv()
    experience = huge.section("experience")
    assert experience is not None
    experience.entries = experience.entries * 5
    calls: list[int] = []

    def condense(state: DocState, target: int) -> tuple[DocState, list[str]]:
        calls.append(target)
        return state, []

    fit(huge, 1, _Counter(), condense)
    assert calls == [1]
    fit(lina_cv(), 1, _Counter(), condense)
    assert calls == [1]  # the short CV fitted without it


def test_condensing_keeps_every_fact() -> None:
    from offline_analyzer.builder.model import BuilderModel

    state = long_cv()
    pieces = sorted((t for t in state.texts() if len(t) > 60), key=len, reverse=True)
    good = [
        p.replace("cross-functional project", "project").replace(" across the network", "")
        for p in pieces
    ]
    good[0] = "Short."  # loses its numbers: refused
    model = ScriptedModel([{"texts": good}])
    after, lines = BuilderModel(model).condense(state, 1)  # type: ignore[arg-type]
    assert lines
    joined = " ".join(after.texts())
    assert "Short." not in joined
    for number in ("2", "3", "120", "5"):
        assert number in joined


def test_a_fit_through_the_builder_is_logged_and_undone(tmp_path: Path) -> None:
    made = builder()
    path = tmp_path / "CV.docx"
    record = Record(long_cv())
    save(path, record)
    from offline_analyzer.builder import render

    render.write(record.state, path)
    result = made.edit(path, "make it a one page cv")
    assert result.fit is not None and result.fit.after == 1
    assert made.state(path).page_target == 1
    assert "1 page" in result.reply or "Now 1 page" in result.reply
    undone = made.edit(path, "undo")
    assert made.state(path).typography == long_cv().typography
    assert "make it a one page cv" in undone.reply


# --- measured by LibreOffice ---------------------------------------------------------------------

_LIBREOFFICE = LibreOfficePages()
needs_libreoffice = pytest.mark.skipif(
    not _LIBREOFFICE.available, reason="LibreOffice is not installed"
)


@needs_libreoffice
@pytest.mark.parametrize(
    "request_text",
    ["make it a one page cv", "fit it on a single page", "too long, shorten to 1 page"],
)
def test_the_one_page_cv_measured(request_text: str, tmp_path: Path) -> None:
    from offline_analyzer.builder import render
    from offline_analyzer.builder.service import DocumentBuilder

    made = DocumentBuilder(None, counter=_LIBREOFFICE)
    path = tmp_path / "CV.docx"
    state = long_cv()
    save(path, Record(state))
    render.write(state, path)
    assert _LIBREOFFICE.pages(state) >= 2
    result = made.edit(path, request_text)
    assert result.fit is not None and result.fit.fits, result.reply
    assert _LIBREOFFICE.pages(made.state(path)) == 1
    assert set(state.texts()) <= set(made.state(path).texts())


@needs_libreoffice
def test_the_estimate_is_close_to_libreoffice() -> None:
    for state in (lina_cv(), long_cv()):
        assert abs(EstimatedPages().pages(state) - _LIBREOFFICE.pages(state)) <= 1


# --- every template, every length, every way of asking --------------------------------------------


def _long(key: str) -> DocState:
    from offline_analyzer.builder import library
    from offline_analyzer.builder.state import Section

    state = library.load(key)
    lines = [
        f"Point {n}: what was agreed about part {n} of the work, and who follows it up."
        for n in range(45)
    ]
    state.sections.append(Section(id="notes", title="Notes", kind="text", paragraphs=lines))
    return state


@pytest.mark.parametrize(
    "key", sorted(__import__("offline_analyzer.builder.library", fromlist=["names"]).names())
)
def test_every_template_made_long_fits_without_losing_a_word(key: str) -> None:
    before = _long(key)
    after, report = fit(before, 1, _Counter())
    assert set(before.texts()) <= set(after.texts())
    assert after.typography.body_size >= MIN_BODY_SIZE
    assert report.fits or "without removing content" in report.summary()


@pytest.mark.parametrize("target", [1, 2])
@pytest.mark.parametrize("extra", range(0, 11))
def test_a_cv_of_any_length(extra: int, target: int) -> None:
    state = long_cv()
    experience = state.section("experience")
    assert experience is not None
    experience.entries = experience.entries + experience.entries[:extra]
    counter = _Counter()
    after, report = fit(state, target, counter)
    assert set(state.texts()) <= set(after.texts())
    assert after.typography.body_size >= MIN_BODY_SIZE
    if report.fits:
        assert counter.pages(after) <= target
    else:
        assert after.typography.body_size == MIN_BODY_SIZE


@pytest.mark.parametrize("request_text", ONE_PAGE)
def test_one_page_said_any_way_fits_the_cv(request_text: str, tmp_path: Path) -> None:
    from offline_analyzer.builder import render

    path = tmp_path / "CV.docx"
    state = long_cv()
    save(path, Record(state))
    render.write(state, path)
    result = builder().edit(path, request_text)
    assert result.fit is not None and result.fit.target == 1, result.reply
    assert result.fit.fits
    assert set(state.texts()) <= set(builder().state(path).texts())
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["CV.docx"]
