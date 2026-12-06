from __future__ import annotations

from datetime import datetime

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from offline_analyzer.core.models import (
    DocumentStatus,
    FileType,
    SearchFilters,
    SearchMode,
    SearchResult,
    TextMatch,
    TextSpan,
)
from offline_analyzer.core.ports import DocumentRepository

app = typer.Typer(help="Search documents.", no_args_is_help=True)
console = Console()

_MATCH_STYLE = {
    SearchMode.KEYWORD: "cyan",
    SearchMode.SEMANTIC: "magenta",
    SearchMode.HYBRID: "bold green",
}


@app.command("query")
def query(
    text: str,
    mode: str = typer.Option("hybrid", help="keyword | semantic | hybrid"),
    top_k: int = typer.Option(20, "--top-k"),
    offsets: bool = typer.Option(
        False, "--offsets", help="Show where each hit falls in the page text."
    ),
    file_type: list[str] = typer.Option([], "--type", help="pdf, docx, pptx, image, text."),
    category: list[str] = typer.Option([], "--category"),
    language: list[str] = typer.Option([], "--language", help="Two-letter code, e.g. ar."),
    status: list[str] = typer.Option([], "--status"),
    modified_from: datetime = typer.Option(None, "--from", help="Modified on or after."),
    modified_to: datetime = typer.Option(None, "--to", help="Modified on or before."),
    match_case: bool = typer.Option(
        False, "--match-case", help="Words only: Vend finds Vendor but not vendor."
    ),
    whole_word: bool = typer.Option(
        False, "--whole-word", help="Words only: vend no longer finds Vendor."
    ),
) -> None:
    """Search across all indexed documents. Words match anywhere inside a word unless
    --whole-word is given, and in any case unless --match-case is."""
    from offline_analyzer.bootstrap import build_container

    search_mode = _mode(mode)
    filters = _filters(file_type, category, language, status, modified_from, modified_to)
    container = build_container()
    if search_mode is not SearchMode.KEYWORD and not container.search.semantic_available:
        if search_mode is SearchMode.SEMANTIC:
            console.print(
                "[red]Semantic search is unavailable.[/red] It needs "
                + escape("pip install 'offline-analyzer[search,llm]'")
                + " and the embedding weights at "
                + escape(str(container.settings.embeddings.model_path))
                + ". Check the log for which one is missing."
            )
            raise typer.Exit(1)
        # Hybrid degrades to keyword rather than refusing; the tag on each row will
        # say "keyword", so nobody is told a fusion happened.
        console.print("[yellow]No embeddings here; searching keywords only.[/yellow]")

    match = TextMatch(case_sensitive=match_case, whole_word=whole_word)
    results = container.search.search(
        text, mode=search_mode, filters=filters, top_k=top_k, match=match
    )
    if not results:
        narrowed = "" if filters.is_empty else " with those filters"
        console.print(f"No matches for {text!r}{narrowed}.")
        raise typer.Exit(0)

    _print_results(results, container.settings.ocr.min_confidence)
    if offsets:
        _print_offsets(results, container.documents)


def _mode(value: str) -> SearchMode:
    try:
        return SearchMode(value)
    except ValueError:
        console.print(f"[red]Unknown mode:[/red] {value}. Use keyword, semantic or hybrid.")
        raise typer.Exit(1) from None


def _filters(
    file_type: list[str],
    category: list[str],
    language: list[str],
    status: list[str],
    modified_from: datetime | None,
    modified_to: datetime | None,
) -> SearchFilters:
    try:
        return SearchFilters(
            file_types=[FileType(value) for value in file_type],
            categories=list(category),
            languages=list(language),
            statuses=[DocumentStatus(value) for value in status],
            modified_from=modified_from,
            modified_to=modified_to,
        )
    except ValueError as exc:
        console.print(f"[red]Bad filter:[/red] {exc}")
        raise typer.Exit(1) from None


# --- saved searches (OA-27) -------------------------------------------------


@app.command("save")
def save(
    name: str = typer.Argument(..., help="What to call it."),
    text: str = typer.Argument(..., help="The query to keep."),
    mode: str = typer.Option("hybrid", help="keyword | semantic | hybrid"),
    file_type: list[str] = typer.Option([], "--type"),
    category: list[str] = typer.Option([], "--category"),
    language: list[str] = typer.Option([], "--language"),
    status: list[str] = typer.Option([], "--status"),
    modified_from: datetime = typer.Option(None, "--from"),
    modified_to: datetime = typer.Option(None, "--to"),
) -> None:
    """Keep a search under a name. Saving again under that name updates it."""
    from offline_analyzer.bootstrap import build_container

    search_mode = _mode(mode)
    filters = _filters(file_type, category, language, status, modified_from, modified_to)
    try:
        saved = build_container().search.save_search(name, text, mode=search_mode, filters=filters)
    except ValueError as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from None
    console.print(
        f"[green]Saved[/green] {escape(saved.name)}: {escape(saved.query)} "
        f"({saved.mode.value}). Run it with `search run {escape(saved.name)}`."
    )


@app.command("saved")
def saved() -> None:
    """List saved searches, newest first."""
    from offline_analyzer.bootstrap import build_container

    searches = build_container().search.saved_searches()
    if not searches:
        console.print("No saved searches yet. Keep one with `search save`.")
        raise typer.Exit(0)

    table = Table(title=f"{len(searches)} saved search(es)")
    for column in ("Name", "Query", "Mode", "Filters", "Saved"):
        table.add_column(column, overflow="fold")
    for item in searches:
        table.add_row(
            escape(item.name),
            escape(item.query),
            item.mode.value,
            "" if item.filters.is_empty else escape(_describe(item.filters)),
            item.created_at.strftime("%Y-%m-%d"),
        )
    console.print(table)


@app.command("run")
def run(
    name: str,
    top_k: int = typer.Option(20, "--top-k"),
) -> None:
    """Run a saved search against the library as it is now."""
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    try:
        results = container.search.run_saved(name, top_k=top_k)
    except KeyError as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from None

    if not results:
        console.print(f"{escape(name)} matches nothing right now.")
        raise typer.Exit(0)
    _print_results(results, container.settings.ocr.min_confidence)


@app.command("forget")
def forget(name: str) -> None:
    """Delete a saved search."""
    from offline_analyzer.bootstrap import build_container

    if build_container().search.delete_saved(name):
        console.print(f"[green]Forgot[/green] {escape(name)}.")
        raise typer.Exit(0)
    console.print(f"No saved search called {escape(name)}.")
    raise typer.Exit(1)


def _describe(filters: SearchFilters) -> str:
    """The filter bar in words, for the list. Only what is set, so an unfiltered
    search shows nothing rather than six empty labels."""
    parts = []
    if filters.file_types:
        parts.append("type " + ", ".join(t.value for t in filters.file_types))
    if filters.categories:
        parts.append("category " + ", ".join(filters.categories))
    if filters.languages:
        parts.append("language " + ", ".join(filters.languages))
    if filters.statuses:
        parts.append("status " + ", ".join(s.value for s in filters.statuses))
    if filters.modified_from or filters.modified_to:
        start = filters.modified_from.date().isoformat() if filters.modified_from else "any"
        end = filters.modified_to.date().isoformat() if filters.modified_to else "any"
        parts.append(f"modified {start} to {end}")
    return "; ".join(parts)


def _print_results(results: list[SearchResult], min_confidence: float) -> None:
    table = Table(title=f"{len(results)} result(s)")
    table.add_column("Document")
    table.add_column("Page", justify="right")
    table.add_column("Found by")
    table.add_column("Score", justify="right")
    table.add_column("Modified")
    table.add_column("OCR", justify="right")
    table.add_column("Snippet", overflow="fold")

    for result in results:
        table.add_row(
            escape(result.title),
            f"{result.page or '-'} of {result.page_count}",
            f"[{_MATCH_STYLE[result.match_type]}]{result.match_type.value}[/]",
            f"{result.score:.3f}",
            result.modified_at.strftime("%Y-%m-%d"),
            _confidence(result, min_confidence),
            escape(" ".join(result.snippet.split())),
        )
    console.print(table)


def _confidence(result: SearchResult, min_confidence: float) -> str:
    """Blank when the page came off a text layer: no OCR ran, which is not the same
    as OCR that was unsure."""
    if result.ocr_confidence is None:
        return ""
    style = "yellow" if result.ocr_confidence < min_confidence else "green"
    return f"[{style}]{result.ocr_confidence:.2f}[/]"


def _print_offsets(results: list[SearchResult], documents: DocumentRepository) -> None:
    """The same stepping the UI does, spelled out. The page text is fetched here
    rather than carried on every result: a search returns twenty rows and the screen
    only needs the text of the one a person opens."""
    for result in results:
        if not result.matches or result.page is None:
            continue
        console.print(
            f"\n[bold]{escape(result.title)}[/bold] · page {result.page} of "
            f"{result.page_count} · {len(result.matches)} hit(s)"
        )
        pages = {page.number: page.text for page in documents.get_pages(result.document_id)}
        text = pages.get(result.page, "")
        total = len(result.matches)
        for index, span in enumerate(result.matches, start=1):
            position = f"chars {span.start}-{span.end}"
            console.print(f"  hit {index} of {total}  {position:<16} {_context(text, span)}")


def _context(text: str, span: TextSpan, width: int = 28) -> str:
    """A window either side of the match, whitespace collapsed so a hit that straddles
    a line break still prints on one row. Escaped: document text is not markup."""
    if not text:
        return "[dim]page text unavailable[/dim]"
    raw_before = text[max(0, span.start - width) : span.start]
    raw_after = text[span.end : span.end + width]
    # A match can be inside a word ("leas" in "lease"): keep the text joined to it
    # unless there really is a space there.
    before = " ".join(raw_before.split()) + (" " if raw_before[-1:].isspace() else "")
    after = (" " if raw_after[:1].isspace() else "") + " ".join(raw_after.split())
    matched = text[span.start : span.end]
    return f"…{escape(before)}[reverse]{escape(matched)}[/reverse]{escape(after)}…"
