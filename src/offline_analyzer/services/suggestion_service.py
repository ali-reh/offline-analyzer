"""Smart suggestions (TF32): the model reviews a filled document and suggests --
missing sections, unclear arguments, dates that do not fit, better wording.

Suggestions are kept apart from the facts: in their own table, shown with their own
pill, and never written into a field or a generated document until the user accepts
one. Accepting a wording suggestion sets that field to the proposed text, as the
user's own (no source, not yet confirmed); the others are notes, accepted or
dismissed. A suggestion for a field that does not exist is dropped, and a locked field
gets no proposed text.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from offline_analyzer.core.models import FieldKind, ProjectSuggestion
from offline_analyzer.core.ports import LanguageModel, SuggestionRepository
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.services.fill_chat_service import field_lines
from offline_analyzer.services.project_service import ProjectService

logger = logging.getLogger(__name__)

KINDS = ("missing_section", "unclear", "dates", "wording")


def _schema(keys: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "suggestions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": list(KINDS)},
                        "key": {"type": "string", "enum": ["", *keys]},
                        "note": {"type": "string"},
                        "proposed": {"type": "string"},
                    },
                    "required": ["kind", "key", "note"],
                },
            }
        },
        "required": ["suggestions"],
    }


class SuggestionService:
    def __init__(
        self,
        projects: ProjectService,
        repository: SuggestionRepository,
        model: LanguageModel,
        *,
        limit: int = 6,
        max_tokens: int = 3072,
    ) -> None:
        self._projects = projects
        self._repository = repository
        self._model = model
        self._limit = limit
        self._max_tokens = max_tokens

    def suggest(self, project_ref: str) -> list[ProjectSuggestion]:
        """Ask for suggestions now; the pending ones from before are replaced."""
        project = self._projects.open(project_ref)
        fields = [f for f in self._projects.fields(project) if not f.leave_blank]
        by_key = {f.key: f for f in fields}
        profile = self._projects.profile(project)
        mode = self._projects.mode(project)
        template = self._projects.template_of(project)
        prompt = render(
            "template_suggest",
            document=(
                profile.document_type if profile and profile.document_type else template.name
            ),
            mode=mode.prompt,
            fields=field_lines(fields, project, profile),
            limit=str(self._limit),
        )
        raw = self._model.chat(
            single_turn(prompt),
            json_schema=_schema(list(by_key)),
            max_tokens=self._max_tokens,
            temperature=0.0,
            think=False,
        )
        try:
            said = json.loads(raw).get("suggestions") or []
        except (ValueError, AttributeError):
            logger.info("Suggestions reply was not JSON; none this time")
            said = []
        made = []
        for item in said[: self._limit]:
            if not isinstance(item, dict) or item.get("kind") not in KINDS:
                continue
            key = str(item.get("key") or "")
            note = " ".join(str(item.get("note") or "").split())
            if (key and key not in by_key) or not note:
                continue
            proposed = str(item.get("proposed") or "").strip() or None
            current = project.values.get(key) if key else None
            if proposed and (
                item["kind"] != "wording"
                or current is None
                or current.locked
                or by_key[key].kind in (FieldKind.LIST, FieldKind.TABLE_ROW)
            ):
                proposed = None  # only text a field can take, never into a locked one
            made.append(
                ProjectSuggestion(
                    project_id=project.id, kind=item["kind"], key=key, note=note, proposed=proposed
                )
            )
        self._repository.replace_pending(project.id, made)
        return made

    def pending(self, project_ref: str) -> list[ProjectSuggestion]:
        project = self._projects.open(project_ref)
        return [s for s in self._repository.suggestions(project.id) if s.status == "pending"]

    def accept(self, suggestion_id: str) -> ProjectSuggestion:
        """The user takes it: a proposed wording goes into its field."""
        suggestion = self._repository.get(suggestion_id)
        if suggestion is None or suggestion.status != "pending":
            raise KeyError("No such suggestion waiting")
        if suggestion.proposed and suggestion.key:
            self._projects.set_value(suggestion.project_id, suggestion.key, suggestion.proposed)
        return self._repository.set_status(suggestion.id, "accepted")

    def dismiss(self, suggestion_id: str) -> ProjectSuggestion:
        suggestion = self._repository.get(suggestion_id)
        if suggestion is None or suggestion.status != "pending":
            raise KeyError("No such suggestion waiting")
        return self._repository.set_status(suggestion.id, "dismissed")
