"""Scoring code for the retrieval, classification, OCR and RAFT datasets."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "datasets"))
sys.path.insert(0, str(ROOT / "scripts" / "train" / "extract"))
sys.path.insert(0, str(ROOT / "scripts" / "train" / "raft"))

import build_raft  # noqa: E402
import eval_classification  # noqa: E402
import eval_ocr  # noqa: E402
import eval_retrieval  # noqa: E402


def _ir_folder(tmp_path: Path) -> Path:
    docs = [
        {
            "_id": "1",
            "title": "توقيف عصابة سرقة سيارات في طرابلس",
            "text": "أوقفت شعبة المعلومات عصابة سرقة سيارات.",
        },
        {
            "_id": "2",
            "title": "الجيش يدهم حي الشراونة",
            "text": "دهمت وحدات الجيش حي الشراونة في بعلبك.",
        },
        {
            "_id": "3",
            "title": "الأمن العام يحذر من عروض هجرة وهمية",
            "text": "حذر الأمن العام من عروض جنسية أوروبية.",
        },
    ]
    (tmp_path / "qrels").mkdir()
    (tmp_path / "corpus.jsonl").write_text(
        "".join(json.dumps(d, ensure_ascii=False) + "\n" for d in docs), encoding="utf-8"
    )
    qs = [
        {"_id": "q1", "text": "مداهمة الشراونة", "lang": "ar", "target": "2"},
        {"_id": "q2", "text": "fake European citizenship offers", "lang": "en", "target": "3"},
    ]
    (tmp_path / "queries.jsonl").write_text(
        "".join(json.dumps(q, ensure_ascii=False) + "\n" for q in qs), encoding="utf-8"
    )
    (tmp_path / "qrels" / "test.tsv").write_text(
        "query-id\tcorpus-id\tscore\nq1\t2\t2\nq2\t3\t2\n", encoding="utf-8"
    )
    return tmp_path


def test_retrieval_perfect_and_bm25(tmp_path: Path) -> None:
    folder = _ir_folder(tmp_path)
    perfect = eval_retrieval.evaluate(folder, {"q1": ["2"], "q2": ["3"]})
    assert perfect["all"]["recall@1"] == 1.0 and perfect["all"]["ndcg@10"] == 1.0
    bm25 = eval_retrieval.evaluate(folder, eval_retrieval.bm25_run(folder))
    assert bm25["arabic"]["recall@1"] == 1.0  # folded "الشراونة" matches
    assert bm25["english"]["recall@10"] == 0.0  # lexical search cannot cross languages


def test_retrieval_tokens_fold_letter_forms() -> None:
    assert eval_retrieval.tokens("الإجراءات") == eval_retrieval.tokens("الاجراءات")


def test_classification_scores() -> None:
    test = [{"id": 1, "label": "a"}, {"id": 2, "label": "a"}, {"id": 3, "label": "b"}]
    res = eval_classification.score(test, {1: "a", 2: "b", 3: "b"})
    assert res["accuracy"] == round(2 / 3, 3)
    assert res["per_class"]["a"]["recall"] == 0.5 and res["per_class"]["b"]["precision"] == 0.5


def test_naive_bayes_learns_words() -> None:
    train = [{"id": i, "label": "army", "t": "وحدات الجيش دهمت"} for i in range(5)]
    train += [{"id": 10 + i, "label": "isf", "t": "شعبة المعلومات أوقفت"} for i in range(5)]
    preds = eval_classification.naive_bayes(train, [{"id": 99, "t": "دهمت وحدات"}], "t")
    assert preds[99] == "army"


def test_ocr_rates() -> None:
    assert eval_ocr.rates("قوى الأمن", "قوى الأمن", folded=False) == (0.0, 0.0)
    cer, wer = eval_ocr.rates("قوى الأمن", "قوى الامن", folded=False)
    assert cer > 0 and wer == 0.5
    assert eval_ocr.rates("قوى الأمن", "قوى الامن", folded=True) == (0.0, 0.0)
    assert eval_ocr.rates("٢٠٢٤", "2024", folded=True) == (0.0, 0.0)
    assert eval_ocr.rates("نص", "", folded=False) == (1.0, 1.0)


def test_raft_check() -> None:
    ctx = {"absent": False, "gold_n": 2, "passages": [{"n": 1}, {"n": 2}, {"n": 3}]}
    assert build_raft.check(ctx, "أوقفت شعبة المعلومات المشتبه به [2].") is None
    assert "does not cite" in build_raft.check(ctx, "أوقفت شعبة المعلومات المشتبه به [1].")
    assert "do not exist" in build_raft.check(ctx, "أوقفت شعبة المعلومات المشتبه به [2][7].")
    absent = {**ctx, "absent": True, "gold_n": None}
    assert build_raft.check(absent, "لا تتضمن المقاطع جواباً عن هذا السؤال.") is None
    assert build_raft.check(absent, "الجواب هو كذا [1].") is not None


def test_statement_frame_removed() -> None:
    sys.path.insert(0, str(ROOT / "src"))
    import build_classification as bc

    out = bc.strip_frame(
        "الجيش: توقيف مطلوبين في بعلبك",
        "صدر عن قيادة الجيش - مديرية التوجيه البيان الآتي: "
        '"أوقفت دورية من مديرية المخابرات مطلوبين."',
    )
    assert out.startswith("توقيف مطلوبين في بعلبك")
    assert "صدر عن" not in out and "البيان" not in out and '"' not in out
    assert "الجيش" not in out and "المخابرات" not in out and "[جهة أمنية]" in out
    news = bc.strip_frame(
        "قصف على الخيام", 'أفاد مندوب "الوكالة الوطنية للإعلام" في مرجعيون عن قصف مدفعي.'
    )
    assert "الوكالة" not in news and "مندوب" not in news and "قصف مدفعي" in news
