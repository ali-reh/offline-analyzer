"""`organize plan | apply | undo` from the command line (OA-22, step 5)."""

from __future__ import annotations

import hashlib
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import Document, FileType
from offline_analyzer.interfaces.cli.main import app

runner = CliRunner()


def snapshot(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture
def inbox(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, tmp_path: Path, fixtures_dir: Path
) -> Path:
    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: settings)
    folder = tmp_path / "inbox"
    folder.mkdir()
    documents = build_container(settings).documents
    for name, category in (("lease.txt", "Contract"), ("order.docx", "Invoice")):
        path = folder / name
        shutil.copy2(fixtures_dir / name, path)
        documents.upsert(
            Document(
                path=path,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                file_type=FileType.TEXT,
                size_bytes=path.stat().st_size,
                modified_at=datetime(2024, 5, 1, tzinfo=UTC),
                category=category,
            )
        )
    return folder


def test_plan_prints_the_plan_and_writes_nothing(inbox: Path, settings: Settings) -> None:
    before = snapshot(inbox)

    result = runner.invoke(app, ["organize", "plan"])

    assert result.exit_code == 0, result.output
    assert "Nothing has been written" in result.output
    assert "2 ready" in result.output
    assert snapshot(inbox) == before
    assert not any(settings.paths.organized.iterdir())


def test_apply_then_undo_leaves_the_folder_as_it_was(inbox: Path, tmp_path: Path) -> None:
    before = snapshot(inbox)
    target = tmp_path / "sorted"

    applied = runner.invoke(
        app, ["organize", "apply", "--to", str(target), "--strategy", "move", "--yes"]
    )
    assert applied.exit_code == 0, applied.output
    assert (target / "Contract" / "2024" / "lease.txt").exists()
    assert snapshot(inbox) == {}

    undone = runner.invoke(app, ["organize", "undo"])
    assert undone.exit_code == 0, undone.output
    assert "Restored 2 file(s)" in undone.output
    assert snapshot(inbox) == before


def test_apply_does_nothing_when_not_confirmed(inbox: Path, tmp_path: Path) -> None:
    target = tmp_path / "sorted"

    result = runner.invoke(app, ["organize", "apply", "--to", str(target)], input="n\n")

    assert result.exit_code == 0
    assert "Cancelled" in result.output
    assert not target.exists()


def test_unknown_strategy_is_refused(inbox: Path) -> None:
    result = runner.invoke(app, ["organize", "apply", "--strategy", "symlink", "--yes"])

    assert result.exit_code == 1
    assert "Unknown strategy" in result.output


def test_undo_with_nothing_to_undo(inbox: Path) -> None:
    result = runner.invoke(app, ["organize", "undo"])

    assert result.exit_code == 0
    assert "Nothing to undo" in result.output
