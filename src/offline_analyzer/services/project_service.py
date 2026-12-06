"""Fill projects (TF8): a document being filled from a template, and what the user
gives it to fill it from.

A project is pinned to the template version it was started on, so editing the
template later cannot change it under the user. Starting again from an existing
project ("start a new version from it") is a new project on the template's latest
version, carrying over the sources and the values that still have a field to go in;
the old project stays as it was.

Sources are extracted and kept with the project, never imported into the library
(D4): a CV given to a project does not turn up in Documents or Search. A file that
cannot be read is kept with the reason -- a password, a type there is no reader for
-- and the others are read anyway.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from offline_analyzer.core.errors import (
    AnalyzerError,
    ConversionError,
    ModelNotAvailableError,
    NotApprovedError,
    ProjectNotFoundError,
    ProtectedDocumentError,
    UnsupportedFileTypeError,
)
from offline_analyzer.core.models import (
    DocumentPreview,
    ExtractedPage,
    ExtractionResult,
    FieldContent,
    FieldKind,
    FieldStatus,
    FieldValue,
    FillProject,
    ProjectExport,
    ProjectMessage,
    ProjectSource,
    ProjectStatus,
    ProjectVersion,
    SourceKind,
    Template,
    TemplateField,
    TemplateProfile,
    ValueTrace,
)
from offline_analyzer.core.ports import (
    ChartMaker,
    DocumentConverter,
    OutputChecker,
    PageRenderer,
    ProjectRepository,
    TemplateFiller,
)
from offline_analyzer.services.field_extraction import (
    ExtractionReport,
    FieldExtractor,
    SourceText,
)
from offline_analyzer.services.template_modes import DocumentMode, ModeCatalog
from offline_analyzer.services.template_service import TemplateService
from offline_analyzer.services.template_validation import (
    CheckItem,
    Severity,
    TemplateValidator,
)
from offline_analyzer.services.version_compare import (
    Comparison,
    compare_fields,
    compare_paragraphs,
)

logger = logging.getLogger(__name__)

#: Reads one source file the way the import would, without importing it.
ReadSource = Callable[[Path], ExtractionResult]

_MIN_PREFIX = 4

#: The writing styles a project can be given (TF10).
STYLES = ("formal", "neutral", "concise")


@dataclass
class SourceUpdate:
    """What bringing a document up to date from new sources did (TF30)."""

    #: Empty fields the new sources filled.
    filled: list[str] = field(default_factory=list)
    #: Lists and tables that gained items: key -> how many.
    added: dict[str, int] = field(default_factory=dict)
    #: Fields where the new sources say something else: now uncertain, to ask.
    asked: list[str] = field(default_factory=list)
    #: Locked fields the new sources had something for, left alone.
    locked: list[str] = field(default_factory=list)

    def say(self, labels: dict[str, str]) -> str:
        parts = []
        if self.filled:
            parts.append(
                "Filled from the new source: " + ", ".join(labels[k] for k in self.filled) + "."
            )
        for key, count in self.added.items():
            parts.append(f"Added {count} to {labels[key]}.")
        if self.asked:
            parts.append(
                "The new source says something else for "
                + ", ".join(labels[k] for k in self.asked)
                + ". Which is right?"
            )
        if self.locked:
            parts.append(
                "Left as you locked them: " + ", ".join(labels[k] for k in self.locked) + "."
            )
        return " ".join(parts)


@dataclass(frozen=True)
class VersionEntry:
    """One line of a project's version history (TF20)."""

    version: ProjectVersion
    #: Fields whose value differs from the version before.
    changed: list[str]


@dataclass(frozen=True)
class StartedProject:
    project: FillProject
    #: Values of the project it was started from that the new template version has
    #: no field for, so they were left behind. Empty for a fresh start.
    dropped: list[str] = field(default_factory=list)


class ProjectService:
    def __init__(
        self,
        projects: ProjectRepository,
        templates: TemplateService,
        read_source: ReadSource,
        data_folder: Callable[[], Path],
        extractor: FieldExtractor | None = None,
        filler: TemplateFiller | None = None,
        converter: DocumentConverter | None = None,
        validator: TemplateValidator | None = None,
        renderer: PageRenderer | None = None,
        checker: OutputChecker | None = None,
        check_pages: bool = True,
        modes: ModeCatalog | None = None,
        charts: ChartMaker | None = None,
        styler: Callable[[Path, str | None], object] | None = None,
    ) -> None:
        """`extractor` finds values in the sources (TF9); None on a machine with no
        language model, where everything else still works."""
        self._projects = projects
        self._templates = templates
        self._read_source = read_source
        self._data_folder = data_folder
        self._extractor = extractor
        self._filler = filler
        self._converter = converter
        self._validator = validator or TemplateValidator()
        self._renderer = renderer
        self._checker = checker
        #: Counting pages converts the template and the output: two LibreOffice runs.
        self._check_pages = check_pages
        #: Gives each generated document the person's house style (HouseStyles.apply),
        #: so its Word file and the PDF made from it look the way they chose.
        self._styler = styler
        #: Document modes (TF27). Without a catalog, every project is "general".
        self._modes = modes
        self._charts = charts

    # --- starting ---------------------------------------------------------------

    def existing(self, template_ref: str) -> list[FillProject]:
        """The projects already started from a template, newest first: what to offer
        when the user picks it -- continue one, or start a new version from it."""
        template = self._templates.find(template_ref)
        return self._projects.list_projects(template_id=template.id)

    def start(
        self, template_ref: str, *, name: str | None = None, from_project: str | None = None
    ) -> StartedProject:
        """A new project on the template's latest version. With `from_project`, the
        sources and values of that project come along (and it stays as it was)."""
        template = self._templates.find(template_ref)
        if not template.fillable:
            raise UnsupportedFileTypeError(
                f"{template.name} is a {template.file_type.value.upper()} with no form "
                "fields: it can be kept and previewed, but only DOCX templates and PDF "
                "forms are filled"
            )
        version = template.latest
        if version is None:
            raise UnsupportedFileTypeError(f"{template.name} has no file to fill")
        earlier = self.open(from_project) if from_project else None
        project = self._projects.create(
            FillProject(
                name=" ".join((name or "").split()) or (earlier.name if earlier else template.name),
                template_id=template.id,
                template_version=version.number,
                style=earlier.style if earlier else None,
            )
        )
        dropped = self._carry_over(earlier, project, version.fields) if earlier else []
        if earlier is None:  # a fresh project writes in its mode's style (TF27)
            style = self.mode(project).style
            if style in STYLES:
                project = self._projects.save(project.model_copy(update={"style": style}))
        return StartedProject(self._changed(project.id, []), dropped)

    def _carry_over(
        self, earlier: FillProject, project: FillProject, fields: Sequence[TemplateField]
    ) -> list[str]:
        """Copy the earlier project's sources into the new one's folder, and its
        values for the fields the new version still has, each pointing at the copy
        of the source it came from."""
        new_ids: dict[str, str] = {}
        for source in earlier.sources:
            copied = ProjectSource(
                project_id=project.id,
                kind=source.kind,
                name=source.name,
                sha256=source.sha256,
                pages=source.pages,
                error=source.error,
            )
            if source.path is not None:
                copied.path = self._store_file(project.id, copied.id, self._file(source.path))
            new_ids[source.id] = self._projects.add_source(copied).id
        keys = {item.key for item in fields}
        dropped = []
        for key, value in earlier.values.items():
            if key not in keys:
                dropped.append(key)
                continue
            source_id = new_ids.get(value.source_id) if value.source_id else None
            self._projects.set_value(project.id, value.model_copy(update={"source_id": source_id}))
        return dropped

    # --- sources ----------------------------------------------------------------

    def add_files(self, project_ref: str, paths: Sequence[Path]) -> list[ProjectSource]:
        """Copy each file into the project and read it. One that cannot be read is
        kept with the reason, and the rest are still read."""
        project = self.open(project_ref)
        added = []
        for path in paths:
            source = ProjectSource(project_id=project.id, name=path.name)
            try:
                source.sha256 = _sha256(path)
                source.path = self._store_file(project.id, source.id, path)
                source.pages = self._read(path)
            except (OSError, AnalyzerError) as exc:
                source.error = _why(path, exc)
                logger.info("Source %s not read: %s", path.name, source.error)
            added.append(self._projects.add_source(source))
        return added

    def add_text(self, project_ref: str, text: str, name: str = "Pasted text") -> ProjectSource:
        """Text the user pasted or typed, kept as a source of its own."""
        project = self.open(project_ref)
        if not text.strip():
            raise ValueError("There is no text to add")
        return self._projects.add_source(
            ProjectSource(
                project_id=project.id,
                kind=SourceKind.PASTED,
                name=" ".join(name.split()) or "Pasted text",
                pages=[ExtractedPage(number=1, text=text.strip())],
            )
        )

    def remove_source(self, project_ref: str, source_id: str) -> bool:
        """Values found in it go back to missing (the repository does that in the
        same transaction). Its copy stays on disk until the project is deleted."""
        project = self.open(project_ref)
        source = next((s for s in project.sources if s.id == source_id), None)
        if source is None:
            return False
        removed = self._projects.remove_source(source_id)
        cited = [k for k, v in project.values.items() if v.source_id == source_id]
        self._changed(project.id, cited and [source.name])
        return removed

    def _read(self, path: Path) -> list[ExtractedPage]:
        result = self._read_source(path)
        if not result.full_text.strip():
            raise _NothingRead(f"No text could be read from {path.name}")
        return result.pages

    def _store_file(self, project_id: str, source_id: str, path: Path) -> Path:
        relative = Path("projects") / project_id / "sources" / f"{source_id[:8]}-{path.name}"
        target = self._data_folder() / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        # Read, never moved: the user's file stays where and as it was.
        shutil.copyfile(path, target)
        return relative

    def _file(self, relative: Path) -> Path:
        return self._data_folder() / relative

    # --- finding values ---------------------------------------------------------

    def extract(self, project_ref: str) -> ExtractionReport:
        """Find every field's value in the project's sources and keep it.

        What the user typed, approved or locked is theirs and is never replaced; the
        report's `kept` names those fields. Sources that could not be read are left
        out. A value the sources do not hold is never stored (field_extraction.py).
        """
        if self._extractor is None:
            raise ModelNotAvailableError(
                "Finding values needs a language model, and none is available here"
            )
        project = self.open(project_ref)
        pages = [
            SourceText(source.id, source.name, page.number, page.text)
            for source in project.sources
            if source.error is None
            for page in source.pages
        ]
        report = self._extractor.extract(self.fields(project), pages)
        changed = []
        for key, value in report.values.items():
            current = project.values.get(key)
            if current is not None and (
                current.status is FieldStatus.USER_ENTERED or current.approved or current.locked
            ):
                report.kept.append(key)
                continue
            if current is None or _content(current) != _content(value):
                changed.append(key)
            self._projects.set_value(project.id, value)
        self._changed(project.id, changed)
        return report

    # --- recurring updates (TF30) -----------------------------------------------

    def new_sources(self, project_ref: str) -> list[ProjectSource]:
        """Sources added since the latest generated version: what an update reads."""
        project = self.open(project_ref)
        versions = self._projects.versions(project.id)
        if not versions:
            return []
        since = versions[-1].created_at
        return [s for s in project.sources if s.added_at > since and s.error is None]

    def update_from(self, project_ref: str, source_ids: Sequence[str]) -> SourceUpdate:
        """A finished document brought up to date from new sources only: the fields
        those sources give are re-extracted and nothing else is touched.

        - A field that was empty takes the new value.
        - A list or table gains the new items or rows after the ones it has (a new
          job is added to the experience; the old ones stay as they were).
        - A field that held something else is not overwritten: it becomes
          uncertain, with both values, so the checklist and the conversation ask
          which is right. A locked field is never touched.
        The conversation gets a message saying what changed and what is asked.
        """
        if self._extractor is None:
            raise ModelNotAvailableError(
                "Finding values needs a language model, and none is available here"
            )
        project = self.open(project_ref)
        wanted = set(source_ids)
        pages = [
            SourceText(source.id, source.name, page.number, page.text)
            for source in project.sources
            if source.id in wanted and source.error is None
            for page in source.pages
        ]
        if not pages:
            raise ValueError("None of those sources could be read")
        fields = {item.key: item for item in self.fields(project)}
        report = self._extractor.extract(list(fields.values()), pages)
        update = SourceUpdate()
        for key, new in report.values.items():
            if new.status is FieldStatus.MISSING or key not in fields:
                continue
            current = project.values.get(key)
            if current is not None and current.locked:
                update.locked.append(key)
                continue
            if current is None or current.status is FieldStatus.MISSING or _empty(current):
                self._projects.set_value(project.id, new)
                update.filled.append(key)
            elif fields[key].kind in (FieldKind.LIST, FieldKind.TABLE_ROW):
                have = list(current.value) if isinstance(current.value, list) else []
                more = (
                    [i for i in new.value or [] if i not in have]
                    if isinstance(new.value, list)
                    else []
                )
                if more:
                    self._projects.set_value(
                        project.id,
                        current.model_copy(update={"value": have + more, "approved": False}),
                    )
                    update.added[key] = len(more)
            elif (
                new.value is not None
                and _said(current.value).casefold().split() != _said(new.value).casefold().split()
            ):
                said = [_said(current.value), _said(new.value)]
                self._projects.set_value(
                    project.id,
                    FieldValue(key=key, status=FieldStatus.UNCERTAIN, candidates=said),
                )
                update.asked.append(key)
        changed = update.filled + list(update.added) + update.asked
        self._changed(project.id, changed)
        if changed or update.locked:
            labels = {k: f.label for k, f in fields.items()}
            self._projects.append_message(
                project.id, ProjectMessage(role="assistant", content=update.say(labels))
            )
        return update

    # --- values -----------------------------------------------------------------

    def fill_blanks(self, project_ref: str, how: str) -> list[str]:
        """Every empty field filled with stand-ins, for a document with nothing to
        write it from (Ali, 2026-11-03): "placeholders" -- the field's name in
        brackets, "[Full name]" -- or "fillers" -- lorem ipsum text, today's date.
        Locked, filled and to-be-signed fields are left alone. Returns the keys
        filled."""
        if how not in BLANKS:
            raise ValueError(f"Fill with placeholders or fillers, not {how!r}")
        project = self.open(project_ref)
        filled = []
        for item in self.fields(project):
            held = project.values.get(item.key)
            if item.leave_blank or (held is not None and held.locked):
                continue
            if held is not None and held.status is not FieldStatus.MISSING and held.value:
                continue
            self.set_value(project.id, item.key, _stand_in(item, how))
            filled.append(item.key)
        return filled

    def set_value(self, project_ref: str, key: str, value: FieldContent) -> FieldValue:
        """What the user typed for a field. It replaces whatever was found for it,
        and is the user's word, so it needs no source."""
        project = self.open(project_ref)
        template_field = next((f for f in self.fields(project) if f.key == key), None)
        if template_field is None:
            raise KeyError(f"{key!r} is not a field of this template")
        current = project.values.get(key)
        if current is not None and current.locked:
            raise PermissionError(f"{key} is locked; unlock it to change it")
        saved = FieldValue(
            key=key, value=_checked(template_field, value), status=FieldStatus.USER_ENTERED
        )
        self._projects.set_value(project.id, saved)
        unchanged = current is not None and _content(current) == _content(saved)
        self._changed(project.id, [] if unchanged else [key])
        return saved

    def approve_values(self, project_ref: str, keys: Sequence[str]) -> list[str]:
        """Mark fields as confirmed by the user, as they are now. A field with no value
        has nothing to confirm and is skipped. Returns the keys approved."""
        project = self.open(project_ref)
        approved = []
        for key in keys:
            current = project.values.get(key)
            if current is None or current.status is FieldStatus.MISSING or current.approved:
                continue
            self._projects.set_value(project.id, current.model_copy(update={"approved": True}))
            approved.append(key)
        self._changed(project.id, [])
        return approved

    def lock(self, project_ref: str, keys: Sequence[str], *, locked: bool = True) -> list[str]:
        """Lock fields (TF24): no edit, no extraction and no chat update changes them
        until they are unlocked. Only a field with a value is locked. Returns the keys
        whose lock changed."""
        project = self.open(project_ref)
        known = {item.key for item in self.fields(project)}
        changed = []
        for key in keys:
            if key not in known:
                raise KeyError(f"{key!r} is not a field of this template")
            current = project.values.get(key)
            if current is None or current.status is FieldStatus.MISSING:
                continue
            if current.locked != locked:
                self._projects.set_value(project.id, current.model_copy(update={"locked": locked}))
                changed.append(key)
        return changed

    def lock_approved(self, project_ref: str) -> list[str]:
        """Lock every field the user has confirmed."""
        project = self.open(project_ref)
        return self.lock(project.id, [k for k, v in project.values.items() if v.approved])

    def set_style(self, project_ref: str, style: str | None) -> FillProject:
        """The way the user wants the document written: formal, neutral or concise."""
        if style not in (None, *STYLES):
            raise ValueError(f"A style is one of {', '.join(STYLES)}")
        project = self.open(project_ref)
        if style == project.style:
            return project
        self._projects.save(project.model_copy(update={"style": style}))
        return self._changed(project.id, ["style"])

    # --- generating (TF12) -------------------------------------------------------

    def generate(self, project_ref: str) -> ProjectVersion:
        """Fill the approved values into a new copy of the template: the project's next
        version, data/projects/<id>/versions/v<n>.docx, named "Draft <n>".

        Only an approved project is generated (require_approved). The template file is
        only read. What was filled in is kept with the version, so two versions can be
        compared field by field later.
        """
        if self._filler is None:
            raise UnsupportedFileTypeError("This build cannot fill templates")
        project = self.require_approved(project_ref)
        template = self.template_of(project)
        version = next(v for v in template.versions if v.number == project.template_version)
        values = {
            key: value.value
            for key, value in project.values.items()
            if value.status in (FieldStatus.FOUND, FieldStatus.USER_ENTERED)
        }
        number = len(self._projects.versions(project.id)) + 1
        suffix = self._templates.file(version).suffix.lower()  # .docx, or .pdf (TF33)
        relative = Path("projects") / project.id / "versions" / f"v{number}{suffix}"
        self._filler.fill(
            self._templates.file(version), version.fields, values, self._file(relative)
        )
        if self._charts is not None:  # a bar chart under each chart-data table
            self._charts.add(self._file(relative), version.fields, values)
        if self._styler is not None and suffix == ".docx":
            self._styler(self._file(relative), project.id)
        issues = []
        if self._checker is not None and suffix == ".pdf":  # a filled PDF form (TF33)
            labels = {item.key: item.label for item in self.fields(project)}
            # What the form itself already has (a font it never embedded) is not
            # something filling it did, so it is not reported.
            own = {
                i.message for i in self._checker.check_pdf(self._templates.file(version), {}, {})
            }
            found = self._checker.check_pdf(self._file(relative), values, labels)
            issues = [i for i in found if i.message not in own]
        elif self._checker is not None:
            usable = self._converter is not None and not self._converter.unavailable()
            convert = self._converter.to_pdf if usable and self._converter else None
            issues = self._checker.check_docx(
                self._templates.file(version),
                self._file(relative),
                self.fields(project),
                values,
                to_pdf=convert if self._check_pages else None,
            )
        return self._projects.add_version(
            ProjectVersion(
                project_id=project.id,
                number=number,
                name=f"Draft {number}",
                path=relative,
                sha256=_sha256(self._file(relative)),
                values={k: v for k, v in project.values.items() if k in values},
                issues=issues,
            )
        )

    # --- version history (TF20) -------------------------------------------------

    def history(self, project_ref: str) -> list[VersionEntry]:
        """The generated versions, oldest first, each with the fields whose value
        differs from the version before it (all of them for the first)."""
        entries = []
        previous: ProjectVersion | None = None
        for version in self.versions(project_ref):
            before = previous.values if previous else {}
            keys = sorted(set(before) | set(version.values))
            changed = [
                k
                for k in keys
                if k not in before
                or k not in version.values
                or _content(before[k]) != _content(version.values[k])
            ]
            entries.append(VersionEntry(version, changed))
            previous = version
        return entries

    def rename_version(self, project_ref: str, number: int, name: str) -> ProjectVersion:
        """Call a version what the user calls it: "Final", "Sent to HR"."""
        version = self._version(project_ref, number)
        cleaned = " ".join(name.split())
        if not cleaned:
            raise ValueError("A version needs a name")
        self._projects.rename_version(version.id, cleaned)
        return version.model_copy(update={"name": cleaned})

    def restore(self, project_ref: str, number: int) -> ProjectVersion:
        """Make an old version the latest again: a NEW version with its file and
        values, and the project's values set back to them. Nothing is deleted, so
        a restore is undone by restoring the version that was latest before it."""
        project = self.open(project_ref)
        old = self._version(project.id, number)
        latest = len(self._projects.versions(project.id)) + 1
        relative = Path("projects") / project.id / "versions" / f"v{latest}{old.path.suffix}"
        target = self._file(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._file(old.path), target)
        for value in old.values.values():
            self._projects.set_value(project.id, value)
        # The values the version was generated from were approved then.
        self._projects.save(
            self.open(project.id).model_copy(
                update={"status": ProjectStatus.APPROVED, "reopened_by": None}
            )
        )
        return self._projects.add_version(
            ProjectVersion(
                project_id=project.id,
                number=latest,
                name=f"Restored from {old.name}",
                path=relative,
                sha256=old.sha256,
                values=old.values,
                restored_from=old.number,
            )
        )

    def undo_restore(self, project_ref: str) -> ProjectVersion:
        """Undo the last restore: the version that was latest before it, restored."""
        versions = self.versions(project_ref)
        if len(versions) < 2 or versions[-1].restored_from is None:
            raise ValueError("The latest version is not a restore; there is nothing to undo")
        return self.restore(project_ref, versions[-2].number)

    def compare(self, project_ref: str, older: int, newer: int | None = None) -> Comparison:
        """Two versions side by side (TF26): each field's value, and the files'
        paragraphs with what was added, removed and changed. `newer` defaults to the
        latest version."""
        project = self.open(project_ref)
        versions = self._projects.versions(project.id)
        if not versions:
            raise ValueError(f"{project.name} has no versions to compare")
        a = self._version(project.id, older)
        b = versions[-1] if newer is None else self._version(project.id, newer)
        text_of = self._checker.text if self._checker is not None else (lambda _path: "")
        return Comparison(
            older=a,
            newer=b,
            fields=compare_fields(self.fields(project), a, b),
            paragraphs=compare_paragraphs(text_of(self._file(a.path)), text_of(self._file(b.path))),
        )

    def _version(self, project_ref: str, number: int) -> ProjectVersion:
        project = self.open(project_ref)
        found = next((v for v in self._projects.versions(project.id) if v.number == number), None)
        if found is None:
            raise ValueError(f"{project.name} has no version {number}")
        return found

    # --- preview (TF21) ----------------------------------------------------------

    def preview(self, project_ref: str, number: int | None = None) -> DocumentPreview:
        """A version's pages as images, drawn from a PDF made by the same converter as
        PDF export, so the preview is the exported PDF page for page. Placeholders
        still empty are highlighted where they are. Refused with the reason, and
        nothing written, when this machine cannot make a PDF."""
        latest = self._projects.versions(self.open(project_ref).id)
        is_form = bool(latest) and latest[-1].path.suffix.lower() == ".pdf"
        if not is_form and (reason := self.pdf_unavailable()):
            raise ConversionError(f"No preview: {reason}")
        if self._renderer is None:
            raise ConversionError("No preview: this build cannot draw pages")
        assert self._converter is not None  # pdf_unavailable said so
        project = self.open(project_ref)
        versions = self._projects.versions(project.id)
        if not versions:
            raise NotApprovedError(f"{project.name} has no generated document to preview yet")
        version = versions[-1] if number is None else self._version(project.id, number)
        folder = self._file(Path("projects") / project.id / "preview" / f"v{version.number}")
        pdf = folder / f"v{version.number}.pdf"
        fields = self.fields(project)
        unfilled = [
            item for item in fields if not item.leave_blank and _empty(version.values.get(item.key))
        ]
        # The generated file has nothing where an empty field is. The preview fills
        # each with its label in brackets, in the same place, and marks that.
        shown = {item.key: f"[{item.label}]" for item in unfilled}
        if not pdf.exists():
            folder.mkdir(parents=True, exist_ok=True)
            source = self._file(version.path)
            if unfilled and self._filler is not None:
                source = folder / f"v{version.number}{version.path.suffix}"
                template = self.template_of(project)
                pinned = next(v for v in template.versions if v.number == project.template_version)
                values = {k: v.value for k, v in version.values.items() if not _empty(v)}
                for item in unfilled:
                    values[item.key] = _placeholder(item, shown[item.key])
                self._filler.fill(self._templates.file(pinned), fields, values, source)
            self._converter.to_pdf(source, pdf)
        pages = self._renderer.render(pdf, folder, list(shown.values()))
        return DocumentPreview(
            project_id=project.id,
            version_number=version.number,
            pdf=pdf,
            pages=pages,
            unfilled=[item.key for item in unfilled],
        )

    # --- exporting (TF13) --------------------------------------------------------

    def pdf_unavailable(self) -> str | None:
        """Why PDF export is off on this machine, with how to turn it on; None when it
        works. The screen disables the PDF choice with this as its reason."""
        if self._converter is None:
            return "This build has no PDF converter. DOCX export works."
        return self._converter.unavailable()

    def export(
        self,
        project_ref: str,
        folder: Path,
        *,
        version: int | None = None,
        formats: Sequence[str] = ("docx",),
    ) -> list[ProjectExport]:
        """Write a generated version into `folder` as DOCX and/or PDF, and record it.

        The version inside the project is only read: exporting never moves or
        changes it. PDF is refused up front, with the reason, when this machine
        cannot make one -- nothing is half-written. An existing file is never
        overwritten: the new one gets " (2)", " (3)" ... after its name.
        """
        project = self.open(project_ref)
        wanted = list(dict.fromkeys(f.lower() for f in formats))
        unknown = [f for f in wanted if f not in ("docx", "pdf")]
        if unknown or not wanted:
            raise ValueError(f"Export as docx or pdf, not {', '.join(unknown) or 'nothing'}")
        versions = self._projects.versions(project.id)
        is_form = bool(versions) and versions[-1].path.suffix.lower() == ".pdf"
        if is_form and "docx" in wanted:
            raise ValueError("A PDF form is exported as a PDF, not a DOCX")
        if "pdf" in wanted and not is_form and (reason := self.pdf_unavailable()):
            raise ConversionError(reason)
        if not versions:
            raise NotApprovedError(
                f"{project.name} has no generated document yet; generate it first"
            )
        chosen = (
            versions[-1]
            if version is None
            else next((v for v in versions if v.number == version), None)
        )
        if chosen is None:
            raise ValueError(f"{project.name} has no version {version}")
        source = self._file(chosen.path)
        folder.mkdir(parents=True, exist_ok=True)
        stem = _file_name(f"{project.name} - {chosen.name}")
        written = []
        for kind in wanted:
            target = _free_path(folder / f"{stem}.{kind}")
            if kind == "docx" or source.suffix.lower() == ".pdf":
                shutil.copyfile(source, target)
            else:
                assert self._converter is not None  # pdf_unavailable said so
                self._converter.to_pdf(source, target)
                self._check_pdf(project, chosen, target)
            written.append(
                self._projects.add_export(
                    ProjectExport(
                        project_id=project.id,
                        version_number=chosen.number,
                        format=kind,  # type: ignore[arg-type]
                        path=target,
                    )
                )
            )
        return written

    def _check_pdf(self, project: FillProject, version: ProjectVersion, pdf: Path) -> None:
        """Read an exported PDF back (TF22) and add what is wrong to the version.
        Its page count is held to the preview's, when one was drawn of a version
        with every field filled (the preview's PDF is then the same document)."""
        if self._checker is None:
            return
        labels = {item.key: item.label for item in self.fields(project)}
        values = {k: v.value for k, v in version.values.items()}
        folder = Path("projects") / project.id / "preview" / f"v{version.number}"
        preview = self._file(folder / f"v{version.number}.pdf")
        filled = not any(_empty(v) for v in version.values.values())
        expected = self._checker.page_count(preview) if preview.exists() and filled else None
        found = self._checker.check_pdf(pdf, values, labels, expected_pages=expected)
        kept = [i for i in version.issues if not i.check.startswith("pdf_")]
        self._projects.set_issues(version.id, kept + found)

    def exports(self, project_ref: str) -> list[ProjectExport]:
        """What was exported from a project, where and when, oldest first."""
        return self._projects.exports(self.open(project_ref).id)

    # --- traceability (TF23) ----------------------------------------------------

    def trace(self, project_ref: str, key: str) -> ValueTrace:
        """Where a field's value came from: the source, the page and the words, found
        on that page. A value the user gave has no source and says so: it is never
        shown as if a document had confirmed it."""
        project = self.open(project_ref)
        if key not in {item.key for item in self.fields(project)}:
            raise KeyError(f"{key!r} is not a field of this template")
        value = project.values.get(key)
        if value is None or value.status is FieldStatus.MISSING:
            return ValueTrace(key=key, origin="missing")
        if value.status is FieldStatus.UNCERTAIN:
            return ValueTrace(key=key, origin="disagree")
        source = next((s for s in project.sources if s.id == value.source_id), None)
        if value.status is FieldStatus.USER_ENTERED or source is None:
            return ValueTrace(key=key, origin="yours")
        page = next((p for p in source.pages if p.number == value.page), None)
        text = page.text if page else ""
        return ValueTrace(
            key=key,
            origin="found",
            source_name=source.name,
            page=value.page,
            quote=value.quote,
            page_text=text,
            span=_find(text, value.quote or ""),
            file=self._file(source.path) if source.path else None,
        )

    # --- approval (TF11) ---------------------------------------------------------

    def open_fields(self, project: FillProject) -> list[str]:
        """Required fields still missing or uncertain: what keeps a project a draft.
        A line signed by hand is filled after printing, so it never does."""
        return [
            item.key
            for item in self.fields(project)
            if item.required and not item.leave_blank and _unsettled(project.values.get(item.key))
        ]

    def checklist(self, project_ref: str) -> list[CheckItem]:
        """What to settle before approving (TF17): blocking items first, then
        warnings. Each names its field and the question to ask about it."""
        project = self.open(project_ref)
        rules = self.mode(project).checks(self.profile(project))
        items = self._validator.with_rules(*rules).check(self.fields(project), project)
        versions = self._projects.versions(project.id)
        if versions:
            latest = versions[-1]
            labels = {item.key: item.label for item in self.fields(project)}
            items += [
                CheckItem(
                    issue.key,
                    labels.get(issue.key, "Document"),
                    Severity.WARNING,
                    f"output:{issue.check}",
                    f"{latest.name}: {issue.message}",
                    f"In {latest.name}: {issue.message} What should change?",
                )
                for issue in latest.issues
            ]
        return items

    def ask_in_chat(self, project_ref: str, item: CheckItem) -> ProjectMessage:
        """ "Back to chat": the checklist item's question, put into the conversation
        as the assistant's turn, so the user's next message answers it."""
        project = self.open(project_ref)
        message = ProjectMessage(role="assistant", content=item.question)
        self._projects.append_message(project.id, message)
        return message

    def approve(self, project_ref: str) -> FillProject:
        """The user approves the whole project for generation. Refused while a
        required field is open, or any blocking checklist item (TF17), naming them."""
        project = self._changed(self.open(project_ref).id, [])
        still_open = self.open_fields(project)
        if still_open:
            raise NotApprovedError(
                f"{project.name} cannot be approved yet: {', '.join(still_open)} still "
                "missing or uncertain"
            )
        blocking = [item for item in self.checklist(project.id) if item.blocking]
        if blocking:
            raise NotApprovedError(
                f"{project.name} cannot be approved yet: "
                + " ".join(item.message for item in blocking)
            )
        approved = project.model_copy(
            update={"status": ProjectStatus.APPROVED, "reopened_by": None}
        )
        return self._projects.save(approved)

    def require_approved(self, project_ref: str) -> FillProject:
        """The one gate generation passes (TF12, TF13, the CLI and the screens): the
        project, if approved; otherwise an error saying why not."""
        project = self.open(project_ref)
        if project.status is ProjectStatus.APPROVED:
            return project
        why = (
            f" since {project.reopened_by} changed"
            if project.reopened_by
            else f": {', '.join(self.open_fields(project))} still open"
            if project.status is ProjectStatus.DRAFT
            else ""
        )
        raise NotApprovedError(f"{project.name} is not approved{why}; approve it first")

    def _changed(self, project_id: str, what: Sequence[str]) -> FillProject:
        """After any change: an approved project that changed is ready again, with
        what changed recorded; one not approved is draft or ready by its fields."""
        project = self.open(project_id)
        reopened: str | None
        status = ProjectStatus.DRAFT if self.open_fields(project) else ProjectStatus.READY
        if project.status is ProjectStatus.APPROVED:
            if not what:
                return project
            # Ready again -- or a draft, if the change left a required field empty.
            reopened = ", ".join(what)
        else:
            reopened = project.reopened_by
        if (status, reopened) == (project.status, project.reopened_by):
            return project
        return self._projects.save(
            project.model_copy(update={"status": status, "reopened_by": reopened})
        )

    def template_of(self, project: FillProject) -> Template:
        return self._templates.get(project.template_id)

    def mode(self, project: FillProject) -> DocumentMode:
        """The document mode the project's template is (TF27)."""
        template = self.template_of(project)
        if self._modes is None:
            return DocumentMode(id="general", name="General")
        return self._modes.for_template(template.name, template.category, self.profile(project))

    def profile(self, project: FillProject) -> TemplateProfile | None:
        """What the template version the project is pinned to expects (TF18)."""
        template = self._templates.get(project.template_id)
        version = next(v for v in template.versions if v.number == project.template_version)
        return version.profile

    def fields(self, project: FillProject) -> list[TemplateField]:
        """The fields of the template version the project is pinned to."""
        template = self._templates.get(project.template_id)
        version = next(v for v in template.versions if v.number == project.template_version)
        return version.fields

    # --- reading ----------------------------------------------------------------

    def open(self, project_ref: str) -> FillProject:
        """A project by its id, the start of its id, or its name, with its sources
        and values. Several matches is an error, not a pick."""
        wanted = project_ref.strip()
        exact = self._projects.get(wanted)
        if exact is not None:
            return exact
        listed = self._projects.list_projects(limit=10_000)
        matches = [p for p in listed if len(wanted) >= _MIN_PREFIX and p.id.startswith(wanted)]
        if not matches:
            matches = [p for p in listed if p.name.casefold() == wanted.casefold()]
        if len(matches) > 1:
            names = ", ".join(f"{p.name} ({p.id[:8]})" for p in matches)
            raise ProjectNotFoundError(f"{project_ref!r} matches {len(matches)} projects: {names}")
        if not matches:
            raise ProjectNotFoundError(f"No project called {project_ref!r}")
        found = self._projects.get(matches[0].id)
        if found is None:  # deleted between the listing and now
            raise ProjectNotFoundError(f"No project called {project_ref!r}")
        return found

    def messages(self, project_ref: str) -> list[ProjectMessage]:
        """The project's conversation, oldest first, as it was left (TF16 reopens it)."""
        return self._projects.messages(self.open(project_ref).id)

    def versions(self, project_ref: str) -> list[ProjectVersion]:
        """The documents generated from the project, oldest first."""
        return self._projects.versions(self.open(project_ref).id)

    # --- deleting ---------------------------------------------------------------

    def rename(self, project_ref: str, name: str) -> FillProject:
        """A filled document's new name (Ali, 2026-11-05: every artifact can be
        renamed). Its versions keep the names they were generated under."""
        cleaned = " ".join(name.split())
        if not cleaned:
            raise ValueError("A document needs a name.")
        project = self.open(project_ref)
        return self._projects.save(project.model_copy(update={"name": cleaned}))

    def delete(self, project_ref: str) -> FillProject:
        """Delete a filled document for good: its sources' copies, values,
        conversation, versions and their files. Files saved elsewhere (exports) and
        the files it was filled from are never touched."""
        project = self.open(project_ref)
        self._projects.delete(project.id)
        shutil.rmtree(self._file(Path("projects") / project.id), ignore_errors=True)
        return project

    def delete_version(self, project_ref: str, number: int) -> ProjectVersion:
        """Delete one generated version and its file. The project and its values stay."""
        version = self._version(project_ref, number)
        self._projects.delete_version(version.id)
        self._file(version.path).unlink(missing_ok=True)
        return version

    def delete_template(self, template_ref: str) -> int:
        """Delete a template and every document filled from it. Returns how many
        documents went with it."""
        template = self._templates.find(template_ref)
        documents = self._projects.list_projects(template_id=template.id, limit=10_000)
        for project in documents:
            self.delete(project.id)
        self._templates.delete(template.id)
        return len(documents)

    def list_projects(self, template_ref: str | None = None) -> list[FillProject]:
        template_id = self._templates.find(template_ref).id if template_ref else None
        return self._projects.list_projects(template_id=template_id)


def _file_name(text: str) -> str:
    """A file name any of Windows, macOS and Linux accepts, from a project's name."""
    cleaned = "".join("-" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in text)
    return " ".join(cleaned.split()).strip(" .") or "document"


def _free_path(path: Path) -> Path:
    """`path`, or "name (2).ext", "name (3).ext" ... if something is already there."""
    n = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


def _find(text: str, quote: str) -> tuple[int, int] | None:
    """Where `quote` is in `text`: exactly, or with the spacing and case of a page
    that was extracted with other line breaks."""
    if not quote.strip():
        return None
    start = text.find(quote)
    if start >= 0:
        return start, start + len(quote)
    words = [re.escape(word) for word in quote.split()]
    match = re.search(r"\s+".join(words), text, re.IGNORECASE)
    return (match.start(), match.end()) if match else None


def _placeholder(item: TemplateField, text: str) -> FieldContent:
    """What an empty field shows in the preview, in the shape it takes."""
    if item.kind is FieldKind.LIST:
        return [text]
    if item.kind is FieldKind.TABLE_ROW:
        return [{column: text for column in item.columns[:1]}]
    return text


def _said(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _empty(value: FieldValue | None) -> bool:
    return value is None or value.value in (None, "", [])


def _unsettled(value: FieldValue | None) -> bool:
    return value is None or value.status in (FieldStatus.MISSING, FieldStatus.UNCERTAIN)


def _content(value: FieldValue) -> tuple[object, ...]:
    """What a value says, apart from when and how it was recorded."""
    return (value.value, value.status, tuple(value.candidates))


class _NothingRead(AnalyzerError):
    """A file that opened but held no text: a scan with no OCR to read it."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _why(path: Path, exc: Exception) -> str:
    """The reason in words a person can act on."""
    if isinstance(exc, ProtectedDocumentError):
        return f"{path.name} is password-protected"
    if isinstance(exc, UnsupportedFileTypeError):
        return f"There is no reader for {path.suffix or 'this kind of'} files"
    if isinstance(exc, FileNotFoundError):
        return f"No file at {path}"
    return str(exc) or type(exc).__name__


def _checked(template_field: TemplateField, value: Any) -> FieldContent:
    """The value in the shape its field's kind needs: text for one value, strings
    for a list, one mapping of the field's columns per row for a table row."""
    if template_field.kind is FieldKind.LIST:
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{template_field.key} is a list: give it a list of texts")
        return [v.strip() for v in value if v.strip()]
    if template_field.kind is FieldKind.TABLE_ROW:
        if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
            raise ValueError(f"{template_field.key} is table rows: give one mapping per row")
        columns = set(template_field.columns)
        for row in value:
            unknown = set(row) - columns
            if unknown:
                raise ValueError(f"{template_field.key} has no column {', '.join(sorted(unknown))}")
        return [{c: str(row.get(c, "")).strip() for c in template_field.columns} for row in value]
    if not isinstance(value, str):
        raise ValueError(f"{template_field.key} takes one text")
    return value.strip()


#: The stand-ins fill_blanks writes: the field's name in brackets, or filler text.
BLANKS = ("placeholders", "fillers")

_LOREM = "Lorem ipsum dolor sit amet, consectetur adipiscing elit."
_LOREM_MORE = (
    f"{_LOREM} Sed do eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut "
    "enim ad minim veniam, quis nostrud exercitation ullamco laboris."
)


def _stand_in(item: TemplateField, how: str) -> FieldContent:
    """A field's placeholder ("[Full name]") or filler (lorem ipsum, today's date)."""

    def named(key: str) -> str:
        return key.replace("_", " ").strip().capitalize() or key

    if how == "placeholders":
        if item.kind is FieldKind.LIST:
            return [f"[{item.label}]"]
        if item.kind is FieldKind.TABLE_ROW:
            return [{column: f"[{named(column)}]" for column in item.columns}]
        return f"[{item.label}]"
    if item.kind is FieldKind.LIST:
        return ["Lorem ipsum", "Dolor sit amet", "Consectetur adipiscing"]
    if item.kind is FieldKind.TABLE_ROW:
        return [dict.fromkeys(item.columns, "Lorem ipsum") for _ in range(2)]
    if item.kind is FieldKind.PARAGRAPH:
        return _LOREM_MORE
    if item.kind is FieldKind.DATE:
        return date.today().strftime("%d %B %Y").lstrip("0")
    return "Lorem ipsum"
