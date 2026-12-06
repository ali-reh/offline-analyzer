"""Plain text / Markdown extractor."""

from __future__ import annotations

from pathlib import Path

from offline_analyzer.core.models import ExtractedPage, ExtractionResult, FileType


class PlainTextExtractor:
    file_types = frozenset({FileType.TEXT})

    def extract(self, path: Path) -> ExtractionResult:
        text = path.read_text(encoding="utf-8", errors="replace")
        return ExtractionResult(pages=[ExtractedPage(number=1, text=text)])
