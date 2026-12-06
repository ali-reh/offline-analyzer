"""Score a retrieval run on the NNA benchmark; without a run, score a BM25 baseline.

    python scripts/datasets/eval_retrieval.py <benchmark folder> [--run run.tsv] [--show-misses 10]

run.tsv: one line per retrieved document, "query-id<TAB>corpus-id<TAB>rank" (rank 1 = best),
any number per query. Reports recall@1/5/10/20, MRR@10 and nDCG@10, overall and for
Arabic / English questions. The BM25 baseline folds Arabic letter forms (alef/ta marbuta/ya variants, diacritics), so it is the floor any search should beat.
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

_WORD = re.compile(r"\w+")


_FOLD = str.maketrans(
    {"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي"}
)
_MARKS = re.compile("[\u064b-\u065f\u0670\u0640]")


def _fold(text: str) -> str:
    """Fold Arabic letter variants and strip diacritics/tatweel, as the app's search does."""
    return _MARKS.sub("", text).translate(_FOLD).lower()


def tokens(text: str) -> list[str]:
    out = []
    for w in _WORD.findall(_fold(text)):
        if len(w) > 3 and w.startswith(
            "ال"
        ):  # the definite article, the one prefix worth stripping
            w = w[2:]
        out.append(w)
    return out


def bm25_run(
    folder: Path, k1: float = 1.2, b: float = 0.75, depth: int = 100
) -> dict[str, list[str]]:
    docs, lengths, df = [], [], Counter()
    for line in (folder / "corpus.jsonl").open(encoding="utf-8"):
        d = json.loads(line)
        tf = Counter(tokens(f"{d['title']} {d['title']} {d['text']}"))  # title counted twice
        docs.append((d["_id"], tf))
        lengths.append(sum(tf.values()))
        df.update(tf.keys())
    n, avg = len(docs), sum(lengths) / len(docs)
    postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for i, (_id, tf) in enumerate(docs):
        for t, c in tf.items():
            postings[t].append((i, c))
    run = {}
    for line in (folder / "queries.jsonl").open(encoding="utf-8"):
        q = json.loads(line)
        scores: dict[int, float] = defaultdict(float)
        for t in set(tokens(q["text"])):
            if t not in df:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            for i, c in postings[t]:
                scores[i] += idf * c * (k1 + 1) / (c + k1 * (1 - b + b * lengths[i] / avg))
        run[q["_id"]] = [
            docs[i][0] for i, _ in sorted(scores.items(), key=lambda kv: -kv[1])[:depth]
        ]
    return run


def load_run(path: Path) -> dict[str, list[str]]:
    rows = defaultdict(list)
    for line in path.open(encoding="utf-8"):
        parts = line.strip().split("\t")
        if len(parts) >= 3 and parts[2].isdigit():
            rows[parts[0]].append((int(parts[2]), parts[1]))
    return {q: [d for _, d in sorted(v)] for q, v in rows.items()}


def evaluate(folder: Path, run: dict[str, list[str]]) -> dict:
    qrels: dict[str, dict[str, int]] = defaultdict(dict)
    for line in list((folder / "qrels" / "test.tsv").open(encoding="utf-8"))[1:]:
        q, d, s = line.rstrip("\n").split("\t")
        qrels[q][d] = int(s)
    queries = {
        json.loads(line)["_id"]: json.loads(line)
        for line in (folder / "queries.jsonl").open(encoding="utf-8")
    }
    per: dict[str, dict] = {}
    for qid, rel in qrels.items():
        ranked = run.get(qid, [])
        first = next((i + 1 for i, d in enumerate(ranked) if d in rel), None)
        dcg = sum(
            (2 ** rel[d] - 1) / math.log2(i + 2) for i, d in enumerate(ranked[:10]) if d in rel
        )
        ideal = sorted(rel.values(), reverse=True)[:10]
        idcg = sum((2**s - 1) / math.log2(i + 2) for i, s in enumerate(ideal))
        per[qid] = {"first_hit": first, "ndcg10": dcg / idcg, "lang": queries[qid]["lang"]}

    def agg(ids: list[str]) -> dict:
        if not ids:
            return {}
        out = {
            f"recall@{k}": round(
                sum(1 for q in ids if per[q]["first_hit"] and per[q]["first_hit"] <= k) / len(ids),
                3,
            )
            for k in (1, 5, 10, 20)
        }
        out["mrr@10"] = round(
            sum(
                1 / per[q]["first_hit"]
                for q in ids
                if per[q]["first_hit"] and per[q]["first_hit"] <= 10
            )
            / len(ids),
            3,
        )
        out["ndcg@10"] = round(sum(per[q]["ndcg10"] for q in ids) / len(ids), 3)
        out["queries"] = len(ids)
        return out

    ids = sorted(per)
    return {
        "all": agg(ids),
        "arabic": agg([q for q in ids if per[q]["lang"] == "ar"]),
        "english": agg([q for q in ids if per[q]["lang"] == "en"]),
        "per_query": per,
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--run", type=Path)
    ap.add_argument("--show-misses", type=int, default=0)
    args = ap.parse_args()
    run = load_run(args.run) if args.run else bm25_run(args.folder)
    res = evaluate(args.folder, run)
    name = args.run.name if args.run else "BM25 baseline"
    print(f"{name}")
    for k in ("all", "arabic", "english"):
        print(f"  {k:8s}", "  ".join(f"{m} {v}" for m, v in res[k].items()))
    if args.show_misses:
        qs = {
            json.loads(line)["_id"]: json.loads(line)
            for line in (args.folder / "queries.jsonl").open(encoding="utf-8")
        }
        misses = [
            q for q, p in res["per_query"].items() if not p["first_hit"] or p["first_hit"] > 10
        ][: args.show_misses]
        for q in misses:
            print(
                f"  MISS {q} (target {qs[q]['target']}, hit at {res['per_query'][q]['first_hit']}): {qs[q]['text']}"
            )
    (args.folder / f"scores-{'bm25' if not args.run else args.run.stem}.json").write_text(
        json.dumps({k: res[k] for k in ("all", "arabic", "english")}, indent=1), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
