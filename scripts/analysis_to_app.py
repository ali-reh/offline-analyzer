"""An analysis-benchmark run saved into the app, to look through in the chat (Ali,
2026-11-06: "i want the tests to be saved on db level and i can view them here").

    python scripts/analysis_to_app.py ../analysis-bench/runs/0-baseline \
        --sources ../analysis-bench/corpus ../analysis-bench/corpus_ar \
        --name "Analysis benchmark: baseline"

Reads a run's results.jsonl and summary.json (scripts/eval_analysis.py, or the lab's
run_lab.py) and saves one project of chats in the app's own database (the one Settings
points at, or --db): per question the question, the app's answer, and the evaluation --
the reference answer, the facts it had to hold, where the answer is, what was cited --
with the source document shown under it; a summary chat on top. Saving the same name
again replaces that run's chats.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _source(folders: list[Path], title: str) -> Path | None:
    for folder in folders:
        for path in folder.glob(f"{title}.*"):
            if path.is_file():
                return path.resolve()
    return None


def _evaluation(row: dict[str, Any]) -> str:
    if row["intent"] != "ask":
        verdict = f"✗ taken for an action ({row['intent']}), not answered"
    elif row["correct"]:
        verdict = "✓ correct"
    elif row["declined"]:
        verdict = "✗ said it could not find it" if row["kind"] != "unanswerable" else "✓ declined"
    else:
        share = row.get("facts_share")
        verdict = f"✗ {round(share * 100) if share is not None else 0}% of the facts"
    lines = [
        f"**{verdict}** · {row['kind']} · {row['seconds']} s",
        "",
        "**Reference answer**",
        "",
        row.get("gold") or "-",
        "",
    ]
    where = ", ".join(row.get("documents") or [])
    if where:
        lines.append(f"**Where:** {where}" + (f", page {row['page']}" if row.get("page") else ""))
    if row.get("cited") is not None:
        cited = "yes" if row["cited"] else "no"
        page = (
            ""
            if row.get("cited_page") is None
            else (" (the right page)" if row["cited_page"] else " (another page)")
        )
        lines.append(f"**Cited the document:** {cited}{page}")
    if row.get("invented"):
        lines.append(f"**Figures not in the document:** {', '.join(row['invented'])}")
    if row.get("failed_checks"):
        lines.append(f"**Failed checks:** {', '.join(row['failed_checks'])}")
    return "\n".join(lines)


def _summary(name: str, summary: dict[str, Any]) -> str:
    o = summary.get("overall", {})

    def pct(v: Any) -> str:
        return "-" if v is None else f"{round(v * 100)}%"

    lines = [
        f"## {name}",
        "",
        f"- Questions: {o.get('questions')}",
        f"- Correct: **{pct(o.get('correct'))}** (facts held {pct(o.get('facts_share'))})",
        f"- Cited the right document: {pct(o.get('cited'))}; "
        f"the right page: {pct(o.get('cited_page'))}",
        f"- Answers with a figure not in the document: {pct(o.get('invented_any'))}",
        f"- Taken for an action: {o.get('taken_for_action')}",
        f"- Time: median {o.get('median_s')} s, 90% within {o.get('p90_s')} s; "
        f"within 20 s: {pct(o.get('within_limit'))}",
        "",
        "| Kind | Questions | Correct | Cited page | Median s |",
        "|---|---|---|---|---|",
    ]
    for kind, k in sorted(summary.get("by_kind", {}).items()):
        lines.append(
            f"| {kind} | {k.get('questions')} | {pct(k.get('correct'))} "
            f"| {pct(k.get('cited_page'))} | {k.get('median_s')} |"
        )
    lines += ["", "| Language | Questions | Correct |", "|---|---|---|"]
    for language, k in sorted(summary.get("by_language", {}).items()):
        lines.append(f"| {language} | {k.get('questions')} | {pct(k.get('correct'))} |")
    settings = summary.get("settings")
    if settings:
        lines += ["", "Settings: " + ", ".join(f"{k} {v}" for k, v in settings.items())]
    return "\n".join(lines)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("--sources", nargs="*", type=Path, default=[])
    parser.add_argument("--name", required=True, help="the project's name in the app")
    parser.add_argument("--db", type=Path, default=None, help="default: the app's database")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

    from offline_analyzer.config.settings import get_settings
    from offline_analyzer.evaluation.app_chats import SavedCase, save_run
    from offline_analyzer.storage.sqlite.chat_project_repository import SqliteChatProjects
    from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository
    from offline_analyzer.storage.sqlite.database import Database

    run = args.run.resolve()
    rows = [
        json.loads(line)
        for line in (run / "results.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    folders = [f.resolve() for f in args.sources]
    saved = []
    for row in rows:
        mark = "✓" if row["correct"] else "✗"
        first = (row.get("documents") or [None])[0]
        saved.append(
            SavedCase(
                title=f"{mark} {row['id']}: {row['question'][:50]}",
                prompt=row["question"],
                reply=row.get("answer") or f"(taken for an action: {row['intent']})",
                made=None,
                evaluation=_evaluation(row),
                reference=_source(folders, first) if first else None,
            )
        )
    database = Database(args.db or get_settings().paths.db_file)
    database.migrate()
    project = save_run(
        SqliteChatRepository(database),
        SqliteChatProjects(database),
        args.name,
        saved,
        _summary(args.name, summary),
    )
    print(f"Saved {len(saved)} questions and a summary as {project.name!r} in {database.file}")


if __name__ == "__main__":
    main()
