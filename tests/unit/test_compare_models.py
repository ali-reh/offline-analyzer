"""Chat models side by side (trainplan.md Phase 9), without a model: made-up runs."""

from __future__ import annotations

import json

import pytest

from offline_analyzer.evaluation.compare import (
    ModelRun,
    as_json,
    compare,
    gpu_fit,
    print_comparison,
    verdict_line,
)
from offline_analyzer.evaluation.gate import Verdict


def _verdict(qid: str, ok: bool) -> Verdict:
    return Verdict(qid, f"{qid}?", int(ok), 1, "" if ok else f"{qid} went wrong")


def _run(model: str, passed: dict[str, bool], ms: int, gpu: str = "100% GPU") -> ModelRun:
    return ModelRun(
        model=model,
        metrics={"facts_present": sum(passed.values()) / len(passed), "not_found_rate": 1.0},
        verdicts={qid: _verdict(qid, ok) for qid, ok in passed.items()},
        seconds=600.0,
        gpu=gpu,
        latencies_ms=[ms] * 4,
    )


SMALL = _run("qwen3:8b", {"rent": True, "who-else": False, "count": False}, ms=1900)
LARGE = _run(
    "qwen3:14b",
    {"rent": False, "who-else": True, "count": True},
    ms=5700,
    gpu="78% GPU, the rest on the CPU",
)


def test_each_model_is_compared_with_the_first_question_by_question() -> None:
    comparison = compare([SMALL, LARGE])
    assert comparison.gains["qwen3:14b"] == [
        ("who-else", "who-else went wrong"),  # why the first one failed it
        ("count", "count went wrong"),
    ]
    assert comparison.losses["qwen3:14b"] == [("rent", "rent went wrong")]


def test_the_verdict_says_how_much_slower_as_well_as_how_many_more() -> None:
    """A 14B that scores two points better and answers in 90 s is not better: the
    line has to say both, and how much of it fit on the card."""
    line = verdict_line(SMALL, LARGE)
    assert line.startswith("qwen3:14b vs qwen3:8b: +1 right (2 vs 1)")
    assert "the median answer 3.0x slower (5700 ms vs 1900 ms)" in line
    assert line.endswith("78% GPU, the rest on the CPU")
    assert "1.5x faster" in verdict_line(_run("a", {"x": True}, 3000), _run("b", {"x": True}, 2000))


def test_gpu_fit_says_when_a_model_spills_onto_the_cpu() -> None:
    assert gpu_fit(9_300, 9_300) == "100% GPU"
    assert gpu_fit(10_000, 6_100) == "61% GPU, the rest on the CPU"
    assert gpu_fit(0, 0) == "n/a"


def test_the_report_prints_and_is_json(capsys) -> None:  # type: ignore[no-untyped-def]
    comparison = compare([SMALL, LARGE])
    print_comparison(comparison)
    printed = capsys.readouterr().out
    assert "questions right" in printed and "1/3" in printed and "2/3" in printed
    assert "only qwen3:14b gets right" in printed and "only qwen3:8b gets right" in printed
    report = json.loads(json.dumps(as_json(comparison)))
    assert [m["model"] for m in report["models"]] == ["qwen3:8b", "qwen3:14b"]
    assert report["models"][1]["gpu"].startswith("78% GPU")


def test_a_missing_model_is_skipped_with_the_command_to_pull_it(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import compare_models

    monkeypatch.setattr(compare_models, "installed", lambda url: set())
    assert compare_models.main(["qwen3:32b"]) == 1
    assert "ollama pull qwen3:32b" in capsys.readouterr().err


def test_eval_chat_takes_the_chat_model_to_use(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import eval_chat

    seen: list[str | None] = []

    def stop_at_prepare(settings, *, rebuild):  # type: ignore[no-untyped-def]
        seen.append(settings.chat.model)
        raise SystemExit(0)

    monkeypatch.setattr(eval_chat, "prepare", stop_at_prepare)
    with pytest.raises(SystemExit):
        eval_chat.main(["--model", "qwen3:14b"])
    assert seen == ["qwen3:14b"]
