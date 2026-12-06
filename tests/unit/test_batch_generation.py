"""Batch generation (TF28): one template, one document per record; a bad row is
reported and skipped and the rest are still generated; progress and cancel."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.services.batch_service import read_records
from offline_analyzer.templates.output_checks import docx_text

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
JOB = json.dumps([{"job_title": "Intern", "company": "Cedar Labs", "job_years": "2025"}])
DEGREE = json.dumps([{"degree": "BSc", "institution": "LU", "year": "2026"}])
HEADER = [
    "Full name",
    "email",
    "phone",
    "city",
    "profile_summary",
    "experience",
    "education",
    "skills",
    "date",
]


def _row(name: str, **change: str) -> list[str]:
    row = {
        "Full name": name,
        "email": f"{name.split()[0].lower()}@example.org",
        "phone": "01 234 567",
        "city": "Beirut",
        "profile_summary": "Engineer.",
        "experience": JOB,
        "education": DEGREE,
        "skills": "Python",
        "date": "3 November 2026",
    }
    row.update(change)
    return [row[h] for h in HEADER]


def _csv(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([*HEADER, "Hobby"])
        for row in rows:
            writer.writerow([*row, "chess"])
    return path


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def test_one_document_per_row_and_a_bad_row_is_skipped(app: Container, tmp_path: Path) -> None:
    records = _csv(
        tmp_path / "people.csv",
        [
            _row("Lina Haddad"),
            _row("Omar Saleh", city=""),  # required and empty
            _row("Rana Aoun", experience="not json"),
            _row("Sami Khoury"),
        ],
    )
    progress: list[tuple[int, int]] = []

    report = app.batch.run(
        "CV", records, tmp_path / "out", on_progress=lambda d, t, _x: progress.append((d, t))
    )

    assert [p.name for p in report.written] == ["Lina Haddad.docx", "Sami Khoury.docx"]
    assert report.skipped == [
        (3, "required and empty: City"),
        (4, "Experience: rows must be JSON, like [{...}]"),
    ]
    assert report.unknown_columns == ["Hobby"] and progress[-1] == (4, 4)
    assert "Sami Khoury" in docx_text(report.written[1]) and "Cedar Labs" in docx_text(
        report.written[1]
    )


def test_cancel_stops_between_rows(app: Container, tmp_path: Path) -> None:
    records = _csv(tmp_path / "people.csv", [_row("A One"), _row("B Two"), _row("C Three")])
    calls = []

    class Stop(Exception):
        pass

    def check() -> None:
        calls.append(1)
        if len(calls) == 2:
            raise Stop

    with pytest.raises(Stop):
        app.batch.run("CV", records, tmp_path / "out", check=check)
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["A One.docx"]


def test_a_spreadsheet_works_like_a_csv_and_names_never_clash(
    app: Container, tmp_path: Path
) -> None:
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(HEADER)
    sheet.append(_row("Lina Haddad"))
    sheet.append(_row("Lina Haddad"))
    book.save(tmp_path / "people.xlsx")

    report = app.batch.run("CV", tmp_path / "people.xlsx", tmp_path / "out")

    assert [p.name for p in report.written] == ["Lina Haddad.docx", "Lina Haddad (2).docx"]


def test_other_files_are_refused(tmp_path: Path) -> None:
    (tmp_path / "people.txt").write_text("x", encoding="utf-8")
    from offline_analyzer.core.errors import UnsupportedFileTypeError

    with pytest.raises(UnsupportedFileTypeError):
        read_records(tmp_path / "people.txt")


def test_batch_from_the_terminal(
    app: Container, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from offline_analyzer.interfaces.cli.main import app as cli

    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: app.settings)
    records = _csv(tmp_path / "people.csv", [_row("Lina Haddad"), _row("Omar Saleh", city="")])

    result = CliRunner().invoke(
        cli,
        ["templates", "batch", "CV", str(records), "--out", str(tmp_path / "out")],
        env={"COLUMNS": "200"},
    )

    assert result.exit_code == 0, result.output
    assert "Wrote 1 of 2 documents" in result.output and "Row 3 skipped" in result.output


# --- the screen ---------------------------------------------------------------------------

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
