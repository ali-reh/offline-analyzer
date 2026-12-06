"""Pre-training evaluation: measured values, verdict rules, no invented labels."""

# ruff: noqa: E501

from __future__ import annotations

import json
from pathlib import Path

from offline_analyzer.dataset_pipeline.config import PipelineConfig
from offline_analyzer.dataset_pipeline.evaluation import evaluate, write_outputs
from offline_analyzer.dataset_pipeline.suitability import IMPROVE, NOT_READY

TEXT = "صدر عن قيادة الجيش مديرية التوجيه البيان الآتي: أوقفت وحدة من الجيش المواطن {n} في بعلبك لحيازته أسلحة."


def _data(tmp_path: Path, labels: bool = True) -> Path:
    src = tmp_path / "in"
    src.mkdir()
    rows = []
    for i in range(60):
        r = {
            "id": i,
            "date": f"202{i % 3 + 4}-01-01",
            "title": f"t{i}",
            "source_url": f"https://nna-leb.gov.lb/ar/news/{i}",
            "text": TEXT.format(
                n=f"شخص رقم {i} " + " ".join(f"كلمة{i}_{k}" for k in range(i % 7 + 3))
            ),
        }
        if labels:
            r["agency"] = "army" if i % 4 else "isf"
        rows.append(r)
    rows.append(dict(rows[0]))  # an exact duplicate
    (src / "d.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    return src


def _config(**ev) -> PipelineConfig:
    c = PipelineConfig()
    c.evaluation.category_field = "agency"
    for k, v in ev.items():
        setattr(c.evaluation, k, v)
    return c


def test_evaluation_writes_every_report_and_keeps_originals(tmp_path: Path):
    src = _data(tmp_path)
    before = (src / "d.jsonl").read_bytes()
    out = tmp_path / "dataset_evaluation"
    e = evaluate(_config(label_fields=["agency"]), src, out)
    write_outputs(e)
    assert (src / "d.jsonl").read_bytes() == before
    assert (out / "original" / "d.jsonl").read_bytes() == before
    for name in (
        "dataset_overview.json",
        "dataset_statistics.csv",
        "quality_analysis.json",
        "training_suitability.json",
        "dataset_evaluation.html",
        "cleaning_log.txt",
    ):
        assert (out / "reports" / name).is_file(), name
    m = e.metrics
    assert m["overview"]["documents"] == 61
    assert m["quality"]["duplicate_documents"]["count"] == 1
    assert m["cleaned"]["documents"] == 60
    assert m["composition"]["year"] == {"2024": 21, "2025": 20, "2026": 20}
    assert m["labels"]["distribution"] == {"army": 45, "isf": 16}


def test_no_label_field_means_classification_not_ready(tmp_path: Path):
    e = evaluate(_config(), _data(tmp_path, labels=False), tmp_path / "o")
    assert e.suitability["document_classification"]["verdict"] == NOT_READY
    assert e.metrics["labels"]["distribution"] == {}  # nothing invented


def test_text_only_data_is_never_ready_for_ocr_or_fine_tuning(tmp_path: Path):
    e = evaluate(_config(label_fields=["agency"]), _data(tmp_path), tmp_path / "o")
    assert e.suitability["ocr_evaluation"]["verdict"] == NOT_READY
    assert e.suitability["llm_fine_tuning"]["verdict"] == NOT_READY
    assert e.suitability["summarization"]["verdict"] == NOT_READY


def test_small_classes_and_weak_labels_block_ready(tmp_path: Path):
    e = evaluate(
        _config(label_fields=["agency"], label_note="keyword rule"), _data(tmp_path), tmp_path / "o"
    )
    v = e.suitability["document_classification"]
    assert v["verdict"] in (IMPROVE, NOT_READY)
    assert any("rule" in r for r in v["reasons"])
    assert any("smallest class" in r for r in v["reasons"])


def test_estimates_are_marked_as_estimates(tmp_path: Path):
    e = evaluate(_config(), _data(tmp_path), tmp_path / "o")
    q = e.metrics["quality"]
    assert q["duplicate_documents"]["measured"] is True
    for key in (
        "incomplete_documents",
        "boilerplate_documents",
        "ocr_artifacts",
        "irrelevant_content",
    ):
        assert q[key]["measured"] is False
    assert q["irrelevant_content"]["count"] is None  # not assessed without keywords


def test_labels_confounded_with_time_are_flagged():
    from offline_analyzer.dataset_pipeline.suitability import _time_confound

    by_year = {"security": {"2022": 900, "2023": 900, "2026": 100}, "politics": {"2026": 800}}
    reason = _time_confound(by_year)
    assert reason and "confounded with time" in reason and "'security'" in reason
    assert _time_confound({"a": {"2025": 50, "2026": 50}, "b": {"2025": 40, "2026": 60}}) is None


def test_every_classification_verdict_states_its_evidence(tmp_path: Path):
    e = evaluate(_config(label_fields=["agency"]), _data(tmp_path), tmp_path / "o")
    assert e.suitability["document_classification"]["reasons"][0].startswith("2 classes in agency")
