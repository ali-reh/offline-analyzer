"""Named entities: find them, catch up on documents that predate the stage."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from offline_analyzer.core.models import Entity, EntityPicture

if TYPE_CHECKING:  # pragma: no cover - typing only
    from offline_analyzer.bootstrap import Container

app = typer.Typer(help="Named entities and their history.", no_args_is_help=True)
console = Console()

#: `ner.enabled` governs whether the stage runs during import; a backfill is asked
#: for explicitly, so the only thing that can stop it is having no model to ask.
_NO_MODEL = (
    "[yellow]No language model available.[/yellow] Entity extraction needs one: "
    "check llm.backend and that the weights or the Ollama server are reachable."
)


@app.command()
def backfill(
    limit: int = typer.Option(0, help="Stop after this many documents. 0 means all."),
) -> None:
    """Find names in documents imported before the entity stage existed.

    Safe to run again: documents that already have mentions are skipped, so an
    interrupted run resumes by being started a second time.
    """
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    if container.entities is None:
        console.print(_NO_MODEL)
        raise typer.Exit(1)

    documents = container.documents.list_all()
    report = container.entities.backfill(documents[:limit] if limit > 0 else None)

    if not report.documents:
        console.print("Every document already has entities. Nothing to catch up on.")
        raise typer.Exit(0)
    console.print(
        f"[green]Processed {len(report.documents)} document(s):[/green] "
        f"{report.mentions} mention(s), {report.entities_created} new entit(ies)."
    )
    if report.duplicates_queued:
        console.print(
            f"[yellow]{report.duplicates_queued} possible duplicate(s)[/yellow] "
            "waiting: run `entities duplicates`."
        )


@app.command("find")
def find(name: str, entity_type: str = typer.Option("", "--type")) -> None:
    """Find entities by name or alias, in any script."""
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    found = container.entity_store.find_entities(name, entity_type or None)
    if not found:
        console.print(f"No entity matching {escape(name)}.")
        raise typer.Exit(0)

    table = Table(title=f"Entities matching {escape(name)}")
    for column in ("Name", "Type", "Also known as", "Mentions", "Documents"):
        table.add_column(column, overflow="fold")
    for entity in found:
        mentions, documents = container.entity_store.mention_counts(entity.id)
        table.add_row(
            escape(entity.canonical_name),
            entity.entity_type,
            escape(", ".join(entity.aliases)),
            str(mentions),
            str(documents),
        )
    console.print(table)


@app.command()
def duplicates() -> None:
    """List entity pairs the resolver could not decide between."""
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    pending = container.entity_store.list_duplicates()
    if not pending:
        console.print("Nothing waiting to be confirmed.")
        raise typer.Exit(0)

    table = Table(title="Possible duplicates")
    for column in ("Id", "Entity", "Other", "Score", "Why"):
        table.add_column(column, overflow="fold")
    known = {entity.id: entity for entity in container.entity_store.list_entities()}
    for candidate in pending:
        table.add_row(
            candidate.id[:8],
            escape(_name(known, candidate.entity_id)),
            escape(_name(known, candidate.other_id)),
            f"{candidate.score:.2f}",
            escape(candidate.reason),
        )
    console.print(table)


def _name(known: Mapping[str, Entity], entity_id: str) -> str:
    """An entity's name, or its id when the row it points at is gone."""
    entity = known.get(entity_id)
    return entity.canonical_name if entity is not None else entity_id


#: History, connections and merging all read SQLite (ADR-0002), so none of them
#: needs Neo4j. What is missing is only ever the entity itself.
_NO_ENTITY = "No entity with id {}."


@app.command()
def history(entity_id: str) -> None:
    """Show how an entity's attributes changed over time, with source documents."""
    from offline_analyzer.bootstrap import build_container

    picture = _picture(build_container(), entity_id)
    table = Table(title=f"History of {escape(picture.entity.canonical_name)}")
    for column in ("From", "To", "What changed", "Source", "Page"):
        table.add_column(column, overflow="fold")
    for entry in picture.timeline:
        table.add_row(
            _day(entry.state.valid_from),
            "[green]open[/green]" if entry.open else _day(entry.state.valid_to),
            escape(", ".join(f"{k}={v}" for k, v in entry.state.attributes.items())),
            escape(entry.document_title or entry.state.source_document_id),
            str(entry.page or ""),
        )
    console.print(table)
    console.print(f"Mentioned in {picture.document_count} document(s).")


@app.command()
def related(
    entity_id: str, at: str = typer.Option("", help="ISO date: relations valid at that time.")
) -> None:
    """List related entities, optionally as of a point in time."""
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    picture = _picture(container, entity_id)
    if at:
        try:
            when = datetime.fromisoformat(at).replace(tzinfo=UTC)
        except ValueError:
            console.print(f"[red]Not an ISO date:[/red] {escape(at)}")
            raise typer.Exit(1) from None
        connections = container.entity_store.related_at(entity_id, when)
        title = f"{picture.entity.canonical_name} on {at}"
    else:
        connections = picture.connections
        title = f"{picture.entity.canonical_name} now"

    if not connections:
        console.print(f"No connections for {escape(picture.entity.canonical_name)}.")
        raise typer.Exit(0)
    table = Table(title=escape(title))
    for column in ("Connected to", "Type", "Connection", "Direction", "From", "To"):
        table.add_column(column, overflow="fold")
    for c in connections:
        table.add_row(
            escape(c.canonical_name),
            c.entity_type,
            escape(c.relation_type),
            c.direction,
            _day(c.valid_from),
            "[green]open[/green]" if c.valid_to is None else _day(c.valid_to),
        )
    console.print(table)


@app.command()
def merge(
    keep: str = typer.Argument(..., help="The entity id to keep."),
    other: str = typer.Argument(..., help="The entity id to fold into it."),
) -> None:
    """Fold one entity into another. Reversible with `entities unmerge`."""
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    try:
        receipt = container.entity_store.merge_entities(keep, other)
    except ValueError as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from None
    console.print(
        f"[green]Merged.[/green] {receipt.mentions_moved} mention(s), "
        f"{receipt.states_moved} state(s), {receipt.relations_moved} connection(s) moved."
    )
    console.print(f"Run `entities unmerge {other}` to put it back.")


@app.command()
def unmerge(entity_id: str) -> None:
    """Undo a merge, restoring the entity that was folded away."""
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    try:
        receipt = container.entity_store.unmerge_entities(entity_id)
    except ValueError as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from None
    console.print(
        f"[green]Restored.[/green] {receipt.mentions_moved} mention(s) and "
        f"{receipt.states_moved} state(s) moved back."
    )


def _picture(container: Container, entity_id: str) -> EntityPicture:
    """The entity's picture, or a clean exit saying there is none."""
    picture = container.entity_store.entity_picture(entity_id)
    if picture is None:
        console.print(_NO_ENTITY.format(escape(entity_id)))
        raise typer.Exit(1)
    return picture


def _day(value: datetime | None) -> str:
    return value.date().isoformat() if value else ""
