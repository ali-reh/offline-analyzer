"""Choose documents and requests for the extraction fine-tune.

    python scripts/train/extract/make_prompts.py <corpus.jsonl> <data folder> [--docs 1500] [--seed 7]

<corpus.jsonl> is nna-chatbot.jsonl from nna-chatbot-corpus.zip (names already redacted).
Writes <data folder>/docs.jsonl (the documents used) and prompts.jsonl, one request per line:
{"id", "task": "extract", "kind": full|ask|absent|qgen, "doc_id", "split": train|val|test,
 "question", "prompt"}.

The split is by document, decided by a hash of its id, so no document's text is in two
splits. Documents are drawn evenly from agency statements, other security news and
politics, and only those short enough to fit the 2,048-token training sequence.
"""

# ruff: noqa: E501

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import MAX_DOC_CHARS, build_prompt

QUESTIONS = {
    "statement": [
        "ما الجهة التي أصدرت هذا البيان؟",
        "أين وقعت الحادثة المذكورة في البيان؟",
        "ما المواد أو الممنوعات التي ض\u064fبطت، وما كمياتها؟",
        "كم عدد الأشخاص الذين أوقفوا؟",
        "ما التهم أو الجرائم المنسوبة إلى الموقوفين؟",
        "متى وقعت الحادثة؟",
        "ما جنسيات الأشخاص المذكورين؟",
        "ما الإجراء الذي ات\u064f\u0651خذ بحق الموقوفين أو المضبوطات؟",
        "اذكر الأشخاص المذكورين في البيان مع سنوات ولادتهم.",
        "ما الهدف من هذا البيان؟",
        "Which agency issued this statement?",
        "What was seized, and in what quantities?",
        "How many people were arrested, and for what?",
    ],
    "news": [
        "أين وقع الحدث؟",
        "ماذا حدث بالضبط؟",
        "هل سقط قتلى أو جرحى؟ كم عددهم؟",
        "ما الجهة المسؤولة عن الحدث وفق الخبر؟",
        "متى وقع الحدث؟",
        "ما البلدات أو المناطق المذكورة؟",
        "Where did this happen, and what happened?",
        "Were there any casualties?",
    ],
    "politics": [
        "من هو المتحدث الرئيسي في هذا الخبر؟",
        "ما الموقف الذي عب\u0651ر عنه المتحدث؟",
        "ما الجهات أو الدول المذكورة في الخبر؟",
        "ما المطالب أو الدعوات الواردة في الخبر؟",
        "ما الموضوع الرئيسي لهذا الخبر؟",
        "من التقى بمن، ولماذا؟",
        "Who is speaking in this article, and what is their main point?",
        "Which countries or organizations are mentioned?",
    ],
}

#: Questions chosen so the document is unlikely to answer them; the teacher still decides.
ABSENT = {
    "statement": [
        "ما موقف رئيس مجلس الوزراء من هذا الحادث؟",
        "ما سعر صرف الدولار المذكور؟",
        "من فاز في الانتخابات النيابية؟",
        "What did the Prime Minister say about this?",
    ],
    "news": [
        "كم عدد الموقوفين وما جنسياتهم؟",
        "ما المواد المخدرة المضبوطة؟",
        "ما موقف وزير الخارجية؟",
        "Which agency issued an official statement about this?",
    ],
    "politics": [
        "ما المواد التي ض\u064fبطت وما كمياتها؟",
        "كم عدد الموقوفين؟",
        "ما سنوات ولادة الموقوفين؟",
        "How many people were arrested?",
    ],
}

KIND_SHARE = [("full", 0.30), ("ask", 0.30), ("absent", 0.15), ("qgen", 0.25)]


def doc_type(doc: dict) -> str:
    if doc.get("section") == "politics":
        return "politics"
    return "statement" if doc.get("agency_statement") else "news"


def split_of(doc_id: int) -> str:
    h = int(hashlib.sha1(str(doc_id).encode()).hexdigest()[:8], 16) % 100
    return "test" if h < 8 else "val" if h < 16 else "train"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--docs", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    if (args.out / "prompts.jsonl").exists():
        sys.exit(
            f"{args.out / 'prompts.jsonl'} exists: choose a new folder (replies are matched to these ids)"
        )
    rng = random.Random(args.seed)
    pools: dict[str, list[dict]] = {"statement": [], "news": [], "politics": []}
    with args.corpus.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if (
                len(d["text"]) + len(d.get("title", "")) <= MAX_DOC_CHARS
                and d.get("words", 99) >= 25
            ):
                pools[doc_type(d)].append(d)
    per = args.docs // 3
    chosen = []
    for _kind, pool in pools.items():
        rng.shuffle(pool)
        chosen += pool[:per]
    rng.shuffle(chosen)
    args.out.mkdir(parents=True, exist_ok=True)
    kinds = [k for k, _ in KIND_SHARE]
    weights = [w for _, w in KIND_SHARE]
    counts: dict[str, int] = {}
    with (
        (args.out / "docs.jsonl").open("w", encoding="utf-8") as docs_out,
        (args.out / "prompts.jsonl").open("w", encoding="utf-8") as out,
    ):
        for d in chosen:
            docs_out.write(json.dumps(d, ensure_ascii=False) + "\n")
            t = doc_type(d)
            kind = rng.choices(kinds, weights)[0]
            question = None
            if kind == "ask":
                question = rng.choice(QUESTIONS[t])
            elif kind == "absent":
                question = rng.choice(ABSENT[t])
            pid = f"x{d['id']}-{kind}"
            row = {
                "id": pid,
                "task": "extract",
                "kind": kind,
                "doc_id": d["id"],
                "doc_type": t,
                "split": split_of(d["id"]),
                "question": question,
                "prompt": build_prompt(d, kind, question),
            }
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            counts[f"{row['split']}/{kind}"] = counts.get(f"{row['split']}/{kind}", 0) + 1
    print(f"{len(chosen)} documents -> {args.out / 'prompts.jsonl'}")
    for k in sorted(counts):
        print(f"  {k:15s} {counts[k]}")


if __name__ == "__main__":
    main()
