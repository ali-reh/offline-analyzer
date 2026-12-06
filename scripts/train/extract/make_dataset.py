"""Training files from the checked teacher replies.

    python scripts/train/extract/make_dataset.py <data folder>

Reads prompts.jsonl, docs.jsonl and replies/<id>.json (only replies that passed the
checks exist there). A "qgen" reply -- questions the teacher wrote about the document --
becomes one "ask" example per question, so the model sees varied, document-specific
questions and not only the fixed list.

Writes, in the format train_qlora.py reads ({"id", "task", "messages": [user, assistant]}):
  train.jsonl, val.jsonl   for training
  test.jsonl               held-out documents, with "kind", "doc_id" and "gold" for eval_extract.py
  review.html              60 random training examples to check by hand before training
  dataset_stats.json
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import html
import json
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import build_prompt, check_reply, reply_text


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    data = Path(sys.argv[1])
    docs = {d["id"]: d for d in map(json.loads, (data / "docs.jsonl").open(encoding="utf-8"))}
    prompts = [json.loads(line) for line in (data / "prompts.jsonl").open(encoding="utf-8")]
    out: dict[str, list[dict]] = {"train": [], "val": [], "test": []}
    stats: Counter[str] = Counter()
    for p in prompts:
        path = data / "replies" / f"{p['id']}.json"
        if not path.is_file():
            stats["no passing reply"] += 1
            continue
        reply = json.loads(path.read_text(encoding="utf-8"))
        doc = docs[p["doc_id"]]
        if check_reply(
            p["kind"], reply, doc, p.get("question")
        ):  # re-checked: replies may be hand-edited
            stats["failed re-check"] += 1
            continue
        if p["kind"] == "qgen":
            for i, item in enumerate(reply["items"]):
                gold = {"found": True, "answer": item["answer"], "evidence": item["evidence"]}
                if check_reply("ask", gold, doc, item["question"]):
                    stats["qgen item failed"] += 1
                    continue
                prompt = build_prompt(doc, "ask", item["question"])
                out[p["split"]].append(
                    {
                        "id": f"{p['id']}{i}",
                        "task": "extract",
                        "kind": "ask",
                        "doc_id": p["doc_id"],
                        "doc_type": p["doc_type"],
                        "question": item["question"],
                        "gold": gold,
                        "messages": [
                            {"role": "user", "content": prompt},
                            {"role": "assistant", "content": reply_text(gold)},
                        ],
                    }
                )
                stats[f"{p['split']}/ask(qgen)"] += 1
            continue
        out[p["split"]].append(
            {
                "id": p["id"],
                "task": "extract",
                "kind": p["kind"],
                "doc_id": p["doc_id"],
                "doc_type": p["doc_type"],
                "question": p.get("question"),
                "gold": reply,
                "messages": [
                    {"role": "user", "content": p["prompt"]},
                    {"role": "assistant", "content": reply_text(reply)},
                ],
            }
        )
        kind = (
            p["kind"]
            if p["kind"] != "absent"
            else ("absent" if not reply["found"] else "ask(absent-q, found)")
        )
        stats[f"{p['split']}/{kind}"] += 1
    rng = random.Random(1)
    for split, rows in out.items():
        rng.shuffle(rows)
        with (data / f"{split}.jsonl").open("w", encoding="utf-8") as f:
            for r in rows:
                if split != "test":
                    r = {k: r[k] for k in ("id", "task", "messages")}
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    sample = rng.sample(out["train"], min(60, len(out["train"])))
    cards = []
    for r in sample:
        user = r["messages"][0]["content"]
        doc = user[user.index("<document") : user.index("</document>")]
        request = user.split("الطلب:", 1)[1].split("\n\nالشكل:")[0]
        cards.append(
            f"<section><h3>{html.escape(r['id'])} · {r['kind']} · {r['doc_type']}</h3>"
            f"<p class=q>{html.escape(request[:600])}</p><pre class=ans>{html.escape(json.dumps(r['gold'], ensure_ascii=False, indent=1))}</pre>"
            f"<details><summary>document</summary><pre>{html.escape(doc)}</pre></details>"
            "<p class=chk>☐ correct &nbsp; ☐ incomplete &nbsp; ☐ wrong</p></section>"
        )
    (data / "review.html").write_text(
        "<!DOCTYPE html><meta charset=utf-8><title>Review extraction labels</title><style>body{font:14px Tahoma,sans-serif;max-width:900px;margin:auto;padding:20px}"
        "section{border:1px solid #ddd;border-radius:8px;padding:12px;margin:12px 0}pre{white-space:pre-wrap;direction:rtl;text-align:right;background:#f7f7f5;padding:8px}"
        ".q{direction:rtl;text-align:right;font-weight:600}</style><h1>60 training labels to check by hand</h1>"
        "<p>Mark each one. If more than ~5 of 60 are wrong, fix the prompt or the checks before training.</p>"
        + "".join(cards),
        encoding="utf-8",
    )
    summary = {split: len(rows) for split, rows in out.items()} | {
        "detail": dict(sorted(stats.items()))
    }
    (data / "dataset_stats.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
