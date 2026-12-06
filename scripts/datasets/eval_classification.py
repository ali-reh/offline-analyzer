"""Score a classifier on an NNA classification set; without predictions, score a baseline.

    python scripts/datasets/eval_classification.py <task folder> [--field text_masked] [--pred pred.jsonl]

pred.jsonl: {"id": ..., "label": ...} per test document. Reports accuracy, macro-F1 and
per-class precision/recall/F1. The baseline is multinomial naive Bayes on word unigrams and
bigrams trained on train.jsonl -- pure Python, no dependencies -- so it is the floor a
fine-tuned model has to beat, and a check that the masked field is not trivially easy.
"""

# ruff: noqa: E501

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

_WORD = re.compile(r"\w+")


def feats(text: str) -> list[str]:
    w = _WORD.findall(text.lower())
    return w + [f"{a}_{b}" for a, b in pairwise(w)]


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8")]


def naive_bayes(train: list[dict], test: list[dict], field: str) -> dict:
    prior, counts, totals, vocab = Counter(), defaultdict(Counter), Counter(), set()
    for r in train:
        f = feats(r[field])
        prior[r["label"]] += 1
        counts[r["label"]].update(f)
        totals[r["label"]] += len(f)
        vocab.update(f)
    v, n = len(vocab), sum(prior.values())
    preds = {}
    for r in test:
        f = [t for t in feats(r[field]) if t in vocab]
        preds[r["id"]] = max(
            prior,
            key=lambda c: (
                math.log(prior[c] / n)
                + sum(math.log((counts[c][t] + 1) / (totals[c] + v)) for t in f)
            ),
        )
    return preds


def score(test: list[dict], preds: dict) -> dict:
    labels = sorted({r["label"] for r in test})
    per = {}
    for c in labels:
        tp = sum(1 for r in test if r["label"] == c and preds.get(r["id"]) == c)
        fp = sum(1 for r in test if r["label"] != c and preds.get(r["id"]) == c)
        fn = sum(1 for r in test if r["label"] == c and preds.get(r["id"]) != c)
        p = tp / (tp + fp) if tp + fp else 0.0
        rc = tp / (tp + fn) if tp + fn else 0.0
        per[c] = {
            "precision": round(p, 3),
            "recall": round(rc, 3),
            "f1": round(2 * p * rc / (p + rc) if p + rc else 0.0, 3),
            "support": tp + fn,
        }
    acc = sum(1 for r in test if preds.get(r["id"]) == r["label"]) / len(test)
    return {
        "accuracy": round(acc, 3),
        "macro_f1": round(sum(x["f1"] for x in per.values()) / len(per), 3),
        "per_class": per,
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument(
        "--field", default=None, help="text field (default: text_masked if present, else text)"
    )
    ap.add_argument("--pred", type=Path)
    ap.add_argument("--hard", action="store_true", help="also score the documents marked hard")
    args = ap.parse_args()
    test = read(args.folder / "test.jsonl")
    field = args.field or ("text_masked" if "text_masked" in test[0] else "text")
    if args.pred:
        preds = {r["id"]: r["label"] for r in read(args.pred)}
        name = args.pred.name
    else:
        preds = naive_bayes(read(args.folder / "train.jsonl"), test, field)
        name = f"naive Bayes baseline on {field}"
    res = score(test, preds)
    print(f"{args.folder.name}: {name}\n  accuracy {res['accuracy']}  macro-F1 {res['macro_f1']}")
    for c, m in res["per_class"].items():
        print(f"  {c:18s} P {m['precision']}  R {m['recall']}  F1 {m['f1']}  n {m['support']}")
    if args.hard and "hard" in test[0]:
        sub = [r for r in test if r["hard"]]
        res["hard"] = score(sub, preds)
        print(
            f"  hard cases ({len(sub)}): accuracy {res['hard']['accuracy']}  macro-F1 {res['hard']['macro_f1']}"
        )
        for c, m in res["hard"]["per_class"].items():
            print(
                f"    {c:16s} P {m['precision']}  R {m['recall']}  F1 {m['f1']}  n {m['support']}"
            )
    if not args.pred:
        (args.folder / f"baseline-{field}.json").write_text(
            json.dumps(res, indent=1), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
