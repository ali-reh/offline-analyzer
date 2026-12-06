"""Understanding a template once, when it comes in (TF18).

TF7's reader finds where the fields are; the profile says what they are: what kind
of document the template is, its sections and what each is for, a readable label for
each field, whether it is required, what goes in it and how much room it has. It is
made once per template version and kept with it -- never per project -- and the user
can edit it. The conversation (TF10) then asks by the profile's labels and hints.

With a language model the model reads the template's outline and fields and answers
in a fixed JSON shape; code keeps only fields the reader found, so the model cannot
add one. Without a model, the profile is read by rules: sections from the headings,
one line for a table cell or a header.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any

from offline_analyzer.core.models import (
    FieldKind,
    FieldPart,
    FieldProfile,
    SectionProfile,
    TemplateField,
    TemplateProfile,
)
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.prompts.loader import render

logger = logging.getLogger(__name__)


def schema_for(fields: Sequence[TemplateField]) -> dict[str, Any]:
    keys = [item.key for item in fields]
    return {
        "type": "object",
        "properties": {
            "document_type": {"type": "string"},
            "summary": {"type": "string"},
            "sections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "purpose": {"type": "string"},
                        "keys": {"type": "array", "items": {"type": "string", "enum": keys}},
                    },
                    "required": ["title", "purpose", "keys"],
                },
            },
            "fields": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "enum": keys},
                        "label": {"type": "string"},
                        "required": {"type": "boolean"},
                        "hint": {"type": "string"},
                        "one_line": {"type": "boolean"},
                        "max_words": {"type": "integer"},
                        "max_items": {"type": "integer"},
                    },
                    "required": ["key", "label", "required", "hint", "one_line"],
                },
            },
        },
        "required": ["document_type", "summary", "sections", "fields"],
    }


class TemplateProfiler:
    """Makes a profile for a template version's fields, from its outline."""

    def __init__(
        self,
        model: LanguageModel | None = None,
        *,
        max_tokens: int = 4096,
        think: bool = False,
    ) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._think = think

    @property
    def uses_model(self) -> bool:
        return self._model is not None

    def profile(
        self,
        fields: Sequence[TemplateField],
        outline: str,
        headings: dict[str, str] | None = None,
    ) -> tuple[TemplateProfile, list[TemplateField]]:
        """The profile, and the fields with the profile's labels and required flags
        on them. A model reply that is not usable falls back to the rules."""
        basic = rule_profile(fields, headings)
        if self._model is None or not fields:
            return basic, list(fields)
        reply = self._ask(fields, outline)
        if reply is None:
            return basic, list(fields)
        return _from_reply(reply, fields, basic)

    def _ask(self, fields: Sequence[TemplateField], outline: str) -> dict[str, Any] | None:
        assert self._model is not None
        listed = "\n".join(f"- {item.key} ({item.kind.value}, {_where(item)})" for item in fields)
        prompt = render("template_profile", outline=outline[:12_000], fields=listed)
        for _attempt in range(2):
            try:
                raw = self._model.chat(
                    single_turn(prompt),
                    json_schema=schema_for(fields),
                    max_tokens=self._max_tokens,
                    temperature=0.0,
                    think=self._think,
                )
            except Exception:  # an upload never fails for want of a profile
                logger.warning(
                    "Template profile: the model failed; reading by rules", exc_info=True
                )
                return None
            try:
                reply = json.loads(raw)
            except ValueError:
                logger.info("Template profile reply was not JSON; asking again")
                continue
            if isinstance(reply, dict):
                return reply
        return None


def rule_profile(
    fields: Sequence[TemplateField], headings: dict[str, str] | None = None
) -> TemplateProfile:
    """A profile read without a model: a section for each heading the fields sit
    under (from the reader, `field_headings`), one line for a field in a table cell,
    a header or a footer."""
    sections: dict[str, SectionProfile] = {}
    for item in fields:
        title = (headings or {}).get(item.key) or "Top"
        sections.setdefault(title, SectionProfile(title=title)).keys.append(item.key)
    profiles = {
        item.key: FieldProfile(
            key=item.key,
            one_line=item.kind in (FieldKind.TEXT, FieldKind.DATE)
            and any(
                location.part in (FieldPart.TABLE, FieldPart.HEADER, FieldPart.FOOTER)
                for location in item.locations
            ),
        )
        for item in fields
    }
    return TemplateProfile(sections=list(sections.values()), fields=profiles)


def _from_reply(
    reply: dict[str, Any], fields: Sequence[TemplateField], basic: TemplateProfile
) -> tuple[TemplateProfile, list[TemplateField]]:
    known = {item.key: item for item in fields}
    said = {
        entry["key"]: entry
        for entry in reply.get("fields") or []
        if isinstance(entry, dict) and entry.get("key") in known
    }
    profiles: dict[str, FieldProfile] = {}
    labelled: list[TemplateField] = []
    for item in fields:
        entry = said.get(item.key)
        if entry is None:
            profiles[item.key] = basic.fields[item.key]
            labelled.append(item)
            continue
        repeated = item.kind in (FieldKind.LIST, FieldKind.TABLE_ROW)
        profiles[item.key] = FieldProfile(
            key=item.key,
            hint=_text(entry.get("hint"))[:200],
            one_line=bool(entry.get("one_line")) or basic.fields[item.key].one_line,
            max_words=_count(entry.get("max_words")),
            max_items=_count(entry.get("max_items")) if repeated else None,
        )
        required = entry.get("required")
        label = _text(entry.get("label"))[:80]
        if not label or (_arabic(item.label) and not _arabic(label)):
            # An Arabic template keeps its Arabic labels: qwen3:14b answered the
            # Arabic CV's in English although asked for the template's language.
            label = item.label
        labelled.append(
            item.model_copy(
                update={
                    "label": label,
                    "required": required if isinstance(required, bool) else item.required,
                }
            )
        )
    sections = []
    placed: set[str] = set()
    for entry in reply.get("sections") or []:
        if not isinstance(entry, dict) or not _text(entry.get("title")):
            continue
        keys = [k for k in entry.get("keys") or [] if k in known and k not in placed]
        placed.update(keys)
        sections.append(
            SectionProfile(
                title=_text(entry.get("title")), purpose=_text(entry.get("purpose")), keys=keys
            )
        )
    profile = TemplateProfile(
        document_type=_text(reply.get("document_type"))[:80],
        summary=_text(reply.get("summary"))[:400],
        sections=sections or basic.sections,
        fields=profiles,
        made_by="model",
    )
    return profile, labelled


def _arabic(text: str) -> bool:
    return any(0x0600 <= ord(character) <= 0x06FF for character in text)


def _where(item: TemplateField) -> str:
    return ", ".join(sorted({location.part.value for location in item.locations})) or "body"


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
