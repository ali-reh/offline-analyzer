"""`chat ask` and `chat repl`: questions answered from the documents, in the terminal.

The answer streams as the model writes it, and the passages it cites are listed
underneath, so a reply can be checked against the page it came from.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING

import typer
from rich.console import Console
from rich.markup import escape

from offline_analyzer.core.models import ChatAnswer, SearchFilters
from offline_analyzer.core.ports import ChatMessage, DocumentRepository

if TYPE_CHECKING:
    from offline_analyzer.services.chat_service import ChatService

app = typer.Typer(help="Ask questions about your documents.", no_args_is_help=True)
console = Console()

#: Typed at the prompt to leave the REPL (as well as Ctrl+C and Ctrl+D).
_QUIT = {"exit", "quit", "q", ":q"}


@app.command("ask")
def ask(
    question: str,
    doc: list[str] = typer.Option(
        [], "--doc", help="Only this document: its id or file name. Repeat for several."
    ),
    category: list[str] = typer.Option([], "--category", help="Only documents filed here."),
) -> None:
    """Answer one question from your documents, with the passages it cites."""
    chat, filters = _setup(doc, category)
    if _answer(chat, question, [], filters) is None:
        raise typer.Exit(1)


@app.command("repl")
def repl(
    doc: list[str] = typer.Option(
        [], "--doc", help="Only this document: its id or file name. Repeat for several."
    ),
    category: list[str] = typer.Option([], "--category", help="Only documents filed here."),
) -> None:
    """A conversation about your documents: each question can follow on from the last."""
    chat, filters = _setup(doc, category)
    history: list[ChatMessage] = []
    console.print("Ask about your documents. Type [bold]exit[/bold] or press Ctrl+C to leave.")
    while True:
        try:
            question = console.input("\n[bold cyan]You:[/bold cyan] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break
        if question.lower() in _QUIT:
            break
        if not question:
            continue
        answer = _answer(chat, question, history, filters)
        if answer is not None:
            history += [
                {"role": "user", "content": question},
                {"role": "assistant", "content": answer.text},
            ]


def _setup(doc: Sequence[str], category: Sequence[str]) -> tuple[ChatService, SearchFilters]:
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    _quiet_terminal_logging()
    if container.chat is None:
        console.print(
            "[red]Chat needs a language model, and none is available.[/red] "
            "Check [llm] in config/local.toml, or run `offline-analyzer system doctor`."
        )
        raise typer.Exit(1)
    filters = SearchFilters(
        document_ids=_document_ids(doc, container.documents), categories=list(category)
    )
    return container.chat, filters


def _quiet_terminal_logging() -> None:
    """Warnings only on the terminal while chatting. The answer streams there, and an
    INFO line landing mid-answer cuts it in two. The log file keeps everything,
    including how each follow-up was rewritten for the search."""
    from rich.logging import RichHandler

    for handler in logging.getLogger().handlers:
        if isinstance(handler, RichHandler):
            handler.setLevel(logging.WARNING)


def _document_ids(wanted: Sequence[str], documents: DocumentRepository) -> list[str]:
    """Each --doc as a document id. An id is taken as it is; anything else is matched
    against file names and titles, since an id is not something a person has to hand."""
    if not wanted:
        return []
    library = documents.list_all()
    ids: list[str] = []
    for value in wanted:
        lowered = value.casefold()
        found = [
            document.id
            for document in library
            if value == document.id
            or lowered in {document.path.name.casefold(), (document.title or "").casefold()}
        ]
        if not found:
            console.print(f"[red]No document called[/red] {escape(value)}.")
            raise typer.Exit(1)
        ids.extend(found)
    return ids


def _answer(
    chat: ChatService,
    question: str,
    history: Sequence[ChatMessage],
    filters: SearchFilters,
) -> ChatAnswer | None:
    """Stream one answer and list its sources. None when it could not be answered at
    all -- the model unreachable, or nothing asked -- after saying why."""
    from offline_analyzer.services.chat_service import NOT_FOUND

    console.print("[bold green]Answer:[/bold green] ", end="")
    try:
        answer = chat.ask(
            question,
            history=history,
            filters=filters,
            # As written: an answer is text, not rich markup, and "[1]" is a citation.
            on_token=lambda piece: console.print(
                piece, end="", markup=False, highlight=False, soft_wrap=True
            ),
        )
    except (RuntimeError, ValueError) as exc:  # Ollama unreachable; an empty question
        console.print(f"\n[red]{escape(str(exc))}[/red]")
        return None
    console.print()

    if answer.citations:
        console.print("[dim]Sources:[/dim]")
        for chunk in answer.citations:
            pages = (
                f"page {chunk.page_start}"
                if chunk.page_start == chunk.page_end
                else f"pages {chunk.page_start}-{chunk.page_end}"
            )
            console.print(f"  [dim]\\[{chunk.n}][/dim] {escape(chunk.title)}, {pages}")
    elif answer.text not in NOT_FOUND.values():
        console.print(
            "[yellow]This answer cites no passage; check it against the documents.[/yellow]"
        )
    return answer
