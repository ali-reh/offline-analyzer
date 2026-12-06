"""Formatting and export checks (TF22): each check has a file that fails it, a fully
filled template passes all of them, and what they find shows in the checklist."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import FieldKind, OutputIssue, TemplateField
from offline_analyzer.templates.docx_fields import DocxFieldReader
from offline_analyzer.templates.docx_filler import DocxFiller
from offline_analyzer.templates.output_checks import OutputChecker
from offline_analyzer.templates.pdf_converter import find_soffice

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
CV = TEMPLATES / "cv_modern.docx"
checker = OutputChecker()


def _values(fields: list[TemplateField], rows: int = 2) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for item in fields:
        if item.leave_blank:
            continue
        if item.kind is FieldKind.LIST:
            values[item.key] = ["Alpha item", "Beta item"]
        elif item.kind is FieldKind.TABLE_ROW:
            values[item.key] = [{c: f"Row{n} {c}" for c in item.columns} for n in range(rows)]
        else:
            values[item.key] = f"Value {item.key}"
    return values


def _filled(
    tmp_path: Path, template: Path = CV, rows: int = 2
) -> tuple[Path, list[TemplateField], dict[str, Any]]:
    fields = DocxFieldReader().read(template)
    values = _values(fields, rows)
    out = tmp_path / f"filled-{template.name}"
    DocxFiller().fill(template, fields, values, out)
    return out, fields, values


def _checks(issues: list[OutputIssue]) -> list[tuple[str, str]]:
    return [(i.check, i.key) for i in issues]


@pytest.mark.parametrize("template", sorted(TEMPLATES.glob("*.docx")), ids=lambda p: p.stem)
def test_a_fully_filled_template_passes_every_check(template: Path, tmp_path: Path) -> None:
    out, fields, values = _filled(tmp_path, template)
    assert checker.check_docx(template, out, fields, values) == []


def test_a_placeholder_left_is_found(tmp_path: Path) -> None:
    fields = DocxFieldReader().read(CV)
    values = _values(fields)
    # The template itself, as if nothing had been written.
    issues = checker.check_docx(CV, CV, fields, values)
    assert ("placeholder_left", "full_name") in _checks(issues)


def test_an_empty_required_field_is_found(tmp_path: Path) -> None:
    out, fields, values = _filled(tmp_path)
    values["city"] = ""
    assert _checks(checker.check_docx(CV, out, fields, values)) == [("required_empty", "city")]


def test_a_missing_table_row_is_found(tmp_path: Path) -> None:
    out, fields, _values_written = _filled(tmp_path, rows=1)
    told = _values(fields, rows=2)  # two jobs given, one in the file
    issues = checker.check_docx(CV, out, fields, told)
    assert ("rows_missing", "experience") in _checks(issues)


def test_a_font_the_template_does_not_use_is_found(tmp_path: Path) -> None:
    out, fields, values = _filled(tmp_path)
    changed = tmp_path / "changed.docx"
    with zipfile.ZipFile(out) as source, zipfile.ZipFile(changed, "w") as target:
        for entry in source.infolist():
            data = source.read(entry.filename)
            if entry.filename == "word/document.xml":
                data = data.replace(
                    b"<w:r>",
                    b'<w:r><w:rPr><w:rFonts w:ascii="Comic Sans MS" w:hAnsi="Comic Sans MS"/>'
                    b"</w:rPr>",
                    1,
                )
            target.writestr(entry, data)
    issues = checker.check_docx(CV, changed, fields, values)
    assert [i.check for i in issues] == ["fonts"] and "Comic Sans MS" in issues[0].message


def test_more_pages_than_the_template_is_found(tmp_path: Path) -> None:
    import pymupdf

    out, fields, values = _filled(tmp_path)

    def to_pdf(source: Path, target: Path) -> None:
        document = pymupdf.open()
        for _ in range(2 if source == out else 1):
            document.new_page()
        document.save(target)

    issues = checker.check_docx(CV, out, fields, values, to_pdf=to_pdf)
    assert [i.check for i in issues] == ["page_count"] and "2 pages" in issues[0].message


def _pdf(path: Path, text: str, pages: int = 1, embed: bool = True) -> Path:
    import pymupdf

    document = pymupdf.open()
    arial = Path("C:/Windows/Fonts/arial.ttf")
    for _ in range(pages):
        page = document.new_page()
        if embed and arial.exists():
            page.insert_font(fontname="arial", fontfile=str(arial))
            page.insert_text((72, 72), text, fontname="arial", fontsize=11)
        else:
            page.insert_text((72, 72), text, fontsize=11)
    document.subset_fonts()
    document.save(path)
    return path


@pytest.mark.skipif(not Path("C:/Windows/Fonts/arial.ttf").exists(), reason="needs a TTF")
def test_a_pdf_with_every_value_and_embedded_fonts_passes(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "ok.pdf", "Nadia Karam\nTripoli")
    values = {"name": "Nadia Karam", "city": "Tripoli"}
    assert checker.check_pdf(pdf, values, {}, expected_pages=1) == []


def test_a_pdf_missing_a_value_is_found(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "missing.pdf", "Nadia Karam")
    issues = checker.check_pdf(pdf, {"name": "Nadia Karam", "city": "Tripoli"}, {"city": "City"})
    assert ("pdf_value_missing", "city") in _checks(issues)


def test_a_pdf_with_a_font_not_embedded_is_found(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "base14.pdf", "Nadia Karam", embed=False)
    issues = checker.check_pdf(pdf, {"name": "Nadia Karam"}, {})
    assert [i.check for i in issues] == ["pdf_fonts"]


def test_a_pdf_with_other_pages_than_the_document_is_found(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "pages.pdf", "Nadia Karam", pages=3)
    issues = checker.check_pdf(pdf, {"name": "Nadia Karam"}, {}, expected_pages=1)
    assert "pdf_pages" in [i.check for i in issues]


# --- in the project ----------------------------------------------------------------------


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(CV, name="CV")
    return container


def _generate(app: Container) -> str:
    project = app.projects.start("CV").project
    for key, value in _values(app.projects.fields(project)).items():
        app.projects.set_value(project.id, key, value)
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    return project.id


def test_a_clean_generation_adds_nothing_to_the_checklist(app: Container) -> None:
    project_id = _generate(app)
    assert app.projects.versions(project_id)[-1].issues == []
    assert not [i for i in app.projects.checklist(project_id) if i.kind.startswith("output:")]


def test_what_the_checks_find_shows_in_the_checklist(app: Container) -> None:
    project_id = _generate(app)
    version = app.projects.versions(project_id)[-1]
    app.projects._projects.set_issues(
        version.id,
        [OutputIssue(key="city", check="placeholder_left", message='"{{city}}" is still there.')],
    )

    items = [i for i in app.projects.checklist(project_id) if i.kind.startswith("output:")]

    assert [(i.key, i.kind, i.blocking) for i in items] == [
        ("city", "output:placeholder_left", False)
    ]
    assert items[0].message.startswith("Draft 1:")


@pytest.mark.skipif(find_soffice() is None, reason="LibreOffice is not installed here")
def test_a_real_export_through_libreoffice_passes_its_checks(
    app: Container, tmp_path: Path
) -> None:
    app.projects._check_pages = True  # pages counted through LibreOffice too
    project_id = _generate(app)

    app.projects.export(project_id, tmp_path, formats=["pdf"])

    issues = app.projects.versions(project_id)[-1].issues
    assert issues == [], issues
    shutil.rmtree(tmp_path, ignore_errors=True)
