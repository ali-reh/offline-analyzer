"""Pre-training dataset evaluation report. Measures the data; never trains a model.

    python scripts/evaluate_dataset.py
    python scripts/evaluate_dataset.py --input D:/datasets/nna --output D:/datasets/nna_evaluation --overwrite

Writes dataset_evaluation/{original,cleaned,rejected,reports}. The reports folder
holds dataset_overview.json, dataset_statistics.csv, quality_analysis.json,
training_suitability.json, dataset_evaluation.html and cleaning_log.txt.
Settings (thresholds, label field, intended task) come from the [evaluation] and
[filtering] sections of config/dataset_pipeline.toml.
"""

# ruff: noqa: E501

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from offline_analyzer.dataset_pipeline.config import load_config  # noqa: E402
from offline_analyzer.dataset_pipeline.evaluation import (  # noqa: E402
    evaluate,
    terminal_summary,
    write_outputs,
)

DEFAULT_CONFIG = ROOT / "config" / "dataset_pipeline.toml"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--config", type=Path, default=DEFAULT_CONFIG if DEFAULT_CONFIG.is_file() else None
    )
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--overwrite", action="store_true", help="allow an output folder that already has files"
    )
    parser.add_argument(
        "--task", help="primary task for the headline recommendation, e.g. document_classification"
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        config = load_config(args.config, {"evaluation": {"primary_task": args.task}})
    except (ValueError, OSError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    base = args.config.parent.parent if args.config else ROOT
    input_dir = args.input or _resolve(base, config.discovery.input_dir)
    output_dir = args.output or _resolve(base, config.evaluation.output_dir)
    try:
        result = evaluate(config, input_dir, output_dir, overwrite=args.overwrite)
    except (FileNotFoundError, FileExistsError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    write_outputs(result)
    print(terminal_summary(result))
    return 0


def _resolve(base: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else base / p


if __name__ == "__main__":
    sys.exit(main())
