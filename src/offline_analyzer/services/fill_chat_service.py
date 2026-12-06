"""The guided conversation in a project's workspace (TF10).

The model explains what the template needs on the first turn, then asks only about
what is still missing or uncertain. What the user says changes the fields, not just
the transcript: "my graduation year is 2026" sets the graduation year.

Each turn is routed, not tool-called, so it works on llama_cpp as well as Ollama:

1. the update call (JSON, no reasoning) says what the user's message changes --
   values, confirmations, a writing style. Code then checks every update before it
   is applied: the value has to be in the user's message (or be one of the values
   the sources disagreed on), the field has to exist, and a locked field is never
   changed. A value the user gave is theirs: it is stored as user-entered.
2. the reply call streams the answer through `on_token`, like ChatService.ask. The
   list of what it may ask about is made in code -- missing and uncertain fields not
   approved -- so a field the user already confirmed is not asked about again.

Both turns are saved with the project, so a reopened project has its conversation.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from offline_analyzer.core.models import (
    FieldKind,
    FieldProfile,
    FieldStatus,
    FieldValue,
    FillProject,
    ProjectMessage,
    TemplateField,
    TemplateProfile,
)
from offline_analyzer.core.ports import ChatMessage, LanguageModel, ProjectRepository
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.services.field_extraction import normalise
from offline_analyzer.services.project_service import STYLES, ProjectService

logger = logging.getLogger(__name__)

_ARABIC = re.compile("[" + chr(0x0600) + "-" + chr(0x06FF) + "]")
_LETTER = re.compile(r"[^\W\d_]")

#: Field kinds the chat can set. Table rows are edited in the fields table (TF16) or
#: by a targeted revision (TF25): one sentence rarely holds a whole row.
_CHAT_KINDS = (FieldKind.TEXT, FieldKind.PARAGRAPH, FieldKind.DATE, FieldKind.LIST)


#: "Write the rest for me" with nothing to go on, and made-up sample data chosen:
#: the request the draft is written to (draft_empty).
SAMPLE_REQUEST = (
    "There is no information about the person yet. Fill every empty field with "
    "realistic made-up sample values -- names, dates, places, numbers and text that "
    "fit this kind of document -- so it can be seen filled. They will be replaced "
    "with the real details later."
)

#: The chat's "fill it with a mobile app project about a gym": what the document is
#: about, in the user's words, for draft_empty to write every empty field from.
BRIEF_REQUEST = (
    "Write this document about: {brief}. Fill every empty field with content that fits "
    "it. Where it gives no fact (a name, a date, a number), write a realistic example "
    "for the user to replace."
)


def _drafted(item: TemplateField, said: dict[str, Any]) -> Any:
    """A drafted field's value, in the field's own shape; empty when there is none."""
    if item.kind is FieldKind.LIST:
        return [str(v).strip() for v in said.get("items") or [] if str(v).strip()]
    if item.kind is FieldKind.TABLE_ROW:
        rows = [
            {c: str(row.get(c, "")).strip() for c in item.columns}
            for row in said.get("rows") or []
            if isinstance(row, dict)
        ]
        return [row for row in rows if any(row.values())]
    return str(said.get("value") or "").strip()


def _closed_fields(
    text: str, keys: Mapping[str, object], done: Sequence[str]
) -> list[tuple[str, object]]:
    """The fields whose object a streamed JSON reply has finished: `"key": {...}` with
    its closing brace there, read as JSON. A field still being written is not."""
    closed = []
    for key in keys:
        if key in done:
            continue
        found = re.search('"' + re.escape(key) + r'"\s*:\s*\{', text)
        if found is None:
            continue
        end = _closing(text, found.end() - 1)
        if end is None:
            continue
        try:
            closed.append((key, json.loads(text[found.end() - 1 : end + 1])))
        except ValueError:
            continue
    return closed


def _closing(text: str, start: int) -> int | None:
    """Where the object or list opened at `start` closes, strings and all; None while
    it is still open."""
    depth, in_string, escaped = 0, False, False
    for at in range(start, len(text)):
        char = text[at]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
            if depth == 0:
                return at
    return None


#: Added to every reply whose message changed no field, so the reply can never seem
#: to have filled one.
NOTHING_CHANGED = chr(10) * 2 + (
    "(No field was changed by this message. Fields are set from values you type "
    "here, from your sources with Find values, or with Revise.)"
)


@dataclass
class FillTurn:
    """One turn of the conversation, as the screen or the terminal shows it."""

    reply: str
    #: Fields this turn set from what the user said.
    updated: list[str] = field(default_factory=list)
    #: Fields the user confirmed this turn.
    approved: list[str] = field(default_factory=list)
    #: Updates the model proposed that were not applied, each with why.
    rejected: list[str] = field(default_factory=list)
    style: str | None = None
    #: The user asked the model to fill the fields itself ("fill them").
    fill_asked: bool = False


def language_of(text: str) -> str:
    """The language to reply in: Arabic when most of the letters are, else English."""
    letters = _LETTER.findall(text)
    arabic = sum(bool(_ARABIC.match(c)) for c in letters)
    return "Arabic" if letters and arabic / len(letters) > 0.5 else "English"


class FillChatService:
    def __init__(
        self,
        projects: ProjectService,
        repository: ProjectRepository,
        model: LanguageModel,
        *,
        max_tokens: int = 1024,
        history_turns: int = 6,
        temperature: float | None = None,
        draft_max_tokens: int = 6144,
    ) -> None:
        self._projects = projects
        self._repository = repository
        self.model = model
        self._max_tokens = max_tokens
        self._history_turns = history_turns
        self._temperature = temperature
        self._draft_max_tokens = draft_max_tokens

    def opening(self, project_ref: str, on_token: Callable[[str], None] | None = None) -> FillTurn:
        """The first turn: what the template needs, what is already there, and the
        first questions. Nothing from the user to apply yet."""
        project = self._projects.open(project_ref)
        fields = self._fields(project)
        language = language_of(" ".join(m for f in fields for m in _markers(f)))
        situation = (
            "This is the start of the conversation. Say in two or three sentences what "
            "the template needs and what the user's files already gave, then ask the "
            "first questions."
        )
        reply = self._reply(project, fields, situation, language, [], on_token)
        self._repository.append_message(project.id, ProjectMessage(role="assistant", content=reply))
        return FillTurn(reply=reply, style=project.style)

    def ask(
        self, project_ref: str, message: str, on_token: Callable[[str], None] | None = None
    ) -> FillTurn:
        """One turn: apply what `message` changes, then answer it."""
        if not message.strip():
            raise ValueError("There is no message to answer")
        project = self._projects.open(project_ref)
        history = self._repository.messages(project.id)
        self._repository.append_message(project.id, ProjectMessage(role="user", content=message))
        fields = self._fields(project)
        last_reply = next((m.content for m in reversed(history) if m.role == "assistant"), "")
        turn = self._apply(project, fields, message, last_reply)
        drafted: list[str] = []
        if turn.fill_asked and not turn.updated:
            # "Fill them": the model writes every empty field itself (Ali, 2026-11-03).
            drafted = self.draft_empty(project.id, message)
            turn.updated += drafted

        project = self._projects.open(project.id)
        changed = ", ".join(turn.updated + turn.approved) or "nothing"
        situation = (
            f"The user's last message changed: {changed}."
            + (f" Not applied: {'; '.join(turn.rejected)}." if turn.rejected else "")
            + " Acknowledge what changed in a few words, then ask what is still open."
        )
        if drafted:
            situation = (
                f"You just filled these empty fields with a draft: {', '.join(drafted)}. "
                "Say so in one or two sentences: the values are in the fields table, "
                "examples written in place of facts nobody gave should be replaced, and "
                "the user can correct any of them here. Do not repeat the values."
            )
        turn.reply = self._reply(
            project, fields, situation, language_of(message), [*history, _said(message)], on_token
        )
        if not (turn.updated or turn.approved):
            # Said by code, not the model: qwen3 answered "fill them" with a whole
            # made-up proposal and "all fields are now filled" while none was.
            note = NOTHING_CHANGED
            if on_token is not None:
                on_token(note)
            turn.reply += note
        self._repository.append_message(
            project.id,
            ProjectMessage(
                role="assistant", content=turn.reply, field_updates=turn.updated + turn.approved
            ),
        )
        turn.style = project.style
        return turn

    # --- drafting the empty fields -------------------------------------------------

    def draft_empty(
        self,
        project_ref: str,
        request: str = "Fill in the empty fields",
        *,
        on_field: Callable[[str], None] | None = None,
    ) -> list[str]:
        """The model writes every empty field itself, from the sources and what the
        user said, with examples where no fact is given. The values are the user's to
        check: no source, not confirmed, so the checklist lists them. Locked and
        filled fields are left alone. Returns the keys it filled.

        With `on_field`, the reply is streamed and each field is stored the moment the
        model has finished writing it, then `on_field(key)` is called (on this thread):
        the chat's page fills in as the draft is written (Ali, 2026-11-04: "show me the
        document while it's being edited")."""
        project = self._projects.open(project_ref)
        fields = self._fields(project)
        empty = [
            item
            for item in fields
            if (held := project.values.get(item.key)) is None
            or held.status is FieldStatus.MISSING
            or (held.value in (None, "", []) and not held.locked)
        ]
        if not empty:
            return []
        profile = self._projects.profile(project)
        mode = self._projects.mode(project)
        template = self._projects.template_of(project)
        given = "\n\n".join(
            [
                f"[{source.name}] " + " ".join(page.text for page in source.pages)
                for source in project.sources
                if source.error is None
            ]
            + [
                f"The user said: {m.content}"
                for m in self._repository.messages(project.id)
                if m.role == "user"
            ]
        )[:12_000]
        kind = profile.document_type if profile and profile.document_type else template.name
        prompt = render(
            "template_draft",
            document=kind,
            mode=mode.prompt,
            fields=field_lines(fields, project, profile),
            keys=", ".join(item.key for item in empty),
            given=given or "(nothing yet)",
            request=request,
            language=_template_language(template.name, fields, profile) or language_of(request),
        )
        by_key = {item.key: item for item in empty}
        filled: list[str] = []

        def store(key: str, said: object) -> None:
            item = by_key.get(key)
            if item is None or key in filled or not isinstance(said, dict):
                return
            value = _drafted(item, said)
            if not value:
                return
            try:
                self._projects.set_value(project.id, key, value)
            except (ValueError, KeyError, PermissionError):
                return
            filled.append(key)
            if on_field is not None:
                on_field(key)

        streamed: list[str] = []

        def on_token(piece: str) -> None:
            streamed.append(piece)
            if "}" in piece:  # a field's object may have closed
                for key, said in _closed_fields("".join(streamed), by_key, filled):
                    store(key, said)

        raw = self.model.chat(
            [{"role": "user", "content": prompt}],
            json_schema=_draft_schema(empty),
            max_tokens=self._draft_max_tokens,
            temperature=self._temperature,
            think=False,
            on_token=on_token if on_field is not None else None,
        )
        try:
            reply = json.loads(raw)
        except ValueError:
            logger.info("The draft reply was not JSON; kept what was written before it broke")
            return filled
        for item in empty:
            store(item.key, reply.get(item.key) if isinstance(reply, dict) else None)
        return filled

    # --- 1. what the message changes ---------------------------------------------

    def _apply(
        self, project: FillProject, fields: Sequence[TemplateField], message: str, last_reply: str
    ) -> FillTurn:
        prompt = render(
            "template_chat_update",
            fields=field_lines(fields, project, self._projects.profile(project)),
            last_reply=last_reply or "(none)",
            message=message,
        )
        raw = self.model.chat(
            [{"role": "user", "content": prompt}],
            json_schema=_update_schema(fields),
            max_tokens=self._max_tokens,
            temperature=self._temperature,
            think=False,
        )
        turn = FillTurn(reply="")
        try:
            proposal = json.loads(raw)
        except ValueError:
            logger.info("The update reply was not JSON; nothing applied this turn")
            return turn
        by_key = {item.key: item for item in fields}
        heard = normalise(message)
        for update in proposal.get("updates") or []:
            self._update(project, by_key, update, heard, turn)
        wanted = [k for k in proposal.get("approve") or [] if k in by_key]
        turn.approved = self._projects.approve_values(project.id, wanted)
        turn.fill_asked = bool(proposal.get("fill_empty")) or bool(_FILL.search(message))
        style = str(proposal.get("style") or "")
        if style in STYLES and style != project.style:
            self._projects.set_style(project.id, style)
        return turn

    def _update(
        self,
        project: FillProject,
        by_key: dict[str, TemplateField],
        update: Any,
        heard: str,
        turn: FillTurn,
    ) -> None:
        key = str(update.get("key", "")) if isinstance(update, dict) else ""
        item = by_key.get(key)
        if item is None or item.kind not in _CHAT_KINDS:
            turn.rejected.append(f"{key or '?'} is not a field the chat can set")
            return
        current = project.values.get(key)
        if current is not None and current.locked:
            # Sent read-only (TF24); a model that changes it anyway is refused here.
            turn.rejected.append(f"{key} is locked")
            logger.warning("Chat update for locked field %s rejected: %r", key, update)
            return
        candidates = {normalise(c) for c in current.candidates} if current else set()
        if item.kind is FieldKind.LIST:
            value: Any = [str(v).strip() for v in update.get("items") or [] if str(v).strip()]
            said = value
        else:
            value = str(update.get("value") or "").strip()
            said = [value]
        if not said or not all(normalise(v) in heard or normalise(v) in candidates for v in said):
            turn.rejected.append(f"{key}: the message does not say {value!r}")
            logger.info("Chat update for %s rejected: %r is not in the message", key, value)
            return
        try:
            self._projects.set_value(project.id, key, value)
        except PermissionError:
            turn.rejected.append(f"{key} is locked")
            return
        turn.updated.append(key)

    # --- 2. the answer --------------------------------------------------------------

    def _reply(
        self,
        project: FillProject,
        fields: Sequence[TemplateField],
        situation: str,
        language: str,
        history: Sequence[ProjectMessage],
        on_token: Callable[[str], None] | None,
    ) -> str:
        template = self._projects.template_of(project)
        open_fields = [
            f"- {item.key}: " + _open_reason(project.values.get(item.key))
            for item in fields
            if _is_open(project.values.get(item.key))
        ]
        system = render(
            "template_chat",
            category=template.category or "document",
            template=template.name,
            language=language,
            style=project.style or "not chosen yet",
            situation=situation,
            fields=field_lines(fields, project, self._projects.profile(project)),
            ask_about="\n".join(open_fields) or "(nothing: every field is filled or confirmed)",
        )
        mode = self._projects.mode(project)
        if mode.prompt:  # the document mode's own instructions (TF27)
            system += f"\n\nAbout this kind of document ({mode.name}): {mode.prompt}"
        messages: list[ChatMessage] = [{"role": "system", "content": system}]
        turns = history[-2 * self._history_turns :] if self._history_turns else []
        messages += [{"role": m.role, "content": m.content} for m in turns]
        if not turns or turns[-1].role != "user":
            messages.append({"role": "user", "content": "Let's start."})
        return self.model.chat(
            messages,
            max_tokens=self._max_tokens,
            temperature=self._temperature,
            on_token=on_token,
            think=False,
        ).strip()

    def _fields(self, project: FillProject) -> list[TemplateField]:
        # A line signed by hand is filled after printing, never in the chat.
        return [item for item in self._projects.fields(project) if not item.leave_blank]


def _said(message: str) -> ProjectMessage:
    return ProjectMessage(role="user", content=message)


def _markers(item: TemplateField) -> list[str]:
    return [item.label, *(location.marker for location in item.locations)]


def _is_open(value: FieldValue | None) -> bool:
    """Still to ask about: no value yet, or sources that disagree, and not confirmed."""
    if value is None:
        return True
    return not value.approved and value.status in (FieldStatus.MISSING, FieldStatus.UNCERTAIN)


def _open_reason(value: FieldValue | None) -> str:
    if value is not None and value.status is FieldStatus.UNCERTAIN:
        return "the sources disagree: " + " or ".join(value.candidates)
    return "missing"


def field_lines(
    fields: Sequence[TemplateField], project: FillProject, profile: TemplateProfile | None = None
) -> str:
    """One line per field: its key, kind, label, what it holds now and -- from the
    template's profile (TF18) -- what it expects and how much room it has."""
    lines = []
    for item in fields:
        value = project.values.get(item.key)
        if value is None or value.status is FieldStatus.MISSING:
            shown = "(missing)"
        elif value.status is FieldStatus.UNCERTAIN:
            shown = "(uncertain: " + " or ".join(value.candidates) + ")"
        else:
            shown = json.dumps(value.value, ensure_ascii=False)
            if value.locked:
                shown += " (locked: read-only, never change it)"
            elif value.approved:
                shown += " (confirmed)"
        expects = _expects(profile.fields.get(item.key) if profile else None)
        lines.append(f"- {item.key} ({item.kind.value}, {item.label}): {shown}{expects}")
    return "\n".join(lines)


def _expects(field_profile: FieldProfile | None) -> str:
    if field_profile is None:
        return ""
    said = [field_profile.hint] if field_profile.hint else []
    if field_profile.one_line:
        said.append("one line")
    if field_profile.max_words:
        said.append(f"at most {field_profile.max_words} words")
    if field_profile.max_items:
        said.append(f"at most {field_profile.max_items} items")
    return f" -- expects: {'; '.join(said)}" if said else ""


def _update_schema(fields: Sequence[TemplateField]) -> dict[str, object]:
    keys = [item.key for item in fields]
    return {
        "type": "object",
        "properties": {
            "updates": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "enum": keys},
                        "value": {"type": "string"},
                        "items": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["key", "value", "items"],
                },
            },
            "approve": {"type": "array", "items": {"type": "string", "enum": keys}},
            "style": {"type": "string", "enum": ["", *STYLES]},
            "fill_empty": {"type": "boolean"},
        },
        "required": ["updates", "approve", "style"],
    }


def _template_language(
    name: str, fields: Sequence[TemplateField], profile: TemplateProfile | None
) -> str | None:
    """The language a template is written in -- its name, its section headings and
    its field labels -- so an Arabic template is filled in Arabic even when asked in
    English. None when it has too few words to say."""
    # The headings are the template's own words; a label can be made from a key
    # ("Intro"), and a name is whatever the user typed when adding it.
    headings = [s.title for s in (profile.sections if profile else []) if s.title not in _MADE_UP]
    for words in (headings, [name, *(f.label for f in fields)]):
        text = " ".join(words)
        if len(text.split()) >= 1 and any(c.isalpha() for c in text):
            return language_of(text)
    return None


#: Section names the rules make up, not the template's own words.
_MADE_UP = {"Top", "Header", "Footer"}


def _draft_schema(fields: Sequence[TemplateField]) -> dict[str, object]:
    """One object per field to fill: text in `value`, a list in `items`, a table's
    rows in `rows`."""
    properties: dict[str, object] = {}
    for item in fields:
        if item.kind is FieldKind.LIST:
            shape: dict[str, object] = {"items": {"type": "array", "items": {"type": "string"}}}
        elif item.kind is FieldKind.TABLE_ROW:
            row = {"type": "object", "properties": {c: {"type": "string"} for c in item.columns}}
            shape = {"rows": {"type": "array", "items": row}}
        else:
            shape = {"value": {"type": "string"}}
        properties[item.key] = {"type": "object", "properties": shape, "required": list(shape)}
    return {"type": "object", "properties": properties, "required": list(properties)}


#: Asking the model to fill the fields itself, in English or Arabic.
_FILL = re.compile(
    r"\b(fill|complete)\b.*\b(it|them|fields?|template|everything|all|in|out)\b"
    r"|^\s*fill\b"
    r"|\u0627\u0645\u0644\u0623|\u0627\u0645\u0644\u0627|\u0639\u0628\u0626|\u0623\u0643\u0645\u0644|\u0627\u0643\u0645\u0644",
    re.IGNORECASE,
)


#: The language a template is written in (the guide asks in it too).
template_language = _template_language
