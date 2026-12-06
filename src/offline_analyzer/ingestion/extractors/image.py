"""Image extractor: normalises (grayscale, upscale small images) with Pillow, then OCR."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image as PilImage

from offline_analyzer.core.models import ExtractedPage, ExtractionResult, FileType
from offline_analyzer.core.ports import OcrEngine


class ImageExtractor:
    file_types = frozenset({FileType.IMAGE})

    def __init__(
        self, *, ocr_engine: OcrEngine | None = None, upscale_below_px: int = 1024
    ) -> None:
        self._ocr_engine = ocr_engine
        self._upscale_below_px = upscale_below_px

    def extract(self, path: Path) -> ExtractionResult:
        if self._ocr_engine is None:
            raise RuntimeError(
                "ImageExtractor needs an OcrEngine. Build it with "
                "OllamaVisionOcr(settings.llm, settings.ocr)."
            )

        with PilImage.open(path) as image:
            normalized = self._normalize(image)
            buffer = BytesIO()
            normalized.save(buffer, format="PNG")
            payload = buffer.getvalue()

        result = self._ocr_engine.image_to_text(payload)
        return ExtractionResult(
            pages=[
                ExtractedPage(
                    number=1,
                    text=result.text,
                    ocr_used=True,
                    ocr_confidence=result.mean_confidence,
                    ocr_words=result.words,
                )
            ]
        )

    def _normalize(self, image: PilImage.Image) -> PilImage.Image:
        """Grayscale, and a small image enlarged: its long side up to
        `upscale_below_px`, at most twice over.

        Only an image small overall: one that is merely narrow -- a line of text, a
        long receipt -- is not small, and doubling both sides of it quadruples what
        the vision model has to read for no gain.
        """
        grayscale = image.convert("L")
        width, height = grayscale.size
        longest = max(width, height)
        if 0 < longest < self._upscale_below_px:
            factor = min(2.0, self._upscale_below_px / longest)
            grayscale = grayscale.resize(
                (max(round(width * factor), 1), max(round(height * factor), 1)),
                PilImage.Resampling.LANCZOS,
            )
        return grayscale
