"""A reusable profile of the user's own facts (TF29): name, contact details,
education -- saved from values the user approved in a project, offered when the next
project starts, and never filled in without the user accepting it.

A profile entry is keyed like a template field, so "full_name" in a CV and "Full
name" in a cover letter find the same entry (matched by key or label, any case). It
is the user's word, so a value taken from the profile is theirs, with no source, and
still has to be confirmed like anything else the user types.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from offline_analyzer.core.models import (
    FieldContent,
    FieldStatus,
    ProfileEntry,
    ProjectStatus,
    TemplateField,
)
from offline_analyzer.core.ports import UserProfileRepository
from offline_analyzer.services.project_service import ProjectService


@dataclass(frozen=True)
class Suggestion:
    """A profile entry that fits an empty field of a project."""

    key: str
    label: str
    value: FieldContent
    entry: str


class UserProfileService:
    def __init__(self, repository: UserProfileRepository, projects: ProjectService) -> None:
        self._repository = repository
        self._projects = projects

    # --- the profile ----------------------------------------------------------------

    def entries(self) -> list[ProfileEntry]:
        return self._repository.entries()

    def set(self, key: str, label: str, value: FieldContent) -> ProfileEntry:
        """Add or change an entry by hand (Settings)."""
        if not str(label).strip() or value in (None, "", []):
            raise ValueError("A profile entry needs a name and a value")
        return self._repository.save(
            ProfileEntry(key=_match_key(key or label), label=" ".join(label.split()), value=value)
        )

    def delete(self, key: str) -> bool:
        return self._repository.delete(key)

    def clear(self) -> int:
        return self._repository.clear()

    # --- from and to projects -----------------------------------------------------------

    def save_from_project(
        self, project_ref: str, keys: Sequence[str] | None = None
    ) -> list[ProfileEntry]:
        """Keep the project's approved facts in the profile: the values the user
        confirmed, or all of them once the whole project is approved. `keys` narrows
        it to those fields. Prose (a profile summary, a letter body) is left out: it
        belongs to one document, not to the person."""
        project = self._projects.open(project_ref)
        approved_project = project.status is ProjectStatus.APPROVED
        saved = []
        for item in self._projects.fields(project):
            if keys is not None and item.key not in keys:
                continue
            value = project.values.get(item.key)
            if (
                value is None
                or value.status is FieldStatus.MISSING
                or value.value in (None, "", [])
            ):
                continue
            if not (value.approved or approved_project) or item.kind.value == "paragraph":
                continue
            saved.append(
                self._repository.save(
                    ProfileEntry(key=_match_key(item.key), label=item.label, value=value.value)
                )
            )
        return saved

    def suggestions(self, project_ref: str) -> list[Suggestion]:
        """Profile entries for the project's fields that have no value yet. Offered,
        never filled: `accept` fills the ones the user picks."""
        project = self._projects.open(project_ref)
        entries = {e.key: e for e in self._repository.entries()}
        offered = []
        for item in self._projects.fields(project):
            if item.leave_blank:
                continue
            current = project.values.get(item.key)
            if current is not None and current.status is not FieldStatus.MISSING:
                continue
            entry = _entry_for(item, entries)
            if entry is not None and _fits(item, entry.value):
                offered.append(Suggestion(item.key, item.label, entry.value, entry.key))
        return offered

    def accept(self, project_ref: str, keys: Sequence[str]) -> list[str]:
        """Fill the chosen suggestions, as the user's own values."""
        chosen = {s.key: s for s in self.suggestions(project_ref) if s.key in keys}
        for suggestion in chosen.values():
            self._projects.set_value(project_ref, suggestion.key, suggestion.value)
        return list(chosen)


def _match_key(text: str) -> str:
    return re.sub(r"[\W_]+", "_", text.casefold()).strip("_")


#: Words that name the same fact in different templates: "email" and "email address",
#: "phone" and "phone number".
_SAME = re.compile(r"_(address|number|no|num)$")


def same_field(key: str, label: str, fields: Sequence[TemplateField]) -> TemplateField | None:
    """The field among `fields` that holds the same fact as (key, label), matched the
    way profile entries are: by key or label, "email" also "email address"."""
    wanted = {_match_key(key), _match_key(label)}
    wanted |= {_SAME.sub("", w) for w in wanted}
    for item in fields:
        if item.leave_blank:
            continue
        mine = {_match_key(item.key), _match_key(item.label)}
        if wanted & (mine | {_SAME.sub("", m) for m in mine}):
            return item
    return None


def _entry_for(item: TemplateField, entries: dict[str, ProfileEntry]) -> ProfileEntry | None:
    by_core = {_SAME.sub("", key): entry for key, entry in entries.items()}
    for text in (item.key, item.label):
        key = _match_key(text)
        found = entries.get(key) or by_core.get(_SAME.sub("", key))
        if found is not None:
            return found
    return None


def _fits(item: TemplateField, value: FieldContent) -> bool:
    """A list for a list field, rows for a table, text for the rest."""
    if item.kind.value == "table_row":
        return isinstance(value, list) and all(isinstance(v, dict) for v in value)
    if item.kind.value == "list":
        return isinstance(value, list)
    return isinstance(value, str)
