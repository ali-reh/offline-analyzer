"""Dataset preparation: discover, inspect, clean, filter and profile downloaded
datasets, and evaluate them before any training. Never modifies the originals and
never trains a model.

    python scripts/clean_datasets.py      # cleaning + profiling (dataset_output/)
    python scripts/evaluate_dataset.py    # pre-training evaluation (dataset_evaluation/)
"""

from .config import PipelineConfig, load_config

__all__ = ["PipelineConfig", "load_config"]
