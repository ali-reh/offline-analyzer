"""Clean and profile downloaded datasets (no training, originals untouched).

    python scripts/clean_datasets.py                                   # settings from config/dataset_pipeline.toml
    python scripts/clean_datasets.py --input D:/datasets/nna --output D:/datasets/nna_clean
    python scripts/clean_datasets.py --dry-run                         # count everything, write nothing
    python scripts/clean_datasets.py --min-words 20 --languages ar en  # override thresholds

Writes dataset_output/{cleaned,rejected,reports}: cleaned datasets in their own
format, every rejected record with its reasons, and dataset_summary.json/.csv,
dataset_report.html and cleaning_log.txt. See offline_analyzer/dataset_pipeline.
"""

# ruff: noqa: E501

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))  # runnable without installing the package

from offline_analyzer.dataset_pipeline.config import load_config  # noqa: E402
from offline_analyzer.dataset_pipeline.pipeline import run  # noqa: E402
from offline_analyzer.dataset_pipeline.reporting import (  # noqa: E402
    summary,
    terminal_summary,
    write_reports,
)

DEFAULT_CONFIG = ROOT / "config" / "dataset_pipeline.toml"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--config", type=Path, default=DEFAULT_CONFIG if DEFAULT_CONFIG.is_file() else None
    )
    parser.add_argument(
        "--input",
        type=Path,
        help="folder with the downloaded datasets (overrides discovery.input_dir)",
    )
    parser.add_argument("--output", type=Path, help="output folder (overrides output.output_dir)")
    parser.add_argument("--dry-run", action="store_true", help="measure everything, write nothing")
    parser.add_argument(
        "--overwrite", action="store_true", help="allow an output folder that already has files"
    )
    parser.add_argument("--min-chars", type=int)
    parser.add_argument("--max-chars", type=int)
    parser.add_argument("--min-words", type=int)
    parser.add_argument("--max-words", type=int)
    parser.add_argument("--languages", nargs="*", help="ISO codes to keep, e.g. ar en")
    parser.add_argument("--keep-duplicates", action="store_true")
    parser.add_argument("--drop-near-duplicates", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    overrides = {
        "filtering": {
            "min_chars": args.min_chars,
            "max_chars": args.max_chars,
            "min_words": args.min_words,
            "max_words": args.max_words,
            "languages": args.languages,
            "drop_duplicates": False if args.keep_duplicates else None,
            "drop_near_duplicates": True if args.drop_near_duplicates else None,
        },
        "output": {"overwrite_output": True if args.overwrite else None},
    }
    try:
        config = load_config(args.config, overrides)
    except (ValueError, OSError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    base = args.config.parent.parent if args.config else ROOT
    input_dir = args.input or _resolve(base, config.discovery.input_dir)
    output_dir = args.output or _resolve(base, config.output.output_dir)
    try:
        result = run(config, input_dir, output_dir, dry_run=args.dry_run, progress=not args.quiet)
    except (FileNotFoundError, FileExistsError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    data = summary(result)
    written = None if args.dry_run else write_reports(result, data)
    if written:
        written.append(output_dir / "reports" / "cleaning_log.txt")
    print(terminal_summary(data, written))
    return 0 if not result.failed else 3


def _resolve(base: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else base / p


if __name__ == "__main__":
    sys.exit(main())
