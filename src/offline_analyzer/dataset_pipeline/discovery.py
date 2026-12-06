"""Find dataset files and stream their records.

Reading is streaming everywhere it can be: JSONL and CSV one line or row at a time,
TXT/MD one file per document. A top-level JSON array is the exception -- the standard
library has no incremental JSON parser -- so a .json file is loaded whole and its
size is checked first.
"""

# Report and rule modules hold long human-readable messages and typographic characters
# (dashes, multiplication and comparison signs) on purpose; splitting the sentences would only hurt reading them.
# ruff: noqa: E501

from __future__ import annotations

import codecs
import csv
import fnmatch
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import SUPPORTED_FORMATS, PipelineConfig

# Large CSV cells (whole articles) exceed the csv module's 128 KB default.
csv.field_size_limit(min(sys.maxsize, 2**31 - 1))

#: A .json file above this is refused rather than loaded whole into memory.
MAX_JSON_BYTES = 512 * 1024 * 1024


@dataclass
class DatasetFile:
    path: Path
    relative: str
    format: str | None  # None = unsupported
    size_bytes: int
    encoding: str | None = None
    readable: bool = True
    error: str | None = None


@dataclass
class Record:
    """One document as read, before any cleaning."""

    file: str
    index: int  # 0-based position in the file (line/row/element)
    raw: str  # the line or row exactly as read, for the rejected file
    fields: dict[str, Any] | None  # structured records; None for plain text
    text: str | None  # the document text; None when it could not be found
    text_source: str | None = None  # which field the text came from
    malformed: str | None = None  # why the record could not be parsed
    encoding_errors: int = 0  # undecodable bytes replaced while reading
    extra: dict[str, Any] = field(default_factory=dict)


def discover(
    config: PipelineConfig, input_dir: Path, exclude_dirs: list[Path] | None = None
) -> list[DatasetFile]:
    """Every file under `input_dir`, supported or not, in a stable order."""
    root = input_dir.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"input folder not found: {input_dir}")
    skip = [d.resolve() for d in exclude_dirs or []]
    walker = root.rglob("*") if config.discovery.recursive else root.glob("*")
    found: list[DatasetFile] = []
    for path in sorted(p for p in walker if p.is_file()):
        rel = path.relative_to(root).as_posix()
        if any(fnmatch.fnmatch(rel, pat) for pat in config.discovery.exclude):
            continue
        if any(_is_within(path.resolve(), d) for d in skip):
            continue
        fmt = SUPPORTED_FORMATS.get(path.suffix.lower())
        try:
            size = path.stat().st_size
        except OSError as exc:
            found.append(
                DatasetFile(path, rel, fmt, 0, readable=False, error=f"cannot stat: {exc}")
            )
            continue
        item = DatasetFile(path, rel, fmt, size)
        if fmt is None:
            item.readable = False
            item.error = "unsupported format"
        elif size > config.discovery.max_file_size_mb * 1024 * 1024:
            item.readable = False
            item.error = (
                f"larger than discovery.max_file_size_mb ({config.discovery.max_file_size_mb} MB)"
            )
        elif fmt == "json" and size > MAX_JSON_BYTES:
            item.readable = False
            item.error = "JSON array too large to load; convert it to JSONL"
        else:
            item.encoding, item.error = detect_encoding(path, config.records.encoding_fallbacks)
            item.readable = item.encoding is not None
        found.append(item)
    return found


def _is_within(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


def detect_encoding(
    path: Path, fallbacks: list[str], sample_bytes: int = 4 * 1024 * 1024
) -> tuple[str | None, str | None]:
    """The encoding to read `path` with, from its BOM or by trial decoding a sample.

    UTF-8 wins whenever the sample decodes as UTF-8. A sample that only decodes with a
    legacy code page (cp1256 is the usual Arabic one) is reported as such.
    """
    try:
        with path.open("rb") as handle:
            head = handle.read(sample_bytes)
    except OSError as exc:
        return None, f"unreadable: {exc}"
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8-sig", None
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16", None
    # Cut at a character boundary: the sample may end inside a multi-byte sequence.
    try:
        head.decode("utf-8")
        return "utf-8", None
    except UnicodeDecodeError as exc:
        if exc.start >= len(head) - 4 and len(head) == sample_bytes:
            return "utf-8", None
    for name in fallbacks:
        if name.lower().replace("_", "-") in ("utf-8", "utf-8-sig"):
            continue
        try:
            head.decode(name)
            return name, f"not UTF-8; read as {name}"
        except (UnicodeDecodeError, LookupError):
            continue
    # Decodable with replacement characters: readable, but the damage is counted.
    return "utf-8", "invalid UTF-8 bytes; undecodable bytes replaced"


def read_records(item: DatasetFile, config: PipelineConfig) -> Iterator[Record]:
    """Stream the records of one file. Parse failures become malformed records,
    never exceptions, so one bad line cannot stop a file."""
    enc = item.encoding or "utf-8"
    reader = {
        "jsonl": _read_jsonl,
        "json": _read_json,
        "csv": _read_csv,
        "tsv": _read_csv,
        "txt": _read_txt,
    }[item.format or ""]
    yield from reader(item, enc, config)


def _open(item: DatasetFile, encoding: str):
    return item.path.open("r", encoding=encoding, errors="replace", newline="")


def _read_jsonl(item: DatasetFile, encoding: str, config: PipelineConfig) -> Iterator[Record]:
    with _open(item, encoding) as handle:
        for index, line in enumerate(handle):
            raw = line.rstrip("\r\n")
            bad = raw.count("\ufffd")
            if not raw.strip():
                yield Record(
                    item.relative,
                    index,
                    raw,
                    None,
                    "",
                    malformed=None,
                    encoding_errors=bad,
                    extra={"blank_line": True},
                )
                continue
            try:
                value = json.loads(raw)
            except json.JSONDecodeError as exc:
                yield Record(
                    item.relative,
                    index,
                    raw,
                    None,
                    None,
                    malformed=f"invalid JSON: {exc.msg} (col {exc.colno})",
                    encoding_errors=bad,
                )
                continue
            yield _structured(item.relative, index, raw, value, config, bad)


def _read_json(item: DatasetFile, encoding: str, config: PipelineConfig) -> Iterator[Record]:
    with _open(item, encoding) as handle:
        content = handle.read()
    bad = content.count("\ufffd")
    try:
        value = json.loads(content)
    except json.JSONDecodeError as exc:
        yield Record(
            item.relative,
            0,
            content[:2000],
            None,
            None,
            malformed=f"invalid JSON file: {exc.msg} (line {exc.lineno})",
            encoding_errors=bad,
        )
        return
    items = value if isinstance(value, list) else _records_in_object(value)
    for index, element in enumerate(items):
        raw = json.dumps(element, ensure_ascii=False)
        yield _structured(item.relative, index, raw, element, config, raw.count("\ufffd"))


def _records_in_object(value: Any) -> list[Any]:
    """A JSON object holding a list of records under one key ({"data": [...]})
    is read as that list; any other object is one record."""
    if isinstance(value, dict):
        lists = [
            v
            for v in value.values()
            if isinstance(v, list) and v and all(isinstance(e, dict) for e in v)
        ]
        if len(lists) == 1:
            return lists[0]
    return [value]


def _read_csv(item: DatasetFile, encoding: str, config: PipelineConfig) -> Iterator[Record]:
    delimiter = "\t" if item.format == "tsv" else config.records.csv_delimiter
    with _open(item, encoding) as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            yield Record(
                item.relative, 0, "", None, None, malformed=f"unreadable CSV header: {exc}"
            )
            return
        header = [h.strip() for h in header]
        index = 0
        while True:
            try:
                row = next(reader)
            except StopIteration:
                break
            except csv.Error as exc:
                yield Record(
                    item.relative, index, "", None, None, malformed=f"CSV parse error: {exc}"
                )
                index += 1
                continue
            raw = delimiter.join(row)
            bad = raw.count("\ufffd")
            if len(row) != len(header):
                yield Record(
                    item.relative,
                    index,
                    raw,
                    None,
                    None,
                    malformed=f"row has {len(row)} fields, header has {len(header)}",
                    encoding_errors=bad,
                )
            else:
                yield _structured(
                    item.relative, index, raw, dict(zip(header, row, strict=True)), config, bad
                )
            index += 1


def _read_txt(item: DatasetFile, encoding: str, config: PipelineConfig) -> Iterator[Record]:
    with _open(item, encoding) as handle:
        content = handle.read()
    yield Record(
        item.relative,
        0,
        content,
        None,
        content,
        text_source="file",
        encoding_errors=content.count("\ufffd"),
    )


def _structured(
    file: str, index: int, raw: str, value: Any, config: PipelineConfig, bad: int
) -> Record:
    if not isinstance(value, dict):
        if isinstance(value, str):
            return Record(file, index, raw, None, value, text_source="value", encoding_errors=bad)
        return Record(
            file,
            index,
            raw,
            None,
            None,
            malformed=f"record is a {type(value).__name__}, not an object",
            encoding_errors=bad,
        )
    for name in config.records.text_fields:
        if name in value:
            text = value[name]
            if text is None:
                return Record(file, index, raw, value, "", text_source=name, encoding_errors=bad)
            if not isinstance(text, str):
                return Record(
                    file,
                    index,
                    raw,
                    value,
                    None,
                    text_source=name,
                    malformed=f"field {name!r} is a {type(text).__name__}, not text",
                    encoding_errors=bad,
                )
            return Record(file, index, raw, value, text, text_source=name, encoding_errors=bad)
    strings = [v for v in value.values() if isinstance(v, str)]
    return Record(
        file, index, raw, value, "\n".join(strings), text_source="*joined*", encoding_errors=bad
    )
