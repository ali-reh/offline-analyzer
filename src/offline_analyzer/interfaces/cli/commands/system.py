from __future__ import annotations

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.paths import app_root, is_frozen
from offline_analyzer.core.models import HealthCheck, HealthState

app = typer.Typer(help="Setup and diagnostics.", no_args_is_help=True)
console = Console()

_STYLE = {
    HealthState.WORKING: "green",
    HealthState.WARNING: "yellow",
    HealthState.FAILED: "red",
}


@app.command()
def init() -> None:
    """Create data folders and the SQLite database."""
    container = build_container()
    console.print(f"[green]Ready.[/green] Database: {container.settings.paths.db_file}")


@app.command()
def doctor(
    check: str = typer.Option("", help="Re-run one check by name instead of all of them."),
) -> None:
    """Check that models, OCR, storage and optional services are available.

    Exits 1 when anything failed, 0 when everything is working or merely warning: a
    warning is something to know about, not a reason for a script to stop.
    """
    container = build_container()
    health = container.health

    if check:
        try:
            checks = [health.check(check)]
        except KeyError as exc:
            console.print(f"[red]{escape(str(exc))}[/red]")
            raise typer.Exit(1) from None
    else:
        checks = health.check_all().checks

    console.print(f"[dim]App root: {escape(str(app_root()))} (frozen={is_frozen()})[/dim]")
    console.print(_table(checks))

    for item in checks:
        if item.fix:
            console.print(f"[{_STYLE[item.state]}]{escape(item.name)}:[/] {escape(item.fix)}")

    failed = [c for c in checks if c.state is HealthState.FAILED]
    warned = [c for c in checks if c.state is HealthState.WARNING]
    console.print(
        f"{len(checks) - len(failed) - len(warned)} working, "
        f"{len(warned)} warning, {len(failed)} failed."
    )
    raise typer.Exit(1 if failed else 0)


def _table(checks: list[HealthCheck]) -> Table:
    table = Table("Check", "State", "Detail")
    for item in checks:
        table.add_row(
            escape(item.name),
            f"[{_STYLE[item.state]}]{item.state.value}[/]",
            escape(item.detail),
        )
    return table
