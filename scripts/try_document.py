"""Run real documents through the pieces that exist today and read them back out.

    python scripts/try_document.py tests/fixtures/documents/order.docx
    python scripts/try_document.py "C:/path/to/a/folder"

There is no ingest service yet (Phase 2 #8), so this wires the parts by hand:
scan -> extract -> clean -> chunk -> save in one transaction -> read back from SQLite.

Tokens are counted by whitespace, not by the real model, so the chunk sizes here are
indicative. Summaries are skipped: the summarizer is Phase 2 #12.
"""

from __future__ import annotations

import argparse
import io
import sys
from datetime import UTC, datetime
from pathlib import Path

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import get_settings
from offline_analyzer.core.models import Document, DocumentStatus, ExtractedPage, FileType
from offline_analyzer.core.ports import OcrEngine, TextExtractor
from offline_analyzer.ingestion.scanner import detect_file_type, scan, sha256_of
from offline_analyzer.processing.chunking import chunk_pages
from offline_analyzer.processing.cleaning import clean_text
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository


def count_tokens(text: str) -> int:
    return len(text.split())


def extractor_for(file_type: FileType) -> TextExtractor:
    """Imported lazily so a missing optional extra only breaks its own file type."""
    if file_type is FileType.DOCX:
        from offline_analyzer.ingestion.extractors.docx import DocxExtractor

        return DocxExtractor()
    if file_type is FileType.PDF:
        from offline_analyzer.ingestion.extractors.pdf import PdfExtractor

        settings = get_settings()
        return PdfExtractor(
            ocr_engine=_vision_ocr() if settings.ingestion.ocr_scanned_pdf_pages else None,
            min_chars_per_page=settings.ingestion.min_chars_per_page,
        )
    if file_type is FileType.PPTX:
        from offline_analyzer.ingestion.extractors.pptx import PptxExtractor

        return PptxExtractor()
    if file_type is FileType.TEXT:
        from offline_analyzer.ingestion.extractors.text import PlainTextExtractor

        return PlainTextExtractor()
    if file_type is FileType.IMAGE:
        from offline_analyzer.ingestion.extractors.image import ImageExtractor

        settings = get_settings()
        return ImageExtractor(
            ocr_engine=_vision_ocr(),
            upscale_below_px=settings.ocr.upscale_below_px,
        )
    raise SystemExit(f"No extractor wired up for {file_type.value} files yet.")


def _vision_ocr() -> OcrEngine:
    from offline_analyzer.ingestion.ocr.ollama_vision import OllamaVisionOcr

    settings = get_settings()
    return OllamaVisionOcr(settings.llm, settings.ocr)


def document_for(path: Path) -> Document:
    stat = path.stat()
    return Document(
        path=path.resolve(),
        sha256=sha256_of(path),
        file_type=detect_file_type(path),
        size_bytes=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
        title=path.stem,
    )


def main() -> None:
    # A Windows console is cp1252 by default, which cannot encode Arabic.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, help="A document, or a folder of documents.")
    parser.add_argument("--show-text", action="store_true", help="Print each chunk in full.")
    args = parser.parse_args()

    settings = get_settings()
    container = build_container(settings)
    repository = SqliteDocumentRepository(container.database)
    print(f"database: {settings.paths.db_file}\n")

    if args.target.is_dir():
        documents = list(
            scan(
                args.target,
                include_extensions=set(settings.ingestion.include_extensions),
                max_size_bytes=settings.ingestion.max_file_size_mb * 1024 * 1024,
            )
        )
    elif args.target.is_file():
        documents = [document_for(args.target)]
    else:
        raise SystemExit(f"Not found: {args.target}")

    if not documents:
        raise SystemExit("Nothing to do: no matching files.")

    for document in documents:
        existing = repository.get_by_hash(document.sha256)
        if existing is not None:
            print(f"= {document.path.name}: already imported as {existing.id}, skipping")
            continue

        extraction = extractor_for(document.file_type).extract(document.path)
        pages = [
            ExtractedPage(
                number=page.number,
                text=clean_text(page.text),
                ocr_used=page.ocr_used,
                ocr_confidence=page.ocr_confidence,
                # Cleaned the same way as the page, or the words stop lining up with
                # the text they describe and the UI underlines the wrong ones.
                ocr_words=[
                    word.model_copy(update={"text": clean_text(word.text)})
                    for word in page.ocr_words
                    if clean_text(word.text)
                ],
            )
            for page in extraction.pages
        ]
        chunks = chunk_pages(
            pages,
            document_id=document.id,
            count_tokens=count_tokens,
            chunk_size_tokens=settings.processing.chunk_size_tokens,
            chunk_overlap_tokens=settings.processing.chunk_overlap_tokens,
        )
        repository.save_document(
            document.model_copy(update={"status": DocumentStatus.CHUNKED}),
            pages=pages,
            chunks=chunks,
        )
        print(f"+ {document.path.name}: {len(pages)} page(s), {len(chunks)} chunk(s)")

        stored = repository.get(document.id)
        assert stored is not None
        print(f"    id        {stored.id}")
        print(f"    sha256    {stored.sha256[:16]}...")
        print(f"    type      {stored.file_type.value}   status {stored.status.value}")
        print(f"    modified  {stored.modified_at.isoformat()}")
        for page in repository.get_pages(document.id):
            if not page.ocr_used:
                continue
            unsure = [w for w in page.ocr_words if w.confidence < settings.ocr.min_confidence]
            mean = f"{page.ocr_confidence:.3f}" if page.ocr_confidence is not None else "n/a"
            print(f"    OCR page {page.number}: mean confidence {mean}, {len(unsure)} unsure")
            for word in unsure:
                print(f"      would be underlined: {word.text!r} ({word.confidence:.3f})")

        for chunk in repository.get_chunks(document.id):
            preview = " ".join(chunk.text.split())[:70]
            print(
                f"    chunk {chunk.index}  pages {chunk.page_start}-{chunk.page_end}  "
                f"{chunk.token_count:>4} tokens  {preview}..."
            )
            if args.show_text:
                print(f"\n{chunk.text}\n")

    total = container.db.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    indexed = container.db.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
    print(f"\nin the database: {total} document(s), {indexed} chunk(s) in the search index")


if __name__ == "__main__":
    main()
