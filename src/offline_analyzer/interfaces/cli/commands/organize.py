"""Plan, apply and undo folder reorganisation."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from offline_analyzer.core.models import (
    ApplyReport,
    OrganizePlan,
    OrganizeStrategy,
    PlanItemStatus,
    UndoReport,
)

app = typer.Typer(help="Reorganize files into category folders.", no_args_is_help=True)
console = Console()

_TO_HELP = "Folder to organize into. Defaults to data/organized."
_STATUS_STYLE = {
    PlanItemStatus.READY: "green",
    PlanItemStatus.RENAMED: "yellow",
    PlanItemStatus.SKIPPED: "dim",
}


@app.command()
def plan(to: Path = typer.Option(None, "--to", help=_TO_HELP)) -> None:
    """Show where each document would go. Nothing is written to disk."""
    from offline_analyzer.bootstrap import build_container

    proposal = build_container().organize.plan(to)
    _print_plan(proposal)
    console.print("[bold]Nothing has been written.[/bold] Run `organize apply` to do it.")


@app.command()
def apply(
    to: Path = typer.Option(None, "--to", help=_TO_HELP),
    strategy: str = typer.Option(
        None, "--strategy", help="copy or move. Defaults to organizer.strategy."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Apply without asking."),
) -> None:
    """Show the plan again, then copy or move the files once confirmed."""
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    chosen = _strategy(strategy or container.settings.organizer.strategy)

    proposal = container.organize.plan(to)
    _print_plan(proposal)
    if not proposal.ready:
        console.print("Nothing to organize.")
        raise typer.Exit(0)
    if not yes and not typer.confirm(
        f"{chosen.value.capitalize()} {len(proposal.ready)} file(s) into {proposal.base}?"
    ):
        console.print("Cancelled. Nothing was written.")
        raise typer.Exit(0)

    report = container.organize.apply(proposal, chosen)
    _print_apply(report, chosen)
    raise typer.Exit(1 if report.skipped else 0)


@app.command()
def undo() -> None:
    """Put back every file from the most recent organize run."""
    from offline_analyzer.bootstrap import build_container

    report = build_container().organize.undo_last()
    _print_undo(report)
    raise typer.Exit(1 if report.skipped else 0)


def _strategy(value: str) -> OrganizeStrategy:
    try:
        return OrganizeStrategy(value)
    except ValueError:
        console.print(f"[red]Unknown strategy:[/red] {escape(value)}. Use copy or move.")
        raise typer.Exit(1) from None


def _print_plan(proposal: OrganizePlan) -> None:
    table = Table(title=f"Organize plan → {escape(str(proposal.base))}")
    table.add_column("From", overflow="fold")
    table.add_column("To", overflow="fold")
    table.add_column("Category")
    table.add_column("Year", justify="right")
    table.add_column("Confidence", justify="right")
    table.add_column("Status")

    for item in proposal.items:
        destination = item.destination
        to = str(destination.relative_to(proposal.base)) if destination else ""
        status = item.status.value + (f": {item.reason}" if item.reason else "")
        table.add_row(
            escape(str(item.source)),
            escape(to),
            escape(item.category or ""),
            str(item.year or ""),
            f"{item.confidence:.0%}" if item.confidence is not None else "",
            f"[{_STATUS_STYLE[item.status]}]{escape(status)}[/]",
        )
    console.print(table)

    counts = {status: 0 for status in PlanItemStatus}
    for item in proposal.items:
        counts[item.status] += 1
    console.print(", ".join(f"{n} {status.value}" for status, n in counts.items()) + ".")


def _print_apply(report: ApplyReport, strategy: OrganizeStrategy) -> None:
    verb = "Copied" if strategy is OrganizeStrategy.COPY else "Moved"
    console.print(f"[green]{verb} {len(report.placed)} file(s).[/green] Run {report.run_id}.")
    for skipped in report.skipped:
        console.print(f"[yellow]Skipped[/yellow] {skipped.document_id}: {escape(skipped.reason)}")
    if report.placed:
        console.print("Run `organize undo` to put them back.")


def _print_undo(report: UndoReport) -> None:
    if report.run_id is None:
        console.print("Nothing to undo.")
        return
    console.print(
        f"[green]Restored {len(report.restored)} file(s)[/green] from run {report.run_id}."
    )
    for skipped in report.skipped:
        console.print(f"[yellow]Kept[/yellow] {skipped.document_id}: {escape(skipped.reason)}")
