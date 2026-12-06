"""The first page of a file as a small picture, for the cards of the Artifacts gallery
(Ali, 2026-11-05: "the templates should be shown this way as claude" -- a picture of
each one over its name).

Drawn once and kept, under a name made of the file's place and its last change: the
next time the gallery opens, the picture is read, not drawn again. A PDF is drawn as it
is; Word, PowerPoint and Excel through LibreOffice. A file that cannot be drawn has no
picture, and the card shows its first words instead (`snippet`).
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import tempfile
from pathlib import Path

from offline_analyzer.authoring.render import page_images, to_pdf
from offline_analyzer.core.ports import DocumentConverter

logger = logging.getLogger(__name__)

#: Files drawn through a PDF (LibreOffice for all but a PDF).
DRAWN = frozenset({".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".odt", ".odp"})
#: How sharp a card's picture is: enough for a card, little to keep.
_DPI = 36
#: Characters of a file's words shown on a card with no picture.
_SNIPPET_CHARS = 260


def thumbnail(path: Path, cache: Path, converter: DocumentConverter | None) -> Path | None:
    """The first page of `path` as a PNG in `cache`; None when it cannot be drawn."""
    if not path.is_file() or path.suffix.lower() not in DRAWN:
        return None
    stamp = f"{path.resolve()}|{path.stat().st_mtime_ns}|{path.stat().st_size}"
    target = cache / f"{hashlib.sha1(stamp.encode('utf-8')).hexdigest()[:20]}.png"
    if target.is_file():
        return target
    usable = converter is not None and converter.unavailable() is None
    if path.suffix.lower() != ".pdf" and not usable:
        return None
    scratch = Path(tempfile.mkdtemp(prefix="oa-thumb-"))
    try:
        pdf = path if path.suffix.lower() == ".pdf" else to_pdf(path, scratch, converter=converter)
        pages = page_images(pdf, scratch / "pages", dpi=_DPI, limit=1)
        if not pages:
            return None
        cache.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pages[0], target)
        return target
    except Exception:  # a picture is a courtesy: the card shows words instead
        logger.info("Could not draw %s", path.name, exc_info=True)
        return None
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def snippet(path: Path) -> str:
    """The first words of a file, for a card with no picture."""
    suffix = path.suffix.lower()
    try:
        if suffix in (".md", ".txt", ".csv", ".html", ".htm"):
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        elif suffix == ".docx":
            from offline_analyzer.services.file_formats import docx_markdown

            text = docx_markdown(path)
        else:
            return ""
    except Exception:  # an unreadable file shows its name only
        logger.info("Could not read %s", path.name, exc_info=True)
        return ""
    lines = [line.strip().lstrip("#").strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines)[:_SNIPPET_CHARS]
