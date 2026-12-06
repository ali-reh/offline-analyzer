"""Information-retrieval benchmark over the NNA corpus (BEIR layout).

    python scripts/datasets/build_retrieval.py <nna-chatbot.jsonl> <queries_source.json> <out folder>

queries_source.json maps a document id to a question written for it:
{"by": "...", "queries": [{"doc_id": 29266, "query": "..."}, ...]}.

Writes:
  corpus.jsonl       {"_id", "title", "text", "date", "section", "agency"} -- every document
  queries.jsonl      {"_id", "text", "lang", "target"}
  qrels/test.tsv     query-id  corpus-id  score   (2 = the document the question was written
                     for, 1 = a near-copy of it: MinHash similarity >= 0.85, or identical title)
  README.md

Judgments are known-item: each question was written for one document, and only that
document and its near-copies are marked relevant. Another article about the same event is
not marked, so scores are a lower bound -- compare systems on the same set, and read
"missed" results by hand before calling them wrong (eval_retrieval.py --show-misses).
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from offline_analyzer.dataset_pipeline.quality import _shingles, minhash, similarity  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    corpus_path, qpath, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    docs = [json.loads(line) for line in corpus_path.open(encoding="utf-8")]
    by_id = {d["id"]: d for d in docs}
    src = json.loads(qpath.read_text(encoding="utf-8"))
    (out / "qrels").mkdir(parents=True, exist_ok=True)
    with (out / "corpus.jsonl").open("w", encoding="utf-8") as f:
        for d in docs:
            f.write(
                json.dumps(
                    {
                        "_id": str(d["id"]),
                        "title": d["title"],
                        "text": d["text"],
                        "date": d.get("date"),
                        "section": d.get("section"),
                        "agency": d.get("agency_statement"),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    targets = {q["doc_id"] for q in src["queries"]}
    tsig = {t: minhash(_shingles(by_id[t]["text"])) for t in targets}
    norm_title = {t: re.sub(r"\W+", " ", by_id[t]["title"]).strip() for t in targets}
    copies: dict[int, set[int]] = defaultdict(set)
    for d in docs:  # one pass: compare every document with the ~100 targets only
        if d["id"] in targets:
            continue
        sh = _shingles(d["text"])
        if not sh:
            continue
        sig = None
        t_norm = re.sub(r"\W+", " ", d["title"]).strip()
        for t in targets:
            if t_norm and t_norm == norm_title[t]:
                copies[t].add(d["id"])
                continue
            sig = sig or minhash(sh)
            if similarity(sig, tsig[t]) >= 0.85:
                copies[t].add(d["id"])
    with (
        (out / "queries.jsonl").open("w", encoding="utf-8") as fq,
        (out / "qrels" / "test.tsv").open("w", encoding="utf-8") as fr,
    ):
        fr.write("query-id\tcorpus-id\tscore\n")
        for i, q in enumerate(src["queries"], 1):
            qid = f"q{i:03d}"
            lang = "en" if re.match(r"[A-Za-z]", q["query"]) else "ar"
            fq.write(
                json.dumps(
                    {"_id": qid, "text": q["query"], "lang": lang, "target": str(q["doc_id"])},
                    ensure_ascii=False,
                )
                + "\n"
            )
            fr.write(f"{qid}\t{q['doc_id']}\t2\n")
            for c in sorted(copies[q["doc_id"]]):
                fr.write(f"{qid}\t{c}\t1\n")
    n_copies = sum(len(v) for v in copies.values())
    sections = defaultdict(int)
    for q in src["queries"]:
        d = by_id[q["doc_id"]]
        sections["statement" if d.get("agency_statement") else d["section"]] += 1
    (out / "README.md").write_text(
        f"""# NNA retrieval benchmark

- Corpus: {len(docs):,} documents (nna-chatbot corpus: cleaned, names redacted).
- Queries: {len(src["queries"])} — {sum(1 for q in src["queries"] if re.match(r"[A-Za-z]", q["query"]))} in English, the rest in Arabic.
  By target type: {", ".join(f"{k} {v}" for k, v in sorted(sections.items()))}.
- Written by: {src["by"]}.
- Judgments: known-item. Score 2 = the document the question was written for; score 1 = a near-copy
  of it ({n_copies} found: MinHash ≥ 0.85 or identical title). Other articles on the same event are not judged,
  so scores are a lower bound.
- Questions paraphrase the article rather than repeat its headline; some carry a date or a number
  because the topic recurs (airspace violations, money-exchange arrests).
- Excluded on purpose: near-identical serial items (daily «المقاومة الإسلامية» communiqués, press
  round-ups) that have no single right answer.

Score a system: `python scripts/datasets/eval_retrieval.py <this folder> --run run.tsv`
(run.tsv: query-id, corpus-id, rank). Without --run it scores the built-in BM25 baseline.
""",
        encoding="utf-8",
    )
    print(f"{len(src['queries'])} queries, {n_copies} near-copies judged relevant -> {out}")


if __name__ == "__main__":
    main()
