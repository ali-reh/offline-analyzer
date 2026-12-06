from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import ProtectedDocumentError
from offline_analyzer.ingestion.extractors.pdf import PdfExtractor
from offline_analyzer.interfaces.cli.main import app
from tests.fakes import FakeOcr

runner = CliRunner()


def test_scanned_page_falls_back_to_ocr(fixtures_dir: Path) -> None:
    """Page 1 has a text layer, page 2 is a scan: only page 2 should reach the engine."""
    fake = FakeOcr("Image-only PDF fixture", confidence=0.82)

    pages = PdfExtractor(ocr_engine=fake).extract(fixtures_dir / "sample.pdf").pages

    assert len(pages) == 2
    assert "Text PDF fixture" in pages[0].text
    assert pages[0].ocr_used is False
    assert pages[0].ocr_confidence is None

    assert pages[1].text == "Image-only PDF fixture"
    assert pages[1].ocr_used is True
    assert pages[1].ocr_confidence == 0.82
    assert len(fake.images) == 1, "the page with a text layer was sent to OCR too"


def test_per_word_confidence_survives_the_fallback(fixtures_dir: Path) -> None:
    fake = FakeOcr("Image-only PDF fixture", confidence=0.4)

    pages = PdfExtractor(ocr_engine=fake).extract(fixtures_dir / "sample.pdf").pages

    assert [word.text for word in pages[1].ocr_words] == ["Image-only", "PDF", "fixture"]
    assert all(word.confidence == 0.4 for word in pages[1].ocr_words)
    assert pages[0].ocr_words == []


def test_scanned_page_is_rendered_before_reading(fixtures_dir: Path) -> None:
    """A scan has to be rasterised: OCR gets an image, not the page object."""
    fake = FakeOcr("read from pixels")

    PdfExtractor(ocr_engine=fake).extract(fixtures_dir / "sample.pdf")

    assert fake.images[0].startswith(b"\x89PNG")


def test_without_an_engine_a_scanned_page_stays_empty(fixtures_dir: Path) -> None:
    """The behaviour this ticket exists to change; pinned so it cannot come back
    silently once an engine is wired in."""
    pages = PdfExtractor().extract(fixtures_dir / "sample.pdf").pages

    assert pages[1].text.strip() == ""
    assert pages[1].ocr_used is False


def test_threshold_decides_what_counts_as_scanned(fixtures_dir: Path) -> None:
    fake = FakeOcr("re-read by OCR")

    # Page 1 holds ~106 characters, so a higher bar makes it count as a scan too.
    pages = (
        PdfExtractor(ocr_engine=fake, min_chars_per_page=500)
        .extract(fixtures_dir / "sample.pdf")
        .pages
    )

    assert [page.ocr_used for page in pages] == [True, True]
    assert len(fake.images) == 2


def test_empty_ocr_result_keeps_the_text_layer(fixtures_dir: Path) -> None:
    """A blank reading must not wipe out the little text the page did have."""
    pages = (
        PdfExtractor(ocr_engine=FakeOcr(""), min_chars_per_page=500)
        .extract(fixtures_dir / "sample.pdf")
        .pages
    )

    assert "Text PDF fixture" in pages[0].text
    assert pages[0].ocr_used is False


def test_a_protected_pdf_is_refused_rather_than_read_as_blank(fixtures_dir: Path) -> None:
    """PyMuPDF opens an encrypted PDF happily and hands back empty pages, so without
    the check this reads as a document that simply has no text."""
    with pytest.raises(ProtectedDocumentError, match="password-protected"):
        PdfExtractor().extract(fixtures_dir / "protected.pdf")


def test_the_right_password_opens_it(fixtures_dir: Path) -> None:
    result = PdfExtractor(password="letmein").extract(fixtures_dir / "protected.pdf")

    assert "readable once unlocked" in result.full_text


def test_the_wrong_password_is_told_apart_from_a_missing_one(fixtures_dir: Path) -> None:
    with pytest.raises(ProtectedDocumentError, match="Wrong password"):
        PdfExtractor(password="not-it").extract(fixtures_dir / "protected.pdf")


def test_cli_reads_a_protected_pdf_when_given_the_password(
    monkeypatch, tmp_path: Path, fixtures_dir: Path
) -> None:
    """`ingest` took a --password but `ocr` did not, so the one command a user reaches
    for to check a single file had no way to open it.

    Settings are pinned because this test invokes the real CLI: left to read
    config/default.toml it would pass or fail on how the machine happens to be set up.
    Pinning a non-vision backend also proves the second half of it — this PDF carries
    its own text, so reading it must not require an OCR backend at all.
    """
    monkeypatch.setattr(
        "offline_analyzer.interfaces.cli.main.get_settings",
        lambda: Settings(llm={"backend": "llama_cpp"}, app={"data_dir": tmp_path / "data"}),
    )

    result = runner.invoke(
        app, ["ocr", str(fixtures_dir / "protected.pdf"), "--password", "letmein"]
    )

    assert result.exit_code == 0, result.output
    assert "readable once unlocked" in result.output


def test_a_scanned_pdf_without_a_vision_backend_explains_itself(
    monkeypatch, tmp_path: Path, fixtures_dir: Path
) -> None:
    """A scanned page does need OCR, so the requirement is real there. It just has to
    arrive as one line instead of a traceback."""
    monkeypatch.setattr(
        "offline_analyzer.interfaces.cli.main.get_settings",
        lambda: Settings(llm={"backend": "llama_cpp"}, app={"data_dir": tmp_path / "data"}),
    )

    result = runner.invoke(app, ["ocr", str(fixtures_dir / "sample.pdf")])

    assert result.exit_code == 1
    assert "llm.backend = 'ollama'" in result.output
    assert "Traceback" not in result.output


def test_cli_ocrs_a_scanned_pdf_page(monkeypatch, tmp_path: Path, fixtures_dir: Path) -> None:
    """The CLI must hand the extractor an OCR engine.

    It did not at first, so `ocr some_scan.pdf` answered "No text found in the image"
    on exactly the files the fallback was built for.
    """

    def read_image(self, payload: bytes, prompt: str, **kwargs: object):
        return "read from the scanned page", [(b"read from the scanned page", -0.01)]

    monkeypatch.setattr(
        "offline_analyzer.interfaces.cli.main.get_settings",
        lambda: Settings(llm={"backend": "ollama"}, app={"data_dir": tmp_path / "data"}),
    )
    monkeypatch.setattr("offline_analyzer.llm.ollama.OllamaModel.read_image", read_image)

    result = runner.invoke(app, ["ocr", str(fixtures_dir / "sample.pdf")])

    assert result.exit_code == 0, result.output
    assert "Text PDF fixture" in result.output, "the text layer page was lost"
    assert "read from the scanned page" in result.output, "the scanned page was not OCR'd"
