from __future__ import annotations

import io
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape

from offline_analyzer import __version__
from offline_analyzer.config.settings import Settings, get_settings
from offline_analyzer.core.models import (
    ExtractedPage,
    FileOutcome,
    IngestReport,
    IngestStatus,
    OcrResult,
)
from offline_analyzer.core.ports import OcrEngine
from offline_analyzer.interfaces.cli.commands import (
    chat,
    entities,
    organize,
    search,
    system,
    template_fill,
    templates,
)
from offline_analyzer.pipeline.events import EventKind, ProgressEvent

# A Windows console is cp1252 by default and cannot encode Arabic, so printing the
# text of an Arabic document would crash on exactly the documents this app is for.
# This has to happen before Console() is built, because rich binds the stream on init.
# stdin too: a question piped into `chat repl` arrives as UTF-8, and read as cp1252 an
# Arabic question turns into accented Latin that no document contains.
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if isinstance(_stream, io.TextIOWrapper):
        _stream.reconfigure(encoding="utf-8", errors="replace")

app = typer.Typer(
    name="offline-analyzer",
    help="Analyze, summarize, organize and search documents fully offline.",
    no_args_is_help=True,
)
app.add_typer(system.app, name="system")
app.add_typer(organize.app, name="organize")
app.add_typer(search.app, name="search")
app.add_typer(entities.app, name="entities")
app.add_typer(chat.app, name="chat")
app.add_typer(templates.app, name="templates")
# Imported for its commands: `templates fill` and `templates projects` register
# on the templates group itself.
_FILL = template_fill.fill

console = Console()


@app.command()
def version() -> None:
    """Show the application version."""
    console.print(f"offline-analyzer {__version__}")


@app.command()
def gui(
    demo: bool = typer.Option(
        False, "--demo", help="Run on demo data: no models, OCR or database."
    ),
    gallery: str | None = typer.Argument(
        None,
        metavar="[GALLERY]",
        help="With --demo, open a gallery instead of the app: tokens or components.",
        show_default=False,
    ),
) -> None:
    """Open the desktop app."""
    try:
        from offline_analyzer.interfaces.gui.app import APP_DEMO, DEMOS, run
    except ImportError:
        console.print(
            "The desktop app needs PySide6, which is not installed. "
            'Install it with: pip install -e ".[gui]"'
        )
        raise typer.Exit(1) from None

    galleries = [name for name in DEMOS if name != APP_DEMO]
    if gallery is not None and not demo:
        console.print(f"Galleries open with --demo: offline-analyzer gui --demo {escape(gallery)}")
        raise typer.Exit(1)
    if gallery is not None and gallery not in galleries:
        console.print(
            f"[red]Unknown gallery:[/red] {escape(gallery)}. Use one of: {', '.join(galleries)}."
        )
        raise typer.Exit(1)
    raise typer.Exit(run((gallery or APP_DEMO) if demo else None))


@app.command()
def ingest(
    source: str = typer.Argument(..., help="Folder to scan."),
    password: str = typer.Option("", help="Password for protected PDFs in this folder."),
    summarize: bool = typer.Option(True, help="Summarize and classify after extraction."),
    ner: bool = typer.Option(False, help="Run entity extraction (needs graph.enabled)."),
) -> None:
    """Scan a folder, extract text (OCR where needed), chunk, index and summarize."""
    from offline_analyzer.bootstrap import build_container

    folder = Path(source)
    if not folder.exists():
        console.print(f"[red]Not found:[/red] {folder}")
        raise typer.Exit(1)

    container = build_container()
    with _progress_bar() as report_progress:
        container.ingest.events.subscribe(report_progress)
        report = container.ingest.ingest(folder, password=password or None)

    _print_ingest_report(report, container.settings)
    # A file behind a password is unfinished business, not a crash: the command says
    # so in its exit code without treating the run as a failure.
    raise typer.Exit(1 if report.failed or report.needs_password else 0)


@app.command()
def summarize(
    path: str = typer.Argument(..., help="UTF-8 text or Markdown file."),
    password: str = typer.Option("", help="Password, if the PDF is protected."),
) -> None:
    """Summarize one UTF-8 text or Markdown file with the configured local model."""
    from pathlib import Path

    from offline_analyzer.ingestion.extractors.docx import DocxExtractor
    from offline_analyzer.ingestion.extractors.text import PlainTextExtractor

    source = Path(path)
    if not source.is_file():
        console.print(f"[red]File not found:[/red] {source}")
        raise typer.Exit(1)
    if source.suffix.lower() in {".txt", ".md"}:
        text = PlainTextExtractor().extract(source).full_text
    elif source.suffix.lower() == ".pdf":
        text = _read_pdf(source, password or None)
    elif source.suffix.lower() == ".docx":
        text = DocxExtractor().extract(source).full_text
    elif source.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}:
        text = _read_image_with_vision(source)
    elif source.suffix.lower() == ".pptx":
        text = _read_pptx(source)
    else:
        console.print(
            "[red]Supported formats:[/red] .txt, .md, .pdf, .docx, .pptx, .png, "
            ".jpg, .jpeg, .bmp, .tif, .tiff, .webp"
        )
        raise typer.Exit(1)
    if not text.strip():
        console.print("No text found. This file may be a scan that needs OCR.")
        raise typer.Exit(1)

    from offline_analyzer.llm.factory import build_language_model

    settings = get_settings()
    model = build_language_model(settings)
    prompt = f"Summarize the following document in a concise paragraph:\n\n{text}"
    prompt_tokens = model.count_tokens(prompt)
    if prompt_tokens + settings.llm.max_tokens > settings.llm.n_ctx:
        console.print(
            "[red]Document is too long to summarize within the configured model "
            "context window.[/red]"
        )
        raise typer.Exit(1)
    result = model.complete(
        prompt,
        system="You summarize documents accurately and do not invent facts.",
    )
    console.print(result)


@app.command()
def ocr(
    path: str = typer.Argument(..., help="Image or document to OCR."),
    password: str = typer.Option("", help="Password, if the PDF is protected."),
) -> None:
    """Read image text directly with an Ollama vision model or extract document text."""
    from pathlib import Path

    from offline_analyzer.ingestion.extractors.docx import DocxExtractor
    from offline_analyzer.ingestion.extractors.text import PlainTextExtractor

    source = Path(path)
    if not source.is_file():
        console.print(f"[red]File not found:[/red] {source}")
        raise typer.Exit(1)

    if source.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}:
        try:
            result = _read_image_with_vision(source)
        except RuntimeError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(1) from exc
        console.print(result or "No text found.")
        return

    suffix = source.suffix.lower()
    if suffix not in {".txt", ".md", ".pdf", ".docx", ".pptx"}:
        console.print(
            "[red]Supported formats:[/red] .txt, .md, .pdf, .docx, .pptx, .png, "
            ".jpg, .jpeg, .bmp, .tif, .tiff, .webp"
        )
        raise typer.Exit(1)

    # typer.Exit subclasses RuntimeError, so the unsupported-format exit above has to
    # stay outside this block or it would be caught and reported as an OCR failure.
    try:
        if suffix in {".txt", ".md"}:
            text = PlainTextExtractor().extract(source).full_text
        elif suffix == ".pdf":
            text = _read_pdf(source, password or None)
        elif suffix == ".docx":
            text = DocxExtractor().extract(source).full_text
        else:
            text = _read_pptx(source)
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    if not text.strip():
        console.print("No text found in the document.")
        raise typer.Exit(0)

    console.print(text)


def _vision_ocr() -> OcrEngine:
    from offline_analyzer.ingestion.ocr.ollama_vision import OllamaVisionOcr

    settings = get_settings()
    if settings.llm.backend != "ollama":
        raise RuntimeError("Direct image reading requires llm.backend = 'ollama'.")
    return OllamaVisionOcr(settings.llm, settings.ocr)


class _LazyVisionOcr:
    """Builds the vision engine on first use.

    A PDF or deck whose pages already carry a text layer needs no OCR at all, so
    building the engine up front turned an optional dependency into a required one:
    `ocr contract.pdf` refused to run on the default llama_cpp backend even though
    nothing on the page needed reading. Deferring it means the backend is only
    required by the pages that actually reach OCR.
    """

    def __init__(self) -> None:
        self._engine: OcrEngine | None = None

    def image_to_text(self, image: bytes) -> OcrResult:
        if self._engine is None:
            self._engine = _vision_ocr()
        return self._engine.image_to_text(image)


def _read_pdf(source: Path, password: str | None = None) -> str:
    """A scanned PDF has no text layer, so the extractor needs the OCR engine or the
    page comes back empty."""
    from offline_analyzer.ingestion.extractors.pdf import PdfExtractor

    settings = get_settings()
    engine = _LazyVisionOcr() if settings.ingestion.ocr_scanned_pdf_pages else None
    result = PdfExtractor(
        ocr_engine=engine,
        min_chars_per_page=settings.ingestion.min_chars_per_page,
        password=password,
    ).extract(source)
    for page in result.pages:
        _warn_about_low_confidence(page, settings, label=f"page {page.number}")
    return result.full_text


def _read_pptx(source: Path) -> str:
    """Slides often carry their content as a pasted screenshot, so the extractor needs
    the OCR engine for the same reason a scanned PDF page does."""
    from offline_analyzer.ingestion.extractors.pptx import PptxExtractor

    settings = get_settings()
    engine = _LazyVisionOcr() if settings.ingestion.ocr_slide_pictures else None
    result = PptxExtractor(ocr_engine=engine).extract(source)
    for page in result.pages:
        _warn_about_low_confidence(page, settings, label=f"slide {page.number}")
    return result.full_text


def _read_image_with_vision(source: Path) -> str:
    """Read an image through the same OCR engine the ingest path uses, so there is
    one transcription prompt in the codebase rather than two that drift apart."""
    from offline_analyzer.ingestion.extractors.image import ImageExtractor

    settings = get_settings()
    page = (
        ImageExtractor(
            ocr_engine=_vision_ocr(),
            upscale_below_px=settings.ocr.upscale_below_px,
        )
        .extract(source)
        .pages[0]
    )
    _warn_about_low_confidence(page, settings)
    return page.text.strip()


@contextmanager
def _progress_bar() -> Iterator[Callable[[ProgressEvent], None]]:
    """A bar fed by the runner's events, the same stream the UI's activity panel
    subscribes to. Events arrive from worker threads; rich locks its own updates."""
    from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn

    with Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("Scanning", total=None)

        def on_event(event: ProgressEvent) -> None:
            if event.kind is EventKind.RUN_STARTED:
                progress.update(task, total=event.total, description="Importing")
            elif event.kind is EventKind.STAGE_STARTED and event.path is not None:
                progress.update(task, description=f"{event.stage} {event.path.name}")
            else:
                progress.update(task, completed=event.done)

        yield on_event


_OUTCOME_STYLE = {
    IngestStatus.PROCESSED: "green",
    IngestStatus.SKIPPED: "dim",
    IngestStatus.NEEDS_PASSWORD: "yellow",
    IngestStatus.FAILED: "red",
    IngestStatus.CANCELLED: "dim",
    # Only seen while a run is going; a finished report never holds them.
    IngestStatus.QUEUED: "dim",
    IngestStatus.IMPORTING: "cyan",
}


def _print_ingest_report(report: IngestReport, settings: Settings) -> None:
    from rich.table import Table

    table = Table(title="Import", show_lines=False)
    for column in ("File", "Status", "Pages", "OCR", "Language", "Chunks", "Note"):
        table.add_column(column)

    for outcome in report.outcomes:
        table.add_row(
            outcome.path.name,
            f"[{_OUTCOME_STYLE[outcome.status]}]{outcome.status.value}[/]",
            str(outcome.pages) if outcome.pages else "",
            _ocr_cell(outcome, settings),
            outcome.language or "",
            str(outcome.chunks) if outcome.chunks else "",
            outcome.reason or "",
        )
    console.print(table)

    summary = (
        f"{len(report.processed)} imported, {len(report.skipped)} skipped, "
        f"{len(report.failed)} failed, {len(report.needs_password)} need a password"
    )
    console.print(summary + (" [yellow](cancelled)[/yellow]" if report.cancelled else ""))
    if report.needs_password:
        console.print(
            "[yellow]Re-run with[/yellow] --password "
            "[yellow]to import the protected files.[/yellow]"
        )


def _ocr_cell(outcome: FileOutcome, settings: Settings) -> str:
    """Pages read by OCR, flagged when the reading was poor. A confident OCR page and
    a barely-legible one look identical in a page count, and only one needs review."""
    if not outcome.ocr_pages:
        return ""
    if outcome.ocr_confidence is None:
        return str(outcome.ocr_pages)
    style = "yellow" if outcome.ocr_confidence < settings.ocr.min_confidence else "green"
    return f"{outcome.ocr_pages} [{style}]({outcome.ocr_confidence:.2f})[/]"


def _warn_about_low_confidence(page: ExtractedPage, settings: Settings, label: str = "") -> None:
    unsure = [word for word in page.ocr_words if word.confidence < settings.ocr.min_confidence]
    if not unsure:
        return
    listed = ", ".join(f"{word.text!r} ({word.confidence:.2f})" for word in unsure)
    where = f" on {label}" if label else ""
    console.print(f"[yellow]Low confidence{where}:[/yellow] {listed}")


@app.command()
def export(
    fmt: str = typer.Option(
        "", "--format", help="txt | jsonl | csv | sqlite. Defaults to the first of export.formats."
    ),
    out: str = typer.Option("", help="Output folder (default: data/output)."),
    category: str = typer.Option("", help="Only documents filed under this category."),
    ids: str = typer.Option("", help="Only these document ids, comma-separated."),
    text: bool = typer.Option(True, "--text/--no-text", help="Include the full text."),
    preview: bool = typer.Option(
        False, "--preview", help="Print exactly what would be written, without writing it."
    ),
    limit: int = typer.Option(20, help="Documents to show with --preview."),
) -> None:
    """Export processed documents and summaries."""
    from offline_analyzer.bootstrap import build_container
    from offline_analyzer.core.models import ExportFormat, ExportOptions, ExportScope

    container = build_container()
    # An empty export.formats is a config that says nothing rather than one that
    # forbids exporting, so fall back to the format every machine can read.
    configured = container.settings.export.formats
    try:
        chosen = ExportFormat(fmt or (configured[0] if configured else ExportFormat.TXT))
    except ValueError:
        known = ", ".join(f.value for f in ExportFormat)
        console.print(f"[red]Unknown format:[/red] {escape(fmt)}. Use one of: {known}.")
        raise typer.Exit(1) from None

    service = container.export
    scope = ExportScope(
        category=category or None,
        document_ids=[i.strip() for i in ids.split(",") if i.strip()] or None,
    )
    options = ExportOptions(include_text=text)

    if not service.rows(scope, options):
        console.print("Nothing to export. Import some documents first.")
        raise typer.Exit(0)

    if preview:
        console.print(service.preview(chosen, scope=scope, options=options, limit=limit))
        console.print(f"[bold]Preview only.[/bold] Drop --preview to write the {chosen.value}.")
        raise typer.Exit(0)

    report = service.export(
        chosen, scope=scope, options=options, out_dir=Path(out) if out else None
    )
    console.print(
        f"[green]Exported {report.documents} document(s)[/green] as "
        f"{report.format.value} to {len(report.files)} file(s):"
    )
    for path in report.files[:10]:
        console.print(f"  {escape(str(path))}")
    if len(report.files) > 10:
        console.print(f"  ... and {len(report.files) - 10} more")
