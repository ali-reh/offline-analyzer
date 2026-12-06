"""The template library (TF6): adding templates, keeping their versions, and the
housekeeping the Templates screen offers -- rename, category, duplicate, archive.

The file a person uploads is only ever read. It is copied into
data/templates/<template id>/ and the copy is what every later step opens, so moving
or editing the original afterwards changes nothing here. Nothing is ever deleted: a
template is archived, and a project started from it can always reopen its file.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from offline_analyzer.core.errors import TemplateNotFoundError, UnsupportedFileTypeError
from offline_analyzer.core.models import (
    FieldContent,
    FieldProfile,
    FileType,
    MarkerStyle,
    Template,
    TemplateField,
    TemplateProfile,
    TemplateStructure,
    TemplateVersion,
)
from offline_analyzer.core.ports import TemplateFieldReader, TemplateRepository
from offline_analyzer.services.template_profile import TemplateProfiler

#: What can be stored as a template. DOCX is filled; PDF is kept as a reference and
#: previewed (D1), and filled once it is a form (TF33).
TEMPLATE_TYPES = {".docx": FileType.DOCX, ".pdf": FileType.PDF}

#: The shortest id prefix accepted for a template, as git accepts a short hash.
_MIN_PREFIX = 4


@dataclass(frozen=True)
class AddedTemplate:
    template: Template
    #: True when exactly this file was already in the library: nothing was copied,
    #: and `template` is the one it already belongs to.
    duplicate: bool = False


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class TemplateService:
    def __init__(
        self,
        repository: TemplateRepository,
        data_folder: Callable[[], Path],
        reader: TemplateFieldReader | None = None,
        profiler: TemplateProfiler | None = None,
        styler: Callable[[Path, str | None], object] | None = None,
    ) -> None:
        """`data_folder` is asked on every call rather than once: Settings can point
        the app at another library while it runs, and the files go with it.
        `reader` finds each stored file's fields (TF7); without one, a template is
        stored with none."""
        self._repository = repository
        self._data_folder = data_folder
        self._reader = reader
        #: Makes each version's profile when it comes in (TF18). Without one, the
        #: profile is read by rules.
        self._profiler = profiler or TemplateProfiler()
        #: Gives a Word file the person's house style before it is handed over.
        self._styler = styler

    # --- adding -------------------------------------------------------------

    def add(
        self, source: Path, *, name: str | None = None, category: str | None = None
    ) -> AddedTemplate:
        """Store `source` as a new template, unless this exact file is already in
        the library, in which case that template is returned and nothing is copied."""
        file_type = _file_type(source)
        sha256 = sha256_of(source)
        existing = self._repository.version_by_hash(sha256)
        if existing is not None:
            return AddedTemplate(self.get(existing.template_id), duplicate=True)
        template = Template(
            name=_clean(name) or source.stem, category=_clean(category), file_type=file_type
        )
        version = self._store(template.id, 1, source, sha256)
        added = self._repository.add(template, version)
        self._read_fields(added.versions[0])
        return AddedTemplate(self.get(added.id))

    def add_version(self, ref: str, source: Path) -> TemplateVersion:
        """A new file for an existing template, kept beside the old ones. The same
        file as one of its versions adds nothing and returns that version."""
        template = self.find(ref)
        if _file_type(source) is not template.file_type:
            raise UnsupportedFileTypeError(
                f"{source.name} is not a {template.file_type.value.upper()} like {template.name}"
            )
        sha256 = sha256_of(source)
        same = next((v for v in template.versions if v.sha256 == sha256), None)
        if same is not None:
            return same
        number = max(v.number for v in template.versions) + 1
        added = self._repository.add_version(self._store(template.id, number, source, sha256))
        return self._read_fields(added)

    def _read_fields(self, version: TemplateVersion) -> TemplateVersion:
        """Find and keep a stored version's fields, once, when it comes in: listing
        or opening a template then needs no file read."""
        if self._reader is None:
            return version
        fields = self._reader.read(self.file(version))
        profile, fields = self._analyse(version, fields)
        self._repository.save_fields(version.id, fields)
        self._repository.save_profile(version.id, profile)
        return version.model_copy(update={"fields": fields, "profile": profile})

    def _analyse(
        self, version: TemplateVersion, fields: list[TemplateField]
    ) -> tuple[TemplateProfile, list[TemplateField]]:
        assert self._reader is not None
        path = self.file(version)
        return self._profiler.profile(
            fields, self._reader.outline(path), self._reader.headings(path, fields)
        )

    # --- the profile (TF18) --------------------------------------------------------

    def profile(self, ref: str) -> TemplateVersion:
        """The latest version, with its profile and its fields' labels."""
        latest = self.find(ref).latest
        if latest is None:
            raise TemplateNotFoundError(f"{ref} has no file")
        return latest

    def analyse(self, ref: str, *, force: bool = False) -> TemplateVersion:
        """Make the latest version's profile again (the model may now be there).
        A profile the user edited is kept unless `force`."""
        version = self.profile(ref)
        if self._reader is None:
            return version
        if version.profile is not None and version.profile.edited and not force:
            return version
        fields = self._reader.read(self.file(version))
        profile, fields = self._analyse(version, fields)
        self._repository.save_fields(version.id, fields)
        self._repository.save_profile(version.id, profile)
        return version.model_copy(update={"fields": fields, "profile": profile})

    def edit_field(
        self,
        ref: str,
        key: str,
        *,
        label: str | None = None,
        required: bool | None = None,
        hint: str | None = None,
        max_words: int | None = None,
        max_items: int | None = None,
    ) -> TemplateVersion:
        """The user's correction to one field of the profile. It applies to projects
        started on this version from now on, and to the conversation in any project
        on it: the chat asks by the label and hint."""
        version = self.profile(ref)
        item = next((f for f in version.fields if f.key == key), None)
        if item is None:
            raise KeyError(f"{key!r} is not a field of this template")
        changes: dict[str, object] = {}
        if label is not None and label.strip():
            changes["label"] = " ".join(label.split())
        if required is not None:
            changes["required"] = required
        fields = [f.model_copy(update=changes) if f.key == key else f for f in version.fields]
        profile = version.profile or TemplateProfile()
        current = profile.fields.get(key, FieldProfile(key=key))
        update: dict[str, object] = {}
        if hint is not None:
            update["hint"] = " ".join(hint.split())
        if max_words is not None:
            update["max_words"] = max_words or None
        if max_items is not None:
            update["max_items"] = max_items or None
        profile = profile.model_copy(
            update={
                "fields": {**profile.fields, key: current.model_copy(update=update)},
                "edited": True,
            }
        )
        self._repository.save_fields(version.id, fields)
        self._repository.save_profile(version.id, profile)
        return version.model_copy(update={"fields": fields, "profile": profile})

    def duplicate(self, ref: str, name: str | None = None) -> Template:
        """A new template from another's latest version: its file, copied into a
        folder of its own, and the fields found in it. The two then change apart."""
        original = self.find(ref)
        latest = original.latest
        if latest is None:
            raise TemplateNotFoundError(f"{original.name} has no file to duplicate")
        copy = Template(
            name=_clean(name) or f"{original.name} (copy)",
            category=original.category,
            file_type=original.file_type,
        )
        version = self._store(copy.id, 1, self.file(latest), latest.sha256)
        added = self._repository.add(copy, version)
        if latest.fields:
            self._repository.save_fields(added.versions[0].id, latest.fields)
        if latest.profile is not None:  # understood once: the copy needs no model call
            self._repository.save_profile(added.versions[0].id, latest.profile)
        return self.get(added.id)

    def _store(self, template_id: str, number: int, source: Path, sha256: str) -> TemplateVersion:
        relative = Path("templates") / template_id / f"v{number}{source.suffix.lower()}"
        target = self._data_folder() / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        # Read, never moved: the upload stays exactly as the person left it.
        shutil.copyfile(source, target)
        return TemplateVersion(
            template_id=template_id,
            number=number,
            path=relative,
            sha256=sha256,
            original_name=source.name,
        )

    # --- housekeeping -------------------------------------------------------

    def rename(self, ref: str, name: str) -> Template:
        cleaned = _clean(name)
        if not cleaned:
            raise ValueError("A template needs a name")
        return self._update(ref, name=cleaned)

    def set_category(self, ref: str, category: str | None) -> Template:
        return self._update(ref, category=_clean(category))

    def archive(self, ref: str) -> Template:
        return self._update(ref, archived=True)

    def unarchive(self, ref: str) -> Template:
        return self._update(ref, archived=False)

    def _update(self, ref: str, **changes: object) -> Template:
        template = self.find(ref)
        self._repository.save(template.model_copy(update=changes))
        return self.get(template.id)

    # --- reading ------------------------------------------------------------

    def list_templates(
        self, *, category: str | None = None, include_archived: bool = False
    ) -> list[Template]:
        return self._repository.list_templates(
            category=_clean(category), include_archived=include_archived
        )

    def get(self, template_id: str) -> Template:
        template = self._repository.get(template_id)
        if template is None:
            raise TemplateNotFoundError(f"No template with id {template_id}")
        return template

    def find(self, ref: str) -> Template:
        """A template by its id, the start of its id, or its name, archived or not:
        what a person types at a terminal. Several matches is an error, not a pick."""
        wanted = ref.strip()
        exact = self._repository.get(wanted)
        if exact is not None:
            return exact
        candidates = self._repository.list_templates(include_archived=True)
        matches = [t for t in candidates if len(wanted) >= _MIN_PREFIX and t.id.startswith(wanted)]
        if not matches:
            matches = [t for t in candidates if t.name.casefold() == wanted.casefold()]
        if len(matches) > 1:
            names = ", ".join(f"{t.name} ({t.id[:8]})" for t in matches)
            raise TemplateNotFoundError(f"{ref!r} matches {len(matches)} templates: {names}")
        if not matches:
            raise TemplateNotFoundError(f"No template called {ref!r}")
        return self.get(matches[0].id)

    def save_copy(self, ref: str, folder: Path) -> Path:
        """The template's latest file, copied into `folder` as it is -- empty fields
        and all -- to hand to others to fill (a proposal template for students). The
        library's copy is only read; an existing file is never overwritten."""
        template = self.find(ref)
        latest = template.latest
        if latest is None:
            raise TemplateNotFoundError(f"{template.name} has no file")
        source = self.file(latest)
        target = _free_name(folder, template.name, source.suffix)
        shutil.copyfile(source, target)
        return target

    def extract_blank(self, ref: str, folder: Path) -> Path:
        """A clean copy to send to people who fill it by hand: each `{{key}}` marker
        becomes its name in brackets ("[Full name]"), a table gets three empty rows to
        write in and a list one empty bullet. Lines to sign and dotted blanks stay as
        they are. A PDF form is copied as it is: its boxes are already fillable."""
        template = self.find(ref)
        latest = template.latest
        if latest is None:
            raise TemplateNotFoundError(f"{template.name} has no file")
        source = self.file(latest)
        if source.suffix.lower() != ".docx" or getattr(self._reader, "fill", None) is None:
            return self.save_copy(template.id, folder)
        return self.extract_file(source, template.name, folder, latest.fields)

    def extract_file(
        self,
        source: Path,
        name: str,
        folder: Path,
        fields: list[TemplateField] | None = None,
    ) -> Path:
        """extract_blank for a DOCX not in the library, such as a draft not saved yet.
        `fields` are read from the file when not given. `source` is only read."""
        fill = getattr(self._reader, "fill", None)
        target = _free_name(folder, f"{name} - to fill", source.suffix)
        if fill is None or self._reader is None:
            shutil.copyfile(source, target)
            return target
        if fields is None:
            fields = self._reader.read(source)
        fill(source, fields, blank_values(fields), target)
        if self._styler is not None:
            self._styler(target, None)
        return target

    def delete(self, ref: str) -> Template:
        """Delete a template for good: its versions and their copies in the data
        folder. The file it was added from is never touched. Documents filled from it
        go first (ProjectService.delete_template does both)."""
        template = self.find(ref)
        self._repository.delete(template.id)
        shutil.rmtree(self._data_folder() / "templates" / template.id, ignore_errors=True)
        return template

    def file(self, version: TemplateVersion) -> Path:
        """Where a version's copy is on this machine."""
        return self._data_folder() / version.path

    def structure_of(self, version: TemplateVersion) -> TemplateStructure | None:
        """The structure the template designer built this version from, kept beside
        its file (v2.structure.json); None for a template that came as a file, or
        when the record cannot be read."""
        sidecar = _sidecar(self.file(version))
        if not sidecar.is_file():
            return None
        try:
            return TemplateStructure.model_validate_json(sidecar.read_text(encoding="utf-8"))
        except ValueError:
            return None

    def keep_structure(self, version: TemplateVersion, structure: TemplateStructure) -> None:
        """Keep the structure a version was built from, so the model can change it
        again later (add or remove fields) rather than the file alone."""
        _sidecar(self.file(version)).write_text(
            structure.model_dump_json(indent=1), encoding="utf-8"
        )


def _sidecar(path: Path) -> Path:
    return path.with_name(f"{path.stem}.structure.json")


#: Rows a table is given in an extracted blank, for people to write in.
BLANK_ROWS = 3

#: Marks shown as they are in a blank: they already look like a place to write.
_KEEP = {MarkerStyle.BLANK_LINE, MarkerStyle.EMPTY_CELL}


def blank_values(fields: list[TemplateField]) -> dict[str, FieldContent | None]:
    """What each field shows in a blank to fill by hand (extract_blank)."""
    values: dict[str, FieldContent | None] = {}
    for item in fields:
        styles = {location.style for location in item.locations}
        if item.kind.value == "table_row":
            empty = [dict.fromkeys(item.columns, "") for _ in range(BLANK_ROWS)]
            values[item.key] = empty if MarkerStyle.PLACEHOLDER_ROW in styles else []
        elif item.kind.value == "list":
            values[item.key] = [""]
        elif styles and styles <= _KEEP:
            values[item.key] = None
        else:
            values[item.key] = f"[{item.label}]"
    return values


def _free_name(folder: Path, name: str, suffix: str) -> Path:
    """`folder/name.suffix`, or "name (2).suffix" and on: nothing is overwritten."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name).strip(" .") or "Template"
    target = folder / f"{stem}{suffix}"
    number = 2
    while target.exists():
        target = folder / f"{stem} ({number}){suffix}"
        number += 1
    return target


def _file_type(source: Path) -> FileType:
    if not source.is_file():
        raise FileNotFoundError(f"No file at {source}")
    file_type = TEMPLATE_TYPES.get(source.suffix.lower())
    if file_type is None:
        kinds = ", ".join(sorted(TEMPLATE_TYPES))
        raise UnsupportedFileTypeError(f"{source.name}: a template has to be one of {kinds}")
    return file_type


def _clean(text: str | None) -> str | None:
    """Spaces collapsed; empty is None, so an empty category is no category."""
    cleaned = " ".join((text or "").split())
    return cleaned or None
