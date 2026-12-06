"""Exporter adapters: write processed results to data/output/."""

from __future__ import annotations

from offline_analyzer.core.models import ExportFormat
from offline_analyzer.core.ports import Exporter
from offline_analyzer.storage.exporters.csv import CsvExporter
from offline_analyzer.storage.exporters.jsonl import JsonlExporter
from offline_analyzer.storage.exporters.sqlite_export import SqliteExporter
from offline_analyzer.storage.exporters.txt import TxtExporter

__all__ = [
    "CsvExporter",
    "JsonlExporter",
    "SqliteExporter",
    "TxtExporter",
    "build_exporters",
]


def build_exporters() -> dict[ExportFormat, Exporter]:
    """Every format this build can write. Unlike the extractor registry nothing here
    is optional: all four are stdlib only, so a missing one is a bug, not a machine."""
    exporters: list[Exporter] = [
        TxtExporter(),
        JsonlExporter(),
        CsvExporter(),
        SqliteExporter(),
    ]
    return {exporter.format: exporter for exporter in exporters}
