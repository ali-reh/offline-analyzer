"""Document preview (TF21): a version drawn page by page from the same PDF export
makes, with the placeholders still empty marked on the page."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import ConversionError, NotApprovedError
from offline_analyzer.core.models import FieldKind
from offline_analyzer.templates.pdf_converter import find_soffice
from offline_analyzer.templates.pdf_pages import PdfPageRenderer

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


class _TextPdf:
    """A converter that writes the DOCX's text into a two-page PDF, as LibreOffice
    would lay it out, without LibreOffice."""

    def __init__(self, reason: str | None = None) -> None:
        self.reason = reason
        self.calls = 0

    def unavailable(self) -> str | None:
        return self.reason

    def to_pdf(self, source: Path, target: Path) -> None:
        import pymupdf
        from docx import Document

        self.calls += 1
        lines = [p.text for p in Document(str(source)).paragraphs if p.text.strip()]
        pdf = pymupdf.open()
        half = len(lines) // 2
        for chunk in (lines[:half], lines[half:]):
            page = pdf.new_page()
            page.insert_text((72, 72), "\n".join(chunk), fontsize=11)
        pdf.save(target)


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def _generated(app: Container, leave_out: tuple[str, ...] = ()) -> str:
    project = app.projects.start("CV").project
    for item in app.projects.fields(project):
        if item.leave_blank or item.key in leave_out:
            continue
        value: object = (
            ["Python"]
            if item.kind is FieldKind.LIST
            else [{c: "x" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else f"{item.key} value"
        )
        app.projects.set_value(project.id, item.key, value)  # type: ignore[arg-type]
    if leave_out:  # an optional field left empty, so approval still goes through
        for key in leave_out:
            app.templates.edit_field("CV", key, required=False)
        project = app.projects.open(project.id)
    app.projects.approve(project.id)
    app.projects.generate(project.id)
    return project.id


def test_every_page_is_drawn_and_an_empty_placeholder_is_marked(app: Container) -> None:
    project_id = _generated(app, leave_out=("city",))
    converter = _TextPdf()
    app.projects._converter = converter

    preview = app.projects.preview(project_id)

    assert [p.number for p in preview.pages] == [1, 2]
    assert all(p.image.exists() and p.image.suffix == ".png" for p in preview.pages)
    assert preview.unfilled == ["city"]
    assert sum(p.marked for p in preview.pages) >= 1  # {{city}} is still on the page

    again = app.projects.preview(project_id)
    assert converter.calls == 1 and again.pdf == preview.pdf  # made once per version


def test_a_filled_version_has_nothing_marked(app: Container) -> None:
    project_id = _generated(app)
    app.projects._converter = _TextPdf()

    preview = app.projects.preview(project_id)

    assert preview.unfilled == [] and sum(p.marked for p in preview.pages) == 0


def test_with_no_converter_the_reason_is_given_and_nothing_written(app: Container) -> None:
    project_id = _generated(app)
    app.projects._converter = _TextPdf("LibreOffice is not installed.")

    with pytest.raises(ConversionError, match="No preview: LibreOffice is not installed"):
        app.projects.preview(project_id)
    assert not (app.settings.paths.data / "projects" / project_id / "preview").exists()


def test_nothing_to_preview_before_generating(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects._converter = _TextPdf()
    with pytest.raises(NotApprovedError, match="no generated document"):
        app.projects.preview(project.id)


@pytest.mark.skipif(find_soffice() is None, reason="LibreOffice is not installed here")
def test_the_preview_is_the_exported_pdf_page_for_page(app: Container, tmp_path: Path) -> None:
    import pymupdf

    project_id = _generated(app)

    preview = app.projects.preview(project_id)
    exported = app.projects.export(project_id, tmp_path, formats=["pdf"])[0]

    with pymupdf.open(exported.path) as pdf:
        assert len(preview.pages) == pdf.page_count
    assert isinstance(app.projects._renderer, PdfPageRenderer)
