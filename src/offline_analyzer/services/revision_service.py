"""Targeted revisions (TF25): "make the introduction more formal", "add the new
internship", "keep everything else unchanged".

The model is shown the document's fields and the request, and returns edits for the
fields the request names. Code then holds it to that:

- only fields the template has, and never a locked one (TF24);
- "add" keeps every item or row the field already has, the new ones after them;
- any field the model did not return an edit for is not written at all, so it is
  identical, byte for byte, in the next version.

The edited values are the model's wording of what the user asked for, not something a
source says, so they are kept as the user's (no source) and not yet confirmed: the
checklist (TF17) lists them. When the project was approved before the revision and
nothing blocks it after, it is approved again and the next version generated, named
after the request; otherwise the revision waits for the user's approval.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from offline_analyzer.core.errors import NotApprovedError
from offline_analyzer.core.models import (
    FieldContent,
    FieldKind,
    ProjectStatus,
    ProjectVersion,
    TemplateField,
)
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.services.fill_chat_service import field_lines
from offline_analyzer.services.project_service import ProjectService

logger = logging.getLogger(__name__)


@dataclass
class Revision:
    request: str
    #: Fields the revision changed.
    changed: list[str] = field(default_factory=list)
    #: Edits the model returned that were not applied, each with why.
    rejected: list[str] = field(default_factory=list)
    #: The version generated from it; None when it waits for approval.
    version: ProjectVersion | None = None
    #: Why no version was generated, when none was.
    waiting: str | None = None


def schema_for(fields: Sequence[TemplateField]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "edits": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "enum": [f.key for f in fields]},
                        "mode": {"type": "string", "enum": ["replace", "add"]},
                        "value": {"type": "string"},
                        "items": {"type": "array", "items": {"type": "string"}},
                        "rows": {
                            "type": "array",
                            "items": {"type": "object", "additionalProperties": {"type": "string"}},
                        },
                    },
                    "required": ["key", "mode"],
                },
            }
        },
        "required": ["edits"],
    }


class RevisionService:
    def __init__(
        self,
        projects: ProjectService,
        model: LanguageModel,
        *,
        max_tokens: int = 4096,
        think: bool = False,
    ) -> None:
        self._projects = projects
        self._model = model
        self._max_tokens = max_tokens
        self._think = think

    def revise(self, project_ref: str, request: str, *, generate: bool = True) -> Revision:
        if not request.strip():
            raise ValueError("Say what to change")
        project = self._projects.open(project_ref)
        was_approved = project.status is ProjectStatus.APPROVED
        fields = [f for f in self._projects.fields(project) if not f.leave_blank]
        template = self._projects.template_of(project)
        profile = self._projects.profile(project)
        prompt = render(
            "template_revise",
            document=(
                profile.document_type if profile and profile.document_type else template.name
            ),
            fields=field_lines(fields, project, profile),
            request=request.strip(),
        )
        mode = self._projects.mode(project)
        if mode.prompt:  # the document mode's own instructions (TF27)
            prompt += f"\n\nAbout this kind of document ({mode.name}): {mode.prompt}"
        raw = self._model.chat(
            single_turn(prompt),
            json_schema=schema_for(fields),
            max_tokens=self._max_tokens,
            temperature=0.0,
            think=self._think,
        )
        revision = Revision(request=request.strip())
        try:
            edits = json.loads(raw).get("edits") or []
        except (ValueError, AttributeError):
            logger.info("The revision reply was not JSON; nothing changed")
            revision.rejected.append("the model's answer could not be read")
            return revision
        by_key = {f.key: f for f in fields}
        seen: set[str] = set()
        for edit in edits:
            self._apply(project.id, by_key, edit, seen, revision)
        if revision.changed and generate:
            self._generate(project.id, was_approved, revision)
        return revision

    def _apply(
        self,
        project_id: str,
        by_key: dict[str, TemplateField],
        edit: Any,
        seen: set[str],
        revision: Revision,
    ) -> None:
        key = str(edit.get("key", "")) if isinstance(edit, dict) else ""
        item = by_key.get(key)
        if item is None or key in seen:
            revision.rejected.append(f"{key or '?'}: not a field of this document")
            return
        seen.add(key)
        current = self._projects.open(project_id).values.get(key)
        if current is not None and current.locked:
            revision.rejected.append(f"{key} is locked")
            logger.warning("Revision of locked field %s rejected", key)
            return
        try:
            value = _value(item, edit, current.value if current else None)
        except ValueError as why:
            revision.rejected.append(f"{key}: {why}")
            return
        if current is not None and current.value == value:
            return  # nothing to change: written as it is would still be identical
        self._projects.set_value(project_id, key, value)
        revision.changed.append(key)

    def _generate(self, project_id: str, was_approved: bool, revision: Revision) -> None:
        if not was_approved:
            revision.waiting = "Approve the document to generate the revised version."
            return
        try:
            self._projects.approve(project_id)
        except NotApprovedError as why:
            revision.waiting = str(why)
            return
        version = self._projects.generate(project_id)
        name = f"Revised: {revision.request[:40]}"
        revision.version = self._projects.rename_version(project_id, version.number, name)


def _value(item: TemplateField, edit: dict[str, Any], current: Any) -> FieldContent:
    mode = edit.get("mode", "replace")
    if item.kind is FieldKind.LIST:
        items = [str(v).strip() for v in edit.get("items") or [] if str(v).strip()]
        if not items:
            raise ValueError("no items given")
        if mode == "add":
            kept = list(current) if isinstance(current, list) else []
            return kept + [i for i in items if i not in kept]
        return items
    if item.kind is FieldKind.TABLE_ROW:
        rows = [
            {c: str(row.get(c, "")).strip() for c in item.columns}
            for row in edit.get("rows") or []
            if isinstance(row, dict)
        ]
        rows = [row for row in rows if any(row.values())]
        if not rows:
            raise ValueError("no rows given")
        if mode == "add":
            kept = list(current) if isinstance(current, list) else []
            return kept + rows
        return rows
    text = str(edit.get("value") or "").strip()
    if not text:
        raise ValueError("no new text given")
    return text
