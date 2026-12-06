"""PDF extractor using PyMuPDF's text layer, falling back to OCR on scanned pages."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf

from offline_analyzer.core.errors import ProtectedDocumentError
from offline_analyzer.core.models import ExtractedPage, ExtractionResult, FileType
from offline_analyzer.core.ports import OcrEngine
from offline_analyzer.ingestion.extractors.pdf_arabic import (
    digits_reversed,
    digits_turned,
    has_arabic,
    page_text,
)


class PdfExtractor:
    file_types = frozenset({FileType.PDF})

    def __init__(
        self,
        *,
        ocr_engine: OcrEngine | None = None,
        min_chars_per_page: int = 30,
        dpi: int = 300,
        password: str | None = None,
    ) -> None:
        """Without an `ocr_engine` a scanned page comes back empty, which is the
        behaviour to avoid; pass one unless ingestion.ocr_scanned_pdf_pages is off."""
        self._ocr_engine = ocr_engine
        self._min_chars_per_page = min_chars_per_page
        self._dpi = dpi
        self._password = password

    def extract(self, path: Path) -> ExtractionResult:
        open_document: Any = pymupdf.open
        with open_document(str(path)) as document:
            self._unlock(document, path)
            pages = [self._page(page, index + 1) for index, page in enumerate(document)]
        # Arabic-Indic digits read backwards (٢٠٢٦ as ٦٢٠٢) are a property of how the
        # PDF was written, so they are judged and turned for the whole document.
        read = [page.text for page in pages if not page.ocr_used]
        if digits_reversed(read):
            pages = [
                page
                if page.ocr_used
                else page.model_copy(update={"text": digits_turned(page.text)})
                for page in pages
            ]
        return ExtractionResult(pages=pages)

    def _unlock(self, document: Any, path: Path) -> None:
        """An encrypted PDF opens fine and then hands back blank pages, so this has to
        be checked rather than waited for: without it the file is imported as an empty
        document and nothing ever says why."""
        if not document.needs_pass:
            return
        if self._password is None:
            raise ProtectedDocumentError(f"{path.name} is password-protected")
        if not document.authenticate(self._password):
            raise ProtectedDocumentError(f"Wrong password for {path.name}")

    def _page(self, page: Any, number: int) -> ExtractedPage:
        text = str(page.get_text())
        if has_arabic(text):
            # Rebuilt from the glyphs: PyMuPDF's plain text of Arabic loses spaces and
            # swaps ligatures in many PDFs (pdf_arabic).
            text = page_text(page)
        if self._ocr_engine is None or len(text.strip()) >= self._min_chars_per_page:
            return ExtractedPage(number=number, text=text)

        # Too little text to be a real text layer: this page is a scan, so read the
        # pixels. 300 dpi is the usual floor for recognising body text.
        image = page.get_pixmap(dpi=self._dpi).tobytes("png")
        result = self._ocr_engine.image_to_text(image)
        if not result.text.strip():
            # OCR found nothing either; keep whatever the text layer had rather than
            # replacing it with an empty string.
            return ExtractedPage(number=number, text=text)
        return ExtractedPage(
            number=number,
            text=result.text,
            ocr_used=True,
            ocr_confidence=result.mean_confidence,
            ocr_words=result.words,
        )
