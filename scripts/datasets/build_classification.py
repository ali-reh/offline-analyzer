"""Document-classification datasets from the NNA corpus, built so a score means something.

    python scripts/datasets/build_classification.py <nna-chatbot.jsonl> <out folder>

Three tasks, each with train / val / test JSONL ({"id", "text", "label", "date"}) and a
card (README) saying what the labels are and how far to trust them:

  agency/          which security agency issued a statement (isf, army, state_security,
                   general_security). Two text variants:
                     raw     as published -- the agency names itself in the first line, so
                             this is a near-trivial keyword task (kept for reference)
                     masked  every agency name, unit name and letterhead replaced with
                             [جهة]: the model has to tell the agency from what happened.
                             Train and report on this one.
                   customs (32 statements) is left out: too few to train or test on.
  statement_vs_news/  security section: an agency's own statement vs NNA's news report.
  section_2026/   security vs politics, 2026 only -- the politics collection covers 2026,
                  so using other years would let a model separate the classes by date.

Splits keep near-duplicates together (MinHash clusters) so a copy cannot sit in train
and test, and are stratified by label. Seeded: the same input gives the same files.
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from offline_analyzer.dataset_pipeline.quality import find_near_duplicates  # noqa: E402

AGENCIES = ["isf", "army", "state_security", "general_security"]
MIN_CLASS = 100

# Names, units and letterheads that give the agency away. Ordered longest first so a
# full title is masked as one piece. Matched on the text as written (with or without
# hamza / taa marbuta / diacritics), via a tolerant pattern built per phrase.
GIVEAWAYS = [
    "المديرية العامة لقوى الأمن الداخلي",
    "قوى الأمن الداخلي",
    "قوى الأمن",
    "الأمن الداخلي",
    "شعبة العلاقات العامة",
    "شعبة المعلومات",
    "مكتب مكافحة المخدرات المركزي",
    "وحدة الشرطة القضائية",
    "قيادة الجيش",
    "مديرية التوجيه",
    "مديرية المخابرات",
    "مخابرات الجيش",
    "الجيش اللبناني",
    "وحدات الجيش",
    "وحدة من الجيش",
    "دورية من الجيش",
    "الجيش",
    "المديرية العامة لأمن الدولة",
    "مديرية أمن الدولة",
    "أمن الدولة",
    "قسم الإعلام والتوجيه والعلاقات العامة",
    "المديرية العامة للأمن العام",
    "مكتب شؤون الإعلام",
    "الأمن العام",
    "اللواء حسن شقير",
    "شقير",
    "المديرية العامة للجمارك",
    "إدارة الجمارك",
    "الجمارك",
    "البلاغ التالي",
    "البيان التالي",
    "البيان الآتي",
    "البيان الاتي",
]
_MARKS = "[\u064b-\u0652\u0640]*"


def _tolerant(phrase: str) -> str:
    out = []
    for ch in phrase:
        if ch in "اأإآ":
            out.append("[اأإآ]")
        elif ch in "ةه":
            out.append("[ةه]")
        elif ch in "ىي":
            out.append("[ىي]")
        elif ch == " ":
            out.append(r"\s+")
        else:
            out.append(re.escape(ch))
        out.append(_MARKS)
    return "".join(out)


_GIVEAWAY = re.compile("|".join(_tolerant(p) for p in sorted(GIVEAWAYS, key=len, reverse=True)))


def mask(text: str) -> str:
    text = _GIVEAWAY.sub("[جهة]", text)
    text = re.sub(r"(\[جهة\][\s\-–—_،,:]*){2,}", "[جهة] ", text)  # runs of masks -> one
    return re.sub(r"[ \t]+", " ", text).strip()


# ---- statement vs news: remove the framing so the label has to come from the content ----
_STRIP = re.compile("[" + "".join(chr(c) for c in range(0x064B, 0x0653)) + chr(0x0640) + "]")
_VERB = r"(?:صدر|اصدرت|أصدرت|اعلنت|أعلنت|اعلن|أعلن|افادت|أفادت|افاد|أفاد|اوضحت|أوضحت|ذكرت|نفت|اكدت|أكدت|اشارت|أشارت|عممت|نشرت)"
_FRAMES = [
    # "صدر عن <issuer> البيان الآتي:" / "البلاغ التالي:"
    re.compile(
        _VERB + r"\s[^:\n]{0,180}?(?:البيان|البلاغ|بيانا|بلاغا)\s*(?:الآتي|الاتي|التالي)?\s*[:،]?"
    ),
    # "أفاد مندوب «الوكالة الوطنية للإعلام» في <place>"
    re.compile(
        r"(?:افاد|أفاد|افادت|أفادت)\s+مندوب\S*\s*\"?\s*الوكالة\s+الوطنية\s+لل?[اإ]علام\"?(?:\s+في\s+\S+)?\s*(?:عن|ب[اأ]ن|ان|أن)?"
    ),
    # "أعلنت <issuer> في بيان، أن"
    re.compile(
        _VERB
        + r"\s[^:\n]{0,120}?في\s+(?:بيان|بلاغ|سلسلة\s+بيانات)[^،,\n]{0,60}[،,]?\s*(?:ب[اأ]ن|[اأ]ن|انه|أنه)?"
    ),
]
_TITLE_SOURCE = re.compile(r"^[^:\n]{2,40}\s*:\s*")


def strip_frame(title: str, body: str) -> str:
    """Title source label ("الجيش:"), the attribution formula at the top of the body, quote
    marks, and agency / NNA names go; what happened stays."""
    title = _TITLE_SOURCE.sub("", _STRIP.sub("", title))
    body = _STRIP.sub("", body)
    head, tail = body[:400], body[400:]
    for frame in _FRAMES:
        head = frame.sub("", head, count=1)
    text = f"{title}\n\n{head}{tail}"
    text = re.sub(r"الوكالة\s*الوطنية\s*لل?[اإ]علام|مندوب\S*", "", text)
    text = re.sub('["«»“”]', "", text)
    text = re.sub(r"\n\s*\n+", "\n\n", mask(text).replace("[جهة]", "[جهة أمنية]"))
    return re.sub(r"^\s*[:،,]\s*", "", text, flags=re.M)


def hard_case(d: dict) -> bool:
    """News that looks like a statement (another body's بيان, or a security agency named in
    the opening) and statements without the usual "صدر عن ... البيان الآتي" formula."""
    head = _STRIP.sub("", d["text"][:250])
    if d.get("agency_statement"):
        return not _FRAMES[0].search(head)
    return bool(re.search("بيان|بلاغ", head) or _GIVEAWAY.search(head))


def doc_text(d: dict) -> str:
    return f"{d['title']}\n\n{d['text']}"


def bucket(key: str, seed: str) -> float:
    return int(hashlib.sha1(f"{seed}:{key}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def split_groups(rows: list[dict], seed: str) -> dict[str, list[dict]]:
    """Stratified 80/10/10 by label; near-duplicate clusters stay in one split."""
    nd = find_near_duplicates(((str(r["id"]), r["text"]) for r in rows), 0.85)
    group_of = {r["id"]: int(nd.duplicate_of.get(str(r["id"]), str(r["id"]))) for r in rows}
    by_label: dict[str, dict[int, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_label[r["label"]][group_of[r["id"]]].append(r)
    out: dict[str, list[dict]] = {"train": [], "val": [], "test": []}
    for _label, groups in by_label.items():
        keys = sorted(groups, key=lambda g: bucket(str(g), seed))
        n = len(keys)
        for i, g in enumerate(keys):
            split = "test" if i < round(n * 0.1) else "val" if i < round(n * 0.2) else "train"
            out[split] += groups[g]
    for split in out:
        random.Random(seed + split).shuffle(out[split])
    return out


def write_task(
    out: Path, name: str, splits: dict[str, list[dict]], card: str, fields: tuple[str, ...]
) -> dict:
    d = out / name
    d.mkdir(parents=True, exist_ok=True)
    stats = {}
    for split, rows in splits.items():
        with (d / f"{split}.jsonl").open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps({k: r[k] for k in fields}, ensure_ascii=False) + "\n")
        stats[split] = dict(sorted(Counter(r["label"] for r in rows).items()))
    table = "\n".join(
        f"| {s} | " + ", ".join(f"{k} {v:,}" for k, v in c.items()) + " |" for s, c in stats.items()
    )
    (d / "README.md").write_text(
        card + "\n\n## Counts\n\n| split | labels |\n|---|---|\n" + table + "\n", encoding="utf-8"
    )
    return stats


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    corpus, out = Path(sys.argv[1]), Path(sys.argv[2])
    docs = [json.loads(line) for line in corpus.open(encoding="utf-8")]
    summary = {}

    rows = []
    for d in docs:
        if d.get("agency_statement") in AGENCIES:
            raw = doc_text(d)
            rows.append(
                {
                    "id": d["id"],
                    "date": d.get("date"),
                    "label": d["agency_statement"],
                    "text": raw,
                    "text_masked": mask(raw),
                }
            )
    left = sum(
        1 for d in docs if d.get("agency_statement") and d["agency_statement"] not in AGENCIES
    )
    leak_raw = sum(1 for r in rows if "[جهة]" not in r["text_masked"]) / len(rows)
    splits = split_groups(rows, "agency")
    card = f"""# Agency classification (NNA security-agency statements)

Label: the agency that issued the statement — {", ".join(AGENCIES)}.
Labels were assigned by keyword rules (statement verb + agency in the opening, an "Agency:" title,
or the agency's formal title + «بيان»), not by people. See ../label_check.md for the measured precision.
customs is excluded ({left} statements: too few to train or test).

Fields: `text` (as published) and `text_masked` (agency names, units, letterheads and the
«البيان/البلاغ التالي» formula replaced with [جهة]).
**Use `text_masked`.** In `text` the agency names itself in the first line, so any model scores
near 100% by reading the letterhead. {100 * (1 - leak_raw):.1f}% of statements had at least one
giveaway masked.

Splits: stratified by label, near-duplicates kept together (MinHash ≥ 0.85), seed "agency".
Classes are imbalanced (isf and army ≈ 18× general_security): report macro-F1 and per-class scores."""
    summary["agency"] = write_task(
        out, "agency", splits, card, ("id", "date", "label", "text", "text_masked")
    )

    sec = [
        {
            "id": d["id"],
            "date": d.get("date"),
            "label": "statement" if d.get("agency_statement") else "news",
            "text": doc_text(d),
            "text_masked": strip_frame(d["title"], d["text"]),
            "hard": hard_case(d),
        }
        for d in docs
        if d.get("section") == "security"
    ]
    svn = split_groups(sec, "svn")
    hard = Counter((r["label"]) for r in svn["test"] if r["hard"])
    card = f"""# Statement vs news (NNA «أمن وقضاء»)

Label: `statement` — the text is a security agency's own statement (rule-detected, see
../label_check.md); `news` — everything else in the section: NNA's reporting and statements by
other bodies (the Resistance, municipalities, ministries). Imbalanced (~1 statement : 3.6 news).

Fields: `text` (as published), `text_masked`, `hard`.
**Use `text_masked`.** The labels were found by the attribution at the top («صدر عن … البيان
الآتي», a "الجيش:" title, «أفاد مندوب الوكالة الوطنية»), so on `text` a model can score ~98% by
reading that formula. `text_masked` removes the title's source label, the attribution formula,
quote marks and every agency / NNA name: the model must decide from what the text says and how.

`hard` marks the cases a formula reader gets wrong: news whose opening contains «بيان/بلاغ» or a
security agency's name, and statements without the usual formula. Test has
{hard.get("news", 0):,} hard news and {hard.get("statement", 0):,} hard statements; report the score on them separately
(`eval_classification.py --hard`)."""
    summary["statement_vs_news"] = write_task(
        out, "statement_vs_news", svn, card, ("id", "date", "label", "text", "text_masked", "hard")
    )

    y26 = [
        {"id": d["id"], "date": d.get("date"), "label": d["section"], "text": doc_text(d)}
        for d in docs
        if (d.get("date") or "").startswith("2026")
    ]
    card = """# Section: security vs politics (2026 only)

Label: the NNA category the publisher filed the article under (`security` = «أمن وقضاء»,
`politics` = «سياسة») — the publisher's own labels, not rules.
Only 2026 is used: the politics collection covers Feb–Nov 2026, and mixing in older security
articles would let a model separate the classes by period instead of topic."""
    summary["section_2026"] = write_task(
        out, "section_2026", split_groups(y26, "sec26"), card, ("id", "date", "label", "text")
    )

    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
