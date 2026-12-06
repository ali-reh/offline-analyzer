"""PDF form templates (TF33): TF2's PDF form fills with every field set and the
original is unchanged; a flat PDF stays a reference."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import UnsupportedFileTypeError
from offline_analyzer.core.models import FieldKind, MarkerStyle
from offline_analyzer.templates.pdf_form import PdfFormFiller, PdfFormReader

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
FORM = TEMPLATES / "registration_form.pdf"
FLAT = TEMPLATES / "flat_application.pdf"
VALUES = {
    "full_name": "Lina Farah",
    "email": "lina.farah@example.com",
    "date_of_birth": "5 May 1999",
    "phone": "01 234 567",
    "course": "Data Analysis with Python",
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _widgets(path: Path) -> dict[str, Any]:
    import pymupdf

    with pymupdf.open(path) as document:  # type: ignore[no-untyped-call]
        return {w.field_name: w.field_value for page in document for w in page.widgets()}


def test_the_form_fields_are_found() -> None:
    fields = PdfFormReader().read(FORM)

    assert [f.key for f in fields] == list(VALUES)
    assert all(loc.style is MarkerStyle.FORM_WIDGET for f in fields for loc in f.locations)
    assert next(f for f in fields if f.key == "date_of_birth").kind is FieldKind.DATE
    assert PdfFormReader().read(FLAT) == []  # a flat PDF has none


def test_every_field_is_filled_and_the_original_is_unchanged(tmp_path: Path) -> None:
    before = _sha(FORM)
    fields = PdfFormReader().read(FORM)

    report = PdfFormFiller().fill(FORM, fields, VALUES, tmp_path / "filled.pdf")

    assert sorted(report.written) == sorted(VALUES) and report.left_empty == []
    assert _widgets(tmp_path / "filled.pdf") == VALUES
    assert _sha(FORM) == before


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(FORM, name="Registration", category="Form")
    container.templates.add(FLAT, name="Application", category="Form")
    return container


def test_a_flat_pdf_stays_a_reference(app: Container) -> None:
    assert app.templates.find("Registration").fillable
    assert not app.templates.find("Application").fillable
    with pytest.raises(
        UnsupportedFileTypeError, match="only DOCX templates and PDF forms are filled"
    ):
        app.projects.start("Application")


def test_a_pdf_form_project_generates_exports_and_previews(app: Container, tmp_path: Path) -> None:
    project = app.projects.start("Registration").project
    for key, value in VALUES.items():
        app.projects.set_value(project.id, key, value)
    app.projects.approve(project.id)

    version = app.projects.generate(project.id)

    assert version.path.suffix == ".pdf" and version.issues == []
    assert _widgets(app.settings.paths.data / version.path) == VALUES
    exported = app.projects.export(project.id, tmp_path, formats=["pdf"])
    assert [e.path.name for e in exported] == ["Registration - Draft 1.pdf"]
    with pytest.raises(ValueError, match="exported as a PDF"):
        app.projects.export(project.id, tmp_path, formats=["docx"])
    preview = app.projects.preview(project.id)
    assert len(preview.pages) >= 1 and preview.unfilled == []
