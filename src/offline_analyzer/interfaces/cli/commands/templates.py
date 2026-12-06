"""`templates add | list | rename | category | duplicate | archive | unarchive |
version`: the template library from the terminal (TF6), before any screen has it.

A template is named by its id, the first characters of its id, or its name, as
`list` prints them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from offline_analyzer.core.errors import TemplateNotFoundError, UnsupportedFileTypeError
from offline_analyzer.core.models import Template
from offline_analyzer.services.template_generation import Draft

if TYPE_CHECKING:
    from offline_analyzer.services.template_service import TemplateService

app = typer.Typer(help="Manage the template library.", no_args_is_help=True)
console = Console()

_TEMPLATE = typer.Argument(..., help="The template: its id, the start of its id, or its name.")


def _service() -> TemplateService:
    from offline_analyzer.bootstrap import build_container

    return build_container().templates


@contextmanager
def _reported() -> Iterator[None]:
    """A problem the person can fix -- a name that matches nothing, a file that is
    not a template -- said in one line, not as a traceback."""
    try:
        yield
    except (
        TemplateNotFoundError,
        UnsupportedFileTypeError,
        FileNotFoundError,
        ValueError,
        KeyError,
    ) as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from exc


@app.command("add")
def add(
    files: list[Path] = typer.Argument(..., help="DOCX or PDF files. Each becomes a template."),
    name: str = typer.Option(
        None, "--name", help="Its name, for one file. Defaults to the file's."
    ),
    category: str = typer.Option(None, "--category", help="CV, Contract, Proposal, ..."),
) -> None:
    """Add templates to the library. The files themselves are only read, never changed."""
    if name and len(files) > 1:
        console.print("[red]--name names one template; give one file with it.[/red]")
        raise typer.Exit(1)
    service = _service()
    failed = False
    for path in files:
        try:
            added = service.add(path, name=name, category=category)
        except (UnsupportedFileTypeError, FileNotFoundError) as exc:
            console.print(f"[red]{escape(str(exc))}[/red]")
            failed = True
            continue
        template = added.template
        if added.duplicate:
            console.print(
                f"Already in the library as [bold]{escape(template.name)}[/bold] "
                f"({template.id[:8]}); nothing added."
            )
        else:
            console.print(f"Added [bold]{escape(template.name)}[/bold] ({template.id[:8]}).")
    if failed:
        raise typer.Exit(1)


@app.command("list")
def list_(
    category: str = typer.Option(None, "--category", help="Only templates filed here."),
    archived: bool = typer.Option(False, "--archived", help="Include archived templates."),
) -> None:
    """The templates in the library, most recently changed first."""
    service = _service()
    templates = service.list_templates(category=category, include_archived=archived)
    if not templates:
        console.print("No templates yet. Add one with `templates add <file>`.")
        return
    table = Table("Id", "Name", "Category", "Type", "Versions", "Changed")
    for listed in templates:
        template = service.get(listed.id)
        name = escape(template.name) + (" [dim](archived)[/dim]" if template.archived else "")
        table.add_row(
            template.id[:8],
            name,
            escape(template.category or "-"),
            template.file_type.value.upper(),
            str(len(template.versions)),
            template.updated_at.astimezone().strftime("%Y-%m-%d %H:%M"),
        )
    console.print(table)


@app.command("rename")
def rename(
    template: str = _TEMPLATE, name: str = typer.Argument(..., help="The new name.")
) -> None:
    """Give a template a new name."""
    _change(lambda service: service.rename(template, name), "Renamed to")


@app.command("category")
def category(
    template: str = _TEMPLATE,
    value: str = typer.Argument("", help="The category. Leave it out to clear it."),
) -> None:
    """File a template under a category, or clear it."""
    _change(lambda service: service.set_category(template, value or None), "Category set for")


@app.command("duplicate")
def duplicate(
    template: str = _TEMPLATE,
    name: str = typer.Option(None, "--name", help='The copy\'s name. Defaults to "<name> (copy)".'),
) -> None:
    """Make a separate template from a copy of this one's latest file."""
    _change(lambda service: service.duplicate(template, name), "Made")


@app.command("archive")
def archive(template: str = _TEMPLATE) -> None:
    """Hide a template from the list. It is kept, and its projects still open."""
    _change(lambda service: service.archive(template), "Archived")


@app.command("unarchive")
def unarchive(template: str = _TEMPLATE) -> None:
    """Put an archived template back in the list."""
    _change(lambda service: service.unarchive(template), "Back in the list:")


@app.command("version")
def version(
    template: str = _TEMPLATE,
    file: Path = typer.Argument(..., help="The new file, of the same type."),
) -> None:
    """Add a new version of a template. Earlier versions are kept."""
    with _reported():
        service = _service()
        added = service.add_version(template, file)
        owner = service.get(added.template_id)
    console.print(f"[bold]{escape(owner.name)}[/bold] is at version {added.number}.")


@app.command("fields")
def fields(
    template: str = _TEMPLATE,
    version_number: int = typer.Option(
        None, "--version", help="Which version. Defaults to the latest."
    ),
) -> None:
    """The fields found in a template: what each one is and every place it sits."""
    with _reported():
        found = _service().find(template)
        chosen = (
            found.latest
            if version_number is None
            else next((v for v in found.versions if v.number == version_number), None)
        )
        if chosen is None:
            raise TemplateNotFoundError(f"{found.name} has no version {version_number}")
    if not chosen.fields:
        console.print(f"No fields found in {escape(found.name)} (version {chosen.number}).")
        return
    table = Table("Field", "Kind", "Where it is", title=f"{found.name}, version {chosen.number}")
    for item in chosen.fields:
        kind = item.kind.value + (f" ({', '.join(item.columns)})" if item.columns else "")
        if item.leave_blank:
            kind += ", left blank"
        # A marker like "[Full Name]" is escaped so rich prints it rather than
        # reading it as markup; the context's dim styling is markup on purpose.
        places = "\n".join(
            f"{location.part.value}: {escape(location.marker)}"
            + (f"  [dim]({escape(location.context)})[/dim]" if location.context else "")
            for location in item.locations
        )
        table.add_row(escape(item.key), escape(kind), places)
    console.print(table)
    console.print(f"{len(chosen.fields)} fields.")


@app.command("profile")
def profile(
    template: str = _TEMPLATE,
    again: bool = typer.Option(
        False, "--again", help="Analyse it again (keeps your edits unless --force)."
    ),
    force: bool = typer.Option(False, "--force", help="With --again: replace your edits too."),
) -> None:
    """What the template expects (TF18): its kind, sections, and each field's label,
    whether it is required, what goes in it and how much room it has."""
    with _reported():
        service = _service()
        chosen = service.analyse(template, force=force) if again else service.profile(template)
    made = chosen.profile
    if made is None:
        console.print("No profile yet. Make one with `templates profile <template> --again`.")
        return
    by = "the model" if made.made_by == "model" else "rules"
    edited = ", edited by you" if made.edited else ""
    console.print(f"[bold]{escape(made.document_type or 'Template')}[/bold] (by {by}{edited})")
    if made.summary:
        console.print(escape(made.summary))
    for section in made.sections:
        purpose = f" [dim]- {escape(section.purpose)}[/dim]" if section.purpose else ""
        console.print(f"[bold]{escape(section.title)}[/bold]{purpose}: {', '.join(section.keys)}")
    table = Table("Field", "Label", "Required", "Expects")
    for item in chosen.fields:
        hints = made.fields.get(item.key)
        expects = []
        if hints and hints.hint:
            expects.append(hints.hint)
        if hints and hints.one_line:
            expects.append("one line")
        if hints and hints.max_words:
            expects.append(f"<= {hints.max_words} words")
        if hints and hints.max_items:
            expects.append(f"<= {hints.max_items} items")
        table.add_row(
            escape(item.key),
            escape(item.label),
            "yes" if item.required else "no",
            escape("; ".join(expects)),
        )
    console.print(table)


@app.command("save-copy")
def save_copy(
    template: str = _TEMPLATE,
    out: Path = typer.Option(..., "--out", help="Folder to save the template file to."),
) -> None:
    """Save the template file itself, empty fields and all, to hand to others to fill."""
    with _reported():
        saved = _service().save_copy(template, out)
    console.print(f"Saved {escape(str(saved))}.")


@app.command("extract")
def extract(
    template: str = _TEMPLATE,
    out: Path = typer.Option(..., "--out", help="Folder to save the blank to."),
) -> None:
    """Save a clean, empty copy to send to people who fill it in by hand: each blank
    shows its name in brackets, like [Full name]."""
    with _reported():
        saved = _service().extract_blank(template, out)
    console.print(f"Saved {escape(str(saved))}, ready to send.")


@app.command("generate")
def generate(
    description: str = typer.Argument(
        ..., help='What you need: "a proposal template for an FYP project".'
    ),
    save: bool = typer.Option(False, "--save", help="Save the first draft without asking."),
    answers: str = typer.Option(
        None, "--answers", help='Answers to its questions, or "just make it".'
    ),
) -> None:
    """Draft a template from a description (TF34). Refine it by typing what to change;
    /save puts it in the library, /quit leaves without saving."""
    from offline_analyzer.bootstrap import build_container

    generator = build_container().generator
    if generator is None:
        console.print("[red]Generating templates needs a language model, and none is here.[/red]")
        raise typer.Exit(1)
    with _reported():
        draft = generator.draft(description, answers)
        if draft.questions:
            for question in draft.questions:
                console.print(
                    f"- {escape(question.question)} "
                    f"[dim](default: {escape(question.default)})[/dim]"
                )
            reply = "just make it" if save else typer.prompt("Your answers", default="just make it")
            draft = generator.draft(description, reply)
    _show_draft(draft)
    while not save:
        line = typer.prompt("Change, /save or /quit", default="/save").strip()
        if line in ("/quit", "/q"):
            console.print("Not saved.")
            return
        if line == "/save":
            break
        with _reported():
            draft = generator.refine(draft, line)
        _show_draft(draft)
    with _reported():
        template = generator.save(draft)
    console.print(f"Saved [bold]{escape(template.name)}[/bold] ({template.id[:8]}).")


def _show_draft(draft: Draft) -> None:
    structure = draft.structure
    if structure is None:
        return
    console.print(
        f"[bold]{escape(structure.title)}[/bold] ({escape(structure.category or 'no category')})"
    )
    for section in structure.sections:
        keys = [f.key for f in section.fields] + [f"{t.key} (table)" for t in section.tables]
        console.print(f"  {escape(section.heading)}: {escape(', '.join(keys))}")
    console.print(f"{len(draft.found)} fields found in the draft.")
    if draft.missing or draft.extra:
        console.print(
            f"[yellow]Not found as declared:[/yellow] missing {draft.missing}, extra {draft.extra}"
        )


@app.command("batch")
def batch(
    template: str = _TEMPLATE,
    records: Path = typer.Argument(..., help="A .csv or .xlsx: a header row, one record a row."),
    out: Path = typer.Option(..., "--out", help="Folder to write the documents to."),
) -> None:
    """Fill a template once per record (TF28). A row that cannot be filled is reported
    and skipped; the others are still written."""
    from offline_analyzer.bootstrap import build_container

    with _reported():
        report = build_container().batch.run(
            template,
            records,
            out,
            on_progress=lambda done, total, _detail: console.print(f"{done}/{total}", end="\r"),
        )
    console.print(f"Wrote {len(report.written)} of {report.total} documents to {out}.")
    for number, why in report.skipped:
        console.print(f"[yellow]Row {number} skipped:[/yellow] {escape(why)}")
    if report.unknown_columns:
        console.print("Columns not used: " + escape(", ".join(report.unknown_columns)))


@app.command("edit-field")
def edit_field(
    template: str = _TEMPLATE,
    key: str = typer.Argument(..., help="The field's key, as `templates profile` lists it."),
    label: str = typer.Option(None, "--label", help="A readable name for it."),
    required: bool = typer.Option(None, "--required/--optional", help="Must it be filled?"),
    hint: str = typer.Option(None, "--hint", help="What goes in it, in a few words."),
    max_words: int = typer.Option(
        None, "--max-words", help="The most words that fit (0: no limit)."
    ),
    max_items: int = typer.Option(
        None, "--max-items", help="The most items that fit (0: no limit)."
    ),
) -> None:
    """Correct the template's profile for one field. The conversation then asks by it."""
    with _reported():
        _service().edit_field(
            template,
            key,
            label=label,
            required=required,
            hint=hint,
            max_words=max_words,
            max_items=max_items,
        )
    console.print(f"Changed {escape(key)}.")


def _change(action: Callable[[TemplateService], Template], verb: str) -> None:
    with _reported():
        template = action(_service())
    console.print(f"{verb} [bold]{escape(template.name)}[/bold] ({template.id[:8]}).")
