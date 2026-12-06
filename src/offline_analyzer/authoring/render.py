"""A spec to a file: PowerPoint, Word, or a PDF made from either through LibreOffice.

`render` is the one entry point: it repairs what can be repaired, draws the deck or
the document, and for a PDF converts what it drew. `page_images` turns any of them
into pictures of their pages, for checking by eye and for comparing two documents.
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from offline_analyzer.authoring.deck import DeckReport, render_deck
from offline_analyzer.authoring.report import DocReport, render_report
from offline_analyzer.authoring.spec import DocumentSpec, problems, repaired


@dataclass
class Rendered:
    path: Path
    #: What the spec still had wrong after repair, and text that did not fit its box.
    warnings: list[str] = field(default_factory=list)
    slides: int = 0
    charts: int = 0
    tables: int = 0
    layouts: list[str] = field(default_factory=list)


def render(spec: DocumentSpec, out: Path, *, converter: object | None = None) -> Rendered:
    """Draw `spec` at `out` (its suffix follows the spec's format)."""
    fixed = repaired(spec)
    warnings = problems(fixed)
    target = out.with_suffix(f".{fixed.format}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if fixed.format != "pdf":
        result = _draw(fixed, target)
        return _rendered(target, result, warnings)
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / f"{target.stem}.{'pptx' if fixed.is_deck else 'docx'}"
        result = _draw(fixed, source)
        _to_pdf(source, target, converter)
    return _rendered(target, result, warnings)


def _draw(spec: DocumentSpec, out: Path) -> DeckReport | DocReport:
    return render_deck(spec, out) if spec.is_deck else render_report(spec, out)


def _rendered(path: Path, result: DeckReport | DocReport, warnings: list[str]) -> Rendered:
    if isinstance(result, DeckReport):
        return Rendered(
            path,
            warnings + [f"text does not fit: {w}" for w in result.overflows],
            result.slides,
            result.charts,
            result.tables,
            result.layouts,
        )
    return Rendered(path, warnings, 0, result.charts, result.tables, result.kinds)


def _to_pdf(source: Path, target: Path, converter: object | None) -> None:
    if converter is None:
        from offline_analyzer.templates.pdf_converter import LibreOfficeConverter

        converter = LibreOfficeConverter()
    converter.to_pdf(source, target)  # type: ignore[attr-defined]


def to_pdf(path: Path, out_dir: Path, *, converter: object | None = None) -> Path:
    """A PDF of a .pptx or .docx (a PDF is copied as it is)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{path.stem}.pdf"
    if path.suffix.lower() == ".pdf":
        if path.resolve() != target.resolve():
            shutil.copyfile(path, target)
        return target
    _to_pdf(path, target, converter)
    return target


def page_images(pdf: Path, out_dir: Path, *, dpi: int = 60, limit: int = 40) -> list[Path]:
    """Each page of `pdf` as a PNG in `out_dir`."""
    import pymupdf

    out_dir.mkdir(parents=True, exist_ok=True)
    pictures = []
    with pymupdf.open(str(pdf)) as document:  # type: ignore[no-untyped-call]
        for n, page in enumerate(document):
            if n >= limit:
                break
            picture = out_dir / f"{pdf.stem}-{n + 1:02d}.png"
            page.get_pixmap(dpi=dpi).save(str(picture))
            pictures.append(picture)
    return pictures
