"""OCR through the local Ollama vision model.

Needs Ollama running with the configured vision model pulled:

    ollama pull qwen2.5vl:7b
    pytest -m integration tests/integration/test_ocr.py

Each image costs a real model call, so every fixture is read once for the module.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

import pytest

from offline_analyzer.config.settings import Settings, get_settings
from offline_analyzer.core.models import ExtractedPage
from offline_analyzer.ingestion.extractors.image import ImageExtractor
from offline_analyzer.ingestion.ocr.ollama_vision import OllamaVisionOcr, words_with_confidence

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parent.parent / "fixtures" / "documents"


def ollama_is_up(settings: Settings) -> bool:
    try:
        with urllib.request.urlopen(f"{settings.llm.ollama_url}/api/tags", timeout=3) as response:
            models = {model["name"] for model in json.loads(response.read())["models"]}
    except OSError:
        return False
    return settings.llm.ollama_vision_model in models


@pytest.fixture(scope="module")
def pages() -> dict[str, ExtractedPage]:
    settings = get_settings()
    if not ollama_is_up(settings):
        pytest.skip(f"Ollama with {settings.llm.ollama_vision_model} is not available")
    extractor = ImageExtractor(
        ocr_engine=OllamaVisionOcr(settings.llm, settings.ocr),
        upscale_below_px=settings.ocr.upscale_below_px,
    )
    return {
        name: extractor.extract(FIXTURES / name).pages[0]
        for name in ("english.png", "english_scan.jpg", "arabic.png", "arabic_scan.jpg")
    }


@pytest.mark.parametrize("name", ["english.png", "english_scan.jpg"])
def test_english_images_read_their_words(pages: dict[str, ExtractedPage], name: str) -> None:
    page = pages[name]

    assert page.ocr_used is True
    for word in ("INVOICE", "2024-118", "ACME", "Holding", "Ltd", "Total", "4500", "USD"):
        assert word in page.text


@pytest.mark.parametrize("name", ["arabic.png", "arabic_scan.jpg"])
def test_arabic_images_read_their_words(pages: dict[str, ExtractedPage], name: str) -> None:
    page = pages[name]

    assert page.ocr_used is True
    # The company name is deliberately left out: it is the one word the model is
    # unsure of, which is what test_confidence_separates_the_hard_word relies on.
    for word in ("عقد", "إيجار", "شركة", "القابضة", "دولار", "4500"):
        assert word in page.text


@pytest.mark.parametrize(
    "name", ["english.png", "english_scan.jpg", "arabic.png", "arabic_scan.jpg"]
)
def test_every_word_carries_a_confidence(pages: dict[str, ExtractedPage], name: str) -> None:
    page = pages[name]

    assert page.ocr_words, "per-word confidence was lost"
    assert [word.text for word in page.ocr_words] == page.text.split()
    assert all(0.0 < word.confidence <= 1.0 for word in page.ocr_words)
    assert page.ocr_confidence is not None
    assert 0.0 < page.ocr_confidence <= 1.0


def test_confidence_separates_the_hard_word(pages: dict[str, ExtractedPage]) -> None:
    """The score has to carry information, or underlining by it is theatre.

    Observed: the model reads the Arabic company name as أكامي or أكمي depending on
    the image, and scores it far below every other word on the page.
    """
    confidences = [word.confidence for word in pages["arabic.png"].ocr_words]

    assert max(confidences) - min(confidences) > 0.1


def test_english_is_read_more_confidently_than_arabic(
    pages: dict[str, ExtractedPage],
) -> None:
    english = pages["english.png"].ocr_confidence
    arabic = pages["arabic.png"].ocr_confidence
    assert english is not None and arabic is not None

    assert english > arabic


def test_words_with_confidence_takes_the_weakest_token() -> None:
    """A word is only as good as its worst piece, so the minimum wins, not the mean."""
    scores = [(b"Ahm", -0.01), (b"ad", -2.0), (b" Ltd", -0.02)]

    words = words_with_confidence("Ahmad Ltd", scores)

    assert [word.text for word in words] == ["Ahmad", "Ltd"]
    assert words[0].confidence == pytest.approx(0.1353, abs=1e-3)  # exp(-2.0)
    assert words[1].confidence == pytest.approx(0.9802, abs=1e-3)  # exp(-0.02)


def test_words_with_confidence_without_scores() -> None:
    assert words_with_confidence("no scores available", []) == []
