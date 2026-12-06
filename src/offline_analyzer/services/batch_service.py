"""Batch generation (TF28): one template, many records, one document per record.

The records come from a CSV file or a spreadsheet's first sheet: a header row naming
the fields (by key or by label, any case), then one record per row. A list field
takes its items separated by ";", a table field its rows as JSON. A row that cannot
be filled -- a required field empty, a table that is not JSON -- is reported with its
row number and why, and skipped; the others are still generated.

Documents are written straight to the output folder, named by an optional
`file_name` column or the first text value of the row, never over an existing file.
It runs as a background job: `on_progress(done, total, detail)` after each row, and
`check()` before each, which raises to stop it there.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from offline_analyzer.core.errors import UnsupportedFileTypeError
from offline_analyzer.core.models import FieldContent, FieldKind, TemplateField
from offline_analyzer.core.ports import TemplateFiller
from offline_analyzer.services.template_service import TemplateService

FILE_NAME = "file_name"


@dataclass
class BatchReport:
    total: int = 0
    written: list[Path] = field(default_factory=list)
    #: (row number as the spreadsheet shows it, why it was skipped)
    skipped: list[tuple[int, str]] = field(default_factory=list)
    #: Header cells that name no field of the template.
    unknown_columns: list[str] = field(default_factory=list)


def read_records(path: Path) -> list[dict[str, str]]:
    """The rows under the header, each a {header: text} dict. Blank rows dropped."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    elif suffix in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError as exc:  # pragma: no cover - a build without it
            raise UnsupportedFileTypeError(
                "Reading spreadsheets needs openpyxl; use a CSV"
            ) from exc
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheet = book.worksheets[0]
        rows = [
            ["" if c is None else str(c) for c in row] for row in sheet.iter_rows(values_only=True)
        ]
        book.close()
    else:
        raise UnsupportedFileTypeError(f"{path.name}: records come from a .csv or .xlsx file")
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    records = []
    for row in rows[1:]:
        cells = [str(c).strip() for c in row] + [""] * (len(header) - len(row))
        if any(cells):
            records.append(dict(zip(header, cells, strict=False)))
    return records


class BatchService:
    def __init__(
        self,
        templates: TemplateService,
        filler: TemplateFiller,
        styler: Callable[[Path, str | None], object] | None = None,
    ) -> None:
        self._templates = templates
        self._filler = filler
        #: Gives each document the person's house style (HouseStyles.apply).
        self._styler = styler

    def run(
        self,
        template_ref: str,
        records_file: Path,
        out: Path,
        *,
        on_progress: Callable[[int, int, str], None] | None = None,
        check: Callable[[], None] | None = None,
    ) -> BatchReport:
        template = self._templates.find(template_ref)
        version = template.latest
        if not template.fillable or version is None:
            raise UnsupportedFileTypeError(f"{template.name} cannot be filled")
        fields = [f for f in version.fields if not f.leave_blank]
        records = read_records(records_file)
        columns = list(records[0]) if records else []
        by_column = {c: _field_for(c, fields) for c in columns}
        report = BatchReport(
            total=len(records),
            unknown_columns=[c for c, f in by_column.items() if f is None and c != FILE_NAME],
        )
        out.mkdir(parents=True, exist_ok=True)
        source = self._templates.file(version)
        for index, record in enumerate(records):
            if check is not None:
                check()
            number = index + 2  # the header is row 1
            try:
                values = _values(record, by_column, fields)
                target = _free(out / f"{_name(record, values, template.name, number)}.docx")
                self._filler.fill(source, version.fields, values, target)
                if self._styler is not None:
                    self._styler(target, None)
                report.written.append(target)
            except (ValueError, KeyError) as why:
                report.skipped.append((number, str(why)))
            if on_progress is not None:
                on_progress(index + 1, len(records), f"Row {number}")
        return report


def _field_for(column: str, fields: Sequence[TemplateField]) -> TemplateField | None:
    wanted = _slug(column)
    return next((f for f in fields if wanted in (_slug(f.key), _slug(f.label))), None)


def _values(
    record: dict[str, str],
    by_column: dict[str, TemplateField | None],
    fields: Sequence[TemplateField],
) -> dict[str, FieldContent | None]:
    values: dict[str, FieldContent | None] = {}
    for column, text in record.items():
        item = by_column.get(column)
        if item is None or not text:
            continue
        values[item.key] = _content(item, text)
    missing = [f.label for f in fields if f.required and not values.get(f.key)]
    if missing:
        raise ValueError(f"required and empty: {', '.join(missing)}")
    return values


def _content(item: TemplateField, text: str) -> FieldContent:
    if item.kind is FieldKind.LIST:
        return [part.strip() for part in text.split(";") if part.strip()]
    if item.kind is FieldKind.TABLE_ROW:
        try:
            rows: Any = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"{item.label}: rows must be JSON, like [{{...}}]") from exc
        rows = rows if isinstance(rows, list) else [rows]
        if not all(isinstance(r, dict) for r in rows):
            raise ValueError(f"{item.label}: each row must be an object of its columns")
        return [{c: str(r.get(c, "")) for c in item.columns} for r in rows]
    return text


def _name(record: dict[str, str], values: dict[str, Any], fallback: str, number: int) -> str:
    chosen = record.get(FILE_NAME) or next(
        (v for v in values.values() if isinstance(v, str) and v.strip()), ""
    )
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", chosen).strip(" .")[:80]
    return " ".join(cleaned.split()) or f"{fallback} row {number}"


def _free(path: Path) -> Path:
    if not path.exists():
        return path
    n = 2
    while (candidate := path.with_name(f"{path.stem} ({n}){path.suffix}")).exists():
        n += 1
    return candidate


def _slug(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())
