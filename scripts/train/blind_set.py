"""Blind judging: each case's outputs from several runs, labelled A, B, C ... in a random
order per case, so the judges cannot tell (or favour) the trained model.

    python scripts/train/blind_set.py <lab> <run> <run> [<run> ...] [--out blind-ft1]
    python scripts/train/blind_set.py <lab> --unblind blind-ft1     # scores per run

Writes <lab>/<out>/<case>/<letter>/ (ours.txt, page pictures) and <lab>/<out>/key.json
(which letter is which run -- not for the judges). --unblind reads the judges'
<lab>/<out>/scores/<case>.json ({"A": {"scores": {...}, ...}, "B": ...}) and prints each
run's mean per score, and writes <lab>/<out>/results.json.
"""

from __future__ import annotations

import json
import random
import shutil
import statistics
import sys
from pathlib import Path


def make(lab: Path, runs: list[str], out: Path) -> None:
    cases = json.loads((lab / "cases.json").read_text(encoding="utf-8"))
    chooser = random.Random(2026)
    key: dict[str, dict[str, str]] = {}
    if out.exists():
        shutil.rmtree(out)
    for case in cases:
        present = [r for r in runs if (lab / r / case["id"] / "ours.txt").is_file()]
        if len(present) < 2:
            continue
        letters = [chr(ord("A") + n) for n in range(len(present))]
        order = present[:]
        chooser.shuffle(order)
        key[case["id"]] = dict(zip(letters, order, strict=True))
        for letter, run in key[case["id"]].items():
            target = out / case["id"] / letter
            target.mkdir(parents=True)
            shutil.copyfile(lab / run / case["id"] / "ours.txt", target / "ours.txt")
            pages = lab / run / case["id"] / "pages"
            if pages.is_dir():
                shutil.copytree(pages, target / "pages")
    (out / "key.json").write_text(json.dumps(key, indent=1), encoding="utf-8")
    print(f"{len(key)} cases, runs {runs}, in {out}")


def unblind(out: Path) -> None:
    key = json.loads((out / "key.json").read_text(encoding="utf-8"))
    per_run: dict[str, dict[str, list[float]]] = {}
    for case_id, letters in key.items():
        path = out / "scores" / f"{case_id}.json"
        if not path.is_file():
            continue
        judged = json.loads(path.read_text(encoding="utf-8"))
        for letter, run in letters.items():
            for name, value in (judged.get(letter, {}).get("scores") or {}).items():
                per_run.setdefault(run, {}).setdefault(name, []).append(float(value))
    results = {
        run: {name: round(statistics.mean(values), 2) for name, values in scores.items()}
        | {"cases": len(scores.get("overall", []))}
        for run, scores in per_run.items()
    }
    (out / "results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    for run, scores in sorted(results.items(), key=lambda kv: -kv[1].get("overall", 0)):
        print(run, scores)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    args = sys.argv[1:]
    lab = Path(args[0])
    if "--unblind" in args:
        unblind(lab / args[args.index("--unblind") + 1])
        return
    out_name = "blind"
    if "--out" in args:
        out_name = args[args.index("--out") + 1]
        args = args[: args.index("--out")] + args[args.index("--out") + 2 :]
    make(lab, args[1:], lab / out_name)


if __name__ == "__main__":
    main()
