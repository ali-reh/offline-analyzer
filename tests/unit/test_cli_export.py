"""`export` from the command line (OA-23).

The ticket's "Prove it" is `offline-analyzer export --format csv`, which is
test_export_csv_is_the_ticket_s_prove_it below.
"""

from __future__ import annotations

import csv as csv_module
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Document,
    ExtractedPage,
    FileType,
    Summary,
)
from offline_analyzer.interfaces.cli.main import app

runner = CliRunner()

ARABIC_TEXT = "هذا عقد إيجار بين الطرفين."


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> Settings:
    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: settings)
    documents = build_container(settings).documents
    for name, category, text in (
        ("lease", "Contract", "The tenant shall pay monthly."),
        ("invoice", "Invoice", "Amount due on receipt."),
        ("عقد", "عقود", ARABIC_TEXT),
    ):
        document = Document(
            path=Path(f"/in/{name}.txt"),
            sha256=f"sha-{name}",
            file_type=FileType.TEXT,
            size_bytes=len(text.encode()),
            modified_at=datetime(2024, 5, 1, tzinfo=UTC),
            title=name,
            category=category,
        )
        documents.save_document(
            document,
            pages=[ExtractedPage(number=1, text=text)],
            summary=Summary(
                document_id=document.id,
                short=f"summary of {name}",
                detailed="longer",
                keywords=["lease"],
                model="qwen",
            ),
        )
    return settings


def written_in(target: Path) -> Path:
    """The folder one export made under `target`: each export gets its own."""
    [folder] = [p for p in target.iterdir() if p.name.startswith("export-")]
    return folder


def test_export_csv_is_the_ticket_s_prove_it(library: Settings) -> None:
    result = runner.invoke(app, ["export", "--format", "csv"])

    assert result.exit_code == 0, result.output
    path = written_in(library.paths.output) / "documents.csv"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")  # Excel needs the BOM
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv_module.reader(handle))
    assert rows[0][:3] == ["id", "path", "title"]
    assert {row[2] for row in rows[1:]} == {"lease", "invoice", "عقد"}


@pytest.mark.parametrize("fmt", ["txt", "jsonl", "csv", "sqlite"])
def test_each_format_writes_something(library: Settings, tmp_path: Path, fmt: str) -> None:
    target = tmp_path / fmt

    result = runner.invoke(app, ["export", "--format", fmt, "--out", str(target)])

    assert result.exit_code == 0, result.output
    written = list(written_in(target).iterdir())
    assert written and all(p.stat().st_size > 0 for p in written)


def test_preview_prints_the_file_and_writes_nothing(library: Settings, tmp_path: Path) -> None:
    target = tmp_path / "nothing"

    result = runner.invoke(app, ["export", "--format", "jsonl", "--out", str(target), "--preview"])

    assert result.exit_code == 0, result.output
    assert "Preview only" in result.output
    assert not target.exists()


def test_category_narrows_what_is_written(library: Settings, tmp_path: Path) -> None:
    target = tmp_path / "contracts"

    result = runner.invoke(
        app, ["export", "--format", "txt", "--out", str(target), "--category", "Contract"]
    )

    assert result.exit_code == 0, result.output
    assert [p.name for p in written_in(target).iterdir()] == ["lease.txt"]


def test_no_text_leaves_the_body_out(library: Settings, tmp_path: Path) -> None:
    target = tmp_path / "index"

    runner.invoke(app, ["export", "--format", "txt", "--out", str(target), "--no-text"])

    lease = (written_in(target) / "lease.txt").read_text(encoding="utf-8")
    assert "Title: lease" in lease
    assert "The tenant shall pay monthly." not in lease


def test_arabic_reaches_the_written_file(library: Settings, tmp_path: Path) -> None:
    target = tmp_path / "arabic"

    runner.invoke(app, ["export", "--format", "txt", "--out", str(target), "--category", "عقود"])

    [written] = list(written_in(target).iterdir())
    assert "الطرفين" in written.read_text(encoding="utf-8")


def test_no_format_falls_back_to_the_first_configured_one(
    library: Settings, tmp_path: Path
) -> None:
    target = tmp_path / "default"

    result = runner.invoke(app, ["export", "--out", str(target)])

    assert result.exit_code == 0, result.output
    # config/default.toml ships export.formats = ["txt", "jsonl"].
    assert library.export.formats[0] == "txt"
    assert sorted(p.name for p in written_in(target).iterdir()) == [
        "invoice.txt",
        "lease.txt",
        "عقد.txt",
    ]


def test_unknown_format_is_refused(library: Settings) -> None:
    result = runner.invoke(app, ["export", "--format", "pdf"])

    assert result.exit_code == 1
    assert "Unknown format" in result.output


def test_export_with_an_empty_library(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: settings)
    build_container(settings)

    result = runner.invoke(app, ["export", "--format", "csv"])

    assert result.exit_code == 0
    assert "Nothing to export" in result.output
