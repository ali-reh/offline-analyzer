"""The analysis benchmark: a corpus imported as a person uploads it, then every question
asked as the window asks it, scored against the reference answers (evaluation/analysis.py).

    python scripts/eval_analysis.py --corpus ../analysis-bench/corpus ../analysis-bench/corpus_ar \
        --questions ../analysis-bench/questions.yaml ../analysis-bench/questions_ar_docs.yaml \
        --library ../analysis-bench/library --out ../analysis-bench/runs/0-baseline

    --sample 60       a stratified sample (by kind and language) for a quick run
    --model qwen3:14b the chat model for this run
    --no-reader       the rules alone read each message (the model reader off)
    --rebuild         import the corpus again into an empty library
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from offline_analyzer.config.settings import Settings
from offline_analyzer.evaluation import analysis
from offline_analyzer.evaluation.questions import Question


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", nargs="+", type=Path, required=True)
    parser.add_argument("--questions", nargs="+", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sample", type=int, help="a stratified sample of this many")
    parser.add_argument("--kinds", nargs="*", help="only these kinds")
    parser.add_argument("--model", help="the chat model for this run")
    parser.add_argument("--no-reader", action="store_true", help="the rules alone read messages")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    settings = Settings()
    if args.model:
        settings.chat.model = args.model
    if args.no_reader:
        settings.chat.reader = False
    container, imported = analysis.prepare(
        settings, [c.resolve() for c in args.corpus], args.library.resolve(), rebuild=args.rebuild
    )
    questions = analysis.load([q.resolve() for q in args.questions])
    if args.kinds:
        questions = [q for q in questions if (q.kind or "fact") in args.kinds]
    if args.sample and args.sample < len(questions):
        # The same share of every kind and language, so a quick run is a small copy.
        groups: dict[tuple[str, str], list[Question]] = defaultdict(list)
        for q in questions:
            groups[(q.kind, q.language or "")].append(q)
        rng = random.Random(args.seed)
        picked = []
        for group in groups.values():
            n = max(1, round(len(group) * args.sample / len(questions)))
            picked += rng.sample(group, min(n, len(group)))
        questions = picked
    print(f"{len(questions)} questions", file=sys.stderr)
    results = []
    started = time.perf_counter()
    for n, question in enumerate(questions, 1):
        result = analysis.ask(container, question)
        results.append(result)
        mark = "+" if result.correct else "-"
        print(
            f"{n:4} {mark} {result.seconds:5.1f}s {result.kind:13} {question.id}",
            file=sys.stderr,
            flush=True,
        )
        if n % 10 == 0:
            analysis.write(args.out, results, analysis.summarise(results, imported))
    summary = analysis.summarise(results, imported)
    summary["run_seconds"] = round(time.perf_counter() - started)
    summary["settings"] = {
        "chat_model": settings.chat.model or settings.llm.ollama_model,
        "reader": settings.chat.reader,
        "top_k": settings.chat.top_k,
    }
    analysis.write(args.out, results, summary)
    overall = summary["overall"]
    print(
        f"correct {overall.get('correct')} | facts {overall.get('facts_share')} | cited "
        f"{overall.get('cited')} | within {analysis.TIME_LIMIT:.0f}s {overall.get('within_limit')} "
        f"| median {overall.get('median_s')}s",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
