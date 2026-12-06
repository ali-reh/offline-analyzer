"""Write what saved answers recorded as training files (trainplan.md Phase 8).

    python scripts/export_dataset.py                   # every recorded answer
    python scripts/export_dataset.py --rated-only      # only those with thumbs
    python scripts/export_dataset.py --out D:/datasets

route.jsonl, rewrite.jsonl, retrieval.jsonl and answer.jsonl, in a folder named for
today under the library's data folder unless --out says otherwise. Reads the active
library and loads no model; the database is not changed. See
offline_analyzer/training/export.py for what each file holds.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from offline_analyzer.config.settings import get_settings
from offline_analyzer.storage.sqlite.database import Database
from offline_analyzer.training.export import FILES, export_dataset


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", type=Path, help="the folder to write the files to")
    parser.add_argument("--rated-only", action="store_true", help="only answers a person rated")
    args = parser.parse_args(argv)

    paths = get_settings().paths
    if not paths.db_file.is_file():
        print(f"No library at {paths.data}: nothing to export.", file=sys.stderr)
        return 1
    database = Database(paths.db_file)
    out = args.out or paths.data / "datasets" / date.today().isoformat()
    counts = export_dataset(database, out, rated_only=args.rated_only, gold=_gold())
    database.close()

    for name in FILES:
        print(f"{name}.jsonl".ljust(18), counts[name])
    print(f"\nWritten to {out}")
    if counts["answer"] == 0:
        print(
            "No answer has been recorded yet: ask questions on the Ask screen, and rate "
            "them with the thumbs, then export again."
        )
    return 0


def _gold() -> list:  # type: ignore[type-arg]
    """The evaluation set's questions with a known route, when PyYAML is there to read
    them -- it is a dev dependency, and the export works without it."""
    try:
        from offline_analyzer.evaluation.questions import load_questions

        return [question for question in load_questions() if question.route]
    except (ImportError, OSError):
        return []


if __name__ == "__main__":
    sys.exit(main())
