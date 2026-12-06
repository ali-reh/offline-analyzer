"""RAFT training data for the chat answer step, in the app's own passage format.

The 14B chat path needs ~10k tokens and cannot be fine-tuned on a 12 GB card. This builds
short-context examples (~1.9k tokens: 4 passages of <=180 words + question + answer) that teach
the 8B model the behaviour the app wants: answer from the passages, cite [n], say so when the
passages do not contain the answer, and ignore near-miss distractors.

Three stages, run in order on the machine with Ollama:

  python scripts/train/raft/build_raft.py contexts <nna-chatbot.jsonl> <work> [--n 3000] [--exclude ids.txt ...]
  python scripts/train/raft/build_raft.py label    <work> --system-prompt <app answer prompt> [--model qwen3:14b]
  python scripts/train/raft/build_raft.py dataset  <work> <train data dir> --system-prompt <same file>
  python scripts/train/raft/build_raft.py eval     <work> --system-prompt <same file> --models qwen3:8b qwen3-raft:r1

contexts  picks gold documents (statements / security news / politics), takes a <=180-word
          window of each, and adds 3 BM25 hard negatives (same-topic documents, never a
          near-copy). 20% of examples drop the gold passage: the right answer is "not found".
label     the teacher writes a question about the gold window, then answers it with the app's
          system prompt over the passages. Kept only if the answer cites the gold passage
          (and no passage that does not exist) -- or, for no-gold examples, cites nothing.
dataset   train.jsonl / val.jsonl for train_qlora.py ({"id","task","messages"}), plus
          reranker.jsonl ({"query","positive","negatives"}) for a reranker fine-tune.

Hold-out: pass the retrieval benchmark's qrels and the classification test ids with
--exclude so no evaluation document is ever a gold or distractor passage.
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "extract"))
sys.path.insert(0, str(HERE.parents[1] / "datasets"))
from common import QGEN_REQUEST, document_block  # noqa: E402
from eval_retrieval import tokens  # noqa: E402

PASSAGE = '<passage n="{n}" doc="{doc}" category="{category}" language="ar" pages="1">\n{text}\n</passage>'
WINDOW = 180
QGEN_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"question": {"type": "string"}, "answer": {"type": "string"}},
                "required": ["question", "answer"],
            },
        }
    },
    "required": ["items"],
}
_CITE = re.compile(r"\[(\d+)\]")


def split_of(doc_id: int) -> str:
    h = int(hashlib.sha1(str(doc_id).encode()).hexdigest(), 16) % 100
    return "val" if h < 8 else "train"


def window(doc: dict, rng: random.Random) -> str:
    words = doc["text"].split(" ")
    if len(words) <= WINDOW:
        return doc["text"]
    start = 0 if rng.random() < 0.6 else rng.randint(0, len(words) - WINDOW)
    return " ".join(words[start : start + WINDOW])


def category(doc: dict) -> str:
    return (
        "بيان أمني"
        if doc.get("agency_statement")
        else ("أمن وقضاء" if doc["section"] == "security" else "سياسة")
    )


def stage_contexts(args: argparse.Namespace) -> None:
    import math

    rng = random.Random(7)
    excluded: set[str] = set()
    for f in args.exclude or []:
        excluded |= set(re.findall(r"\b\d{3,7}\b", Path(f).read_text(encoding="utf-8")))
    with Path(args.corpus).open(encoding="utf-8") as f:
        docs = [d for d in map(json.loads, f) if str(d["id"]) not in excluded]
    print(f"{len(docs):,} documents after excluding {len(excluded):,} evaluation ids")
    tfs, lengths, df = [], [], Counter()
    for d in docs:
        tf = Counter(tokens(d["title"] + " " + " ".join(d["text"].split()[:300])))
        tfs.append(tf)
        lengths.append(sum(tf.values()))
        df.update(tf.keys())
    post: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for i, tf in enumerate(tfs):
        for t, c in tf.items():
            if df[t] < len(docs) * 0.05:  # skip very common words: faster and no loss for ranking
                post[t].append((i, c))
    avg, n = sum(lengths) / len(lengths), len(docs)

    def neighbours(i: int, k: int) -> list[int]:
        scores: dict[int, float] = defaultdict(float)
        for t in set(tokens(docs[i]["title"])):
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            for j, c in post.get(t, ()):
                scores[j] += idf * c * 2.2 / (c + 1.2 * (0.25 + 0.75 * lengths[j] / avg))
        out, seen = [], {re.sub(r"\W+", "", docs[i]["title"])}
        for j, _ in sorted(scores.items(), key=lambda kv: -kv[1]):
            key = re.sub(r"\W+", "", docs[j]["title"])
            if j == i or key in seen:  # same title = near-copy, would be a second right answer
                continue
            seen.add(key)
            out.append(j)
            if len(out) == k:
                break
        return out

    groups = {"statement": [], "news": [], "politics": []}
    for i, d in enumerate(docs):
        if d["words"] >= 40:
            groups[
                "statement"
                if d.get("agency_statement")
                else ("news" if d["section"] == "security" else "politics")
            ].append(i)
    share = {"statement": 0.45, "news": 0.35, "politics": 0.20}
    picked = [
        i
        for g, s in share.items()
        for i in rng.sample(groups[g], min(len(groups[g]), round(args.n * s)))
    ]
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    with (work / "contexts.jsonl").open("w", encoding="utf-8") as f:
        for k, i in enumerate(picked):
            gold = docs[i]
            negs = neighbours(i, 4)
            absent = rng.random() < args.absent_share
            members = negs[:4] if absent else [i, *negs[:3]]
            rng.shuffle(members)
            passages = [
                {
                    "n": m + 1,
                    "doc": f"nna-{docs[j]['id']}.txt",
                    "doc_id": docs[j]["id"],
                    "category": category(docs[j]),
                    "text": (docs[j]["title"] + "\n" + window(docs[j], rng)) if j != i else None,
                }
                for m, j in enumerate(members)
            ]
            gold_window = window(gold, rng)
            for p in passages:
                if p["text"] is None:
                    p["text"] = gold["title"] + "\n" + gold_window
            f.write(
                json.dumps(
                    {
                        "id": f"raft{k:05d}",
                        "split": split_of(gold["id"]),
                        "gold_doc": gold["id"],
                        "gold_title": gold["title"],
                        "gold_window": gold_window,
                        "gold_date": gold.get("date"),
                        "absent": absent,
                        "gold_n": None
                        if absent
                        else next(p["n"] for p in passages if p["doc_id"] == gold["id"]),
                        "passages": passages,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            if k % 500 == 0:
                print(k, flush=True)
    print(f"{len(picked)} contexts -> {work / 'contexts.jsonl'}")


def ollama(url: str, model: str, messages: list[dict], schema: dict | None = None) -> str:
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "messages": messages,
        "options": {"temperature": 0.2, "num_ctx": 6144, "num_predict": 700},
    }
    if schema:
        payload["format"] = schema
    req = urllib.request.Request(
        f"{url}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read().decode("utf-8"))["message"]["content"]


def user_turn(ctx: dict, question: str) -> str:
    blocks = "\n\n".join(PASSAGE.format(**p) for p in ctx["passages"])
    return f"{blocks}\n\nالسؤال: {question}"


def check(ctx: dict, answer: str) -> str | None:
    cites = {int(c) for c in _CITE.findall(answer)}
    valid = {p["n"] for p in ctx["passages"]}
    if cites - valid:
        return f"cites passage(s) that do not exist: {sorted(cites - valid)}"
    if ctx["absent"]:
        return "cites a passage although the answer is not in them" if cites else None
    if ctx["gold_n"] not in cites:
        return "does not cite the passage that holds the answer"
    if len(answer) < 15:
        return "too short"
    return None


def stage_label(args: argparse.Namespace) -> None:
    work = Path(args.work)
    system = Path(args.system_prompt).read_text(encoding="utf-8")
    done = {
        json.loads(line)["id"]
        for f in ("labelled.jsonl", "rejected.jsonl")
        if (work / f).exists()
        for line in (work / f).open(encoding="utf-8")
    }
    rng = random.Random(11)
    with (
        (work / "labelled.jsonl").open("a", encoding="utf-8") as ok,
        (work / "rejected.jsonl").open("a", encoding="utf-8") as bad,
    ):
        for line in (work / "contexts.jsonl").open(encoding="utf-8"):
            ctx = json.loads(line)
            if ctx["id"] in done:
                continue
            try:
                doc = {
                    "id": ctx["gold_doc"],
                    "date": ctx["gold_date"],
                    "title": ctx["gold_title"],
                    "text": ctx["gold_window"],
                }
                qs = json.loads(
                    ollama(
                        args.url,
                        args.model,
                        [
                            {
                                "role": "user",
                                "content": f"{document_block(doc)}\n\nالطلب: {QGEN_REQUEST}",
                            }
                        ],
                        QGEN_SCHEMA,
                    )
                )["items"]
                if not qs:
                    raise ValueError("no question")
                question = rng.choice(qs)["question"]
                answer = ollama(
                    args.url,
                    args.model,
                    [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user_turn(ctx, question)},
                    ],
                )
            except (
                urllib.error.URLError,
                TimeoutError,
                ValueError,
                KeyError,
                json.JSONDecodeError,
            ) as exc:
                bad.write(
                    json.dumps(
                        {"id": ctx["id"], "problem": f"teacher error: {exc}"}, ensure_ascii=False
                    )
                    + "\n"
                )
                continue
            answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.S).strip()
            problem = check(ctx, answer)
            rec = {"id": ctx["id"], "question": question, "answer": answer}
            if problem:
                rec["problem"] = problem
                bad.write(json.dumps(rec, ensure_ascii=False) + "\n")
            else:
                ok.write(json.dumps(rec, ensure_ascii=False) + "\n")
            ok.flush()
            bad.flush()
    n_ok = sum(1 for _ in (work / "labelled.jsonl").open(encoding="utf-8"))
    n_bad = sum(1 for _ in (work / "rejected.jsonl").open(encoding="utf-8"))
    print(f"kept {n_ok}, rejected {n_bad} (see rejected.jsonl)")


def stage_dataset(args: argparse.Namespace) -> None:
    work, out = Path(args.work), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    system = Path(args.system_prompt).read_text(encoding="utf-8") if args.system_prompt else None
    ctxs = {c["id"]: c for c in map(json.loads, (work / "contexts.jsonl").open(encoding="utf-8"))}
    files = {s: (out / f"{s}.jsonl").open("w", encoding="utf-8") for s in ("train", "val")}
    rer = (out / "reranker.jsonl").open("w", encoding="utf-8")
    counts = Counter()
    for rec in map(json.loads, (work / "labelled.jsonl").open(encoding="utf-8")):
        ctx = ctxs[rec["id"]]
        user = user_turn(ctx, rec["question"])
        msgs = [{"role": "user", "content": user}, {"role": "assistant", "content": rec["answer"]}]
        if system:  # train_qlora.py takes [user, assistant]; the app's prompt goes in front of the user turn
            msgs[0]["content"] = f"{system}\n\n{user}"
        files[ctx["split"]].write(
            json.dumps(
                {
                    "id": rec["id"],
                    "task": "raft_absent" if ctx["absent"] else "raft",
                    "messages": msgs,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        counts[(ctx["split"], ctx["absent"])] += 1
        if not ctx["absent"]:
            pos = next(p["text"] for p in ctx["passages"] if p["n"] == ctx["gold_n"])
            rer.write(
                json.dumps(
                    {
                        "query": rec["question"],
                        "positive": pos,
                        "negatives": [
                            p["text"] for p in ctx["passages"] if p["n"] != ctx["gold_n"]
                        ],
                        "split": ctx["split"],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    for f in (*files.values(), rer):
        f.close()
    print({f"{s}{' (not found)' if a else ''}": n for (s, a), n in sorted(counts.items())})


def stage_eval(args: argparse.Namespace) -> None:
    """Base vs fine-tuned on the held-out (val) contexts: right citation, honest "not found"."""
    work = Path(args.work)
    system = Path(args.system_prompt).read_text(encoding="utf-8")
    with (work / "contexts.jsonl").open(encoding="utf-8") as f:
        ctxs = {c["id"]: c for c in map(json.loads, f)}
    with (work / "labelled.jsonl").open(encoding="utf-8") as f:
        items = [r for r in map(json.loads, f) if ctxs[r["id"]]["split"] == "val"][: args.limit]
    summary = {}
    for model in args.models:
        hit = absent_ok = n_abs = 0
        for r in items:
            ctx = ctxs[r["id"]]
            msgs = [
                {"role": "system", "content": system},
                {"role": "user", "content": user_turn(ctx, r["question"])},
            ]
            try:
                ans = re.sub(r"<think>.*?</think>", "", ollama(args.url, model, msgs), flags=re.S)
            except (urllib.error.URLError, TimeoutError):
                ans = ""
            ok = check(ctx, ans) is None
            if ctx["absent"]:
                n_abs += 1
                absent_ok += ok
            else:
                hit += ok
        n_gold = len(items) - n_abs
        summary[model] = {
            "examples": len(items),
            "cites_right_passage": round(hit / max(1, n_gold), 3),
            "honest_not_found": round(absent_ok / max(1, n_abs), 3),
        }
        print(model, summary[model], flush=True)
    (work / "eval_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="stage", required=True)
    c = sub.add_parser("contexts")
    c.add_argument("corpus")
    c.add_argument("work")
    c.add_argument("--n", type=int, default=3000)
    c.add_argument("--absent-share", type=float, default=0.2)
    c.add_argument("--exclude", nargs="*")
    lab = sub.add_parser("label")
    lab.add_argument("work")
    lab.add_argument(
        "--system-prompt",
        required=True,
        help="the app's chat answer prompt (prompts/chat_answer.md)",
    )
    lab.add_argument("--model", default="qwen3:14b")
    lab.add_argument("--url", default="http://localhost:11434")
    d = sub.add_parser("dataset")
    d.add_argument("work")
    d.add_argument("out")
    d.add_argument("--system-prompt", help="same file as for label; prepended to each user turn")
    e = sub.add_parser("eval")
    e.add_argument("work")
    e.add_argument("--system-prompt", required=True)
    e.add_argument("--models", nargs="+", required=True)
    e.add_argument("--limit", type=int, default=200)
    e.add_argument("--url", default="http://localhost:11434")
    args = ap.parse_args()
    stages = {
        "contexts": stage_contexts,
        "label": stage_label,
        "dataset": stage_dataset,
        "eval": stage_eval,
    }
    stages[args.stage](args)


if __name__ == "__main__":
    main()
