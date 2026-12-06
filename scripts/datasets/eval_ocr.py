"""Score OCR output on the NNA synthetic page benchmark (CER / WER per condition).

    python scripts/datasets/eval_ocr.py <benchmark folder> --pred <folder>     # your engine's output
    python scripts/datasets/eval_ocr.py <benchmark folder> --tesseract         # Tesseract baseline (ara+eng)

--pred folder layout: <page id>/<condition>.txt (condition = clean, scan, fax, photo), e.g.
pred/p001/scan.txt. Missing files count as empty output (CER 1.0).

Two scores are reported:
  strict -- text as given, whitespace collapsed
  folded -- also folds alef/hamza/ta marbuta/ya variants, strips diacritics and tatweel, and
            maps Arabic-Indic digits to 0-9: errors that do not change meaning for search.
Line order is ignored (lines are joined); reading order inside a line is not.
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

_MARKS = re.compile(
    "[" + "".join(chr(c) for c in range(0x064B, 0x0660)) + chr(0x0670) + chr(0x0640) + "]"
)
_FOLD = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ة": "ه",
        "ى": "ي",
        "ؤ": "و",
        "ئ": "ي",
        **{chr(0x0660 + i): str(i) for i in range(10)},
        **{chr(0x06F0 + i): str(i) for i in range(10)},
    }
)
CONDITIONS = ("clean", "scan", "fax", "photo")


def norm(text: str, folded: bool) -> str:
    if folded:
        text = _MARKS.sub("", text).translate(_FOLD)
        text = re.sub(r"[«»\"'“”]", "", text)
    return " ".join(text.split())


def edit_distance(a: list | str, b: list | str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def rates(truth: str, pred: str, folded: bool) -> tuple[float, float]:
    t, p = norm(truth, folded), norm(pred, folded)
    cer = edit_distance(t, p) / max(1, len(t))
    wer = edit_distance(t.split(), p.split()) / max(1, len(t.split()))
    return min(cer, 1.0), min(wer, 1.0)


def run_tesseract(folder: Path, out: Path) -> None:
    exe = shutil.which("tesseract")
    if not exe:
        sys.exit("tesseract not found on PATH")
    for line in (folder / "manifest.jsonl").open(encoding="utf-8"):
        m = json.loads(line)
        (out / m["id"]).mkdir(parents=True, exist_ok=True)
        for cond, name in m["conditions"].items():
            target = out / m["id"] / f"{cond}.txt"
            if not target.exists():
                r = subprocess.run(
                    [
                        exe,
                        str(folder / "pages" / m["id"] / name),
                        "stdout",
                        "-l",
                        "ara+eng",
                        "--psm",
                        "4",
                    ],
                    capture_output=True,
                )
                target.write_bytes(r.stdout)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--pred", type=Path)
    ap.add_argument("--tesseract", action="store_true")
    args = ap.parse_args()
    if args.tesseract:
        args.pred = args.pred or args.folder / "runs" / "tesseract"
        run_tesseract(args.folder, args.pred)
    if not args.pred:
        sys.exit("give --pred <folder> or --tesseract")
    totals = {c: {"strict": [0.0, 0.0], "folded": [0.0, 0.0], "n": 0} for c in CONDITIONS}
    per_page = []
    for line in (args.folder / "manifest.jsonl").open(encoding="utf-8"):
        m = json.loads(line)
        truth = (args.folder / "pages" / m["id"] / "truth.txt").read_text(encoding="utf-8")
        row = {"id": m["id"]}
        for cond in m["conditions"]:
            f = args.pred / m["id"] / f"{cond}.txt"
            pred = f.read_text(encoding="utf-8", errors="replace") if f.exists() else ""
            for mode in ("strict", "folded"):
                cer, wer = rates(truth, pred, mode == "folded")
                totals[cond][mode][0] += cer
                totals[cond][mode][1] += wer
                row[f"{cond}_{mode}_cer"] = round(cer, 4)
            totals[cond]["n"] += 1
        per_page.append(row)
    summary = {}
    print(f"{args.pred}\n  condition   pages   CER strict  WER strict   CER folded  WER folded")
    for cond, t in totals.items():
        if not t["n"]:
            continue
        n = t["n"]
        summary[cond] = {
            "pages": n,
            "cer": round(t["strict"][0] / n, 4),
            "wer": round(t["strict"][1] / n, 4),
            "cer_folded": round(t["folded"][0] / n, 4),
            "wer_folded": round(t["folded"][1] / n, 4),
        }
        s = summary[cond]
        print(
            f"  {cond:10s} {n:5d}   {s['cer']:10.3f}  {s['wer']:10.3f}   {s['cer_folded']:10.3f}  {s['wer_folded']:10.3f}"
        )
    (args.pred / "scores.json").write_text(
        json.dumps({"summary": summary, "per_page": per_page}, indent=1), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
