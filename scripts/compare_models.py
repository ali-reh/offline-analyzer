"""Chat models side by side on the evaluation set (trainplan.md Phase 9).

    python scripts/compare_models.py qwen3:8b qwen3:14b
    python scripts/compare_models.py qwen3:8b qwen3:14b --out report.json
    python scripts/compare_models.py qwen3:8b qwen3:14b --set templates

Each model answers all the questions -- router, rewrite and answer -- one model after
another, each with the card to itself. Prints each one's numbers, its speed and how
much of it fit on the GPU, then what only one of them gets right, and writes it all as
JSON. The first model is the one the others are measured against. A model this
Ollama does not have is skipped, with the command to pull it.

With --set templates it is the template filler's work instead (TF3): extracting each
template's fields from its sources and writing one field in a style, with thinking
off and on, scored against tests/fixtures/templates. Each model is also loaded at a
range of window sizes, to find the largest that stays entirely on the GPU.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date
from pathlib import Path

from offline_analyzer.config.settings import Settings, get_settings
from offline_analyzer.evaluation import load_questions
from offline_analyzer.evaluation.compare import (
    as_json,
    compare,
    installed,
    print_comparison,
    run_model,
)
from offline_analyzer.evaluation.gate import RETRIES

#: Window sizes tried on each model for --set templates; Qwen3 holds 40960 at most.
CONTEXT_SIZES = (8192, 12288, 16384, 20480, 24576, 32768, 40960)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("models", nargs="+", help="chat models, the first one to compare with")
    parser.add_argument("--out", type=Path, help="where the JSON report goes")
    parser.add_argument(
        "--retries", type=int, default=RETRIES, help="how often a failure is asked again"
    )
    parser.add_argument(
        "--set", choices=("chat", "templates"), default="chat", help="which work to compare"
    )
    parser.add_argument(
        "--think",
        choices=("off", "on", "both"),
        default="both",
        help="--set templates: run with reasoning off, on, or each in turn",
    )
    parser.add_argument(
        "--n-ctx", type=int, help="--set templates: the window to run in (default llm.n_ctx)"
    )
    parser.add_argument(
        "--no-probe", action="store_true", help="--set templates: skip the window sizes"
    )
    args = parser.parse_args(argv)

    settings = get_settings().model_copy(deep=True)
    models = list(dict.fromkeys(args.models))
    if settings.llm.backend == "ollama":
        have = installed(settings.llm.ollama_url)
        missing = [model for model in models if model not in have]
        for model in missing:
            print(f"{model} is not in Ollama: run `ollama pull {model}` first.", file=sys.stderr)
        models = [model for model in models if model not in missing]
    if not models:
        return 1

    # One INFO line per retrieval would bury the comparison.
    logging.disable(logging.INFO)
    if args.set == "templates":
        return _templates(settings, models, args)
    questions = load_questions()
    runs = []
    for model in models:
        print(f"Asking {len(questions)} questions on {model} ...", file=sys.stderr, flush=True)
        runs.append(run_model(settings, model, questions, retries=args.retries))
    comparison = compare(runs)
    print_comparison(comparison)

    out = args.out or settings.paths.data / "reports" / f"models-{date.today().isoformat()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(as_json(comparison), indent=2, ensure_ascii=False) + "\n", "utf-8")
    print(f"\nWritten to {out}")
    return 0


def _templates(settings: Settings, models: list[str], args: argparse.Namespace) -> int:
    from offline_analyzer.evaluation import templates

    if args.n_ctx:
        settings.llm.n_ctx = args.n_ctx
    work = templates.TemplateSet.load(settings)
    thinking = {"off": (False,), "on": (True,), "both": (False, True)}[args.think]
    fits: dict[str, list[templates.ContextFit]] = {}
    runs = []
    for model in models:
        if settings.llm.backend == "ollama" and not args.no_probe:
            print(f"Window sizes on {model} ...", file=sys.stderr, flush=True)
            fits[model] = templates.probe_context(
                settings.llm.ollama_url, model, work.largest_prompt(), CONTEXT_SIZES
            )
        for think in thinking:
            print(
                f"{len(work.cases)} templates and {len(work.writing)} fields to write on "
                f"{model}, think {'on' if think else 'off'}, n_ctx {settings.llm.n_ctx} ...",
                file=sys.stderr,
                flush=True,
            )
            runs.append(
                templates.run_templates(
                    settings,
                    model,
                    think=think,
                    cases=work.cases,
                    writing=work.writing,
                    pages=work.pages,
                )
            )
    templates.print_runs(runs, fits)

    name = f"templates-models-{date.today().isoformat()}.json"
    out = args.out or settings.paths.data / "reports" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    report = {"n_ctx": settings.llm.n_ctx, **templates.as_json(runs, fits)}
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", "utf-8")
    print(f"\nWritten to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
