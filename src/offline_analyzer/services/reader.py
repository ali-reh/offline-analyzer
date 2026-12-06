# ruff: noqa: E501 -- the brief's examples are kept whole
"""The model reads every message first (Ali, 2026-11-09: "if qwen is already an llm why do
I need the rules?"). In a 20-message test of the messages the rules got wrong, qwen3:8b
alone read 15 right from a short brief; its mistakes were of kinds code can check in a
line. So: one structured reading per message, checked here, and the old rules only behind
it (a reading that is unclear or about an app action falls through to them).

The reading: what the person wants (intent), on which open document (target), from which
library documents (sources), in which format and how many pages, in which language, and
the exact detail said (field / value).

Checked in code: "undo" and "what did you change?" are what their words say; sources are
documents the message actually names (or all of them when it says all); an email has an @;
a phone has seven digits; a change needs a document open.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from offline_analyzer.core.ports import LanguageModel

logger = logging.getLogger(__name__)

INTENTS = (
    "ask",  # a question to answer in the chat
    "write_in_chat",  # text written in the chat itself (a message to copy, a reply)
    "make_document",  # a new file
    "ask_me_first",  # questions first, then a new file
    "change_document",  # change the document open beside the chat
    "undo",
    "show_changes",
    "app_action",  # import, export, organize, search, open a screen, settings
)

BRIEF = """You read one chat message sent to an offline document assistant and say what the
person wants. You do not answer it. The message may be English, Arabic, Lebanese Arabic or
Arabizi (Arabic in Latin letters). Use the context: the document open beside the chat, the
last messages, the library's documents.

intent:
- "ask": a question to answer in the chat, about their documents or in general.
- "write_in_chat": text to write in the chat itself (a short message to copy, a reply).
- "make_document": a new file (Word, PDF, slides) -- a report, CV, letter, proposal ...
- "ask_me_first": ask the person questions first, then make a new file.
- "change_document": change the document that is open: its content, the person's details
  (name, email, phone, job title, address), its look, layout, length or language. A bare
  detail ("software engineer", an email address) with a document open is a change to it.
- "undo": take back the last change. "show_changes": say what was changed.
- "app_action": import, export, organize, search, open a screen, settings.
"target": the open document's name when changing it, else null.
"sources": library documents a new document is made from -- only those the message names,
or ["ALL"] when it says all of them; else [].
"format": "docx", "pdf" or "pptx" when said, else null. "pages": the pages asked, or null.
"field"/"value": for a person's detail: name, email, phone, title, address, and its exact
value as said. "action": what to do, in a few English words.

Examples:
- "email ali@x.com" (a CV open) -> change_document, field email, value ali@x.com
- «شو غيّرت؟» -> show_changes   - «تراجع» / "undo" -> undo
- «عملّي ملف بيشرحلي كل الملفات تبعي وحطّلي ياه PDF» -> make_document, sources ["ALL"], format pdf
- «حوّل محضر الاجتماع minutes_en لمحضر رسمي بملف وورد» -> make_document, sources ["minutes_en"], format docx
- «اكتبلي رسالة قصيرة لصاحب البيت بالشات» -> write_in_chat
- «اسألني أسئلة قبل ما تعمل لي رسالة تغطية» -> ask_me_first
- "a3mel li cv bel 3arabe" -> make_document
- «حط الاسم بالنص وكبّر خطه» (a CV open) -> change_document (the look of the name)"""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": list(INTENTS)},
        "target": {"type": ["string", "null"]},
        "sources": {"type": "array", "items": {"type": "string"}},
        "format": {"type": ["string", "null"], "enum": ["docx", "pdf", "pptx", None]},
        "pages": {"type": ["integer", "null"]},
        "language": {"type": "string"},
        "field": {"type": ["string", "null"]},
        "value": {"type": ["string", "null"]},
        "action": {"type": "string"},
    },
    "required": ["intent", "action"],
}

_UNDO = re.compile(
    r"^\s*(?:undo|undo (?:it|that)|revert|go back|تراجع|تراجعي|رجّع|رجع|رجّعها|رجعها|بطّل|بطل"
    r"|ارجع|الغِ|الغ آخر تعديل|تراجع عن (?:آخر )?(?:تعديل|تغيير))\s*[.!؟?]*\s*$",
    re.IGNORECASE,
)
_CHANGES = re.compile(
    r"\bwhat (?:did|have) you (?:change|changed|do|done)\b|\bwhat changed\b"
    r"|شو\s+غيّرت|شو\s+غيرت|ماذا\s+غيّرت|ماذا\s+غيرت|شو\s+عملت\s+فيه|ما\s+الذي\s+غيّرت",
    re.IGNORECASE,
)
_ALL = re.compile(
    r"\ball\b|\bevery\b|(?<!\w)[وبل]?(?:كل|جميع|كافة|كلن|كلها|كلهم)(?!\w)", re.IGNORECASE
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


@dataclass(frozen=True)
class Reading:
    intent: str
    action: str
    target: str | None = None
    sources: tuple[str, ...] = ()
    format: str | None = None
    pages: int | None = None
    language: str = ""
    field: str | None = None
    value: str | None = None


def read(
    model: LanguageModel,
    message: str,
    *,
    open_document: str | None,
    last_messages: Sequence[dict[str, str]] = (),
    library: Sequence[str] = (),
) -> Reading | None:
    """The model's reading of `message`, checked; None when it could not be had."""
    said = message.strip()
    if not said:
        return None
    if _UNDO.match(said) and open_document:
        return Reading("undo", "undo the last change", target=open_document)
    if _CHANGES.search(said) and open_document:
        return Reading("show_changes", "say what was changed", target=open_document)
    last = "\n".join(
        f"{m.get('role', '')}: {' '.join(str(m.get('content', '')).split())[:300]}"
        for m in list(last_messages)[-4:]
    )
    context = (
        f"Open document: {open_document or 'none'}\n"
        f"Last messages:\n{last or '(none)'}\n"
        f"Library: {', '.join(library[:80]) or '(empty)'}\n\n"
        f"Message: {said}"
    )
    try:
        raw = model.chat(
            [{"role": "system", "content": BRIEF}, {"role": "user", "content": context}],
            max_tokens=300,
            temperature=0.0,
            json_schema=SCHEMA,
            think=False,
        )
        data = json.loads(raw)
    except Exception as exc:
        logger.info("Reader: no reading (%s)", exc)
        return None
    if not isinstance(data, dict) or data.get("intent") not in INTENTS:
        return None
    return checked(data, said, open_document=open_document, library=library)


def checked(
    data: dict[str, Any], said: str, *, open_document: str | None, library: Sequence[str]
) -> Reading | None:
    """The model's reading, kept only where it agrees with what is there to see."""
    intent = str(data["intent"])
    if intent in ("change_document", "undo", "show_changes") and not open_document:
        return None  # nothing open to change: the rules decide what was meant
    folded = said.casefold()
    sources: list[str] = []
    for name in data.get("sources") or []:
        name = str(name).strip()
        if name.upper() == "ALL":
            if _ALL.search(said):
                sources = ["ALL"]
                break
            continue
        spelled = {name.casefold(), name.casefold().replace("_", " ")}
        if name in library and any(s in folded for s in spelled):
            sources.append(name)
    field = str(data.get("field") or "").strip().casefold() or None
    value = str(data.get("value") or "").strip() or None
    if (
        field == "email"
        and value
        and not _EMAIL.search(value)
        and not re.fullmatch(r"[\w.+-]{3,}", value)
    ):
        field = value = None
    if field == "phone" and value and len(re.sub(r"\D", "", value)) < 7:
        field = value = None
    pages = data.get("pages")
    fmt = data.get("format")
    return Reading(
        intent=intent,
        action=str(data.get("action") or "").strip(),
        target=open_document if intent in ("change_document", "undo", "show_changes") else None,
        sources=tuple(dict.fromkeys(sources)),
        format=fmt if fmt in ("docx", "pdf", "pptx") else None,
        pages=pages if isinstance(pages, int) and 0 < pages < 200 else None,
        language=str(data.get("language") or ""),
        field=field,
        value=value,
    )
