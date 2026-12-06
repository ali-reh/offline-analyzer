"""Measure how the app reads related documents, against the doc lab's ground truth
(offline_analyzer.evaluation.correlation, services.correlation).

The documents are imported first, into a library of their own:

    set OA_APP__DATA_DIR=C:\\...\\doc-lab\\library
    python -m offline_analyzer ingest C:\\...\\doc-lab\\reference

then:

    python scripts/eval_correlation.py --library ../doc-lab/library --corpus ../doc-lab/corpus
        --out ../doc-lab/analysis/run1 [--questions] [--figures] [--reports]
        [--topics t01 t02] [--model qwen3:14b]

Always: grouping by meaning (nearest neighbours from the same topic, groups' purity, a
picture of the 100 x 100 similarity) and the entities shared across documents.
--questions asks each topic's questions through the chat (--scoped: the chat's "ask about
these documents only", set to the topic's ten); --figures has the model list
and compare each document's figures (the contradictions); --reports draws each topic's
correlation report as a Word file and a PDF.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--topics", nargs="*", default=[])
    parser.add_argument("--questions", action="store_true")
    parser.add_argument(
        "--scoped", action="store_true", help="ask each topic's questions of its documents only"
    )
    parser.add_argument("--figures", action="store_true")
    parser.add_argument("--reports", action="store_true")
    parser.add_argument("--model", default="")
    parser.add_argument("--group-at", type=float, default=None)
    parser.add_argument(
        "--judge", default="qwen3:14b", help="model that compares each answer with the truth"
    )
    args = parser.parse_args()
    os.environ["OA_APP__DATA_DIR"] = str(args.library.resolve())

    from offline_analyzer.bootstrap import _with_model, build_container
    from offline_analyzer.config.settings import Settings
    from offline_analyzer.core.models import SearchFilters
    from offline_analyzer.evaluation.correlation import (
        corpus_id,
        group_purity,
        load_truths,
        neighbour_precision,
        score_answer,
        score_entities,
        score_figures,
    )
    from offline_analyzer.llm.factory import build_language_model
    from offline_analyzer.services.correlation import GROUP_AT, CorrelationService, group

    settings = Settings()
    container = build_container(settings)

    def connection() -> Any:
        return container.database.connection

    truths = load_truths(args.corpus)
    topics = args.topics or sorted(truths)
    args.out.mkdir(parents=True, exist_ok=True)

    rows = connection().execute("SELECT id, path FROM documents").fetchall()
    by_corpus: dict[str, str] = {}
    for doc_id, path in rows:
        cid = corpus_id(Path(path).name)
        if cid:
            by_corpus[cid] = doc_id
    to_corpus = {v: k for k, v in by_corpus.items()}
    ids = [by_corpus[c] for c in sorted(by_corpus)]
    topic_of = {by_corpus[c]: c[:3] for c in by_corpus}
    print(f"{len(ids)} corpus documents in the library", flush=True)
    result: dict[str, Any] = {"documents": len(ids), "started": time.strftime("%H:%M:%S")}

    service = CorrelationService(connection)
    vectors = service.vectors(ids)
    similarity = [
        [
            round(
                sum(x * y for x, y in zip(vectors.get(a, []), vectors.get(b, []), strict=False)), 4
            )
            for b in ids
        ]
        for a in ids
    ]
    at = args.group_at if args.group_at is not None else GROUP_AT
    groups = group(ids, similarity, at=at)
    same = [
        similarity[i][j]
        for i in range(len(ids))
        for j in range(len(ids))
        if i != j and topic_of[ids[i]] == topic_of[ids[j]]
    ]
    other = [
        similarity[i][j]
        for i in range(len(ids))
        for j in range(len(ids))
        if topic_of[ids[i]] != topic_of[ids[j]]
    ]
    result["grouping"] = {
        "neighbour_precision": neighbour_precision(ids, similarity, topic_of),
        "groups": len(groups),
        "purity": group_purity(groups, topic_of),
        "group_at": at,
        "mean_same_topic": round(sum(same) / max(len(same), 1), 3),
        "mean_other_topic": round(sum(other) / max(len(other), 1), 3),
        "groups_found": [[to_corpus[m] for m in g] for g in groups],
    }
    _heatmap(similarity, [to_corpus[i] for i in ids], args.out / "similarity.png")
    print(
        json.dumps({k: v for k, v in result["grouping"].items() if k != "groups_found"}), flush=True
    )

    entity_rows = (
        connection()
        .execute(
            "SELECT e.canonical_name, e.entity_type, m.document_id FROM mentions m "
            "JOIN entities e ON e.id = m.entity_id"
        )
        .fetchall()
    )
    app_entities: dict[tuple[str, str], set[str]] = {}
    for name, kind, doc_id in entity_rows:
        if doc_id in to_corpus:
            app_entities.setdefault((name, kind), set()).add(to_corpus[doc_id])
    flat = [(n, k, d) for (n, k), d in app_entities.items()]
    entity_scores = []
    for topic in topics:
        entity_scores.extend(score_entities(truths[topic], flat))
    pairs = sum(len(s.wanted) for s in entity_scores)
    hits = sum(len(set(s.found) & set(s.wanted)) for s in entity_scores)
    result["entities"] = {
        "truth_entities": len(entity_scores),
        "found_at_all": sum(1 for s in entity_scores if s.found),
        "document_recall": round(hits / max(pairs, 1), 3),
        "split_over_several": sum(1 for s in entity_scores if s.split > 1),
        "app_entities": len(app_entities),
        "missed": [s.name for s in entity_scores if not s.found],
    }
    print(json.dumps({k: v for k, v in result["entities"].items() if k != "missed"}), flush=True)

    if args.questions:
        chat = container.chat
        assert chat is not None, "no chat model"
        answers = []
        for topic in topics:
            for question in truths[topic].get("questions", []):
                started = time.monotonic()
                scope = (
                    SearchFilters(document_ids=[d for d, c in to_corpus.items() if c[:3] == topic])
                    if args.scoped
                    else None
                )
                reply = chat.ask(question["question"], filters=scope)
                cited = [to_corpus.get(c.document_id, "?") for c in reply.citations]
                names = [e.get("name", "") for e in truths[topic].get("entities", [])]
                scored = score_answer(topic, question, reply.text, cited, names)
                answers.append(
                    {
                        **asdict(scored),
                        "right": scored.right,
                        "cited_all": scored.cited_all,
                        "seconds": round(time.monotonic() - started, 1),
                    }
                )
                print(
                    f"{topic} {question.get('kind', ''):13} right={scored.right} "
                    f"terms {len(scored.found)}/{len(scored.terms)} cited_all="
                    f"{scored.cited_all}",
                    flush=True,
                )
        if args.judge:
            # After the questions, so the chat model and the judge are not swapped in
            # and out of the GPU at every question.
            judge = build_language_model(_with_model(settings, args.judge))
            for answer in answers:
                answer["verdict"] = _verdict(judge, answer)
        (args.out / "answers.json").write_text(
            json.dumps(answers, indent=1, ensure_ascii=False), encoding="utf-8"
        )
        by_kind: dict[str, list[bool]] = {}
        for a in answers:
            by_kind.setdefault(a["kind"], []).append(a["right"])
        verdicts = [a.get("verdict", "") for a in answers]
        result["questions"] = {
            "asked": len(answers),
            "scoped": args.scoped,
            "right": sum(a["right"] for a in answers),
            "judge_right": verdicts.count("right"),
            "judge_partly": verdicts.count("partly"),
            "judge_wrong": verdicts.count("wrong"),
            "cited_all": sum(a["cited_all"] for a in answers),
            "by_kind": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(by_kind.items())},
        }
        print(json.dumps(result["questions"]), flush=True)

    if args.figures or args.reports:
        name = args.model or settings.templates.model
        model = build_language_model(_with_model(settings, name))
        analyst = CorrelationService(connection, model)
        figure_scores = {}
        for topic in topics:
            members = [by_corpus[c] for c in sorted(by_corpus) if c.startswith(topic)]
            started = time.monotonic()
            correlation = analyst.analyse(members, figures=args.figures)
            figures = [
                {
                    "about": f.about,
                    "agree": f.agree,
                    "claims": [
                        {
                            "document": to_corpus.get(c.document_id),
                            "value": c.value,
                            "quote": c.quote,
                        }
                        for c in f.claims
                    ],
                }
                for f in correlation.figures
            ]
            scored = score_figures(truths[topic], figures)
            figure_scores[topic] = {**asdict(scored), "seconds": round(time.monotonic() - started)}
            (args.out / f"{topic}-correlation.json").write_text(
                json.dumps(
                    {
                        "groups": correlation.groups,
                        "figures": figures,
                        "entities": [asdict(e) for e in correlation.entities],
                        "facts": {
                            to_corpus.get(d, d): items for d, items in correlation.facts.items()
                        },
                    },
                    indent=1,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            print(
                f"{topic}: contradictions {scored.contradictions_found}/{scored.contradictions}"
                f" flagged {scored.flagged} (true {scored.flagged_true}) shared "
                f"{scored.shared_found}/{scored.shared}",
                flush=True,
            )
            if args.reports:
                from offline_analyzer.authoring.render import page_images, render, to_pdf

                organization = truths[topic].get("organization", "")
                spec = analyst.report(
                    correlation,
                    title=f"{organization}: how the documents relate",
                    organization=organization,
                    date=time.strftime("%d %B %Y"),
                )
                done = render(spec, args.out / "reports" / f"{topic}-correlation")
                pdf = to_pdf(done.path, args.out / "reports")
                page_images(pdf, args.out / "reports" / "pages")
        if args.figures:
            total = {
                k: sum(s[k] for s in figure_scores.values())
                for k in (
                    "contradictions",
                    "contradictions_found",
                    "flagged",
                    "flagged_true",
                    "shared",
                    "shared_found",
                )
            }
            result["figures"] = {**total, "by_topic": figure_scores}
            print(json.dumps(total), flush=True)

    (args.out / "correlation.json").write_text(
        json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    return 0


def _verdict(model: Any, answer: dict[str, Any]) -> str:
    """right / partly / wrong: the judge model compares the app's answer with the truth."""
    from offline_analyzer.llm.factory import single_turn

    prompt = (
        "Compare an answer with the correct answer to the same question about a set of "
        'documents. Say "right" when it gives the same facts (figures, dates, names) that '
        'matter, "partly" when it gives some of them or only one side of a disagreement, '
        '"wrong" when it gives other facts, says it does not know, or answers something '
        "else. Wording does not matter; facts do.\n\n"
        f"Question: {answer['question']}\n\nCorrect answer: {answer['expected']}\n\n"
        f"Answer to judge: {answer['answer']}"
    )
    schema = {
        "type": "object",
        "properties": {"verdict": {"type": "string", "enum": ["right", "partly", "wrong"]}},
        "required": ["verdict"],
    }
    try:
        raw = model.chat(
            single_turn(prompt), json_schema=schema, max_tokens=64, temperature=0.0, think=False
        )
        return str(json.loads(raw).get("verdict", ""))
    except Exception:  # a judge that fails leaves the keyword score
        return ""


def _heatmap(similarity: list[list[float]], labels: list[str], out: Path) -> None:
    """The similarity of every pair, darker = closer, topics in order with a line
    between them."""
    from PIL import Image, ImageDraw

    n = len(labels)
    cell = max(4, 700 // max(n, 1))
    size = cell * n
    image = Image.new("RGB", (size + 60, size + 60), "white")
    draw = ImageDraw.Draw(image)
    low = min(min(row) for row in similarity) if n else 0
    for i in range(n):
        for j in range(n):
            value = (similarity[i][j] - low) / max(1 - low, 1e-6)
            shade = int(255 - 220 * max(0.0, min(1.0, value)))
            draw.rectangle(
                [60 + j * cell, 60 + i * cell, 60 + (j + 1) * cell - 1, 60 + (i + 1) * cell - 1],
                fill=(shade, shade + (255 - shade) // 3, 255),
            )
    for i in range(1, n):
        if labels[i][:3] != labels[i - 1][:3]:
            draw.line([60, 60 + i * cell, 60 + size, 60 + i * cell], fill=(200, 60, 60))
            draw.line([60 + i * cell, 60, 60 + i * cell, 60 + size], fill=(200, 60, 60))
    for i in range(0, n, max(1, n // 10)):
        draw.text((2, 60 + i * cell), labels[i][:3], fill="black")
        draw.text((60 + i * cell, 40), labels[i][:3], fill="black")
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)


if __name__ == "__main__":
    sys.exit(main())
