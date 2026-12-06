"""Measure how well the chat understands requests (offline_analyzer.evaluation.requests).

    python scripts/eval_requests.py                    # the rules alone (no model, instant)
    python scripts/eval_requests.py --model            # with this machine's chat model
    python scripts/eval_requests.py --model qwen3:14b  # with another Ollama model
    python scripts/eval_requests.py --only false_action --only wrong_detail
    python scripts/eval_requests.py --save-baseline    # what passes now, as the baseline
    python scripts/eval_requests.py --gate             # exit 1 if a case that passed fails
    python scripts/eval_requests.py --json run.json    # every case's reading, for diffing

The rules alone are what tests/unit/test_assistant_eval.py gates on; with a model the
run has its own baseline (baseline_model.json), since a model reads a little
differently from run to run.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from offline_analyzer.config.settings import Settings
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.evaluation import requests as evaluation
from offline_analyzer.llm.factory import build_language_model


def _model(name: str) -> LanguageModel:
    real = Settings()
    chosen = name or real.chat.model or real.llm.ollama_model
    llm = real.llm.model_copy(update={"backend": "ollama", "ollama_model": chosen})
    print(f"model: {chosen}", file=sys.stderr)
    return build_language_model(real.model_copy(update={"llm": llm}))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", nargs="?", const="", default=None, help="read with a model")
    parser.add_argument("--only", action="append", choices=evaluation.PROBLEMS, default=[])
    parser.add_argument("--ids", nargs="*", default=[], help="only these cases")
    parser.add_argument("--save-baseline", action="store_true")
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--json", type=Path, help="write every case's reading here")
    parser.add_argument(
        "--reader",
        action="store_true",
        help="the model reads each message first (services/reader.py)",
    )
    args = parser.parse_args()

    cases = evaluation.load_cases()
    if args.ids:
        cases = [c for c in cases if c.id in set(args.ids)]
    model = _model(args.model) if args.model is not None else None
    baseline_path = (
        evaluation.FIXTURES / ("baseline_reader.json" if args.reader else "baseline_model.json")
        if model is not None
        else evaluation.BASELINE
    )
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        assistant = evaluation.make_assistant(model, home, reader=args.reader)
        results = evaluation.run(
            cases,
            assistant,
            home,
            on_result=(lambda r: print(".", end="", file=sys.stderr, flush=True))
            if model is not None
            else None,
        )
    print(file=sys.stderr)
    shown = [r for r in results if not args.only or r.problem in args.only]
    print(evaluation.report(shown if args.only else results))
    print(f"\n{len(results)} cases in {time.monotonic() - started:.1f} s")

    if args.json is not None:
        records = [
            {
                "id": r.case.id,
                "message": r.case.message,
                "kind": r.case.kind,
                "wanted": r.case.intent,
                "got": r.plan.intent.value,
                "problem": r.problem,
                "why": r.why,
            }
            for r in results
        ]
        args.json.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.save_baseline:
        evaluation.save_baseline(results, cases, baseline_path)
        print(f"baseline saved: {baseline_path}")
    if args.gate:
        baseline = evaluation.load_baseline(baseline_path)
        if baseline is None:
            print("no baseline yet: --save-baseline first")
            return 1
        broken = evaluation.regressions(results, baseline)
        for result in broken:
            print(f"REGRESSED {result.case.id}: {result.case.message!r} -> {result.why}")
        return 1 if broken else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
