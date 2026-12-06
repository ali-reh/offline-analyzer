"""Drawing a PDF's pages as images, with PyMuPDF (TF21's preview).

The places still holding a placeholder are marked with a highlight before the page is
drawn, so an empty field shows on the page where it is, not only in a list.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import PreviewPage

#: Pixels per point: 1.5 draws an A4 page about 900 pixels wide, sharp enough to read.
ZOOM = 1.5
#: The highlight's colour: the design's warning yellow.
MARK = (1.0, 0.85, 0.2)


class PdfPageRenderer:
    """Implements the PageRenderer port with PyMuPDF."""

    def render(self, pdf: Path, folder: Path, highlight: Sequence[str]) -> list[PreviewPage]:
        import pymupdf

        # PyMuPDF is untyped; the extractors (pdf.py) hold it the same way.
        open_document: Any = pymupdf.open
        matrix: Any = pymupdf.Matrix
        folder.mkdir(parents=True, exist_ok=True)
        pages = []
        with open_document(pdf) as document:
            for index, page in enumerate(document):
                marked = 0
                for text in dict.fromkeys(t for t in highlight if t.strip()):
                    for area in page.search_for(text):
                        annotation = page.add_highlight_annot(area)
                        annotation.set_colors(stroke=MARK)
                        annotation.update()
                        marked += 1
                image = folder / f"page-{index + 1}.png"
                page.get_pixmap(matrix=matrix(ZOOM, ZOOM), annots=True).save(image)
                pages.append(PreviewPage(number=index + 1, image=image, marked=marked))
        return pages
