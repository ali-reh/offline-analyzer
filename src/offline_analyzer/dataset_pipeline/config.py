"""Settings for the dataset pipeline, read from a TOML file.

Every threshold the pipeline applies lives here, so a run can be repeated exactly:
the resolved settings and their digest are written into every report.
Defaults keep data rather than drop it: a filter is off until its threshold is set.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

#: Extensions read as datasets. Anything else is reported as unsupported, never read.
SUPPORTED_FORMATS: dict[str, str] = {
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
    ".json": "json",
    ".csv": "csv",
    ".tsv": "tsv",
    ".txt": "txt",
    ".md": "txt",
}


@dataclass
class DiscoveryConfig:
    input_dir: str = "data/datasets/downloads"
    recursive: bool = True
    #: Glob patterns (relative to input_dir) that are skipped, e.g. ["**/backup/**"].
    exclude: list[str] = field(default_factory=list)
    #: Bigger files are still streamed; this only stops a stray multi-GB file.
    max_file_size_mb: float = 4096.0


@dataclass
class RecordConfig:
    #: Fields that hold a record's document text, tried in order. If none is present,
    #: every top-level string field is joined (and the record is marked as such).
    text_fields: list[str] = field(default_factory=lambda: ["text", "content", "body", "document"])
    id_field: str = "id"
    #: Metadata a record is expected to carry; a missing or empty one is "missing metadata".
    required_metadata: list[str] = field(default_factory=list)
    csv_delimiter: str = ","
    #: Each non-empty .txt/.md file is one document.
    encoding_fallbacks: list[str] = field(
        default_factory=lambda: ["utf-8-sig", "cp1256", "latin-1"]
    )


@dataclass
class CleaningConfig:
    #: NFC keeps every character's meaning; NFKC also folds compatibility forms
    #: (Arabic presentation forms, ligatures, full-width digits). "none" turns it off.
    unicode_form: str = "NFC"
    normalize_whitespace: bool = True
    #: Zero-width and bidi control characters. ZWNJ (U+200C) is kept because Persian
    #: and Urdu spell with it.
    remove_invisible: bool = True
    #: C0/C1 control characters other than tab and newline.
    remove_control_chars: bool = True
    #: Arabic tatweel only stretches a word; dropping it never changes the word.
    remove_tatweel: bool = False
    #: Missing metadata: "keep" leaves the field as it is, "null" writes null for a
    #: required field that is absent, "reject" rejects the record.
    missing_metadata: str = "keep"


@dataclass
class FilterConfig:
    drop_empty: bool = True
    drop_duplicates: bool = True
    #: Near-duplicates are always measured; removing them is a separate decision.
    drop_near_duplicates: bool = False
    near_duplicate_threshold: float = 0.85
    drop_invalid: bool = True
    #: Share of U+FFFD / mojibake characters above which text counts as corrupted.
    max_invalid_char_ratio: float = 0.01
    min_chars: int = 0
    max_chars: int = 0  # 0 = no limit
    min_words: int = 0
    max_words: int = 0  # 0 = no limit
    #: ISO codes kept, e.g. ["ar", "en"]. Empty = every language kept.
    languages: list[str] = field(default_factory=list)


@dataclass
class OutputConfig:
    output_dir: str = "dataset_output"
    #: An existing output folder is refused unless this is true. Originals are never
    #: written either way.
    overwrite_output: bool = False


@dataclass
class EvaluationConfig:
    output_dir: str = "dataset_evaluation"
    dataset_name: str = ""
    dataset_source: str = ""
    #: What the documents are for; shown in the report, never used to invent labels.
    intended_task: str = ""
    category_field: str = ""
    date_field: str = "date"
    source_field: str = "source_url"
    #: Fields that would serve as labels for classification (e.g. a category assigned
    #: by the publisher). Empty = no labels are claimed.
    label_fields: list[str] = field(default_factory=list)
    #: A line repeated in at least this share of documents counts as boilerplate.
    boilerplate_min_share: float = 0.02
    #: Copy the original files into dataset_evaluation/original/ (they are only read).
    copy_originals: bool = True
    #: How the labels were made, when not by people (e.g. "keyword rule on the first
    #: 250 characters"). Non-empty marks them as weak labels in the report.
    label_note: str = ""
    #: A field holding human-written reference summaries, if any.
    summary_field: str = ""
    #: Words that make a document on-topic. Empty = relevance is not assessed (the
    #: report says so instead of guessing).
    relevance_keywords: list[str] = field(default_factory=list)
    #: The task the headline recommendation is about (one of suitability.TASKS).
    primary_task: str = "document_ingestion"
    #: Near-duplicate similarity (MinHash estimate of word 5-gram Jaccard).
    near_duplicate_threshold: float = 0.85
    download_date: str = ""


@dataclass
class PipelineConfig:
    discovery: DiscoveryConfig = field(default_factory=DiscoveryConfig)
    records: RecordConfig = field(default_factory=RecordConfig)
    cleaning: CleaningConfig = field(default_factory=CleaningConfig)
    filtering: FilterConfig = field(default_factory=FilterConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    evaluation: EvaluationConfig = field(default_factory=EvaluationConfig)
    batch_size: int = 1000

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def digest(self) -> str:
        """Same settings, same digest: written into every report so two runs can be
        compared."""
        blob = json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    def validate(self) -> None:
        f = self.filtering
        if self.cleaning.unicode_form not in ("NFC", "NFKC", "NFD", "NFKD", "none"):
            raise ValueError(f"cleaning.unicode_form: unknown form {self.cleaning.unicode_form!r}")
        if self.cleaning.missing_metadata not in ("keep", "null", "reject"):
            raise ValueError("cleaning.missing_metadata must be keep, null or reject")
        if f.max_chars and f.min_chars > f.max_chars:
            raise ValueError("filtering.min_chars is above filtering.max_chars")
        if f.max_words and f.min_words > f.max_words:
            raise ValueError("filtering.min_words is above filtering.max_words")
        if not 0 < f.near_duplicate_threshold <= 1:
            raise ValueError("filtering.near_duplicate_threshold must be in (0, 1]")
        if self.batch_size < 1:
            raise ValueError("batch_size must be at least 1")


_SECTIONS = {
    "discovery": DiscoveryConfig,
    "records": RecordConfig,
    "cleaning": CleaningConfig,
    "filtering": FilterConfig,
    "output": OutputConfig,
    "evaluation": EvaluationConfig,
}


def load_config(
    path: Path | None = None, overrides: dict[str, dict[str, Any]] | None = None
) -> PipelineConfig:
    """Defaults, then the TOML file, then `overrides` (from the command line).

    An unknown key is an error rather than silently ignored: a misspelt threshold
    would otherwise run with the default and nobody would notice.
    """
    data: dict[str, Any] = {}
    if path is not None:
        with Path(path).open("rb") as handle:
            data = tomllib.load(handle)
    for section, values in (overrides or {}).items():
        data.setdefault(section, {}).update({k: v for k, v in values.items() if v is not None})

    config = PipelineConfig()
    for key, value in data.items():
        if key == "batch_size":
            config.batch_size = int(value)
            continue
        if key not in _SECTIONS:
            raise ValueError(f"unknown section [{key}] in {path}")
        target = getattr(config, key)
        known = {f.name for f in fields(target)}
        for name, item in value.items():
            if name not in known:
                raise ValueError(f"unknown setting {key}.{name} in {path}")
            setattr(target, name, item)
    config.validate()
    return config
