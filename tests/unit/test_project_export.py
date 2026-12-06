"""Exporting a generated document (TF13): DOCX always, PDF when LibreOffice is here,
a reason instead of a traceback when it is not, and the project's own copy never
touched."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pymupdf
import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import ConversionError, NotApprovedError
from offline_analyzer.templates.pdf_converter import LibreOfficeConverter, find_soffice

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


class _FakeConverter:
    def __init__(self, reason: str | None = None) -> None:
        self.reason = reason
        self.converted: list[Path] = []

    def unavailable(self) -> str | None:
        return self.reason

    def to_pdf(self, source: Path, target: Path) -> None:
        self.converted.append(source)
        target.write_bytes(b"%PDF-1.7 fake")


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cover_letter.docx", name="Letter")
    return container


def _generated(app: Container, name: str = "My letter") -> str:
    project = app.projects.start("Letter", name=name).project
    for item in app.projects.fields(project):
        app.projects.set_value(project.id, item.key, f"{item.key} value")
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    return project.id


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_version_is_exported_as_docx_and_the_projects_copy_is_left_alone(
    app: Container, tmp_path: Path, settings: Settings
) -> None:
    project_id = _generated(app)
    inside = settings.paths.data / app.projects._projects.versions(project_id)[0].path
    before = _sha(inside)

    (export,) = app.projects.export(project_id, tmp_path / "out")

    assert export.path == tmp_path / "out" / "My letter - Draft 1.docx"
    assert _sha(export.path) == before
    assert inside.exists() and _sha(inside) == before  # never moved or changed
    assert (export.format, export.version_number) == ("docx", 1)
    assert [e.path for e in app.projects.exports(project_id)] == [export.path]


def test_exporting_again_never_overwrites_a_file_already_there(
    app: Container, tmp_path: Path
) -> None:
    project_id = _generated(app)

    first = app.projects.export(project_id, tmp_path)[0].path
    second = app.projects.export(project_id, tmp_path)[0].path

    assert (first.name, second.name) == ("My letter - Draft 1.docx", "My letter - Draft 1 (2).docx")


def test_pdf_without_a_converter_is_refused_with_the_reason_and_nothing_written(
    app: Container, tmp_path: Path
) -> None:
    project_id = _generated(app)
    app.projects._converter = _FakeConverter("LibreOffice was not found. Install it.")

    assert app.projects.pdf_unavailable() == "LibreOffice was not found. Install it."
    with pytest.raises(ConversionError, match="LibreOffice was not found"):
        app.projects.export(project_id, tmp_path / "out", formats=["docx", "pdf"])
    assert not (tmp_path / "out").exists()
    assert app.projects.exports(project_id) == []


def test_pdf_and_docx_together_when_a_converter_is_here(app: Container, tmp_path: Path) -> None:
    project_id = _generated(app)
    converter = _FakeConverter()
    app.projects._converter = converter

    exported = app.projects.export(project_id, tmp_path, formats=["docx", "pdf"])

    assert [e.path.name for e in exported] == [
        "My letter - Draft 1.docx",
        "My letter - Draft 1.pdf",
    ]
    assert converter.converted[0].name == "v1.docx"  # converted from the project's copy


def test_an_earlier_version_can_be_exported_by_number(app: Container, tmp_path: Path) -> None:
    project_id = _generated(app)
    app.projects.generate(project_id)

    (export,) = app.projects.export(project_id, tmp_path, version=1)

    assert export.version_number == 1 and export.path.name == "My letter - Draft 1.docx"
    with pytest.raises(ValueError, match="no version 9"):
        app.projects.export(project_id, tmp_path, version=9)


def test_nothing_to_export_before_anything_is_generated(app: Container, tmp_path: Path) -> None:
    project = app.projects.start("Letter").project

    with pytest.raises(NotApprovedError, match="generate it first"):
        app.projects.export(project.id, tmp_path)
    with pytest.raises(ValueError, match="docx or pdf"):
        app.projects.export(project.id, tmp_path, formats=["rtf"])


def test_a_project_name_any_file_system_accepts(app: Container, tmp_path: Path) -> None:
    project_id = _generated(app, name='CV: banks/finance "2026"?')

    (export,) = app.projects.export(project_id, tmp_path)

    assert export.path.name == "CV- banks-finance -2026-- - Draft 1.docx"
    assert export.path.exists()


@pytest.mark.skipif(find_soffice() is None, reason="LibreOffice is not installed here")
def test_a_real_pdf_through_libreoffice_holds_the_filled_values(
    app: Container, tmp_path: Path
) -> None:
    project_id = _generated(app)
    app.projects._converter = LibreOfficeConverter()

    exports = app.projects.export(project_id, tmp_path, formats=["pdf"])

    with pymupdf.open(exports[0].path) as pdf:
        text = "".join(page.get_text() for page in pdf)
    assert "recipient_name value" in text and "{{" not in text
