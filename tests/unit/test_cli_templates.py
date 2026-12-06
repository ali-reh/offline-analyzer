"""`templates ...` from the command line (TF6), on the real container and TF2's
templates."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.interfaces.cli.main import app

runner = CliRunner()
TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: settings)


def _run(*args: str) -> str:
    # Wide enough that a table never wraps a cell over two lines.
    result = runner.invoke(app, ["templates", *args], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return result.output


def _fails(*args: str) -> str:
    result = runner.invoke(app, ["templates", *args])
    assert result.exit_code == 1, result.output
    return result.output


def _hashes() -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in TEMPLATES.glob("*.docx")}


def test_every_operation_works_from_the_terminal_on_the_fixture_templates(
    settings: Settings,
) -> None:
    before = _hashes()

    assert "Added" in _run(
        "add", *(str(p) for p in sorted(TEMPLATES.glob("*.docx"))), "--category", "Test"
    )
    assert "Already in the library" in _run("add", str(TEMPLATES / "cv_modern.docx"))
    _run(
        "add",
        str(TEMPLATES / "registration_form.pdf"),
        "--name",
        "Course form",
        "--category",
        "Form",
    )
    listing = _run("list")
    assert "cv_modern" in listing and "Course form" in listing and "PDF" in listing
    assert "Course form" not in _run("list", "--category", "Test")

    assert "Renamed to Modern CV" in _run("rename", "cv_modern", "Modern CV")
    assert "Category set for Modern CV" in _run("category", "Modern CV", "CV")
    assert "Made Modern CV (copy)" in _run("duplicate", "Modern CV")
    assert "is at version 2" in _run("version", "Modern CV", str(TEMPLATES / "cv_classic.docx"))
    assert "Archived" in _run("archive", "Modern CV (copy)")
    assert "Modern CV (copy)" not in _run("list")
    assert "(archived)" in _run("list", "--archived")
    assert "Back in the list" in _run("unarchive", "Modern CV (copy)")

    templates = build_container(settings).templates
    modern = templates.find("Modern CV")
    assert [v.number for v in modern.versions] == [1, 2] and modern.category == "CV"
    assert len(templates.list_templates()) == 11  # nine DOCX, the PDF, the copy
    assert _hashes() == before  # every upload exactly as it was


def test_mistakes_are_one_line_and_exit_1() -> None:
    assert "No template called" in _fails("rename", "Nothing", "x")
    assert "has to be one of .docx, .pdf" in _fails("add", str(TEMPLATES / "manifest.yaml"))
    _run("add", str(TEMPLATES / "cv_modern.docx"))
    assert "not a DOCX" in _fails("version", "cv_modern", str(TEMPLATES / "registration_form.pdf"))
    assert "--name names one template" in _fails(
        "add", str(TEMPLATES / "cv_modern.docx"), str(TEMPLATES / "cv_classic.docx"), "--name", "x"
    )


def test_an_empty_library_says_how_to_start() -> None:
    assert "templates add" in _run("list")


def test_fields_shows_what_was_found_and_where() -> None:
    _run("add", str(TEMPLATES / "cv_classic.docx"), str(TEMPLATES / "service_contract.docx"))

    classic = _run("fields", "cv_classic")
    contract = _run("fields", "service_contract")

    assert "[Skill 1]" in classic and "[Phone Number]" in classic and "9 fields." in classic
    assert "left blank" in contract and "For the Provider" in contract
    assert "has no version 4" in _fails("fields", "cv_classic", "--version", "4")


def test_the_profile_is_shown_and_a_field_corrected_from_the_terminal() -> None:
    _run("add", str(TEMPLATES / "cv_modern.docx"), "--name", "CV")

    shown = _run("profile", "CV")
    assert "by rules" in shown and "Experience" in shown and "full_name" in shown

    _run("edit-field", "CV", "city", "--label", "Home town", "--optional", "--hint", "a town")
    shown = _run("profile", "CV")
    assert "edited by you" in shown and "Home town" in shown and "a town" in shown

    wrong = runner.invoke(app, ["templates", "edit-field", "CV", "nope", "--label", "x"])
    assert wrong.exit_code == 1 and "not a field" in wrong.output
