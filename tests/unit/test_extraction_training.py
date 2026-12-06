"""The checks that decide what the extraction fine-tune is trained on (scripts/train/extract)."""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "train" / "extract"))

from common import build_prompt, check_reply, fold, grounded
from eval_extract import f1, parse, score

DOC = {
    "id": 1,
    "date": "2026-05-02",
    "title": "قوى الأمن: توقيف شخصين وضبط كمية من حشيشة الكيف في بعلبك",
    "text": "صدر عن المديرية العامة لقوى الأمن الداخلي البلاغ التالي: أوقفت دورية في محلة بعلبك كل\u064bا من ح. ح. (مواليد عام 1990، سوري) "
    "و[اسم محجوب] (مواليد عام 1985، لبناني)، وضبطت بحوزتهما 5 كلغ من حشيشة الكيف. أجري المقتضى القانوني بحقهما.",
}


def full(**over):
    reply = {
        "document_type": "بيان",
        "issuer": "المديرية العامة لقوى الأمن الداخلي",
        "event_date": None,
        "places": ["بعلبك"],
        "people": [{"name": "ح. ح.", "birth_year": 1990, "nationality": "سوري", "role": "موقوف"}],
        "organizations": [],
        "events": ["توقيف شخصين"],
        "seized_items": [{"item": "حشيشة الكيف", "quantity": "5 كلغ"}],
        "counts": {"arrested": 2, "killed": None, "injured": None},
        "summary": "توقيف شخصين في بعلبك.",
    }
    reply.update(over)
    return reply


def test_fold_ignores_diacritics_letter_forms_and_punctuation():
    assert fold("كل\u064bا من «ح. ح.»") == fold("كلا من ح ح")
    assert fold("الأمن") == fold("الامن")


def test_grounding_is_verbatim_after_folding():
    assert grounded("وضبطت بحوزتهما 5 كلغ من حشيشة الكيف", DOC["text"])
    assert not grounded("وضبطت بحوزتهما 7 كلغ من حشيشة الكيف", DOC["text"])
    assert not grounded("وضبطت بحوزتهما 5 كلغ من حشيشة الك", DOC["text"])  # cut mid-word


def test_full_reply_passes_and_invented_values_fail():
    assert check_reply("full", full(), DOC) == []
    assert any(
        "not in the document" in p for p in check_reply("full", full(places=["طرابلس"]), DOC)
    )
    bad_year = full(
        people=[{"name": "ح. ح.", "birth_year": 1991, "nationality": None, "role": None}]
    )
    assert any("birth year" in p for p in check_reply("full", bad_year, DOC))
    assert check_reply("full", {"places": []}, DOC)  # schema


def test_answer_must_quote_the_document():
    ok = {
        "found": True,
        "answer": "5 كلغ من حشيشة الكيف",
        "evidence": ["وضبطت بحوزتهما 5 كلغ من حشيشة الكيف"],
    }
    assert check_reply("ask", ok, DOC, "ما المضبوطات؟") == []
    made_up = dict(ok, evidence=["وضبطت بحوزتهما مسدس\u064bا حربي\u064bا"])
    assert check_reply("ask", made_up, DOC, "ما المضبوطات؟")


def test_absent_answer_must_be_empty():
    assert check_reply("absent", {"found": False, "answer": None, "evidence": []}, DOC) == []
    assert check_reply("absent", {"found": False, "answer": "ربما", "evidence": []}, DOC)


def test_english_question_needs_english_answer():
    arabic = {"found": True, "answer": "حشيشة الكيف", "evidence": ["حشيشة الكيف"]}
    assert check_reply("ask", arabic, DOC, "What was seized?")
    english = {
        "found": True,
        "answer": "5 kg of cannabis (حشيشة الكيف)",
        "evidence": ["حشيشة الكيف"],
    }
    assert check_reply("ask", english, DOC, "What was seized?") == []


def test_prompt_holds_document_and_request_and_fits():
    p = build_prompt(DOC, "ask", "ما المضبوطات؟")
    assert '<document id="1"' in p and "الطلب: ما المضبوطات؟" in p
    assert (
        len(build_prompt(DOC | {"text": "ا" * 3000}, "full")) < 5200
    )  # ~2048 tokens with the reply


def test_eval_parses_fenced_json_and_scores():
    assert parse('```json\n{"found": false, "answer": null, "evidence": []}\n```') == {
        "found": False,
        "answer": None,
        "evidence": [],
    }
    assert f1({"a", "b"}, {"a"}) == 2 / 3
    row = {"kind": "full", "gold": full()}
    assert score(row, full(), DOC["text"])["fields_f1"] == 1.0
    row = {"kind": "absent", "gold": {"found": False, "answer": None, "evidence": []}}
    assert (
        score(row, {"found": True, "answer": "x", "evidence": ["x"]}, DOC["text"])["found_correct"]
        is False
    )
