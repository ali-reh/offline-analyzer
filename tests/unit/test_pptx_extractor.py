from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from typer.testing import CliRunner

from offline_analyzer.config.settings import Settings
from offline_analyzer.ingestion.extractors.pptx import PptxExtractor
from offline_analyzer.interfaces.cli.main import app
from tests.fakes import FakeOcr

runner = CliRunner()


def test_one_page_per_slide_with_notes(fixtures_dir: Path) -> None:
    """The shape of the result: two slides in, two pages out, notes on both."""
    pages = PptxExtractor().extract(fixtures_dir / "sample.pptx").pages

    assert [page.number for page in pages] == [1, 2]
    assert "Slide text" in pages[0].text
    assert "Speaker notes fixture" in pages[0].text
    assert "Second slide notes" in pages[1].text
    assert "Second slide notes" not in pages[0].text, "notes leaked across slides"


def test_title_leads_the_slide_and_notes_close_it(fixtures_dir: Path) -> None:
    """Title, then the body, then tables, then picture text, then notes. XML order
    follows z-order, so the extractor has to impose this rather than inherit it."""
    fake = FakeOcr("Picture on a slide")

    page = PptxExtractor(ocr_engine=fake).extract(fixtures_dir / "sample.pptx").pages[1]
    lines = page.text.splitlines()

    assert lines[0] == "Quarterly table"
    assert lines.index("Name | Role | Since") < lines.index("Picture on a slide")
    assert lines[-1] == "Second slide notes"


def test_table_rows_are_read_cell_by_cell(fixtures_dir: Path) -> None:
    page = PptxExtractor().extract(fixtures_dir / "sample.pptx").pages[1]
    lines = page.text.splitlines()

    assert "Name | Role | Since" in lines
    assert "Alice | CEO | 2024" in lines


def test_a_merged_cell_is_not_repeated(fixtures_dir: Path) -> None:
    """PowerPoint stores the text in every cell a merge spans; printing all of them
    would give 'Bob | CTO since 2023 | CTO since 2023'."""
    page = PptxExtractor().extract(fixtures_dir / "sample.pptx").pages[1]

    assert "Bob | CTO since 2023" in page.text.splitlines()


def test_slide_pictures_go_through_ocr(fixtures_dir: Path) -> None:
    fake = FakeOcr("Picture on a slide", confidence=0.77)

    pages = PptxExtractor(ocr_engine=fake).extract(fixtures_dir / "sample.pptx").pages

    assert "Picture on a slide" in pages[1].text
    assert pages[1].ocr_used is True
    assert pages[1].ocr_confidence == 0.77
    assert [word.text for word in pages[1].ocr_words] == ["Picture", "on", "a", "slide"]
    assert len(fake.images) == 1, "a slide without a picture was sent to OCR"


def test_the_picture_reaches_the_engine_as_image_bytes(fixtures_dir: Path) -> None:
    fake = FakeOcr("read from pixels")

    PptxExtractor(ocr_engine=fake).extract(fixtures_dir / "sample.pptx")

    assert fake.images[0].startswith(b"\x89PNG")


def test_a_slide_without_a_picture_is_not_flagged_as_ocr(fixtures_dir: Path) -> None:
    fake = FakeOcr("Picture on a slide")

    page = PptxExtractor(ocr_engine=fake).extract(fixtures_dir / "sample.pptx").pages[0]

    assert page.ocr_used is False
    assert page.ocr_confidence is None
    assert page.ocr_words == []


def test_without_an_engine_the_picture_is_skipped(fixtures_dir: Path) -> None:
    """Pinned so wiring an engine in cannot silently become the only path that works:
    the text shapes and tables must still come through on their own."""
    page = PptxExtractor().extract(fixtures_dir / "sample.pptx").pages[1]

    assert "Picture on a slide" not in page.text
    assert "Alice | CEO | 2024" in page.text
    assert page.ocr_used is False


def test_a_blank_reading_adds_nothing(fixtures_dir: Path) -> None:
    """An engine that finds no text must not leave a stray blank line behind, nor an
    ocr_used flag with no text under it."""
    page = PptxExtractor(ocr_engine=FakeOcr("")).extract(fixtures_dir / "sample.pptx").pages[1]

    assert page.ocr_used is False
    assert page.text.splitlines()[-1] == "Second slide notes"


def test_a_deck_with_no_notes_reads_cleanly(tmp_path: Path) -> None:
    """`slide.notes_slide` builds the notes part on first touch, so an unguarded read
    would both invent an empty line here and mutate the deck in memory."""
    deck = tmp_path / "no_notes.pptx"
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "Only a title"
    presentation.save(deck)

    page = PptxExtractor().extract(deck).pages[0]

    assert page.text == "Only a title"
    assert Presentation(str(deck)).slides[0].has_notes_slide is False


def test_cli_ocrs_a_picture_on_a_slide(monkeypatch, tmp_path: Path, fixtures_dir: Path) -> None:
    """The CLI has to hand the extractor an OCR engine, the way the PDF path does,
    or a deck whose content is pasted screenshots comes back as titles only."""

    def read_image(self, payload: bytes, prompt: str, **kwargs: object):
        return "read from the slide picture", [(b"read from the slide picture", -0.01)]

    monkeypatch.setattr(
        "offline_analyzer.interfaces.cli.main.get_settings",
        lambda: Settings(llm={"backend": "ollama"}, app={"data_dir": tmp_path / "data"}),
    )
    monkeypatch.setattr("offline_analyzer.llm.ollama.OllamaModel.read_image", read_image)

    result = runner.invoke(app, ["ocr", str(fixtures_dir / "sample.pptx")])

    assert result.exit_code == 0, result.output
    assert "Speaker notes fixture" in result.output, "the slide text was lost"
    assert "read from the slide picture" in result.output, "the picture was not OCR'd"
