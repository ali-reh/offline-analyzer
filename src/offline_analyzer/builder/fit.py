"""Fit a document on N pages: measured, a step at a time, nothing deleted.

The order is the one a person would try: tighter spacing first (it changes the look
least), then smaller margins, then a smaller font -- never under 9 pt for the body --
and only then shorter wording, by the model, with every fact kept. After each step the
pages are counted again (builder/measure.py), and it stops as soon as it fits.

Content is never removed to make it fit. When even the tightest layout and the
shortest wording are too long, it says so, with the page count it reached.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from offline_analyzer.builder.measure import PageCounter
from offline_analyzer.builder.state import MIN_BODY_SIZE, DocState

#: (new state, one line per piece of wording shortened) -- the model's part.
Condenser = Callable[[DocState, int], tuple[DocState, list[str]]]

#: The narrowest margins it goes to, in centimetres.
MIN_MARGIN = 1.0
MIN_MARGIN_TOP = 1.0


@dataclass
class FitReport:
    target: int
    before: int
    after: int = 0
    #: One line per step taken ("Spacing tightened", "Margins 2 -> 1.5 cm").
    steps: list[str] = field(default_factory=list)
    #: One line per piece of wording the model shortened.
    condensed: list[str] = field(default_factory=list)

    @property
    def fits(self) -> bool:
        return self.after <= self.target

    def summary(self) -> str:
        if self.before <= self.target:
            return f"It already fits: {self.before} page{'s' if self.before != 1 else ''}."
        pages = f"{self.after} page{'s' if self.after != 1 else ''}"
        what = "; ".join(self.steps) if self.steps else "nothing"
        if self.fits:
            text = f"Now {pages} (was {self.before}). Done: {what}."
        else:
            text = (
                f"It does not fit on {self.target} page{'s' if self.target != 1 else ''} without "
                f"removing content: at the smallest readable size it is {pages} (was "
                f"{self.before}). Done: {what}. Say which sections to cut or shorten."
            )
        if self.condensed:
            text += f" Shortened the wording of {len(self.condensed)} part(s); every fact kept."
        return text


def _spacing_steps() -> list[tuple[str, Callable[[DocState], bool]]]:
    def tighter(state: DocState) -> bool:
        t = state.typography
        before = (t.line_height, t.paragraph_spacing, t.section_spacing)
        t.line_height = min(t.line_height, 1.08)
        t.paragraph_spacing = max(2.0, round(t.paragraph_spacing * 0.7, 1))
        t.section_spacing = max(6.0, round(t.section_spacing * 0.7, 1))
        return before != (t.line_height, t.paragraph_spacing, t.section_spacing)

    def tightest(state: DocState) -> bool:
        t = state.typography
        before = (t.line_height, t.paragraph_spacing, t.section_spacing)
        t.line_height = min(t.line_height, 1.0)
        t.paragraph_spacing = min(t.paragraph_spacing, 1.5)
        t.section_spacing = min(t.section_spacing, 5.0)
        return before != (t.line_height, t.paragraph_spacing, t.section_spacing)

    return [("Spacing tightened", tighter), ("Spacing at its tightest", tightest)]


def _compact_steps() -> list[tuple[str, Callable[[DocState], bool]]]:
    """Entries drawn tight: the place on the title's line, short points on one line --
    lines saved, nothing removed (2026-11-09: five jobs and five projects on one page)."""

    def compact(state: DocState) -> bool:
        has = any(
            e.location or e.bullets
            for s in state.sections
            if s.kind == "entries"
            for e in s.entries
        )
        if state.typography.compact_entries or not has:
            return False
        state.typography.compact_entries = True
        return True

    return [("Entries compact", compact)]


def _list_steps() -> list[tuple[str, Callable[[DocState], bool]]]:
    def one_line(state: DocState) -> bool:
        """Lists of short items (skills, languages) drawn on one line: nothing goes."""
        changed = False
        for section in state.sections:
            if (
                section.kind == "list"
                and not section.inline
                and len(section.items) >= 3
                and sum(len(i) for i in section.items) / len(section.items) <= 28
            ):
                section.inline = True
                changed = True
        return changed

    return [("Lists on one line", one_line)]


def _margin_steps() -> list[tuple[str, Callable[[DocState], bool]]]:
    steps: list[tuple[str, Callable[[DocState], bool]]] = []
    for value in (1.8, 1.5, 1.27, MIN_MARGIN):

        def narrower(state: DocState, value: float = value) -> bool:
            layout = state.layout
            before = (
                layout.margin_top,
                layout.margin_bottom,
                layout.margin_left,
                layout.margin_right,
            )
            layout.margin_left = min(layout.margin_left, value)
            layout.margin_right = min(layout.margin_right, value)
            layout.margin_top = min(layout.margin_top, max(MIN_MARGIN_TOP, value))
            layout.margin_bottom = min(layout.margin_bottom, max(MIN_MARGIN_TOP, value))
            return before != (
                layout.margin_top,
                layout.margin_bottom,
                layout.margin_left,
                layout.margin_right,
            )

        steps.append((f"Margins {value:g} cm", narrower))
    return steps


def _font_steps() -> list[tuple[str, Callable[[DocState], bool]]]:
    def smaller(state: DocState) -> bool:
        t = state.typography
        if t.body_size <= MIN_BODY_SIZE:
            return False
        t.body_size = max(MIN_BODY_SIZE, round(t.body_size - 0.5, 1))
        t.heading_size = max(t.body_size + 1.0, round(t.heading_size - 0.5, 1))
        t.title_size = max(t.body_size + 5.0, round(t.title_size - 1.0, 1))
        for section in state.sections:
            if section.style.size is not None:
                section.style.size = max(MIN_BODY_SIZE - 1, round(section.style.size - 0.5, 1))
        return True

    return [("Font smaller", smaller)] * 6


def fit(
    state: DocState,
    target: int,
    counter: PageCounter,
    condense: Condenser | None = None,
) -> tuple[DocState, FitReport]:
    """`state` fitted on `target` pages as far as it can be without removing content,
    and what was done."""
    if target < 1:
        raise ValueError("at least one page")
    current = state.model_copy(deep=True)
    current.page_target = target
    report = FitReport(target, counter.pages(current))
    report.after = report.before
    if report.before <= target:
        return current, report
    taken: dict[str, str] = {}
    steps = _spacing_steps() + _compact_steps() + _list_steps() + _margin_steps() + _font_steps()
    for name, step in steps:
        if not step(current):
            continue
        report.after = counter.pages(current)
        taken[name.split(" ")[0]] = _describe(name, current)
        if report.after <= target:
            break
    report.steps = list(taken.values())
    if report.after > target and condense is not None:
        shorter, lines = condense(current, target)
        if lines:
            current = shorter
            report.condensed = lines
            report.after = counter.pages(current)
            report.steps.append("wording shortened")
    return current, report


def _describe(name: str, state: DocState) -> str:
    t, layout = state.typography, state.layout
    if name.startswith("Spacing"):
        return (
            f"spacing tightened (line height {t.line_height:g}, "
            f"{t.paragraph_spacing:g} pt after paragraphs)"
        )
    if name.startswith("Margins"):
        return f"margins {layout.margin_left:g} cm"
    if name.startswith("Entries"):
        return "entries tightened (places on the title line, short points on one line)"
    if name.startswith("Lists"):
        return "short lists on one line"
    return f"font {t.body_size:g} pt"


#: The largest the text grows to when filling a page.
MAX_FILL_BODY = 14.0
MAX_FILL_SPACING = 16.0


def fill_page(state: DocState, counter: PageCounter) -> tuple[DocState, str]:
    """ "Make it fill the page", "no empty space": the text larger, a half point at a
    time, then more space between paragraphs, each kept only while the document stays on
    the pages it has -- measured after every step (Ali, 2026-11-09: "keep enlarging it
    until it fills the whole page"). Returns the new state and what was done."""
    current = state.model_copy(deep=True)
    pages = counter.pages(current)
    t = current.typography
    before_size, before_spacing = t.body_size, t.paragraph_spacing

    def tried(change: Callable[[DocState], bool]) -> bool:
        attempt = current.model_copy(deep=True)
        if not change(attempt) or counter.pages(attempt) > pages:
            return False
        current.typography = attempt.typography
        return True

    def bigger(s: DocState) -> bool:
        ty = s.typography
        if ty.body_size >= MAX_FILL_BODY:
            return False
        ty.body_size = round(ty.body_size + 0.5, 1)
        ty.heading_size = round(ty.heading_size + 0.5, 1)
        ty.title_size = round(ty.title_size + 0.5, 1)
        return True

    def roomier(s: DocState) -> bool:
        ty = s.typography
        if ty.paragraph_spacing >= MAX_FILL_SPACING:
            return False
        ty.paragraph_spacing = round(ty.paragraph_spacing + 2, 1)
        ty.line_height = round(min(1.5, ty.line_height + 0.05), 2)
        return True

    while tried(bigger):
        pass
    while tried(roomier):
        pass
    t = current.typography
    current.page_target = pages  # kept on its pages: a later change that spills is said
    done = []
    if t.body_size != before_size:
        done.append(f"text {before_size:g} -> {t.body_size:g} pt")
    if t.paragraph_spacing != before_spacing:
        done.append(f"space between paragraphs {before_spacing:g} -> {t.paragraph_spacing:g} pt")
    word = "page" if pages == 1 else f"{pages} pages"
    if not done:
        return current, f"It already fills the {word}: one step larger would not fit"
    return current, f"Fills the {word}: " + ", ".join(done)
