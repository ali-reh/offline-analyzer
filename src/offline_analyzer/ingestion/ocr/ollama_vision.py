"""OCR through the local Ollama vision model.

The ticket for this work named Tesseract. This project reads images with the vision
model already running locally (`llm.ollama_vision_model`), so there is no second OCR
engine to install and no language packs to ship. Per-word confidence, which the UI
needs to underline poor readings, comes from the model's per-token log probabilities
rather than from a recogniser's own score.

The trade-off to know about: a vision model can produce fluent text that is not in the
image, where a classical recogniser produces obvious rubbish. Confidence is the guard,
so it must never be discarded.

Two things keep it from taking forever. The model's work grows with the pixels it is
given, so an image over `ocr.max_pixels` is scaled down first. And images are sent
`ocr.parallel` at a time (one, by default): Ollama serves one request at a time unless
told otherwise, so four sent at once only queue inside it -- nothing finishes sooner,
and a request's timeout runs out while it waits.
"""

from __future__ import annotations

import math
import re
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from io import BytesIO

from offline_analyzer.config.languages import SUPPORTED_LANGUAGES
from offline_analyzer.config.settings import LlmSection, OcrSection
from offline_analyzer.core.models import OcrResult, OcrWord

_WORD = re.compile(r"\S+")

#: One gate per Ollama server, shared by every engine that talks to it: the PDF,
#: image and slide extractors each hold one, and a run has several workers.
_GATES: dict[str, threading.Semaphore] = {}
_GATES_LOCK = threading.Lock()


@contextmanager
def _turn(server: str, parallel: int) -> Iterator[None]:
    """Wait for a free slot on `server`, then hold it while the image is read."""
    with _GATES_LOCK:
        gate = _GATES.setdefault(server, threading.Semaphore(max(1, parallel)))
    with gate:
        yield


def fit_to_pixels(image: bytes, max_pixels: int) -> bytes:
    """`image`, scaled down to at most `max_pixels` if it is larger; otherwise as is."""
    from PIL import Image

    with Image.open(BytesIO(image)) as opened:
        width, height = opened.size
        if width * height <= max_pixels:
            return image
        scale = math.sqrt(max_pixels / (width * height))
        smaller = opened.resize(
            (max(1, int(width * scale)), max(1, int(height * scale))),
            Image.Resampling.LANCZOS,
        )
        buffer = BytesIO()
        smaller.save(buffer, format="PNG")
        return buffer.getvalue()


class OllamaVisionOcr:
    def __init__(self, llm: LlmSection, ocr: OcrSection) -> None:
        self._llm = llm
        self._ocr = ocr

    @property
    def prompt(self) -> str:
        languages = " or ".join(self._ocr.languages or SUPPORTED_LANGUAGES)
        return (
            f"Transcribe only the visible text in this image. The text may be in "
            f"{languages}. Preserve reading order and line breaks. Do not describe, "
            f"interpret, translate or summarize the image, and do not add any text "
            f"that is not visible. If there is no visible text, reply exactly: "
            f"No text found."
        )

    def image_to_text(self, image: bytes) -> OcrResult:
        from offline_analyzer.llm.ollama import OllamaModel

        image = fit_to_pixels(image, self._ocr.max_pixels)
        with _turn(self._llm.ollama_url, self._ocr.parallel):
            text, scores = OllamaModel(self._llm).read_image(
                image,
                self.prompt,
                max_tokens=self._ocr.max_tokens,
                n_ctx=self._ocr.n_ctx,
                # Transcription is not a creative task: the same page must read the
                # same way.
                temperature=0.0,
            )
        words = words_with_confidence(text, scores)
        mean = sum(word.confidence for word in words) / len(words) if words else None
        return OcrResult(text=text, mean_confidence=mean, words=words)


def words_with_confidence(text: str, scores: Sequence[tuple[bytes, float]]) -> list[OcrWord]:
    """Fold per-token log probabilities into per-word confidences.

    A word takes the score of its *least* certain token: one garbled character is
    enough to make the whole word worth underlining, and averaging would hide it.
    """
    if not scores:
        return []

    spans: list[tuple[int, int, float]] = []
    offset = 0
    for raw, logprob in scores:
        spans.append((offset, offset + len(raw), math.exp(logprob)))
        offset += len(raw)
    fallback = sum(probability for _, _, probability in spans) / len(spans)

    words: list[OcrWord] = []
    for match in _WORD.finditer(text):
        start = len(text[: match.start()].encode("utf-8"))
        end = start + len(match.group().encode("utf-8"))
        covering = [
            probability
            for span_start, span_end, probability in spans
            if span_start < end and span_end > start
        ]
        words.append(
            OcrWord(text=match.group(), confidence=min(covering) if covering else fallback)
        )
    return words
