from __future__ import annotations

from pathlib import Path

from PIL import Image as PilImage
from typer.testing import CliRunner

from offline_analyzer.config.settings import Settings
from offline_analyzer.ingestion.extractors.image import ImageExtractor
from offline_analyzer.interfaces.cli.main import app
from tests.fakes import FakeOcr

runner = CliRunner()


def test_image_extractor_uses_ocr_engine(fixtures_dir: Path) -> None:
    fake = FakeOcr("English text from image")
    result = ImageExtractor(ocr_engine=fake).extract(fixtures_dir / "english.png")

    assert result.full_text == "English text from image"
    assert fake.images


def write_image(path: Path) -> Path:
    """A real image, because the ocr command now normalises it with Pillow first."""
    PilImage.new("RGB", (16, 16), "white").save(path)
    return path


def fake_reader(text: str, logprob: float = -0.01):
    def read_image(self, payload: bytes, prompt: str, **kwargs: object):
        assert "Transcribe only" in prompt
        return text, [(text.encode("utf-8"), logprob)]

    return read_image


def test_ocr_command_outputs_extracted_image_text(monkeypatch, tmp_path: Path) -> None:
    image = write_image(tmp_path / "ocr.png")

    monkeypatch.setattr(
        "offline_analyzer.interfaces.cli.main.get_settings",
        lambda: Settings(llm={"backend": "ollama"}),
    )
    monkeypatch.setattr(
        "offline_analyzer.llm.ollama.OllamaModel.read_image", fake_reader("hello from vision")
    )

    result = runner.invoke(app, ["ocr", str(image)])

    assert result.exit_code == 0
    assert "hello from vision" in result.output


def test_ocr_command_warns_about_low_confidence_words(monkeypatch, tmp_path: Path) -> None:
    image = write_image(tmp_path / "blurry.png")

    monkeypatch.setattr(
        "offline_analyzer.interfaces.cli.main.get_settings",
        lambda: Settings(llm={"backend": "ollama"}),
    )
    # exp(-2.0) = 0.135, well under the 0.6 default.
    monkeypatch.setattr(
        "offline_analyzer.llm.ollama.OllamaModel.read_image", fake_reader("smudged", -2.0)
    )

    result = runner.invoke(app, ["ocr", str(image)])

    assert result.exit_code == 0
    assert "Low confidence" in result.output
    assert "smudged" in result.output


def test_ocr_command_reports_when_no_text_is_found(monkeypatch, tmp_path: Path) -> None:
    image = write_image(tmp_path / "empty.png")

    monkeypatch.setattr(
        "offline_analyzer.interfaces.cli.main.get_settings",
        lambda: Settings(llm={"backend": "ollama"}),
    )
    monkeypatch.setattr(
        "offline_analyzer.llm.ollama.OllamaModel.read_image", lambda *_a, **_k: ("", [])
    )

    result = runner.invoke(app, ["ocr", str(image)])

    assert result.exit_code == 0
    assert "No text found" in result.output
