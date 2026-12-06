"""What keeps OCR from taking forever: the image the vision model is given, and one
image at a time.

A vision model's work grows with the pixels it reads, and Ollama serves one request at
a time by default -- several sent at once only queue inside it, each running down its
own timeout while it waits.
"""

from __future__ import annotations

import threading
import time
from io import BytesIO

import pytest
from PIL import Image

from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import OcrResult
from offline_analyzer.ingestion.extractors.image import ImageExtractor
from offline_analyzer.ingestion.ocr import ollama_vision
from offline_analyzer.ingestion.ocr.ollama_vision import OllamaVisionOcr, fit_to_pixels


def _png(width: int, height: int) -> bytes:
    buffer = BytesIO()
    Image.new("L", (width, height), color=255).save(buffer, format="PNG")
    return buffer.getvalue()


def _size(image: bytes) -> tuple[int, int]:
    with Image.open(BytesIO(image)) as opened:
        return opened.size


class _Recorder:
    """An OCR engine that remembers the size of what it was asked to read."""

    def __init__(self) -> None:
        self.sizes: list[tuple[int, int]] = []

    def image_to_text(self, image: bytes) -> OcrResult:
        self.sizes.append(_size(image))
        return OcrResult(text="text", mean_confidence=0.9, words=[])


# --- enlarging small images --------------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "read_at"),
    [
        # A line of text, 900 wide: nearly big enough. Was doubled to 1800x600 --
        # four times the pixels -- because its short side is under the threshold.
        ((900, 300), (1024, 341)),
        # A tall photograph: long enough already, left as it is.
        ((721, 1390), (721, 1390)),
        # Genuinely small: enlarged, but never more than twice over.
        ((300, 200), (600, 400)),
    ],
)
def test_only_small_images_are_enlarged(
    tmp_path,
    size: tuple[int, int],
    read_at: tuple[int, int],  # type: ignore[no-untyped-def]
) -> None:
    path = tmp_path / "scan.png"
    path.write_bytes(_png(*size))
    ocr = _Recorder()
    ImageExtractor(ocr_engine=ocr, upscale_below_px=1024).extract(path)
    assert ocr.sizes == [read_at]


# --- the pixel budget ----------------------------------------------------------------------


def test_a_large_image_is_scaled_down_to_the_budget() -> None:
    # An A4 page rendered at 300 dpi.
    width, height = _size(fit_to_pixels(_png(2480, 3508), 2_000_000))
    assert width * height <= 2_000_000
    assert abs(width / height - 2480 / 3508) < 0.01  # the same shape


def test_an_image_within_the_budget_is_sent_as_it_is() -> None:
    image = _png(900, 300)
    assert fit_to_pixels(image, 2_000_000) is image


# --- one image at a time ---------------------------------------------------------------------


def test_images_are_read_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    from offline_analyzer.llm import ollama

    at_once, most = 0, 0
    lock = threading.Lock()

    def read_image(
        self: object, image: bytes, prompt: str, **options: object
    ) -> tuple[str, list[tuple[bytes, float]]]:
        nonlocal at_once, most
        with lock:
            at_once += 1
            most = max(most, at_once)
        time.sleep(0.05)
        with lock:
            at_once -= 1
        return "text", []

    monkeypatch.setattr(ollama.OllamaModel, "read_image", read_image)
    settings = Settings()
    # A server of its own: the gate is shared per server, across engines.
    llm = settings.llm.model_copy(update={"ollama_url": "http://gate-test:1"})
    engines = [OllamaVisionOcr(llm, settings.ocr) for _ in range(2)]
    image = _png(100, 100)
    workers = [
        threading.Thread(target=engines[n % 2].image_to_text, args=(image,)) for n in range(4)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()

    assert settings.ocr.parallel == 1
    assert most == 1
    assert "http://gate-test:1" in ollama_vision._GATES
