"""An evaluation run saved into the app, to look through in the chat (Ali, 2026-11-06:
"i want the tests to be saved on db level and i can view them here").

    python scripts/eval_to_app.py ../doc-lab/arabic-real --run ours-v2 --judge judge-v2 \
        --before ours --before-judge judge --name "Evaluation: Arabic real documents"

Reads the lab folder scripts/eval_arabic_real.py writes (cases.json, <run>/<id>/metrics.json
and the file made, refs/<id>/ the real document) and the judges' scores (<judge>/<id>.json),
and saves one project of chats in the app's own database (the one Settings points at, or
--db): per case the prompt, the app's reply with its file, and the evaluation with the
real document; a summary chat on top. Saving the same name again replaces that run's
chats. Open them under Chat > Projects (or Recents).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

_MAKES = {"make_document", "write_document", "design_template", "extract_template"}
_LABELS = {
    "overall": "Overall",
    "structure": "Structure",
    "completeness": "Completeness",
    "arabic": "Arabic",
    "relevance": "Relevance",
    "accuracy": "Accuracy",
    "layout": "Layout",
    "usability": "Usability",
}


def _json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _made_file(folder: Path, metrics: dict[str, Any]) -> Path | None:
    name = metrics.get("file")
    if name and (folder / name).is_file():
        return (folder / name).resolve()
    return None


def _reference(lab: Path, case: dict[str, Any]) -> Path | None:
    folder = lab / "refs" / case.get("ref", case["id"])
    found = sorted(folder.glob("source.*")) or sorted(folder.glob("text.txt"))
    return found[0].resolve() if found else None


def _evaluation(
    case: dict[str, Any],
    metrics: dict[str, Any],
    judged: dict[str, Any],
    before: dict[str, Any],
    before_judged: dict[str, Any],
) -> str:
    if metrics.get("checks") is not None:
        return _checked(case, metrics)
    scores = judged.get("scores", {})
    earlier = before_judged.get("scores", {})
    lines = ["**Evaluation**: judged against a real document of the same kind.", ""]
    lines.append(
        f"Real document: {case.get('kind', '')} -- {case.get('source', '')}, "
        f"{metrics.get('ref_words', '?')} words (the file below)."
    )
    if scores:
        lines += ["", "| | Score (of 5) |" + (" Before the fixes |" if earlier else ""),
                  "|---|---|" + ("---|" if earlier else "")]  # fmt: skip
        for key, label in _LABELS.items():
            if key in scores:
                row = f"| {label} | {'**' if key == 'overall' else ''}{scores[key]}"
                row += f"{'**' if key == 'overall' else ''} |"
                if earlier:
                    row += f" {earlier.get(key, '-')} |"
                lines.append(row)
        lines += ["", f"**Verdict:** {judged.get('verdict', '')}"]
        named = (("Missing", "missing"), ("Wrong", "wrong"), ("Better", "better_than_ref"))
        for title, key in named:
            items = judged.get(key) or []
            if items:
                lines += ["", f"**{title}:**", *[f"- {item}" for item in items]]
    else:
        lines += ["", "Not judged yet."]
    route = metrics.get("route", "?")
    made_here = "made in the chat" if route in _MAKES else "answered in words, not made"
    lines += [
        "",
        f"**Measured:** read as `{route}` ({made_here}) · {metrics.get('seconds', '?')} s · "
        f"{metrics.get('words', '?')} words (real: {metrics.get('ref_words', '?')}) · "
        f"{metrics.get('sections', '?')} sections · Arabic {metrics.get('arabic_share', '?')} · "
        f"{'right to left' if metrics.get('rtl') else 'left to right'} · "
        f"other scripts {metrics.get('foreign', '?')} · "
        f"word coverage {metrics.get('coverage', '?')}",
    ]
    if before:
        lines.append(
            f"Before the fixes: read as `{before.get('route', '?')}`, "
            f"{before.get('words', '?')} words, coverage {before.get('coverage', '?')}."
        )
    if metrics.get("error"):
        lines += ["", f"**Error:** {metrics['error']}"]
    return "\n".join(lines)


def _checked(case: dict[str, Any], metrics: dict[str, Any]) -> str:
    """A case checked in code (scripts/eval_styling.py): each check passed or not."""
    checks = metrics.get("checks") or []
    passed = sum(bool(c.get("ok")) for c in checks)
    lines = [
        f"**Evaluation**: checked in code -- {passed}/{len(checks)} checks passed"
        + (" ✓" if metrics.get("passed") else " ✗"),
        "",
        f"Started from: {case.get('source', '')} (the file above is the result).",
        "",
        "| Check | |",
        "|---|---|",
        *[f"| {c.get('what', '')} | {'✓' if c.get('ok') else '✗ failed'} |" for c in checks],
        "",
        f"**Read as:** `{metrics.get('route', '?')}` · {metrics.get('seconds', '?')} s",
        f"**Replied:** {metrics.get('reply', '')}",
    ]
    if metrics.get("error"):
        lines += ["", f"**Error:** {metrics['error']}"]
    return "\n".join(lines)


def _summary(name: str, rows: list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]]) -> str:
    checked = [m for _, m, _, _, _ in rows if m.get("checks") is not None]
    if checked:
        passed = sum(bool(m.get("passed")) for m in checked)
        lines = [f"**{name}**: {len(rows)} cases, checked in code.", ""]
        lines.append(f"- Every check passed: **{passed}/{len(checked)}** cases")
        lines += ["", "| Case | Prompt | Read as | Result |", "|---|---|---|---|"]
        for case, metrics, _, _, _ in rows:
            failed = [c["what"] for c in metrics.get("checks") or [] if not c.get("ok")]
            result = "✓" if metrics.get("passed") else "✗ " + "; ".join(failed)
            lines.append(
                f"| {case['id']} | {metrics.get('prompt', '')[:60]} | "
                f"{metrics.get('route', '')} | {result} |"
            )
        lines += ["", "Each case is a chat in this project: the prompt, the reply with the "
                  "changed file, then the checks."]  # fmt: skip
        return "\n".join(lines)
    with_scores = [(j, bj) for _, _, j, _, bj in rows if j.get("scores")]
    made = sum(m.get("route") in _MAKES for _, m, _, _, _ in rows)
    made_before = sum(b.get("route") in _MAKES for _, _, _, b, _ in rows if b)
    lines = [f"**{name}**: {len(rows)} cases.", ""]
    lines.append(
        f"- Made in the chat: **{made}/{len(rows)}**"
        + (f" (before the fixes: {made_before}/{len(rows)})" if made_before else "")
    )
    if with_scores:
        after = statistics.mean(j["scores"]["overall"] for j, _ in with_scores)
        lines.append(f"- Judges' mean overall: **{after:.2f}** of 5")
        paired = [(bj["scores"]["overall"], j["scores"]["overall"]) for j, bj in with_scores if bj.get("scores")]
        if paired:
            before = statistics.mean(b for b, _ in paired)
            better = sum(a > b for b, a in paired)
            worse = sum(a < b for b, a in paired)
            lines.append(
                f"- Before the fixes: {before:.2f}; better {better}, same "
                f"{len(paired) - better - worse}, worse {worse}"
            )
    lines += ["", "| Case | Overall | Words (real) | Read as |", "|---|---|---|---|"]
    for case, metrics, judged, _, before_judged in rows:
        overall = judged.get("scores", {}).get("overall", "-")
        earlier = before_judged.get("scores", {}).get("overall")
        shown = f"{earlier} → **{overall}**" if earlier is not None else f"**{overall}**"
        lines.append(
            f"| {case['prompt'][:60]} | {shown} | {metrics.get('words', '?')} "
            f"({metrics.get('ref_words', '?')}) | {metrics.get('route', '?')} |"
        )
    lines += ["", "Each case is a chat in this project: the prompt, the app's reply with "
              "the file it made, then the evaluation with the real document."]  # fmt: skip
    return "\n".join(lines)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    parser = argparse.ArgumentParser()
    parser.add_argument("lab", type=Path)
    parser.add_argument("--run", default="ours")
    parser.add_argument("--judge", default="judge")
    parser.add_argument("--before", default=None, help="an earlier run, to compare with")
    parser.add_argument("--before-judge", default=None)
    parser.add_argument("--name", default=None, help="the project's name in the app")
    parser.add_argument("--db", type=Path, default=None, help="default: the app's database")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

    from offline_analyzer.config.settings import get_settings
    from offline_analyzer.evaluation.app_chats import SavedCase, save_run
    from offline_analyzer.storage.sqlite.chat_project_repository import SqliteChatProjects
    from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository
    from offline_analyzer.storage.sqlite.database import Database

    lab = args.lab.resolve()
    name = args.name or f"Evaluation: {lab.name} ({args.run})"
    cases = json.loads((lab / "cases.json").read_text(encoding="utf-8"))
    rows = []
    saved = []
    for case in cases:
        folder = lab / args.run / case["id"]
        metrics = _json(folder / "metrics.json")
        if not metrics:
            continue
        judged = _json(lab / args.judge / f"{case['id']}.json")
        before = _json(lab / args.before / case["id"] / "metrics.json") if args.before else {}
        before_judged = (
            _json(lab / args.before_judge / f"{case['id']}.json") if args.before_judge else {}
        )
        url = lab / "refs" / case.get("ref", case["id"]) / "url.txt"
        if url.is_file():  # the article's own page, not only the site
            case = {**case, "source": url.read_text(encoding="utf-8").strip().splitlines()[0]}
        rows.append((case, metrics, judged, before, before_judged))
        overall = judged.get("scores", {}).get("overall")
        saved.append(
            SavedCase(
                title=(
                    f"Eval {'✓' if metrics.get('passed') else '✗'}: {case['prompt'][:50]}"
                    if metrics.get("checks") is not None
                    else f"Eval {overall if overall is not None else '-'}/5: {case['prompt'][:50]}"
                ),
                prompt=case["prompt"],
                reply=str(metrics.get("reply") or metrics.get("error") or "(no reply)"),
                made=_made_file(folder, metrics),
                evaluation=_evaluation(case, metrics, judged, before, before_judged),
                # The real document judged against; for a case checked in code, the file
                # it started from -- to see before and after side by side.
                reference=(
                    Path(metrics["start_file"]).resolve()
                    if metrics.get("start_file") and Path(metrics["start_file"]).is_file()
                    else _reference(lab, case)
                ),
            )
        )
    database = Database(args.db or get_settings().paths.db_file)
    database.migrate()
    project = save_run(
        SqliteChatRepository(database),
        SqliteChatProjects(database),
        name,
        saved,
        _summary(name, rows),
    )
    print(f"Saved {len(saved)} cases and a summary as {project.name!r} in {database.file}")


if __name__ == "__main__":
    main()
