"""How well the chat understands requests (evaluation/requests.py): the scoring, and
the gate that keeps the rules from slipping back on the labelled set."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.evaluation import requests as evaluation
from offline_analyzer.evaluation.requests import Case, judge
from offline_analyzer.services.assistant import Intent, Plan


def case(intent: str, **expected: object) -> Case:
    return Case(id="c", message="m", kind="request", intent=intent, expected=dict(expected))


def test_a_question_read_as_something_to_do_is_a_false_action() -> None:
    assert judge(case("ask"), Plan(Intent.EXPORT, "m")).problem == "false_action"
    assert judge(case("ask"), Plan(Intent.ASK, "m")).ok


def test_a_request_answered_with_words_or_read_as_another_is_said_so() -> None:
    assert judge(case("export"), Plan(Intent.ASK, "m")).problem == "missed_action"
    assert judge(case("export"), Plan(Intent.IMPORT, "m")).problem == "wrong_action"


def test_what_the_app_cannot_do_yet_is_counted_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(evaluation, "FUTURE", frozenset({"translate_document"}))
    answered = judge(case("translate_document"), Plan(Intent.ASK, "m"))
    other = judge(case("translate_document"), Plan(Intent.OPEN_DOCUMENT, "m"))

    assert (answered.problem, answered.why) == ("not_yet", "answered")
    assert (other.problem, other.why) == ("not_yet", "did open_document instead")


def test_a_document_converted_is_a_file_sent_in_that_format() -> None:
    assert judge(case("convert_document"), Plan(Intent.SEND_FILE, "m")).ok


@pytest.mark.parametrize(
    ("expected", "plan", "ok"),
    [
        ({"template": "CV (modern)"}, {"template_name": "CV (modern)", "template_id": "t"}, True),
        ({"template": "CV (modern)"}, {"template_name": "CV (classic)", "template_id": "t"}, False),
        ({"template": None, "options": ["A", "B"]}, {"options": ("B", "A")}, True),
        ({"template": None}, {"template_name": "A", "template_id": "t"}, False),
        (
            {"template": "@attached:T.docx"},
            {"template_name": "T.docx", "template_file": Path("x/T.docx")},
            True,
        ),
        ({"template": "@attached:T.docx"}, {"template_name": "A", "template_id": "t"}, False),
        ({"brief": "a mobile app for a gym"}, {"brief": "mobile app for a gym"}, True),
        ({"brief": "a mobile app for a gym"}, {"brief": "gym and fill this"}, False),
        ({}, {"brief": "for me"}, False),  # no brief wanted: none given
    ],
)
def test_a_writing_requests_details(
    expected: dict[str, object], plan: dict[str, object], ok: bool
) -> None:
    result = judge(case("write_document", **expected), Plan(Intent.WRITE_DOCUMENT, "m", **plan))  # type: ignore[arg-type]

    assert result.ok is ok
    assert result.problem == ("" if ok else "wrong_detail")


def test_the_rules_keep_every_case_that_passed(tmp_path: Path) -> None:
    """The labelled set read by the rules alone (no model): a case that passed in the
    baseline and fails now is a regression. New passes are welcome; save them with
    scripts/eval_requests.py --save-baseline."""
    baseline = evaluation.load_baseline()
    if not evaluation.MESSAGES.is_file() or baseline is None:
        pytest.skip("no labelled set or no baseline yet")
    cases = evaluation.load_cases()
    results = evaluation.run(cases, evaluation.make_assistant(None, tmp_path), tmp_path)

    broken = evaluation.regressions(results, baseline)

    assert not broken, "\n".join(
        f"{r.case.id}: {r.case.message!r} -> {r.problem} {r.why}" for r in broken
    )
