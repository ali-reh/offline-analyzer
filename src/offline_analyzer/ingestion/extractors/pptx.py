"""PPTX extractor (python-pptx): one ExtractedPage per slide.

A slide is assembled in a fixed order rather than in XML order: title, the other
text boxes, tables, charts (their series and values, chart_text.py), whatever OCR
reads out of the embedded pictures, then the speaker notes. XML order follows the
z-order a deck was edited into, which is not reading order, so fixing the order here
keeps chunks comparable between decks.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from statistics import fmean
from typing import Any

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from offline_analyzer.core.models import (
    ExtractedPage,
    ExtractionResult,
    FileType,
    OcrResult,
    OcrWord,
)
from offline_analyzer.core.ports import OcrEngine
from offline_analyzer.ingestion.extractors.chart_text import chart_lines


class PptxExtractor:
    file_types = frozenset({FileType.PPTX})

    def __init__(self, *, ocr_engine: OcrEngine | None = None) -> None:
        """Without an `ocr_engine` a slide that carries its content as a screenshot
        comes back holding only its title; pass one unless
        ingestion.ocr_slide_pictures is off."""
        self._ocr_engine = ocr_engine

    def extract(self, path: Path) -> ExtractionResult:
        presentation = Presentation(str(path))
        return ExtractionResult(
            pages=[
                self._slide(slide, number)
                for number, slide in enumerate(presentation.slides, start=1)
            ]
        )

    def _slide(self, slide: Any, number: int) -> ExtractedPage:
        title = slide.shapes.title
        # By id, not by identity: `shapes.title` wraps the element in a fresh proxy
        # on every access, so `is` never matches the shape the walk yields.
        title_id = title.shape_id if title is not None else None
        texts: list[str] = []
        tables: list[str] = []
        charts: list[str] = []
        pictures: list[bytes] = []

        for kind, item in self._walk(slide.shapes):
            if kind == "picture":
                pictures.append(item)
            elif kind == "table":
                tables.extend(self._table_text(item))
            elif kind == "chart":
                charts.extend(chart_lines(item._chartSpace))
            elif item.shape_id != title_id:
                # The title is held back so it can lead the page regardless of
                # where the shape sits in the slide's XML.
                texts.append(item.text_frame.text)

        readings = self._read(pictures)

        parts: list[str] = []
        if title is not None and title.has_text_frame:
            parts.append(title.text_frame.text)
        parts.extend(texts)
        parts.extend(tables)
        parts.extend(charts)
        parts.extend(reading.text for reading in readings)
        parts.append(self._notes_text(slide))

        confidences = [
            reading.mean_confidence for reading in readings if reading.mean_confidence is not None
        ]
        words: list[OcrWord] = [word for reading in readings for word in reading.words]

        return ExtractedPage(
            number=number,
            text="\n".join(part.strip() for part in parts if part.strip()),
            ocr_used=bool(readings),
            ocr_confidence=fmean(confidences) if confidences else None,
            ocr_words=words,
        )

    def _walk(self, shapes: Any) -> Iterator[tuple[str, Any]]:
        """Flatten the shape tree. Groups are walked into, because a diagram pasted
        as a group hides its labels one level down."""
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from self._walk(shape.shapes)
            elif shape.has_table:
                yield "table", shape.table
            elif getattr(shape, "has_chart", False):
                yield "chart", shape.chart
            elif (blob := self._picture_blob(shape)) is not None:
                yield "picture", blob
            elif shape.has_text_frame:
                yield "text", shape

    def _read(self, pictures: list[bytes]) -> list[OcrResult]:
        """Readings that came back blank are dropped: an empty string would add a
        stray newline to the slide and an ocr_used flag with nothing behind it."""
        if self._ocr_engine is None:
            return []
        readings = [self._ocr_engine.image_to_text(blob) for blob in pictures]
        return [reading for reading in readings if reading.text.strip()]

    @staticmethod
    def _picture_blob(shape: Any) -> bytes | None:
        """`.image` covers both a plain picture and one sitting in a placeholder.
        It raises for a picture that is linked rather than embedded: there are no
        bytes in the file to read, so that shape is simply skipped."""
        if not hasattr(shape, "image"):
            return None
        try:
            return bytes(shape.image.blob)
        except (ValueError, AttributeError):
            return None

    @staticmethod
    def _table_text(table: Any) -> list[str]:
        """One line per row, cells joined with ' | ' as the DOCX extractor does, so
        a table reads the same way whichever format it arrived in."""
        rows: list[str] = []
        for row in table.rows:
            # A merged cell repeats its text in every cell it spans; only the
            # origin is kept, or the row reads "CEO from 2024 | CEO from 2024".
            values = [cell.text for cell in row.cells if not cell.is_spanned]
            if any(value.strip() for value in values):
                rows.append(" | ".join(values))
        return rows

    @staticmethod
    def _notes_text(slide: Any) -> str:
        """`slide.notes_slide` creates the notes part on first access, so the
        has_notes_slide guard is what keeps reading a deck from rewriting it."""
        if not slide.has_notes_slide:
            return ""
        frame = slide.notes_slide.notes_text_frame
        return frame.text if frame is not None else ""
