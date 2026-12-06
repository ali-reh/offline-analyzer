"""Suite: CHANGE-AWARENESS and long edit chains (Task 28).

Twenty and more edits in a row on one document: after each, the state kept beside the
file is exactly what was asked, the Word file shows it, nothing drifts or goes missing,
the log says what changed, and undo / redo go back and forth exactly.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from pathlib import Path

import pytest
from docx import Document

from offline_analyzer.builder import library, render, rules, store
from offline_analyzer.builder.fill import filled
from offline_analyzer.builder.ops import apply_ops
from offline_analyzer.builder.service import verify
from offline_analyzer.builder.state import DocState
from offline_analyzer.builder.store import Record, save
from tests.builder_support import LINA_VALUES, builder, built_cv

Check = Callable[[DocState], bool]

#: 25 edits in a row on Lina's CV, each with what must be true after it.
CHAIN: list[tuple[str, Check]] = [
    ("make the font Georgia", lambda s: s.typography.body_font == "Georgia"),
    ("font size 11", lambda s: s.typography.body_size == 11),
    # The CV's headings are 15 pt (2026-11-10), 14.5 with the body at 11: a bit bigger is 15.
    ("make the headings a bit bigger", lambda s: s.typography.heading_size == 15),
    (
        "move skills above experience",
        lambda s: (
            [x.id for x in s.sections].index("skills")
            < [x.id for x in s.sections].index("experience")
        ),
    ),
    ("rename summary to Profile", lambda s: s.sections[0].title == "Profile"),
    ("add Tableau to skills", lambda s: s.section("skills").items[-1] == "Tableau"),  # type: ignore[union-attr]
    ("margins 1.5 cm", lambda s: s.layout.margin_left == 1.5),
    ("tighter spacing", lambda s: s.typography.paragraph_spacing == 2),
    ("use dashes for bullets", lambda s: s.typography.bullet == "dash"),
    ("make the headings navy", lambda s: s.typography.accent == "#1F3864"),
    ("remove the certifications section", lambda s: s.section("certifications") is None),
    ("add a section called Volunteering", lambda s: s.sections[-1].title == "Volunteering"),
    ("change Beirut to Dubai", lambda s: "Dubai" in " ".join(s.texts())),
    ("center the name", lambda s: s.typography.title_align == "center"),
    ("make the font a bit smaller", lambda s: s.typography.body_size == 10.5),
    ("two columns", lambda s: s.layout.columns == 2),
    ("put languages in the sidebar", lambda s: s.section("languages").column == "side"),  # type: ignore[union-attr]
    ("line spacing 1.2", lambda s: s.typography.line_height == 1.2),
    ("remove Excel from skills", lambda s: "Excel" not in s.section("skills").items),  # type: ignore[union-attr]
    ("letter size", lambda s: s.layout.page_size == "Letter"),
    # 4 pt more than the new CV's title had by then (2026-11-10: it starts at 24, not 22).
    ("make the name stand out", lambda s: s.typography.title_size >= 26),
    ("single column", lambda s: s.layout.columns == 1),
    ("black and white please", lambda s: s.typography.accent is None),
    ("move education to the top", lambda s: s.sections[0].id == "education"),
    (
        "set the headline to Senior Data Analyst",
        lambda s: s.header.subtitle == "Senior Data Analyst",
    ),
]


def test_twenty_five_edits_in_a_row(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    first = made.state(path)
    changed = 0
    for n, (request, check) in enumerate(CHAIN, 1):
        result = made.edit(path, request)
        assert result.changed or "already like that" in result.reply, (n, request, result.reply)
        changed += result.changed
        kept = store.load(path)
        assert kept is not None
        assert check(kept.state), (n, request)
        assert verify(path, kept.state) == [], (n, request)
        assert kept.state.id == first.id
        assert [p for p in tmp_path.iterdir() if p.is_file()] == [path]
        assert len(kept.log) == changed + 1  # the making, then each change
    # Every check still holds that nothing after it undid.
    final = made.state(path)
    for request, check in CHAIN[-3:]:
        assert check(final), request
    # The facts are all still there.
    words = " ".join(final.texts())
    for fact in (
        "Lina Haddad",
        "Cedar Retail",
        "Byblos Bank",
        "Trained 5 new hires",
        "Power BI",
        "Arabic",
    ):
        assert fact in words


def test_each_step_of_the_chain_can_be_undone_in_order(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    states = [made.state(path)]
    for request, _ in CHAIN[:12]:
        made.edit(path, request)
        states.append(made.state(path))
    for expected in reversed(states[:-1]):
        made.edit(path, "undo")
        assert made.state(path).model_dump() == expected.model_dump()
    assert "nothing to undo" in made.edit(path, "undo").reply.casefold()


def test_redo_puts_back_what_undo_took(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    made.edit(path, "make the font Georgia")
    after = made.state(path)
    made.edit(path, "undo")
    made.edit(path, "redo")
    assert made.state(path).model_dump() == after.model_dump()


def test_a_new_change_after_undo_clears_redo(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    made.edit(path, "make the font Georgia")
    made.edit(path, "undo")
    made.edit(path, "font size 12")
    assert "nothing to redo" in made.edit(path, "redo").reply.casefold()


def test_undo_two_changes(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    start = made.state(path)
    made.edit(path, "make the font Georgia")
    made.edit(path, "font size 12")
    made.edit(path, "undo the last 2 changes")
    assert made.state(path).typography == start.typography


@pytest.mark.parametrize(
    "question",
    [
        "what did you change?",
        "what changed",
        "show me the changes",
        "what have you changed so far",
        "list the edits",
    ],
)
def test_what_did_you_change(question: str, tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    made.edit(path, "make the font Georgia")
    made.edit(path, "move skills above experience")
    result = made.edit(path, question)
    assert not result.changed
    assert "Georgia" in result.reply and "Moved" in result.reply
    assert result.reply.index("Georgia") < result.reply.index("Moved")


def test_nothing_changed_yet(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    assert "Nothing has been changed" in made.edit(path, "what did you change?").reply


def test_a_failed_change_leaves_the_document_as_it_was(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    before, written = made.state(path), path.read_bytes()
    result = made.edit(path, "remove the publications section")
    assert not result.changed
    assert made.state(path).model_dump() == before.model_dump()
    assert path.read_bytes() == written


# --- random chains on every template ------------------------------------------------------------

POOL = [
    "make the font Georgia", "make the font Arial", "use Calibri", "font size 11", "font size 10",
    "make the font a bit bigger", "make the font a bit smaller", "make the headings bigger",
    "make the headings smaller", "tighter spacing", "more breathing room", "line spacing 1.3",
    "single spacing", "margins 1.5 cm", "margins 2 cm", "narrow margins", "letter size", "A4",
    "make it landscape", "make it portrait", "use dashes for bullets", "square bullets",
    "round bullets", "make the headings navy", "black and white please", "add some color",
    "center the name", "left align the name", "justify the text", "align the text left",
    "remove the dividers", "add lines between sections", "make the headings italic",
    "make the headings not italic", "two columns", "single column", "add a section called Notes",
    "remove the notes section",
]  # fmt: skip


def _state_for(key: str) -> DocState:
    return filled(library.load(key), LINA_VALUES) if key.startswith("cv") else library.load(key)


@pytest.mark.parametrize("seed", range(10))
@pytest.mark.parametrize("key", library.names())
def test_a_random_chain_of_twenty_edits(key: str, seed: int, tmp_path: Path) -> None:
    pick = random.Random(f"{key}-{seed}")
    path = tmp_path / "Document.docx"
    state = _state_for(key)
    save(path, Record(state))
    render.write(state, path)
    made = builder()
    expected = state
    history: list[DocState] = []
    for step in range(20):
        request = pick.choice(POOL)
        if step % 7 == 6 and history:
            made.edit(path, "undo")
            expected = history.pop()
        else:
            reading = rules.read(request, expected)
            applied = apply_ops(expected, reading.ops)
            result = made.edit(path, request)
            if result.changed:
                history.append(expected)
                expected = applied.state
        kept = made.state(path)
        assert kept.model_dump(exclude={"page_target"}) == expected.model_dump(
            exclude={"page_target"}
        ), (step, request)
        assert verify(path, kept) == []
        assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["Document.docx"]
    normal = Document(str(path)).styles["Normal"]
    assert normal.font.name == expected.typography.body_font


def test_a_change_that_changes_nothing_is_said_and_not_kept(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    # The CV's own size (2026-11-10: Georgia 11.5; it was Calibri before).
    result = made.edit(path, "font size 11.5")
    assert not result.changed and "already like that" in result.reply
    assert len(store.load(path).history) == 0  # type: ignore[union-attr]
    assert "nothing to undo" in made.edit(path, "undo").reply.casefold()
