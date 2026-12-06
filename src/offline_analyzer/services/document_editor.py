"""A changed copy of a library document (Ali, 2026-11-05: "it should recognize what i
want create, delete, modify, add"; a change makes a copy, the original untouched).

The model is shown the document's paragraphs, numbered, and the request, and returns
edits -- replace paragraph 4, insert after paragraph 9, delete paragraph 12 -- not the
document again. Code applies them, so every paragraph it did not name is the same, word
for word, in the copy; a Word file keeps its own look, since its paragraphs are changed
in place in a copy of the file. When the request is not clear enough to act on ("make it
better"), the model asks instead, and the chat says its question.

Numbers are the risk, as in the documents the model makes: a figure in a changed
paragraph that neither the document nor the request has is named, for the person to
check.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from offline_analyzer.core.models import Document
from offline_analyzer.core.ports import DocumentRepository, LanguageModel
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.prompts.loader import render as render_prompt
from offline_analyzer.services.file_formats import docx_markdown, pages_markdown

logger = logging.getLogger(__name__)

Action = Literal["replace", "insert_after", "delete"]
#: Characters of numbered paragraphs shown to the model in one call (about 4,000
#: tokens); a longer document is read in parts, each with its own call.
WINDOW_CHARS = 16_000
#: The edits' reply, at most: a section or two of new text. Measured (qwen3:14b,
#: 2026-11-05): "make it better" with no cap wrote for 7 minutes and came back unread.
MAX_TOKENS = 2048
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_HEADING = re.compile(r"^#{1,6}\s+")


@dataclass(frozen=True)
class Edit:
    action: Action
    #: 1-based; insert_after 0 is before the first paragraph.
    paragraph: int
    text: str = ""
    heading: bool = False


@dataclass
class Edited:
    """What a change made: the copy, and what changed in it, in words."""

    path: Path | None
    changes: list[str] = field(default_factory=list)
    #: Asked instead of changing anything: the request was not clear.
    question: str = ""
    #: Figures in the changed text that the document and the request do not have.
    unchecked: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Paragraph:
    text: str
    heading: bool = False


class DocumentEditor:
    def __init__(
        self,
        model: LanguageModel,
        *,
        max_tokens: int = MAX_TOKENS,
        window_chars: int = WINDOW_CHARS,
    ) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._window = window_chars

    def edits(self, paragraphs: Sequence[str], request: str, title: str) -> tuple[list[Edit], str]:
        """The edits `request` asks of `paragraphs`, and the model's question when it
        asked one instead. Read in parts when long; a part the request is not about
        comes back with no edits."""
        edits: list[Edit] = []
        question = ""
        for start, end in _windows(paragraphs, self._window):
            numbered = "\n".join(f"[{n}] {paragraphs[n - 1]}" for n in range(start + 1, end + 1))
            part = (
                ""
                if (start, end) == (0, len(paragraphs))
                else (
                    f"This is paragraphs {start + 1} to {end} of {len(paragraphs)}; the rest is "
                    "read on its own. Edit only what is here; add a new part only where it "
                    "belongs in these paragraphs, or at the end if this is the last part."
                )
            )
            prompt = render_prompt(
                "document_edit",
                title=title,
                request=request.strip(),
                paragraphs=numbered,
                part=part,
                count=str(len(paragraphs)),
            )
            said = self._ask(prompt)
            if said is None:
                continue
            for raw in said.get("edits") or []:
                edit = _edit_of(raw, start, end)
                if edit is None or edit in edits:
                    continue
                if _blanks_facts(edit, paragraphs, request):
                    logger.info("An edit that blanked the document's facts was dropped")
                    continue
                edits.append(edit)
            asked = str(said.get("question") or "").strip()
            question = question or asked
        return edits, ("" if edits else question)

    def _ask(self, prompt: str) -> dict[str, Any] | None:
        for attempt in (1, 2):
            try:
                raw = self._model.chat(
                    single_turn(prompt),
                    json_schema=_SCHEMA,
                    max_tokens=self._max_tokens,
                    temperature=0.1,
                    think=False,
                )
                said = json.loads(raw)
            except ValueError:
                logger.info("Edit reply was not JSON (attempt %d)", attempt)
                continue
            if isinstance(said, dict):
                return said
        return None


def change(
    editor: DocumentEditor,
    documents: DocumentRepository,
    document: Document,
    request: str,
    target: Path,
) -> Edited:
    """`document` changed as `request` asks, written to `target` (its suffix is the
    format: the document's own Word file changed in a copy, else Markdown made into
    `target`'s kind by the caller -- see FileDelivery.edit)."""
    source = Path(document.path)
    word = source.suffix.lower() == ".docx" and target.suffix.lower() == ".docx"
    paragraphs = _docx_paragraphs(source) if word else _text_paragraphs(documents, document)
    if not paragraphs:
        raise ValueError(f"{document.title or source.name} has no text to change.")
    title = document.title or source.stem
    edits, question = editor.edits([p.text for p in paragraphs], request, title)
    if not edits:
        return Edited(None, question=question or _NOTHING_ASKED.format(title=title))
    changes = describe(edits, [p.text for p in paragraphs])
    known = " ".join([*(p.text for p in paragraphs), request])
    unchecked = sorted(
        {n for e in edits for n in _NUMBER.findall(e.text) if n not in known and len(n) > 1}
    )
    if word:
        shutil.copyfile(source, target)
        _apply_docx(target, edits)
    else:
        target.write_text(_markdown(apply(paragraphs, edits)), encoding="utf-8")
    return Edited(target, changes, unchecked=unchecked)


_NOTHING_ASKED = "I could not tell what to change in {title}: what should change, and where?"


def apply(paragraphs: Sequence[_Paragraph], edits: Sequence[Edit]) -> list[_Paragraph]:
    """The paragraphs with the edits made: replaced and deleted in place, inserted
    after the paragraph named (0: at the start), in the order given."""
    replaced = {e.paragraph: e for e in edits if e.action == "replace"}
    deleted = {e.paragraph for e in edits if e.action == "delete"}
    inserted: dict[int, list[Edit]] = {}
    for e in edits:
        if e.action == "insert_after":
            inserted.setdefault(e.paragraph, []).append(e)
    out = [_Paragraph(e.text, e.heading) for e in inserted.get(0, [])]
    for number, paragraph in enumerate(paragraphs, 1):
        if number in replaced:
            edit = replaced[number]
            out.append(_Paragraph(edit.text, edit.heading or paragraph.heading))
        elif number not in deleted:
            out.append(paragraph)
        out.extend(_Paragraph(e.text, e.heading) for e in inserted.get(number, []))
    return out


def describe(edits: Sequence[Edit], paragraphs: Sequence[str]) -> list[str]:
    """Each edit in a line, for the chat: what was, and what is now."""
    lines = []
    for edit in sorted(edits, key=lambda e: (e.paragraph, e.action != "delete")):
        was = (
            _short(paragraphs[edit.paragraph - 1]) if 0 < edit.paragraph <= len(paragraphs) else ""
        )
        if edit.action == "replace":
            lines.append(f"Changed: “{was}” → “{_short(edit.text)}”")
        elif edit.action == "delete":
            lines.append(f"Removed: “{was}”")
        else:
            where = "at the start" if edit.paragraph == 0 else f"after “{_short(was, 40)}”"
            lines.append(f"Added {where}: “{_short(edit.text)}”")
    return lines


def _short(text: str, limit: int = 90) -> str:
    text = " ".join(_HEADING.sub("", text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _edit_of(raw: object, start: int, end: int) -> Edit | None:
    """One of the model's edits, kept only when it names a paragraph of this part."""
    if not isinstance(raw, dict):
        return None
    action = raw.get("action")
    number = raw.get("paragraph")
    text = " ".join(str(raw.get("text") or "").split()) if action != "delete" else ""
    if action not in ("replace", "insert_after", "delete") or not isinstance(number, int):
        return None
    lowest = start if action == "insert_after" else start + 1
    if not lowest <= number <= end:
        return None
    if action != "delete" and not text:
        return None
    if text.casefold() in _PLACEHOLDER_WORDS:
        return None  # measured (qwen3:14b): a section's title written as "heading"
    return Edit(action, number, text, bool(raw.get("heading")))


#: Words a model writes for a part's text when it means the part's kind.
_PLACEHOLDER_WORDS = frozenset({"heading", "title", "section", "paragraph", "text", "new section"})


def _blanks_facts(edit: Edit, paragraphs: Sequence[str], request: str) -> bool:
    """Whether a replacement turns the document's own facts into blanks ("1,200 USD" ->
    "[amount]") when the request never asked for that. Measured (qwen3:14b,
    2026-11-05): "make it better" blanked every name, date and amount of a lease."""
    if edit.action != "replace" or not 0 < edit.paragraph <= len(paragraphs):
        return False
    if _BLANKING.search(request):
        return False
    before = paragraphs[edit.paragraph - 1]
    return len(_BLANK.findall(edit.text)) > len(_BLANK.findall(before))


_BLANK = re.compile(r"\[[^\]]{1,30}\]")
#: Asked for blanks in so many words: "anonymize it", "replace the names with blanks".
_BLANKING = re.compile(
    r"\b(?:anonymi[sz]e|redact|blank|blanks|placeholders?|template|remove\s+(?:the\s+)?names)\b",
    re.IGNORECASE,
)


def _windows(paragraphs: Sequence[str], limit: int) -> list[tuple[int, int]]:
    spans, start, size = [], 0, 0
    for index, paragraph in enumerate(paragraphs):
        if size and size + len(paragraph) > limit:
            spans.append((start, index))
            start, size = index, 0
        size += len(paragraph) + 8
    spans.append((start, len(paragraphs)))
    return spans


def _text_paragraphs(documents: DocumentRepository, document: Document) -> list[_Paragraph]:
    source = Path(document.path)
    if source.suffix.lower() == ".docx" and source.is_file():
        markdown = docx_markdown(source)
    elif source.suffix.lower() in (".md", ".txt") and source.is_file():
        markdown = source.read_text(encoding="utf-8", errors="replace")
    else:
        markdown = pages_markdown(documents.get_pages(document.id))
    blocks = [b.strip() for b in re.split(r"\n\s*\n", markdown) if b.strip()]
    return [_Paragraph(b, bool(_HEADING.match(b))) for b in blocks]


def _markdown(paragraphs: Sequence[_Paragraph]) -> str:
    lines = []
    for p in paragraphs:
        text = p.text
        if p.heading and not _HEADING.match(text):
            text = f"## {text}"
        lines.append(text)
    return "\n\n".join(lines).strip() + "\n"


def _docx_paragraphs(path: Path) -> list[_Paragraph]:
    """A Word file's paragraphs with words in them, in order (tables' cells apart)."""
    from docx import Document as open_docx

    return [
        _Paragraph(p.text.strip(), _is_heading(p))
        for p in open_docx(str(path)).paragraphs
        if p.text.strip()
    ]


def _is_heading(paragraph: Any) -> bool:
    style = (paragraph.style.name if paragraph.style is not None else "").lower()
    return style == "title" or style.startswith("heading")


def _apply_docx(path: Path, edits: Sequence[Edit]) -> None:
    """The edits made in the Word file at `path`, each paragraph keeping its look: a
    replaced one its first run's font, an inserted one the look of the one before."""
    from docx import Document as open_docx

    document = open_docx(str(path))
    shown = [p for p in document.paragraphs if p.text.strip()]
    deleted = {e.paragraph for e in edits if e.action == "delete"}
    for edit in edits:
        if edit.action == "replace" and 0 < edit.paragraph <= len(shown):
            _set_text(shown[edit.paragraph - 1], edit.text)
    # Inserted after their paragraph, the last paragraph first so the numbers still
    # hold, and of several after one paragraph the last first, so they read in order.
    inserts = [e for e in edits if e.action == "insert_after"]
    for _, edit in sorted(enumerate(inserts), key=lambda n: (n[1].paragraph, n[0]), reverse=True):
        if edit.paragraph == 0:
            anchor = shown[0]
            new = copy.deepcopy(anchor._p)
            anchor._p.addprevious(new)
        else:
            anchor = shown[min(edit.paragraph, len(shown)) - 1]
            new = copy.deepcopy(anchor._p)
            anchor._p.addnext(new)
        from docx.text.paragraph import Paragraph

        paragraph = Paragraph(new, anchor._parent)
        _set_text(paragraph, edit.text)
        if edit.heading:
            _style(document, paragraph, "Heading 2")
        elif _is_heading(anchor):
            _style(document, paragraph, "Normal")
    for number in sorted(deleted, reverse=True):
        if 0 < number <= len(shown):
            element = shown[number - 1]._p
            element.getparent().remove(element)
    document.save(str(path))


def _set_text(paragraph: Any, text: str) -> None:
    runs = list(paragraph.runs)
    if not runs:
        paragraph.add_run(text)
        return
    runs[0].text = text
    for run in runs[1:]:
        run._r.getparent().remove(run._r)


def _style(document: Any, paragraph: Any, name: str) -> None:
    try:
        paragraph.style = document.styles[name]
    except KeyError:
        logger.info("No %s style in the document", name)


_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["replace", "insert_after", "delete"]},
                    "paragraph": {"type": "integer"},
                    "text": {"type": "string"},
                    "heading": {"type": "boolean"},
                },
                "required": ["action", "paragraph", "text", "heading"],
            },
        },
        "question": {"type": "string"},
    },
    "required": ["edits", "question"],
}
