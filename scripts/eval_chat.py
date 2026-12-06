"""Measure Ask against a fixed question set, so settings are tuned on numbers (OA, Task 10).

    python scripts/eval_chat.py                      # the configured settings
    python scripts/eval_chat.py --top-k 6            # one setting changed
    python scripts/eval_chat.py --model qwen3:14b    # another chat model
    python scripts/eval_chat.py --top-k 10 --json    # machine-readable, for diffing
    python scripts/eval_chat.py --save-baseline      # what passes now, as the baseline
    python scripts/eval_chat.py --gate               # fail if anything that passed fails

Three numbers, because three different things go wrong:

* **hit@k** -- did retrieval even fetch the right document? Nothing downstream can
  recover from a miss here, so this is the first thing to look at when an answer is
  wrong.
* **citation accuracy** -- the answer cited the document, and the page, that actually
  says it. A right answer citing the wrong page is a right answer nobody can check.
* **not-found rate** -- of the questions nothing in the corpus answers, how many were
  declined rather than invented. Raising top_k usually helps the first two and hurts
  this one, which is the trade-off the set exists to show.

Then the checks (offline_analyzer/evaluation/checks.py) for how answers have actually
gone wrong -- the wrong language, prompt markup echoed back, the wrong route, a word
that must not be there, a padded list -- and the latency, from each answer's trace.
`--json` also holds one record per question, so a run says which question flipped.

`--save-baseline` and `--gate` are the regression gate (offline_analyzer/evaluation/
gate.py): a question that fails is asked twice more and judged by the majority, and
`--gate` exits 1 when one that passed in the baseline fails now.

The corpus is ingested once into a cache folder and reused, because embedding seven
documents takes far longer than asking fifteen questions. `--rebuild` starts over.

The set, the scoring and the run live in `offline_analyzer.evaluation`; this is the
command line over them.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from offline_analyzer.config.settings import get_settings
from offline_analyzer.evaluation import load_questions, measure
from offline_analyzer.evaluation.gate import (
    compare,
    load_baseline,
    print_gate,
    save_baseline,
    settle,
)
from offline_analyzer.evaluation.report import as_record, print_misses, print_table
from offline_analyzer.evaluation.runner import prepare, run, run_again


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--model", help="the chat model for this run: an Ollama name, or a GGUF path"
    )
    parser.add_argument("--top-k", type=int, help="chat.top_k for this run")
    parser.add_argument("--context-tokens", type=int, help="chat.context_tokens for this run")
    parser.add_argument("--min-similarity", type=float, help="chat.min_similarity for this run")
    parser.add_argument("--rebuild", action="store_true", help="re-ingest the corpus first")
    parser.add_argument("--json", action="store_true", help="print the metrics as JSON")
    gate = parser.add_mutually_exclusive_group()
    gate.add_argument(
        "--save-baseline", action="store_true", help="save what passes now as the baseline"
    )
    gate.add_argument(
        "--gate", action="store_true", help="exit 1 if a question that passed now fails"
    )
    args = parser.parse_args(argv)

    settings = get_settings().model_copy(deep=True)
    if args.model is not None:
        # The router, the rewrite and the answer all run on it (bootstrap._chat_service);
        # the embedder and OCR stay as configured.
        settings.chat.model = args.model
    if args.top_k is not None:
        settings.chat.top_k = args.top_k
    if args.context_tokens is not None:
        settings.chat.context_tokens = args.context_tokens
    if args.min_similarity is not None:
        settings.chat.min_similarity = args.min_similarity

    questions = load_questions()
    if args.json:
        # --json has to be pipeable. build_container configures logging onto stdout,
        # and one INFO line per retrieval would put the app's log inside the JSON.
        logging.disable(logging.INFO)
    container = prepare(settings, rebuild=args.rebuild)
    ks = tuple(sorted({1, 3, settings.chat.top_k}))
    outcomes = run(container, questions, settings.chat.top_k)
    metrics = measure(outcomes, ks)

    if args.save_baseline or args.gate:
        setup = {
            "model": container.chat.model.name,
            "top_k": settings.chat.top_k,
            "context_tokens": settings.chat.context_tokens,
            "min_similarity": settings.chat.min_similarity,
            "n_ctx": settings.llm.n_ctx,
        }
        verdicts = settle(
            outcomes,
            lambda again: run_again(container, again, questions, settings.chat.top_k),
        )
        print_table(metrics, ks, settings)
        if args.save_baseline:
            save_baseline(verdicts, setup=setup, metrics=metrics.as_dict(ks))
            passing = sum(verdict.ok for verdict in verdicts.values())
            print(f"\nBaseline saved: {passing} of {len(verdicts)} questions pass.")
            return 0
        result = compare(load_baseline(), verdicts, setup=setup)
        print_gate(result)
        return 0 if result.passed else 1

    if args.json:
        payload = {
            "settings": {"top_k": settings.chat.top_k},
            **metrics.as_dict(ks),
            # One record per question, so two runs can be diffed question by question.
            "questions": [as_record(outcome) for outcome in outcomes],
        }
        print(json.dumps(payload, indent=2))
    else:
        print_table(metrics, ks, settings)
        print_misses(outcomes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
