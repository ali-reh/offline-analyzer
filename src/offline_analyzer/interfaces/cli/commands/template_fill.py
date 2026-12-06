"""`templates fill` and `templates projects`: the whole template filler in the terminal
(TF14), before any screen has it.

    offline-analyzer templates fill CV --source old_cv.pdf --source notes.txt --out ./out
    offline-analyzer templates fill --project "My CV"          # reopen one
    offline-analyzer templates projects

`fill` starts a project (or reopens one), reads the sources, finds the values, shows
them, and opens a conversation. Plain text goes to the guided chat; a line starting
with "/" is a command:

    /fields             the fields and what each holds
    /set key=value      a value by hand (a list: a, b, c; table rows: JSON)
    /style formal       formal, neutral or concise
    /check              what to settle before approving (TF17)
    /lock key [key...]  lock fields: nothing changes them (TF24); /unlock to undo
    /revise request     change only what the request names, as a new version (TF25)
    /update             read only the sources added since the last version (TF30)
    /also template      start a linked document on another template, from these facts
    /push key           put this field's value in the linked documents (TF31)
    /suggest            the model's suggestions; /accept N or /dismiss N (TF32)
    /approve            approve, then generate and export
    /quit               leave; the project is kept as it is

Nothing is generated before /approve succeeds (TF11), and the template file is only
ever read (TF12). These commands register on `templates`, next to the library's own.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer
from rich.markup import escape
from rich.table import Table

from offline_analyzer.core.errors import (
    AnalyzerError,
    ConversionError,
    NotApprovedError,
    ProjectNotFoundError,
    TemplateNotFoundError,
    UnsupportedFileTypeError,
)
from offline_analyzer.core.models import (
    FieldKind,
    FieldStatus,
    FieldValue,
    FillProject,
    TemplateField,
)
from offline_analyzer.interfaces.cli.commands.templates import app, console

if TYPE_CHECKING:
    from offline_analyzer.bootstrap import Container

_QUIT = {"/quit", "/exit", "/q", "exit", "quit"}
_STATUS = {
    FieldStatus.FOUND: "[green]found[/green]",
    FieldStatus.USER_ENTERED: "[cyan]yours[/cyan]",
    FieldStatus.UNCERTAIN: "[yellow]uncertain[/yellow]",
    FieldStatus.MISSING: "[red]missing[/red]",
}
_HELP = (
    "Type to talk about the document. [bold]/fields[/bold] shows the fields, "
    "[bold]/set key=value[/bold] sets one, [bold]/style formal[/bold] sets the style, "
    "[bold]/check[/bold] lists what to settle, [bold]/approve[/bold] approves and generates, "
    "[bold]/quit[/bold] leaves."
)


@app.command("fill")
def fill(
    template: str = typer.Argument(None, help="The template to fill: id, start of id, or name."),
    source: list[Path] = typer.Option(
        [], "--source", help="A file to fill it from. Repeat for several."
    ),
    text: list[str] = typer.Option(
        [], "--text", help="Text to fill it from, as typed. Repeat for several."
    ),
    project_ref: str = typer.Option(
        None, "--project", help="Reopen this project instead of starting one."
    ),
    new_from: str = typer.Option(None, "--new-from", help="Start a new version from this project."),
    name: str = typer.Option(None, "--name", help="The new project's name."),
    out: Path = typer.Option(Path("."), "--out", help="Where the finished document goes."),
    pdf: bool = typer.Option(False, "--pdf", help="Export a PDF as well as the DOCX."),
) -> None:
    """Fill a template from your files, in a conversation, then generate and export it."""
    from offline_analyzer.bootstrap import build_container
    from offline_analyzer.interfaces.cli.commands.chat import _quiet_terminal_logging

    container = build_container()
    _quiet_terminal_logging()
    try:
        project = _project(container, template, project_ref, new_from, name)
        _add_sources(container, project, source, text)
        if source or text or not project.values:
            _extract(container, project)
        _show_fields(container, project.id)
        _converse(container, project.id, out, pdf)
    except (AnalyzerError, KeyError, ValueError, PermissionError) as exc:
        console.print(f"[red]{escape(str(exc).strip(chr(39)))}[/red]")
        raise typer.Exit(1) from exc


@app.command("projects")
def projects(
    template: str = typer.Option(
        None, "--template", help="Only projects started from this template."
    ),
) -> None:
    """The fill projects, most recently worked on first."""
    from offline_analyzer.bootstrap import build_container

    container = build_container()
    try:
        listed = container.projects.list_projects(template)
    except TemplateNotFoundError as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from exc
    if not listed:
        console.print(
            "No projects yet. Start one with `templates fill <template> --source <file>`."
        )
        return
    table = Table("Id", "Name", "Template", "Status", "Changed")
    for project in listed:
        template_name = container.projects.template_of(project).name
        status = project.status.value + (
            f" (since {project.reopened_by} changed)" if project.reopened_by else ""
        )
        table.add_row(
            project.id[:8],
            escape(project.name),
            escape(template_name),
            status,
            project.updated_at.astimezone().strftime("%Y-%m-%d %H:%M"),
        )
    console.print(table)


@app.command("versions")
def versions(
    project: str = typer.Argument(..., help="The project's name or the start of its id."),
    rename: tuple[int, str] = typer.Option(
        (None, None), "--rename", help="Rename version N: --rename 2 Final"
    ),
    restore: int = typer.Option(None, "--restore", help="Make version N the latest again."),
    undo: bool = typer.Option(False, "--undo", help="Undo the last restore."),
    compare: int = typer.Option(
        None, "--compare", help="Compare version N with the latest, field by field."
    ),
) -> None:
    """A project's generated versions (TF20): name, date and how many fields changed.
    Restoring makes a new version; nothing is ever deleted."""
    from offline_analyzer.bootstrap import build_container

    service = build_container().projects
    try:
        if rename[0] is not None:
            renamed = service.rename_version(project, rename[0], rename[1] or "")
            console.print(f"Version {renamed.number} is now {escape(renamed.name)}.")
        if restore is not None:
            made = service.restore(project, restore)
            console.print(f"{escape(made.name)} is version {made.number}, the latest.")
        if undo:
            made = service.undo_restore(project)
            console.print(f"Undone: {escape(made.name)} is version {made.number}, the latest.")
        history = service.history(project)
        if compare is not None:
            comparison = service.compare(project, compare)
            console.print(
                f"[bold]{escape(comparison.older.name)}[/bold] -> "
                f"[bold]{escape(comparison.newer.name)}[/bold]"
            )
            for diff in comparison.changed_fields or []:
                console.print(
                    f"  {escape(diff.label)} ({diff.state}): [red]{escape(diff.before) or '-'}"
                    f"[/red] -> [green]{escape(diff.after) or '-'}[/green]"
                )
            if not comparison.changed_fields:
                console.print("  No field differs.")
    except (AnalyzerError, ValueError) as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from exc
    if not history:
        console.print("No versions yet. Generate one with /approve in `templates fill`.")
        return
    table = Table("No.", "Name", "Made", "Changed")
    for entry in history:
        version = entry.version
        table.add_row(
            str(version.number),
            escape(version.name),
            version.created_at.astimezone().strftime("%Y-%m-%d %H:%M"),
            f"{len(entry.changed)} fields",
        )
    console.print(table)


# --- starting -------------------------------------------------------------------------


def _project(
    container: Container,
    template: str | None,
    project_ref: str | None,
    new_from: str | None,
    name: str | None,
) -> FillProject:
    """The project to work on: reopened, a new version of one, or a new one. A template
    that already has projects offers them first (TF8)."""
    projects = container.projects
    if project_ref:
        project = projects.open(project_ref)
        console.print(f"Reopened [bold]{escape(project.name)}[/bold] ({project.status.value}).")
        return project
    if template is None and new_from is None:
        raise ValueError("Name a template to fill, or --project to reopen one")
    if new_from:
        earlier = projects.open(new_from)
        template = template or earlier.template_id
        started = projects.start(template, name=name, from_project=earlier.id)
        console.print(
            f"Started [bold]{escape(started.project.name)}[/bold] from {escape(earlier.name)}."
        )
        if started.dropped:
            console.print(f"Left behind (no such field now): {', '.join(started.dropped)}")
        return started.project
    assert template is not None
    existing = projects.existing(template)
    if existing:
        console.print("This template already has projects:")
        for n, project in enumerate(existing, start=1):
            console.print(
                f"  {n}. {escape(project.name)} ({project.status.value}, {project.id[:8]})"
            )
        answer = console.input(
            "Continue one (its number), or [bold]n[/bold] for a new project: "
        ).strip()
        if answer.isdigit() and 1 <= int(answer) <= len(existing):
            return projects.open(existing[int(answer) - 1].id)
    started = projects.start(template, name=name)
    console.print(
        f"Started [bold]{escape(started.project.name)}[/bold] ({started.project.id[:8]})."
    )
    return started.project


def _add_sources(
    container: Container, project: FillProject, files: list[Path], texts: list[str]
) -> None:
    for source in container.projects.add_files(project.id, files):
        if source.error:
            console.print(f"[yellow]Not read:[/yellow] {escape(source.error)}")
        else:
            console.print(f"Read {escape(source.name)} ({len(source.pages)} pages).")
    for n, typed in enumerate(texts, start=1):
        container.projects.add_text(project.id, typed, name=f"Typed text {n}")


def _extract(container: Container, project: FillProject) -> None:
    if not container.projects.open(project.id).sources:
        return
    try:
        with console.status("Finding the values in your files ..."):
            report = container.projects.extract(project.id)
    except AnalyzerError as exc:  # no model: carry on by hand
        console.print(f"[yellow]{escape(str(exc))}[/yellow] You can still set values with /set.")
        return
    found = sum(v.status is FieldStatus.FOUND for v in report.values.values())
    unsure = sum(v.status is FieldStatus.UNCERTAIN for v in report.values.values())
    console.print(f"Found {found} values, {unsure} the files disagree on.")
    for line in report.dropped:
        console.print(f"[dim]Ignored, not in your files: {escape(line)}[/dim]")


# --- showing ----------------------------------------------------------------------------


def _show_fields(container: Container, project_id: str) -> None:
    project = container.projects.open(project_id)
    table = Table(
        "Field", "Status", "Value", "From", title=f"{project.name}: {project.status.value}"
    )
    for item in container.projects.fields(project):
        if item.leave_blank:
            continue
        value = project.values.get(item.key)
        table.add_row(
            escape(item.key), _status(value), _shown(item, value), _origin(project, value)
        )
    console.print(table)
    still_open = container.projects.open_fields(project)
    if still_open:
        console.print(f"Still needed: {', '.join(still_open)}")


def _status(value: FieldValue | None) -> str:
    if value is None:
        return _STATUS[FieldStatus.MISSING]
    shown = _STATUS[value.status]
    return shown + (" [green]✓[/green]" if value.approved else "")


def _shown(item: TemplateField, value: FieldValue | None) -> str:
    if value is None or value.status is FieldStatus.MISSING:
        return ""
    if value.status is FieldStatus.UNCERTAIN and value.value is None:
        return escape(" or ".join(value.candidates))
    if item.kind is FieldKind.TABLE_ROW and isinstance(value.value, list):
        return escape(
            "\n".join(
                " | ".join(str(c) for c in row.values())
                for row in value.value
                if isinstance(row, dict)
            )
        )
    if isinstance(value.value, list):
        return escape(", ".join(str(v) for v in value.value))
    return escape(str(value.value))


def _origin(project: FillProject, value: FieldValue | None) -> str:
    if value is None or value.source_id is None:
        return ""
    source = next((s for s in project.sources if s.id == value.source_id), None)
    return escape(f"{source.name if source else '?'} p.{value.page}") if value.page else ""


# --- the conversation ---------------------------------------------------------------------


def _converse(container: Container, project_id: str, out: Path, pdf: bool) -> None:
    chat = container.fill_chat
    if chat is None:
        console.print(
            "[yellow]No language model here: the chat is off.[/yellow] Use /set and /approve."
        )
    else:
        console.print("[bold green]Assistant:[/bold green] ", end="")
        chat.opening(project_id, on_token=_stream)
        console.print()
    console.print(_HELP)
    while True:
        try:
            line = console.input("\n[bold cyan]You:[/bold cyan] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\nThe project is kept. Reopen it with --project.")
            return
        if not line:
            continue
        if line.lower() in _QUIT:
            console.print("The project is kept. Reopen it with --project.")
            return
        if line.startswith("/"):
            if _command(container, project_id, line, out, pdf):
                return
            continue
        if chat is None:
            console.print("The chat is off here. Use /set key=value.")
            continue
        console.print("[bold green]Assistant:[/bold green] ", end="")
        turn = chat.ask(project_id, line, on_token=_stream)
        console.print()
        if turn.updated or turn.approved:
            console.print(f"[dim]Changed: {', '.join(turn.updated + turn.approved)}[/dim]")
        for rejected in turn.rejected:
            console.print(f"[dim]Not applied: {escape(rejected)}[/dim]")


def _stream(piece: str) -> None:
    console.print(piece, end="", markup=False, highlight=False)


def _command(container: Container, project_id: str, line: str, out: Path, pdf: bool) -> bool:
    """Run one /command. True when the session is over: generated and exported."""
    word, _space, rest = line.partition(" ")
    word = word.lower()
    try:
        if word == "/fields":
            _show_fields(container, project_id)
        elif word == "/set":
            key, equals, raw = rest.partition("=")
            if not equals:
                raise ValueError("Write it as /set key=value")
            project = container.projects.open(project_id)
            item = next(
                (f for f in container.projects.fields(project) if f.key == key.strip()), None
            )
            if item is None:
                raise KeyError(f"{key.strip()} is not a field of this template")
            container.projects.set_value(project_id, item.key, _parsed(item, raw.strip()))
            console.print(f"Set {item.key}.")
        elif word == "/style":
            container.projects.set_style(project_id, rest.strip().lower() or None)
            console.print(f"Style: {rest.strip().lower() or 'none'}.")
        elif word in ("/lock", "/unlock"):
            keys = rest.split()
            if not keys:
                raise ValueError(f"Write it as {word} key [key ...]")
            changed = container.projects.lock(project_id, keys, locked=word == "/lock")
            done = "Locked" if word == "/lock" else "Unlocked"
            console.print(f"{done}: {', '.join(changed) or 'nothing changed'}.")
        elif word == "/also":
            started = container.workflows.start_together(project_id, rest.strip())
            console.print(f"Started {escape(started.name)} ({started.id[:8]}), filled from this.")
        elif word == "/push":
            key = rest.strip()
            targets = container.workflows.push_preview(project_id, key)
            if not targets:
                console.print("No linked document holds something else there.")
            else:
                for target in targets:
                    console.print(f"  {escape(target.project_name)}: {escape(str(target.current))}")
                if typer.confirm(f"Put this {key} in these {len(targets)} documents?"):
                    chosen = [t.project_id for t in targets]
                    changed_in = container.workflows.push(project_id, key, chosen)
                    console.print(f"Changed in: {escape(', '.join(changed_in))}.")
        elif word in ("/suggest", "/accept", "/dismiss"):
            _suggestions(container, project_id, word, rest.strip())
        elif word == "/update":
            fresh = container.projects.new_sources(project_id)
            if not fresh:
                raise ValueError("No source was added since the last version")
            update = container.projects.update_from(project_id, [s.id for s in fresh])
            project = container.projects.open(project_id)
            labels = {f.key: f.label for f in container.projects.fields(project)}
            console.print(escape(update.say(labels) or "The new sources change nothing."))
        elif word == "/revise":
            _revise(container, project_id, rest.strip())
        elif word == "/check":
            _show_checklist(container, project_id)
        elif word == "/approve":
            return _approve_and_generate(container, project_id, out, pdf)
        elif word in ("/help", "/?"):
            console.print(_HELP)
        else:
            console.print(f"No command {escape(word)}. {_HELP}")
    except (AnalyzerError, KeyError, ValueError, PermissionError) as exc:
        console.print(f"[red]{escape(str(exc).strip(chr(39)))}[/red]")
    return False


def _suggestions(container: Container, project_id: str, word: str, rest: str) -> None:
    service = container.suggestions
    if service is None:
        raise ValueError("Suggestions need a language model, and none is available here")
    if word == "/suggest":
        service.suggest(project_id)
    else:
        pending = service.pending(project_id)
        if not rest.isdigit() or not 1 <= int(rest) <= len(pending):
            raise ValueError(f"Write it as {word} N, N from /suggest's list")
        chosen = pending[int(rest) - 1]
        (service.accept if word == "/accept" else service.dismiss)(chosen.id)
        console.print("Accepted." if word == "/accept" else "Dismissed.")
    for number, item in enumerate(service.pending(project_id), start=1):
        change = f' -> "{escape(item.proposed)}"' if item.proposed else ""
        console.print(
            f"  [dim]suggestion[/dim] {number}. {escape(item.key or 'document')}: "
            f"{escape(item.note)}{change}"
        )


def _revise(container: Container, project_id: str, request: str) -> None:
    if container.revisions is None:
        raise ValueError("Revising needs a language model, and none is available here")
    done = container.revisions.revise(project_id, request)
    console.print(f"Changed: {', '.join(done.changed) or 'nothing'}.")
    for why in done.rejected:
        console.print(f"[yellow]Not changed:[/yellow] {escape(why)}")
    if done.version is not None:
        console.print(f"Generated {escape(done.version.name)} (version {done.version.number}).")
    elif done.waiting:
        console.print(escape(done.waiting))


def _show_checklist(container: Container, project_id: str) -> None:
    items = container.projects.checklist(project_id)
    if not items:
        console.print("[green]Nothing to settle: ready to approve.[/green]")
    for item in items:
        tag = "[red]blocking[/red]" if item.blocking else "[yellow]warning[/yellow]"
        console.print(f"{tag} {escape(item.message)}")


def _parsed(item: TemplateField, raw: str) -> Any:
    """What /set was given, in the shape the field needs."""
    if item.kind is FieldKind.LIST:
        return [part.strip() for part in raw.split(",") if part.strip()]
    if item.kind is FieldKind.TABLE_ROW:
        try:
            rows = json.loads(raw)
        except ValueError as exc:
            columns = ", ".join(f'"{c}": "..."' for c in item.columns)
            raise ValueError(f"{item.key} takes rows as JSON: [{{{columns}}}]") from exc
        return rows if isinstance(rows, list) else [rows]
    return raw.replace("\\n", "\n")


def _approve_and_generate(container: Container, project_id: str, out: Path, pdf: bool) -> bool:
    projects = container.projects
    try:
        project = projects.approve(project_id)
    except NotApprovedError as exc:
        console.print(f"[yellow]{escape(str(exc))}[/yellow]")
        return False
    console.print(f"Approved [bold]{escape(project.name)}[/bold].")
    version = projects.generate(project_id)
    console.print(f"Generated {escape(version.name)}.")
    formats = ["docx"]
    if pdf:
        reason = projects.pdf_unavailable()
        if reason:
            console.print(f"[yellow]No PDF:[/yellow] {escape(reason)}")
        else:
            formats.append("pdf")
    try:
        exports = projects.export(project_id, out, formats=formats)
    except (ConversionError, UnsupportedFileTypeError, ProjectNotFoundError) as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        return True
    for export in exports:
        console.print(f"Saved [bold]{escape(str(export.path))}[/bold]")
    return True
