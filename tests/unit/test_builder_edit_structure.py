"""Suite: EDIT-STRUCTURE -- sections and fields added, removed, renamed, moved; words
replaced; entries and items changed -- by rule, or by the model's operations (Task 28).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from offline_analyzer.builder import library, rules
from offline_analyzer.builder.fill import filled
from offline_analyzer.builder.model import BadReply, loads
from offline_analyzer.builder.ops import Op, apply_ops, parse_ops
from offline_analyzer.builder.state import DocState
from tests.builder_support import LINA_VALUES, ScriptedModel, built_cv, lina_cv


def titles(state: DocState) -> list[str]:
    return [s.title for s in state.sections]


def skills(state: DocState) -> list[str]:
    found = state.section("skills")
    return found.items if found is not None else []


Check = Callable[[DocState], bool]
CASES: list[tuple[str, Check]] = [
    # remove a section
    ("remove the certifications section", lambda s: "Certifications" not in titles(s)),
    ("delete languages", lambda s: "Languages" not in titles(s)),
    ("get rid of the summary", lambda s: "Summary" not in titles(s)),
    ("drop the education section", lambda s: "Education" not in titles(s)),
    ("take out certifications", lambda s: "Certifications" not in titles(s)),
    ("احذف قسم المهارات", lambda s: "Skills" not in titles(s)),
    ("remove the whole experience section", lambda s: "Experience" not in titles(s)),
    ("delete the work history", lambda s: "Experience" not in titles(s)),
    # rename
    ("rename summary to Profile", lambda s: "Profile" in titles(s) and "Summary" not in titles(s)),
    ("rename the experience section to Work history", lambda s: "Work history" in titles(s)),
    ("call the skills section Tools", lambda s: "Tools" in titles(s) and "Skills" not in titles(s)),
    ("change the education heading to Studies", lambda s: "Studies" in titles(s)),
    ("retitle languages as Spoken languages", lambda s: "Spoken languages" in titles(s)),
    # move
    (
        "move skills above experience",
        lambda s: titles(s).index("Skills") < titles(s).index("Experience"),
    ),
    (
        "put education before experience",
        lambda s: titles(s).index("Education") < titles(s).index("Experience"),
    ),
    ("move the summary to the bottom", lambda s: titles(s)[-1] == "Summary"),
    ("move languages to the top", lambda s: titles(s)[0] == "Languages"),
    (
        "move certifications after education",
        lambda s: titles(s).index("Certifications") == titles(s).index("Education") + 1,
    ),
    ("move skills first", lambda s: titles(s)[0] == "Skills"),
    ("bring education to the top", lambda s: titles(s)[0] == "Education"),
    (
        "move experience below education",
        lambda s: titles(s).index("Experience") == titles(s).index("Education") + 1,
    ),
    # add a section
    ("add a section called Volunteering", lambda s: titles(s)[-1] == "Volunteering"),
    ("add a Projects section", lambda s: "Projects" in titles(s)),
    (
        "add a hobbies section after languages",
        lambda s: titles(s)[titles(s).index("Languages") + 1] == "Hobbies",
    ),
    ("add a new section named Awards at the top", lambda s: titles(s)[0] == "Awards"),
    # (the CV of 2026-11-10 has References already: a section neither CV has)
    ("add a publications section", lambda s: "Publications" in titles(s)),
    # items
    ("add Tableau to skills", lambda s: skills(s)[-1] == "Tableau"),
    ("add Tableau and Looker to my skills", lambda s: skills(s)[-2:] == ["Tableau", "Looker"]),
    (
        "add German to languages",
        lambda s: "German" in (s.section("languages").items if s.section("languages") else []),
    ),
    ("remove Excel from skills", lambda s: "Excel" not in skills(s) and "SQL" in skills(s)),
    (
        "delete French from languages",
        lambda s: (
            "French" not in (s.section("languages").items if s.section("languages") else ["French"])
        ),
    ),
    ("remove pandas from the skills list", lambda s: "pandas" not in skills(s)),
    (
        "add Tableau, Looker and dbt to skills",
        lambda s: skills(s)[-3:] == ["Tableau", "Looker", "dbt"],
    ),
    (
        "remove 'Trained 5 new hires' from experience",
        lambda s: "Trained 5 new hires" not in " ".join(s.texts()),
    ),
    # words
    (
        "change Beirut to Dubai",
        lambda s: "Dubai" in " ".join(s.texts()) and "Beirut" not in " ".join(s.texts()),
    ),
    ("replace Cedar Retail with Cedar Group", lambda s: "Cedar Group" in " ".join(s.texts())),
    (
        "correct 'Byblos Bank' to 'Bank of Byblos'",
        lambda s: "Bank of Byblos" in " ".join(s.texts()),
    ),
    ("change 2018 - 2021 to 2017 - 2021", lambda s: "2017 - 2021" in " ".join(s.texts())),
    # the header
    ("change my name to Lina H. Haddad", lambda s: s.header.title == "Lina H. Haddad"),
    (
        "set the headline to Senior Data Analyst",
        lambda s: s.header.subtitle == "Senior Data Analyst",
    ),
    ("change the job title to BI Analyst", lambda s: s.header.subtitle == "BI Analyst"),
    # a placeholder left to fill
    ("my links is linkedin.com/in/lina", lambda s: "linkedin.com/in/lina" in " ".join(s.texts())),
]


@pytest.mark.parametrize("key", ["cv", "cv_two_column"])
@pytest.mark.parametrize(("request_text", "check"), CASES)
def test_a_structure_request(key: str, request_text: str, check: Check) -> None:
    state = filled(library.load(key), LINA_VALUES)
    reading = rules.read(request_text, state)
    assert not reading.unknown, f"no rule read {reading.unknown!r}"
    applied = apply_ops(state, reading.ops)
    assert not applied.failed, applied.failed
    assert check(applied.state)


@pytest.mark.parametrize(("request_text", "check"), CASES[::5])
def test_a_structure_change_keeps_the_rest(request_text: str, check: Check) -> None:
    before = lina_cv()
    after = apply_ops(before, rules.read(request_text, before).ops).state
    assert after.typography == before.typography and after.layout == before.layout


def test_a_section_that_is_not_there_is_not_done() -> None:
    applied = apply_ops(lina_cv(), [Op(op="remove_section", section="publications")])
    assert applied.failed and "publications" in applied.failed[0]


def test_moving_next_to_a_missing_section_is_not_done() -> None:
    applied = apply_ops(
        lina_cv(), [Op(op="move_section", section="skills", position="after", target="hobbies")]
    )
    assert applied.failed


def test_entries_added_updated_and_removed() -> None:
    state = lina_cv()
    entry = {"title": "Sales Intern", "org": "Zain", "dates": "Summer 2017"}
    ops = [
        Op(op="add_entry", section="experience", entry=entry),
        Op(op="update_entry", section="experience", match="Zain", entry={"dates": "2017"}),
        Op(op="add_item", section="experience", match="Zain", items=["Sold 40 phone plans"]),
    ]
    after = apply_ops(state, ops).state
    experience = after.section("experience")
    assert experience is not None
    zain = experience.entries[-1]
    assert (zain.org, zain.dates, zain.bullets) == ("Zain", "2017", ["Sold 40 phone plans"])
    gone = apply_ops(after, [Op(op="remove_entry", section="experience", match="Zain")]).state
    assert len(gone.section("experience").entries) == 2  # type: ignore[union-attr]


def test_set_text_replaces_a_paragraph() -> None:
    after = apply_ops(
        lina_cv(), [Op(op="set_text", section="summary", index=1, text="New summary.")]
    ).state
    assert after.section("summary").paragraphs == ["New summary."]  # type: ignore[union-attr]


def test_set_field_fills_every_use_and_clears_missing() -> None:
    letter = filled(library.load("cover_letter"), {"full_name": "Omar Saad"})
    assert letter.fill is not None and "recipient_name" in letter.fill.missing
    reading = rules.read("the recipient name is Ms. Rana Khoury", letter)
    after = apply_ops(letter, reading.ops).state
    assert " ".join(after.texts()).count("Ms. Rana Khoury") == 2  # the address and "Dear ..."
    assert after.fill is not None and "recipient_name" not in after.fill.missing


# --- the model's operations -----------------------------------------------------------------


def test_what_no_rule_reads_goes_to_the_model_with_the_document_as_it_is_now(
    tmp_path: Path,
) -> None:
    made, path = built_cv(tmp_path)
    made.edit(path, "font size 11")
    model = ScriptedModel(
        [{"ops": [{"op": "set_text", "section": "summary", "index": 1, "text": "Analyst."}]}]
    )
    made._model = type(made)(model)._model
    result = made.edit(path, "say in the summary that I am an analyst")
    assert result.changed
    prompt = model.prompts[-1]
    assert "Skill: editing a document with operations" in prompt
    assert "body 11 pt" in prompt  # the state now, not the original 10.5
    assert "font size 11" in prompt  # the change log
    assert made.state(path).section("summary").paragraphs == ["Analyst."]  # type: ignore[union-attr]


def test_the_model_asks_when_it_is_unclear(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    made._model = type(made)(
        ScriptedModel([{"ops": [], "question": "What should I change?"}])
    )._model
    result = made.edit(path, "change it")
    assert not result.changed and result.question == "What should I change?"


def test_operations_the_model_got_wrong_are_dropped_and_said(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    size = made.state(path).typography.body_size  # the CV's own (11.5 since 2026-11-10)
    reply = {
        "ops": [{"op": "explode"}, {"op": "set_size", "scope": "body", "delta": 1}, "nonsense"]
    }
    made._model = type(made)(ScriptedModel([reply]))._model
    result = made.edit(path, "do the thing with the size")
    assert made.state(path).typography.body_size == size + 1
    assert any("not understood" in f for f in result.failed)


def test_a_model_change_that_drops_sections_is_refused(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    before = made.state(path)
    reply = {"ops": [{"op": "replace_text", "find": "a", "replace": ""}]}
    made._model = type(made)(ScriptedModel([reply]))._model
    made.edit(path, "tidy the words")
    assert len(made.state(path).sections) == len(before.sections)


@pytest.mark.parametrize(
    "reply",
    [
        '```json\n{"ops": [{"op": "set_size", "scope": "body", "delta": 1}]}\n```',
        'Here you go: {"ops": [{"op": "set_size", "scope": "body", "delta": 1}]} hope it helps',
        '{"ops": [{"op": "set_size", "scope": "body", "delta": 1},]}',
        '{"ops": [{"op": "set_size", "scope": "body", "delta": 1}',
        '<think>bigger</think>{"ops": [{"op": "set_size", "scope": "body", "delta": 1}]}',
        "{“ops”: [{“op”: “set_size”, “scope”: “body”, “delta”: 1}]}",
        '[{"op": "set_size", "scope": "body", "delta": 1}]',
        '{"operations": [{"op": "font_size", "scope": "body", "delta": 1}]}',
    ],
)
def test_malformed_json_is_repaired(reply: str) -> None:
    ops, _dropped = parse_ops(loads(reply))
    assert [(o.op, o.scope, o.delta) for o in ops] == [("set_size", "body", 1)]


@pytest.mark.parametrize("reply", ["", "no json here", "{{{{", "the font is bigger now"])
def test_unreadable_replies_are_said_unreadable(reply: str) -> None:
    with pytest.raises(BadReply):
        loads(reply)


def test_an_unreadable_reply_is_asked_again(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    size = made.state(path).typography.body_size  # the CV's own (11.5 since 2026-11-10)
    model = ScriptedModel(
        ["not json at all", {"ops": [{"op": "set_size", "scope": "body", "delta": 1}]}]
    )
    made._model = type(made)(model)._model
    made.edit(path, "something only the model reads")
    assert len(model.prompts) == 2 and "could not be used" in model.prompts[1]
    assert made.state(path).typography.body_size == size + 1


def test_a_section_reworded_keeps_its_facts(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    punchy = "Data analyst: Power BI dashboards, SQL and Python reports."
    model = ScriptedModel([{"texts": [punchy]}])
    made._model = type(made)(model)._model
    result = made.edit(path, "make the summary more punchy")
    assert result.changed, result.reply
    assert made.state(path).section("summary").paragraphs == [punchy]  # type: ignore[union-attr]
    assert 'Asked: "make the summary more punchy"' in model.prompts[-1]


def test_a_rewording_that_adds_facts_is_not_taken(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    before = made.state(path).section("summary").paragraphs  # type: ignore[union-attr]
    model = ScriptedModel([{"texts": ["Award-winning analyst with 12 years at Google."]}])
    made._model = type(made)(model)._model
    result = made.edit(path, "make the summary more impressive")
    assert not result.changed
    assert made.state(path).section("summary").paragraphs == before  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "request_text",
    [
        "make the summary more punchy", "rewrite the summary",
        "make my profile sound more confident", "shorten the summary",
        "make the summary shorter", "reword the experience section to be more formal",
        "polish the summary", "make the summary more concise",
    ],
)  # fmt: skip
def test_wording_requests_read_as_a_rewrite(request_text: str) -> None:
    state = lina_cv()
    state.sections[0].title = "Profile" if "profile" in request_text else state.sections[0].title
    ops = rules.read(request_text, state).ops
    assert [o.op for o in ops] == ["rewrite_section"]


def test_a_server_error_is_asked_again_then_without_the_schema() -> None:
    from offline_analyzer.builder.model import BuilderModel

    calls: list[object] = []

    class Flaky:
        def chat(self, messages: object, **kw: object) -> str:
            calls.append(kw.get("json_schema"))
            if kw.get("json_schema") is not None:
                raise RuntimeError("Could not connect to Ollama: HTTP Error 500")
            return '{"ops": []}'

    assert BuilderModel(Flaky()).ask("x", {"type": "object"}) == {"ops": []}  # type: ignore[arg-type]
    assert calls[-1] is None and len(calls) == 3


#: What the first run with the real model found (docs/upgrades/02_TEST_REPORT.md).
RUN_1: list[tuple[str, Check]] = [
    ("remove my first job", lambda s: s.section("experience") is not None),  # not the section
    (
        "add a line to the summary saying I mentor juniors",
        lambda s: s.section("summary").paragraphs == lina_cv().section("summary").paragraphs,
    ),  # type: ignore[union-attr]
    (
        "my linkedin is linkedin.com/in/lina",
        lambda s: "linkedin.com/in/lina" in " ".join(s.texts()),
    ),
    (
        "my phone number changed to +961 76 555 444",
        lambda s: (
            "+961 76 555 444" in " ".join(s.texts())
            and "+961 70 123 456" not in " ".join(s.texts())
        ),
    ),
    (
        "change my job title at the top to Senior Analyst",
        lambda s: s.header.subtitle == "Senior Analyst",
    ),
    ("my email is now lina@cedar.com", lambda s: "lina@cedar.com" in " ".join(s.texts())),
]


@pytest.mark.parametrize(("request_text", "check"), RUN_1)
def test_what_the_first_model_run_found(request_text: str, check: Check) -> None:
    state = lina_cv()
    applied = apply_ops(state, rules.read(request_text, state).ops)
    assert check(applied.state)


def test_an_item_added_to_an_unfilled_list_closes_the_gap() -> None:
    from offline_analyzer.builder import render

    values = {**LINA_VALUES, "certifications": []}
    state = filled(library.load("cv"), values)
    assert state.fill is not None and "certifications" in state.fill.missing
    after = apply_ops(
        state, [Op(op="add_item", section="certifications", items=["PMP, 2024"])]
    ).state
    assert after.section("certifications").items == ["PMP, 2024"]  # type: ignore[union-attr]
    assert "certifications" not in after.fill.missing  # type: ignore[union-attr]
    assert render.drawn(after).section("certifications") is not None


def test_a_section_said_again_takes_the_items() -> None:
    op = Op(op="add_section", title="Certifications", kind="list", items=["PMP, 2024"])
    after = apply_ops(lina_cv(), [op]).state
    assert after.section("certifications").items[-1] == "PMP, 2024"  # type: ignore[union-attr]
    assert [s.title for s in after.sections].count("Certifications") == 1


def test_a_field_is_not_filled_with_nothing() -> None:
    applied = apply_ops(lina_cv(), [Op(op="set_field", field="links", text="")])
    assert applied.failed


@pytest.mark.parametrize(
    ("request_text", "gone"),
    [
        ("remove my first job", "Byblos Bank"),
        ("delete my latest job", "Cedar Retail"),
        ("remove the oldest position", "Byblos Bank"),
    ],
)
def test_an_entry_removed_by_its_place(request_text: str, gone: str) -> None:
    """Eval run 2: "remove my first job" -- the model said remove_entry but not which."""
    state = lina_cv()
    after = apply_ops(state, rules.read(request_text, state).ops).state
    assert gone not in " ".join(after.texts())
    assert after.section("experience") is not None


def test_a_rewording_that_adds_facts_is_asked_once_more(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    better = "Data analyst who builds Power BI dashboards and automates reports in Python."
    model = ScriptedModel([{"texts": ["Analyst with 12 years at Google."]}, {"texts": [better]}])
    made._model = type(made)(model)._model
    result = made.edit(path, "rewrite the summary to sound more confident")
    assert result.changed and "added facts" in model.prompts[-1]
    assert made.state(path).section("summary").paragraphs == [better]  # type: ignore[union-attr]


def test_shorter_that_is_not_shorter_is_asked_again(tmp_path: Path) -> None:
    """Eval run 2: "make the summary shorter" came back as long, and was reported as added
    facts."""
    made, path = built_cv(tmp_path)
    before = made.state(path).section("summary").paragraphs[0]  # type: ignore[union-attr]
    longer = before + " Always."
    short = "Data analyst: Power BI dashboards, SQL and Python reports."
    model = ScriptedModel([{"texts": [longer]}, {"texts": [short]}])
    made._model = type(made)(model)._model
    result = made.edit(path, "make the summary shorter")
    assert result.changed and "not shorter" in model.prompts[-1]
    assert made.state(path).section("summary").paragraphs == [short]  # type: ignore[union-attr]


def test_no_shorter_wording_is_said_so(tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    before = made.state(path).section("summary").paragraphs[0]  # type: ignore[union-attr]
    model = ScriptedModel([{"texts": [before + " Yes."]}, {"texts": [before + " Yes!"]}])
    made._model = type(made)(model)._model
    result = made.edit(path, "make the summary shorter")
    assert not result.changed and "no shorter wording" in result.reply
