"""Make the doc lab corpus's documents with the app and score them against the
references (offline_analyzer.evaluation.documents).

    python scripts/eval_documents.py --corpus ../doc-lab/corpus --out ../doc-lab/system/run1
        [--model qwen3:14b] [--topics t01 t02] [--ids t01-d01] [--per-topic 2] [--think]
        [--pdf]        also convert each made document to PDF and page pictures

Writes <out>/scores.jsonl (one line per document, as it finishes, so a long run can be
read while it goes), <out>/summary.json and each made document with its spec.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

from offline_analyzer.authoring.render import page_images, render, to_pdf
from offline_analyzer.authoring.spec import DocumentSpec
from offline_analyzer.bootstrap import _with_model
from offline_analyzer.config.settings import Settings
from offline_analyzer.evaluation.documents import load_corpus, score, summary
from offline_analyzer.llm.factory import build_language_model
from offline_analyzer.services.document_maker import DocumentMaker, Made, invented_numbers


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="qwen3:14b")
    parser.add_argument("--topics", nargs="*", default=[])
    parser.add_argument("--ids", nargs="*", default=[])
    parser.add_argument("--per-topic", type=int, default=0)
    parser.add_argument("--think", action="store_true")
    parser.add_argument("--pdf", action="store_true")
    parser.add_argument(
        "--rescore", action="store_true", help="score the specs already in --out again"
    )
    args = parser.parse_args()

    docs = load_corpus(args.corpus, args.topics, args.ids)
    if args.per_topic:
        kept, seen = [], {}
        for doc in docs:
            if seen.get(doc.topic, 0) < args.per_topic:
                kept.append(doc)
                seen[doc.topic] = seen.get(doc.topic, 0) + 1
        docs = kept
    model = None if args.rescore else build_language_model(_with_model(Settings(), args.model))
    maker = DocumentMaker(model, think=args.think)  # type: ignore[arg-type]
    args.out.mkdir(parents=True, exist_ok=True)
    if not args.rescore:
        (args.out / "run.json").write_text(
            json.dumps(
                {
                    "model": args.model,
                    "think": args.think,
                    "documents": len(docs),
                    "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                },
                indent=1,
            ),
            encoding="utf-8",
        )
    scores = []
    name = "rescores.jsonl" if args.rescore else "scores.jsonl"
    lines = (args.out / name).open("w", encoding="utf-8")
    for n, doc in enumerate(docs, 1):
        target = args.out / doc.topic / doc.id
        started = time.monotonic()
        try:
            if args.rescore:
                spec = DocumentSpec.model_validate_json(
                    target.with_suffix(".spec.json").read_text(encoding="utf-8")
                )
                made = Made(spec, invented=invented_numbers(spec, doc.brief))
            else:
                made = maker.make(doc.brief, format=doc.spec.format)  # type: ignore[arg-type]
            done = render(made.spec, target)
            target.with_suffix(".spec.json").write_text(
                made.spec.model_dump_json(indent=1), encoding="utf-8"
            )
            result = score(
                doc,
                made.spec,
                invented=made.invented,
                warnings=done.warnings,
                seconds=time.monotonic() - started,
            )
            if args.pdf and not args.rescore:
                pdf = to_pdf(done.path, args.out / "pdf")
                page_images(pdf, args.out / "pages")
        except Exception as exc:  # a failure is a result too
            result = score(
                doc, None, seconds=time.monotonic() - started, error=f"{type(exc).__name__}: {exc}"
            )
        scores.append(result)
        lines.write(json.dumps(asdict(result), ensure_ascii=False) + "\n")
        lines.flush()
        print(
            f"[{n}/{len(docs)}] {doc.id} {doc.format:4} score {result.total:5.1f} "
            f"facts {result.facts_found}/{result.facts_all} charts "
            f"{result.made.get('charts', 0)}/{result.reference.get('charts', 0)} "
            f"{result.seconds:.0f}s {result.error}",
            flush=True,
        )
    lines.close()
    total = summary(scores)
    summary_name = "summary-rescored.json" if args.rescore else "summary.json"
    (args.out / summary_name).write_text(json.dumps(total, indent=1), encoding="utf-8")
    print(json.dumps(total, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
