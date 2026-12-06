"""Suite: OUTPUT EXPORT -- every template and document drawn as Word, PDF, Markdown,
HTML and text, each showing what the state says (Task 28).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from offline_analyzer.builder import library, render
from offline_analyzer.builder.fill import filled
from offline_analyzer.builder.measure import LibreOfficePages, pdf_pages
from offline_analyzer.builder.state import DocState
from tests.builder_support import LINA_VALUES, built_cv, lina_cv

KEYS = library.names()
FORMATS = ("docx", "md", "html", "txt")


def _text(path: Path) -> str:
    if path.suffix == ".docx":
        document = Document(str(path))
        cells = [c.text for t in document.tables for r in t.rows for c in r.cells]
        return "\n".join([p.text for p in document.paragraphs] + cells)
    if path.suffix == ".pdf":
        import pymupdf

        opened = pymupdf.open
        with opened(str(path)) as pdf:  # type: ignore[no-untyped-call]
            return "\n".join(page.get_text() for page in pdf)
    return path.read_text(encoding="utf-8")


def _document(key: str) -> DocState:
    return filled(library.load(key), LINA_VALUES if key.startswith("cv") else {})


def _shown_titles(state: DocState) -> list[str]:
    return [s.title for s in render.drawn(state).sections if s.title and not s.hide_title]


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("key", KEYS)
def test_a_template_shows_its_title_and_sections(key: str, fmt: str, tmp_path: Path) -> None:
    state = library.load(key)
    text = _text(render.write(state, tmp_path / f"t.{fmt}"))
    folded = text.casefold()
    assert state.header.title.casefold() in folded
    for title in _shown_titles(state):
        assert title.casefold() in folded, title


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("key", KEYS)
def test_a_document_shows_no_placeholder(key: str, fmt: str, tmp_path: Path) -> None:
    text = _text(render.write(_document(key), tmp_path / f"d.{fmt}"))
    assert "{{" not in text and "}}" not in text


@pytest.mark.parametrize("fmt", FORMATS)
def test_the_cv_shows_every_fact(fmt: str, tmp_path: Path) -> None:
    text = _text(render.write(lina_cv(), tmp_path / f"cv.{fmt}"))
    for fact in (
        "Lina Haddad",
        "Data Analyst",
        "Cedar Retail",
        "2021 - Present",
        "Trained 5 new hires",
        "Power BI",
        "French",
    ):
        assert fact in text, fact


@pytest.mark.parametrize("key", KEYS)
def test_the_word_file_has_the_typography(key: str, tmp_path: Path) -> None:
    state = library.load(key)
    document = Document(str(render.write(state, tmp_path / "t.docx")))
    normal = document.styles["Normal"]
    assert normal.font.name == state.typography.body_font
    assert normal.font.size.pt == state.typography.body_size
    assert document.styles["Title"].font.size.pt == state.typography.title_size
    section = document.sections[0]
    assert round(section.left_margin.cm, 2) == state.layout.margin_left
    assert (section.page_width > section.page_height) == (state.layout.orientation == "landscape")


@pytest.mark.parametrize("key", KEYS)
def test_the_web_page_has_the_typography(key: str, tmp_path: Path) -> None:
    state = library.load(key)
    page = render.write(state, tmp_path / "t.html").read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>")
    assert f"font-family: '{state.typography.body_font}'" in page
    assert f"font-size: {state.typography.body_size}pt" in page
    assert f"margin: {state.layout.margin_top}cm" in page


@pytest.mark.parametrize("key", KEYS)
def test_markdown_has_one_heading_per_section(key: str, tmp_path: Path) -> None:
    state = library.load(key)
    text = render.write(state, tmp_path / "t.md").read_text(encoding="utf-8")
    assert text.startswith(f"# {state.header.title}")
    for title in _shown_titles(state):
        assert f"## {title}" in text


@pytest.mark.parametrize("key", KEYS)
def test_plain_text_has_no_markup(key: str, tmp_path: Path) -> None:
    text = render.write(_document(key), tmp_path / "t.txt").read_text(encoding="utf-8")
    assert "**" not in text and "<" not in text and "#" not in text.split("\n")[0]


_LIBREOFFICE = LibreOfficePages()
needs_libreoffice = pytest.mark.skipif(
    not _LIBREOFFICE.available, reason="LibreOffice is not installed"
)


class _Converter:
    def to_pdf(self, source: Path, target: Path) -> None:
        from offline_analyzer.templates.pdf_converter import LibreOfficeConverter

        LibreOfficeConverter().to_pdf(source, target)


@needs_libreoffice
@pytest.mark.parametrize("key", KEYS)
def test_a_pdf_of_every_template(key: str, tmp_path: Path) -> None:
    state = _document(key)
    path = render.write(state, tmp_path / "d.pdf", converter=_Converter())
    assert pdf_pages(path) >= 1
    if state.header.title and "{{" not in state.header.title:
        assert state.header.title.split()[0] in _text(path)


def test_a_pdf_without_libreoffice_says_so(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="LibreOffice"):
        render.write(lina_cv(), tmp_path / "cv.pdf", converter=None)
    assert not (tmp_path / "cv.pdf").exists()


@pytest.mark.parametrize("fmt", [*FORMATS])
def test_export_a_copy_in_any_format(fmt: str, tmp_path: Path) -> None:
    made, path = built_cv(tmp_path / "chat")
    copy = made.export(path, fmt, tmp_path / "Downloads")
    assert copy.suffix == f".{fmt}" and "Lina Haddad" in _text(copy)
    assert path.suffix == ".docx" and path.is_file()


@pytest.mark.parametrize("fmt", ["xlsx", "pptx", "exe"])
def test_formats_it_cannot_write(fmt: str, tmp_path: Path) -> None:
    made, path = built_cv(tmp_path)
    with pytest.raises(ValueError, match="Word, PDF, Markdown"):
        made.export(path, fmt, tmp_path / "out")


def test_arabic_is_right_to_left(tmp_path: Path) -> None:
    state = filled(library.load("cv"), {"full_name": "لينا حداد", "skills": ["بايثون"]})
    state.language = "ar"
    document = Document(str(render.write(state, tmp_path / "ar.docx")))
    title = document.paragraphs[0]
    assert (
        title._p.pPr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}bidi")
        is not None
    )
    page = render.write(state, tmp_path / "ar.html").read_text(encoding="utf-8")
    assert 'dir="rtl"' in page


def test_two_columns_in_word_are_a_side_and_a_main_column(tmp_path: Path) -> None:
    state = filled(library.load("cv_two_column"), LINA_VALUES)
    document = Document(str(render.write(state, tmp_path / "two.docx")))
    table = document.tables[0]
    side, main = table.cell(0, 0).text, table.cell(0, 2).text
    assert "Skills".casefold() in side.casefold() and "Experience".casefold() in main.casefold()


def test_a_failed_drawing_leaves_no_half_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = render.write(lina_cv(), tmp_path / "cv.docx")
    before = path.read_bytes()

    def broken(state: DocState, target: Path) -> Path:
        raise RuntimeError("drawing failed")

    monkeypatch.setattr(render, "write_docx", broken)
    with pytest.raises(RuntimeError):
        render.write(lina_cv(), path)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["cv.docx"]
