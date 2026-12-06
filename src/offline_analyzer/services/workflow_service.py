"""Multi-template workflows (TF31): one set of approved facts fills several
templates -- a CV and its cover letter -- and a value corrected in one can be pushed
to the others.

Projects are linked by a shared workflow id. Starting another template "together
with" a project creates a linked project on that template, with the same sources,
and fills every field that matches one of the first project's values (by key or
label, "email" also matching "email address"). Facts the user had confirmed stay
confirmed.

Pushing is never automatic: `push_preview` says which linked documents hold that
field and what they hold now, and `push` changes only the ones the user chose.
Locked fields are left alone.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from offline_analyzer.core.models import FieldStatus, FillProject, TemplateField
from offline_analyzer.core.ports import ProjectRepository
from offline_analyzer.services.project_service import ProjectService
from offline_analyzer.services.user_profile import same_field


@dataclass(frozen=True)
class PushTarget:
    project_id: str
    project_name: str
    key: str
    current: object


class WorkflowService:
    def __init__(self, projects: ProjectService, repository: ProjectRepository) -> None:
        self._projects = projects
        self._repository = repository

    def linked(self, project_ref: str) -> list[FillProject]:
        """The other projects filled from the same facts, newest first."""
        project = self._projects.open(project_ref)
        if project.workflow_id is None:
            return []
        return [
            p
            for p in self._repository.list_projects(limit=10_000)
            if p.workflow_id == project.workflow_id and p.id != project.id
        ]

    def start_together(self, project_ref: str, template_ref: str) -> FillProject:
        """A project on another template, linked to this one and filled from it."""
        first = self._projects.open(project_ref)
        if first.workflow_id is None:
            first = self._repository.save(
                first.model_copy(update={"workflow_id": uuid.uuid4().hex})
            )
        started = self._projects.start(template_ref).project
        started = self._repository.save(
            started.model_copy(update={"workflow_id": first.workflow_id})
        )
        for source in first.sources:
            copy = source.model_copy(update={"id": uuid.uuid4().hex, "project_id": started.id})
            self._repository.add_source(copy)
        fields = self._projects.fields(self._projects.open(started.id))
        confirmed = []
        for key, value in first.values.items():
            if value.status in (FieldStatus.MISSING, FieldStatus.UNCERTAIN) or value.value in (
                None,
                "",
                [],
            ):
                continue
            target = same_field(key, _label(self._projects, first, key), fields)
            if target is None:
                continue
            try:
                self._projects.set_value(started.id, target.key, value.value)
            except (ValueError, KeyError):
                continue  # a value that does not fit the other template's field
            if value.approved:
                confirmed.append(target.key)
        self._projects.approve_values(started.id, confirmed)
        return self._projects.open(started.id)

    def push_preview(self, project_ref: str, key: str) -> list[PushTarget]:
        """Linked documents whose matching field holds something else."""
        project = self._projects.open(project_ref)
        value = project.values.get(key)
        if value is None or value.value in (None, "", []):
            return []
        label = _label(self._projects, project, key)
        targets = []
        for other in self.linked(project.id):
            opened = self._projects.open(other.id)
            match = same_field(key, label, self._projects.fields(opened))
            if match is None:
                continue
            held = opened.values.get(match.key)
            if held is not None and held.locked:
                continue
            if held is None or held.value != value.value:
                targets.append(
                    PushTarget(opened.id, opened.name, match.key, held.value if held else None)
                )
        return targets

    def push(self, project_ref: str, key: str, project_ids: Sequence[str]) -> list[str]:
        """Set the value in the chosen linked documents. Returns their names."""
        project = self._projects.open(project_ref)
        value = project.values[key].value
        chosen = set(project_ids)
        done = []
        for target in self.push_preview(project.id, key):
            if target.project_id in chosen:
                self._projects.set_value(target.project_id, target.key, value)  # type: ignore[arg-type]
                done.append(target.project_name)
        return done


def _label(projects: ProjectService, project: FillProject, key: str) -> str:
    fields: list[TemplateField] = projects.fields(project)
    return next((f.label for f in fields if f.key == key), key)
