"""Discover -> inspect -> clean -> filter -> write, one record at a time.

Originals are only ever opened for reading. Output goes to a separate folder, which
must not be (or contain) an input file, and an existing output folder is refused
unless `output.overwrite_output` is set. `dry_run` does everything except write:
the counts and sizes it reports are the ones a real run would produce.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501

from __future__ import annotations

import csv
import io
import json
import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from .cleaning import clean_text, count_words
from .config import PipelineConfig
from .discovery import DatasetFile, Record, discover, read_records
from .filtering import REASON_GROUP, RecordFilter
from .inspection import DatasetProfile, is_missing

log = logging.getLogger("offline_analyzer.dataset_pipeline")


@dataclass
class FileResult:
    file: DatasetFile
    original: DatasetProfile
    cleaned: DatasetProfile
    kept: int = 0
    rejected: int = 0
    flagged: int = (
        0  # kept, but with a reason noted (e.g. a duplicate when drop_duplicates = false)
    )
    reasons: Counter[str] = field(default_factory=Counter)  # primary reason of rejected records
    all_reasons: Counter[str] = field(default_factory=Counter)  # every reason, rejected or kept
    operations: Counter[str] = field(default_factory=Counter)
    records_modified: int = 0
    cleaned_bytes: int = 0
    cleaned_path: Path | None = None
    rejected_path: Path | None = None
    error: str | None = None
    seconds: float = 0.0


@dataclass
class RunResult:
    config: PipelineConfig
    input_dir: Path
    output_dir: Path
    dry_run: bool
    files: list[DatasetFile]
    results: list[FileResult]
    original: DatasetProfile
    cleaned: DatasetProfile
    started: float
    finished: float = 0.0
    near_duplicates: dict[str, str] = field(default_factory=dict)

    @property
    def processed(self) -> list[FileResult]:
        return [r for r in self.results if r.error is None]

    @property
    def failed(self) -> list[DatasetFile | FileResult]:
        bad: list[Any] = [f for f in self.files if f.format is not None and not f.readable]
        return bad + [r for r in self.results if r.error is not None]

    @property
    def unsupported(self) -> list[DatasetFile]:
        return [f for f in self.files if f.format is None]

    def totals(self) -> dict[str, int]:
        t: Counter[str] = Counter()
        for r in self.processed:
            t["kept"] += r.kept
            t["rejected"] += r.rejected
            t["flagged"] += r.flagged
            t["original_bytes"] += r.file.size_bytes
            t["cleaned_bytes"] += r.cleaned_bytes
            t["records_modified"] += r.records_modified
            for reason, n in r.reasons.items():
                t[f"group_{REASON_GROUP[reason]}"] += n
        return dict(t)


class _Logger:
    """cleaning_log.txt: one line per changed or rejected record, plus run events."""

    def __init__(self, path: Path | None) -> None:
        self.handle: TextIO | None = path.open("w", encoding="utf-8") if path else None

    def write(self, line: str) -> None:
        if self.handle:
            self.handle.write(line + "\n")

    def close(self) -> None:
        if self.handle:
            self.handle.close()


def prepare_output(
    config: PipelineConfig, output_dir: Path, input_dir: Path, dry_run: bool
) -> None:
    out, inp = output_dir.resolve(), input_dir.resolve()
    if out == inp or inp.is_relative_to(out):
        raise ValueError(f"output folder {out} would contain the input folder; choose another")
    if dry_run:
        return
    if out.exists() and any(out.iterdir()) and not config.output.overwrite_output:
        raise FileExistsError(
            f"output folder {out} already has files; set output.overwrite_output = true "
            "or pass --overwrite to replace them (originals are never touched)"
        )
    for sub in ("cleaned", "rejected", "reports"):
        (out / sub).mkdir(parents=True, exist_ok=True)


def run(
    config: PipelineConfig,
    input_dir: Path,
    output_dir: Path,
    *,
    dry_run: bool = False,
    progress: bool = True,
) -> RunResult:
    prepare_output(config, output_dir, input_dir, dry_run)
    started = time.time()
    files = discover(config, input_dir, exclude_dirs=[output_dir])
    readable = [f for f in files if f.readable and f.format]
    log.info(
        "discovered %d files (%d readable, %d unsupported, %d unreadable)",
        len(files),
        len(readable),
        sum(f.format is None for f in files),
        sum(f.format is not None and not f.readable for f in files),
    )

    near: dict[str, str] = {}
    if config.filtering.drop_near_duplicates:
        from .quality import find_near_duplicates

        log.info("near-duplicate pre-pass over %d files", len(readable))
        near = find_near_duplicates(
            _cleaned_texts(readable, config), config.filtering.near_duplicate_threshold
        ).duplicate_of

    result = RunResult(
        config,
        input_dir,
        output_dir,
        dry_run,
        files,
        [],
        DatasetProfile("all"),
        DatasetProfile("all"),
        started,
        near_duplicates=near,
    )
    logger = _Logger(None if dry_run else output_dir / "reports" / "cleaning_log.txt")
    logger.write(
        f"# dataset cleaning run {time.strftime('%Y-%m-%d %H:%M:%S')}  config digest {config.digest()}"
    )
    logger.write(f"# input {input_dir.resolve()}  output {output_dir.resolve()}  dry_run={dry_run}")
    for f in files:
        if not f.readable or f.format is None:
            logger.write(f"SKIP {f.relative}: {f.error}")
        elif f.error:
            logger.write(f"NOTE {f.relative}: {f.error}")
    record_filter = RecordFilter(config.filtering)
    for n, item in enumerate(readable, 1):
        if progress:
            log.info(
                "[%d/%d] %s (%s, %s bytes)",
                n,
                len(readable),
                item.relative,
                item.format,
                f"{item.size_bytes:,}",
            )
        fr = _process_file(item, config, output_dir, dry_run, record_filter, near, logger, result)
        result.results.append(fr)
    result.finished = time.time()
    totals = result.totals()
    logger.write(
        f"# done in {result.finished - started:.1f}s: kept {totals.get('kept', 0)}, rejected {totals.get('rejected', 0)}"
    )
    logger.close()
    return result


def _cleaned_texts(files: list[DatasetFile], config: PipelineConfig):
    for item in files:
        for record in read_records(item, config):
            if record.malformed is None and record.text:
                yield f"{record.file}#{record.index}", clean_text(record.text, config.cleaning).text


def _process_file(
    item: DatasetFile,
    config: PipelineConfig,
    output_dir: Path,
    dry_run: bool,
    record_filter: RecordFilter,
    near: dict[str, str],
    logger: _Logger,
    run_result: RunResult,
) -> FileResult:
    fr = FileResult(item, DatasetProfile(item.relative), DatasetProfile(item.relative))
    t0 = time.time()
    writer = _Writer(item, output_dir, dry_run)
    rejected_out: TextIO | None = None
    if not dry_run:
        fr.rejected_path = output_dir / "rejected" / (item.relative + ".rejected.jsonl")
        fr.rejected_path.parent.mkdir(parents=True, exist_ok=True)
        rejected_out = fr.rejected_path.open("w", encoding="utf-8")
    try:
        for record in read_records(item, config):
            _process_record(
                record, config, fr, writer, rejected_out, record_filter, near, logger, run_result
            )
    except Exception as exc:  # a broken file must not stop the run
        fr.error = f"{type(exc).__name__}: {exc}"
        log.exception("failed on %s", item.relative)
        logger.write(f"FAIL {item.relative}: {fr.error}")
    finally:
        fr.cleaned_bytes = writer.close()
        fr.cleaned_path = writer.path
        if rejected_out:
            rejected_out.close()
    fr.seconds = time.time() - t0
    return fr


def _process_record(
    record: Record,
    config: PipelineConfig,
    fr: FileResult,
    writer: _Writer,
    rejected_out: TextIO | None,
    record_filter: RecordFilter,
    near: dict[str, str],
    logger: _Logger,
    run_result: RunResult,
) -> None:
    location = f"{record.file}#{record.index}"
    fr.original.add(record)
    run_result.original.add(record)

    fields = dict(record.fields) if record.fields is not None else None
    ops: list[str] = []
    text = record.text
    if record.malformed is None and text is not None:
        res = clean_text(text, config.cleaning)
        text = res.text
        ops += [f"text:{op}" for op in res.operations]
        if fields is not None:
            if record.text_source in fields:
                fields[record.text_source] = text
            for name, value in list(fields.items()):
                if name != record.text_source and isinstance(value, str):
                    meta = clean_text(value, config.cleaning)
                    if meta.operations:
                        fields[name] = meta.text
                        ops += [f"{name}:{op}" for op in meta.operations]

    missing: list[str] = []
    if fields is not None:
        for name in config.records.required_metadata:
            if name not in fields or is_missing(fields[name]):
                missing.append(name)
                if config.cleaning.missing_metadata == "null" and name not in fields:
                    fields[name] = None
                    ops.append(f"{name}:missing_set_null")

    verdict = record_filter.check(
        text,
        malformed=record.malformed,
        encoding_errors=record.encoding_errors,
        missing_metadata=missing,
        reject_missing_metadata=config.cleaning.missing_metadata == "reject",
        near_duplicate_of=near.get(location),
        location=location,
    )
    for reason in verdict.reasons:
        fr.all_reasons[reason] += 1
    if ops:
        fr.records_modified += 1
        fr.operations.update(ops)

    if verdict.keep:
        fr.kept += 1
        if verdict.reasons:
            fr.flagged += 1
            logger.write(
                f"FLAG {location}: {','.join(verdict.reasons)} {json.dumps(verdict.details, ensure_ascii=False)}"
            )
        if ops:
            logger.write(f"CLEAN {location}: {','.join(ops)}")
        cleaned_record = Record(
            record.file, record.index, record.raw, fields, text, record.text_source
        )
        writer.write(cleaned_record)
        fr.cleaned.add(cleaned_record, text)
        run_result.cleaned.add(cleaned_record, text)
    else:
        fr.rejected += 1
        fr.reasons[verdict.primary or "unknown"] += 1
        logger.write(
            f"REJECT {location}: {','.join(verdict.reasons)} {json.dumps(verdict.details, ensure_ascii=False)}"
        )
        if rejected_out:
            rejected_out.write(
                json.dumps(
                    {
                        "file": record.file,
                        "index": record.index,
                        "reason": verdict.primary,
                        "reasons": verdict.reasons,
                        "details": verdict.details,
                        "cleaning_applied": ops,
                        "words": count_words(text) if text else 0,
                        "chars": len(text) if text else 0,
                        "original": record.raw,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )


class _Writer:
    """Writes kept records in the file's own format; in a dry run it only counts the
    bytes it would have written."""

    def __init__(self, item: DatasetFile, output_dir: Path, dry_run: bool) -> None:
        self.item = item
        self.fmt = item.format
        self.count = 0
        self.bytes = 0
        self.dry_run = dry_run
        self.path: Path | None = None
        self.handle: TextIO | None = None
        self.csv_header: list[str] | None = None
        if not dry_run:
            self.path = output_dir / "cleaned" / item.relative
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.fmt != "txt":
                self.handle = self.path.open("w", encoding="utf-8", newline="")

    def _emit(self, s: str) -> None:
        self.bytes += len(s.encode("utf-8"))
        if self.handle:
            self.handle.write(s)

    def write(self, record: Record) -> None:
        if self.fmt == "txt":
            data = (record.text or "") + "\n"
            self.bytes += len(data.encode("utf-8"))
            if not self.dry_run and self.path:
                self.path.write_text(data, encoding="utf-8")
        elif self.fmt == "jsonl":
            value: Any = record.fields if record.fields is not None else record.text
            self._emit(json.dumps(value, ensure_ascii=False) + "\n")
        elif self.fmt == "json":
            value = record.fields if record.fields is not None else record.text
            self._emit(
                ("[\n" if self.count == 0 else ",\n") + json.dumps(value, ensure_ascii=False)
            )
        elif self.fmt in ("csv", "tsv"):
            fields = record.fields or {}
            buf = io.StringIO()
            w = csv.writer(buf, delimiter="\t" if self.fmt == "tsv" else ",")
            if self.csv_header is None:
                self.csv_header = list(fields)
                w.writerow(self.csv_header)
            w.writerow(["" if fields.get(h) is None else fields.get(h) for h in self.csv_header])
            self._emit(buf.getvalue())
        self.count += 1

    def close(self) -> int:
        if self.fmt == "json":
            self._emit("[]\n" if self.count == 0 else "\n]\n")
        if self.handle:
            self.handle.close()
        if not self.dry_run and self.fmt == "txt" and self.count == 0:
            self.path = None  # a rejected .txt document leaves no cleaned file
        return self.bytes
