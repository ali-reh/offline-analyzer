"""Score models on the held-out documents (test.jsonl), offline through Ollama.

    python scripts/train/extract/eval_extract.py <data folder> --models qwen3:8b qwen3-extract:ft1 [--limit 200]

For each model, every test request is sent as it will be at use time (no schema forced by
Ollama -- the fine-tuned model must produce the shape on its own) and scored against the
teacher's checked reply:

  valid_json      the reply parses and fits the shape
  grounded        evidence quotes found verbatim in the document (answers that were found)
  found_accuracy  says "not in the document" exactly when the reference does
  absent_accuracy the same, on the questions the document does not answer
  answer_f1       word overlap with the reference answer (questions the document answers)
  fields_f1       full extraction: places / people / organizations / seized items, set F1
  counts_exact    full extraction: arrested / killed / injured all equal to the reference
  seconds         mean time per request

Writes eval-<model>.jsonl (every reply) and eval_summary.json. The reference is the
teacher's reply that passed the checks -- good, not perfect -- so compare models with
each other rather than reading a score as absolute accuracy.
"""

# ruff: noqa: E501

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ANSWER_SCHEMA, FULL_SCHEMA, fold, grounded, schema_problems


def call(url: str, model: str, prompt: str) -> tuple[str, float]:
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "messages": [{"role": "user", "content": prompt}],
        "options": {"temperature": 0, "num_ctx": 6144, "num_predict": 1200},
    }
    req = urllib.request.Request(
        f"{url}/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    t = time.time()
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read().decode())["message"]["content"], time.time() - t


def parse(raw: str):
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    return None


def f1(pred: set[str], gold: set[str]) -> float:
    if not pred and not gold:
        return 1.0
    tp = len(pred & gold)
    if tp == 0:
        return 0.0
    p, r = tp / len(pred), tp / len(gold)
    return 2 * p * r / (p + r)


def words(s) -> set[str]:
    return set(fold(str(s or "")).split())


def field_set(reply: dict, key: str) -> set[str]:
    items = reply.get(key) or []
    if key == "people":
        return {fold(p.get("name", "")) for p in items if isinstance(p, dict)}
    if key == "seized_items":
        return {fold(s.get("item", "")) for s in items if isinstance(s, dict)}
    return {fold(x) for x in items if isinstance(x, str)}


def score(row: dict, reply, doc_text: str) -> dict:
    gold, kind = row["gold"], row["kind"]
    out: dict = {"valid_json": False}
    schema = FULL_SCHEMA if kind == "full" else ANSWER_SCHEMA
    if not isinstance(reply, dict) or schema_problems(reply, schema):
        return out
    out["valid_json"] = True
    if kind == "full":
        out["fields_f1"] = (
            sum(
                f1(field_set(reply, k), field_set(gold, k))
                for k in ("places", "people", "organizations", "seized_items")
            )
            / 4
        )
        out["counts_exact"] = reply["counts"] == gold["counts"]
        return out
    out["found_correct"] = reply["found"] == gold["found"]
    if gold["found"] and reply["found"]:
        out["answer_f1"] = f1(words(reply["answer"]), words(gold["answer"]))
        ev = reply.get("evidence") or []
        out["grounded"] = bool(ev) and all(grounded(e, doc_text) for e in ev)
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser()
    ap.add_argument("data", type=Path)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    docs = {d["id"]: d for d in map(json.loads, (args.data / "docs.jsonl").open(encoding="utf-8"))}
    rows = [json.loads(line) for line in (args.data / "test.jsonl").open(encoding="utf-8")]
    if args.limit:
        rows = rows[: args.limit]
    summary = {}
    for model in args.models:
        scores, secs = [], []
        safe = re.sub(r"[^\w.-]", "_", model)
        with (args.data / f"eval-{safe}.jsonl").open("w", encoding="utf-8") as log:
            for i, row in enumerate(rows, 1):
                doc = docs[row["doc_id"]]
                raw, s = call(args.url, model, row["messages"][0]["content"])
                sc = score(row, parse(raw), f"{doc.get('title', '')}\n{doc['text']}")
                scores.append((row["kind"], sc))
                secs.append(s)
                log.write(
                    json.dumps(
                        {"id": row["id"], "kind": row["kind"], "score": sc, "raw": raw},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                if i % 20 == 0:
                    print(f"{model}: {i}/{len(rows)}", flush=True)

        def mean(key: str, kinds: tuple[str, ...] | None = None, scores=scores) -> float | None:
            vals = [
                float(sc[key]) for k, sc in scores if key in sc and (kinds is None or k in kinds)
            ]
            return round(sum(vals) / len(vals), 3) if vals else None

        summary[model] = {
            "requests": len(scores),
            "valid_json": mean("valid_json"),
            "found_accuracy": mean("found_correct"),
            "absent_accuracy": mean("found_correct", ("absent",)),
            "answer_f1": mean("answer_f1"),
            "grounded": mean("grounded"),
            "fields_f1": mean("fields_f1"),
            "counts_exact": mean("counts_exact"),
            "seconds": round(sum(secs) / len(secs), 1) if secs else None,
        }
        print(model, json.dumps(summary[model], ensure_ascii=False))
    (args.data / "eval_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    keys = [
        "valid_json",
        "found_accuracy",
        "absent_accuracy",
        "answer_f1",
        "grounded",
        "fields_f1",
        "counts_exact",
        "seconds",
    ]
    print("\n" + f"{'model':28s}" + "".join(f"{k:>16s}" for k in keys))
    for model, s in summary.items():
        print(f"{model:28s}" + "".join(f"{('-' if s[k] is None else s[k])!s:>16}" for k in keys))


if __name__ == "__main__":
    main()
