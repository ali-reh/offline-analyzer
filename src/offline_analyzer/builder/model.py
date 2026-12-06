"""What the builder asks the local model, and how its JSON is read.

Four things only, each with its skill (builder/skills/*.md) in the prompt:
- `edit_ops`: the operations for a request no rule read (DOCUMENT_EDITING);
- `design`: a template the library does not have (TEMPLATE_CREATION);
- `extract`: the values for a template's fields from what the person gave
  (TEMPLATE_FILLING);
- `condense`: the wording of the longest parts, shorter, every fact kept
  (LAYOUT_AND_FIT).

Every reply is held to a JSON schema. A reply that still is not JSON -- cut off,
wrapped in a code fence, with a trailing comma -- is repaired; one that cannot be is
asked for again once, with what was wrong with it.
"""

from __future__ import annotations

import json
import logging
import re
from functools import cache
from pathlib import Path
from typing import Any

from offline_analyzer.builder import library
from offline_analyzer.builder.fill import Field, describe, schema
from offline_analyzer.builder.ops import OP_NAMES, Op, parse_ops
from offline_analyzer.builder.state import PLACEHOLDER, DocState, get_text, set_text, walk_texts
from offline_analyzer.core.ports import LanguageModel

logger = logging.getLogger(__name__)

SKILLS = Path(__file__).parent / "skills"


@cache
def skill(name: str) -> str:
    """A skill file's text: TEMPLATE_CREATION, TEMPLATE_FILLING, DOCUMENT_EDITING,
    LAYOUT_AND_FIT."""
    return (SKILLS / f"{name}.md").read_text(encoding="utf-8").strip()


#: Said when the reply is asked for without a schema.
_JSON_ONLY = "\n\nReply with one JSON object only: no words before or after it, no code fence."


class BadReply(ValueError):
    """The model's reply could not be read as JSON, even repaired."""


def loads(text: str) -> Any:
    """JSON from a model's reply, repaired where it can be: a code fence, words around
    the object, trailing commas, smart quotes, an object cut off at the end."""
    cleaned = text.strip()
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL).strip()
    start = min((i for i in (cleaned.find("{"), cleaned.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise BadReply("no JSON object in the reply")
    cleaned = cleaned[start:]
    cleaned = cleaned.replace("“", '"').replace("”", '"')
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    for attempt in (cleaned, _closed(cleaned)):
        try:
            return json.loads(attempt)
        except ValueError:
            continue
    try:
        return json.JSONDecoder().raw_decode(cleaned)[0]
    except ValueError as exc:
        raise BadReply(f"not JSON: {exc}") from exc


def _closed(text: str) -> str:
    """A reply cut off mid-object, closed: the open string ended, the open brackets
    shut, a dangling key or comma dropped."""
    stack: list[str] = []
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
            continue
        if char == '"':
            quoted = True
        elif char in "{[":
            stack.append("}" if char == "{" else "]")
        elif char in "}]" and stack:
            stack.pop()
    out = text + ('"' if quoted else "")
    out = re.sub(r',\s*"[^"]*"\s*:?\s*$', "", out)
    out = re.sub(r"[,:]\s*$", "", out)
    return out + "".join(reversed(stack))


class BuilderModel:
    def __init__(
        self,
        model: LanguageModel,
        *,
        max_tokens: int = 4096,
        think: bool = False,
        temperature: float = 0.2,
    ) -> None:
        self._model = model
        self._max_tokens = max_tokens
        self._think = think
        self._temperature = temperature
        #: The last raw reply, for logs and tests.
        self.last_reply = ""
        #: Why the last rewording took nothing: "facts" (it added some), "longer" (asked
        #: shorter, it was not), "" (it took something, or the model gave nothing).
        self.last_problem = ""

    def ask(
        self,
        prompt: str,
        json_schema: dict[str, Any],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> Any:
        """The JSON the model returns for `prompt`; asked twice at most."""

        problem = ""
        for attempt in (1, 2):
            text = (
                prompt
                if not problem
                else (
                    f"{prompt}\n\nYour last reply could not be used ({problem}). "
                    "Reply with the JSON object only, complete, nothing else."
                )
            )
            reply = self._answer(text, json_schema, max_tokens or self._max_tokens, temperature)
            self.last_reply = reply
            try:
                return loads(reply)
            except BadReply as exc:
                problem = str(exc)
                logger.info("Builder reply was not JSON (attempt %d): %s", attempt, exc)
        raise BadReply(problem or "no reply")

    def _answer(
        self,
        text: str,
        json_schema: dict[str, Any],
        max_tokens: int,
        temperature: float | None = None,
    ) -> str:
        """The model's reply. When the server fails -- Ollama answers 500 now and then to
        a call held to a schema, cancelling it half way -- it is asked again after a
        moment, then once more without the schema: the reply is read (and repaired) as
        JSON either way."""
        import time

        from offline_analyzer.llm.factory import single_turn

        tries: list[dict[str, Any] | None] = [json_schema, json_schema, None]
        for attempt, schema_now in enumerate(tries, 1):
            try:
                return self._model.chat(
                    single_turn(text if schema_now is not None else text + _JSON_ONLY),
                    json_schema=schema_now,
                    max_tokens=max_tokens,
                    temperature=self._temperature if temperature is None else temperature,
                    think=self._think,
                )
            except (RuntimeError, OSError) as exc:
                if attempt == len(tries):
                    raise BadReply(f"the model did not answer ({exc})") from exc
                logger.info("The model failed (%s); asking again", exc)
                time.sleep(2)
        raise BadReply("the model did not answer")

    # --- edits -------------------------------------------------------------------------

    def edit_ops(
        self, state: DocState, request: str, recent: list[str]
    ) -> tuple[list[Op], str, list[str]]:
        """(operations, a question when the request is unclear, operations dropped)."""
        prompt = "\n\n".join(
            [
                skill("DOCUMENT_EDITING"),
                "## The document now\n" + outline(state),
                "## Changes made so far (newest last)\n" + ("\n".join(recent[-6:]) or "none"),
                f'## The request\n"{request.strip()}"\n\n'
                'Return {"ops": [...]} (and "question" only if it is unclear).',
            ]
        )
        reply = self.ask(prompt, OPS_SCHEMA, max_tokens=2048)
        ops, dropped = parse_ops(reply)
        question = str(reply.get("question") or "").strip() if isinstance(reply, dict) else ""
        return ops, question, dropped

    # --- templates ---------------------------------------------------------------------

    def choose_template(self, request: str) -> str | None:
        """Which library template fits a request no keyword named; None: none fits."""
        options = {k: library.TITLES.get(k, k) for k in library.names()}
        prompt = (
            "Which of these templates is the person asking for? Answer with its key, or "
            '"none" when none of them fits.\n\n'
            + "\n".join(f"- {k}: {v}" for k, v in options.items())
            + f'\n\nThe request: "{request.strip()}"\n\nReturn {{"template": "<key or none>"}}.'
        )
        reply = self.ask(
            prompt,
            {
                "type": "object",
                "properties": {"template": {"type": "string", "enum": [*options, "none"]}},
                "required": ["template"],
            },
            max_tokens=256,
        )
        key = reply.get("template") if isinstance(reply, dict) else None
        return key if key in options else None

    def draft_section(
        self, state: DocState, request: str, source: str = "", *, arabic: bool = False
    ) -> dict[str, Any]:
        """ONE new section for a document the model wrote ("add religions"), written as
        the rest was -- in its language, from `source` when given (an answer from the
        chat), its figures as given. The section as the draft schema has it."""
        from offline_analyzer.builder.arabic import TERMS

        outline = "\n".join(f"- {s.title}" for s in state.sections if s.title)
        language = (
            "Write it in ARABIC (Arabic script only, no word of another script). "
            f"Use these names: {TERMS}"
            if arabic
            else "Write it in the language of the document."
        )
        prompt = "\n\n".join(
            [
                "You add ONE new section to a document. Its title: "
                f'"{state.header.title or state.name}". Its sections now:\n{outline}',
                f'The request: "{request.strip()}"',
                (
                    f"The text to use (its facts and figures, as given):\n{source.strip()[:4000]}"
                    if source
                    else ""
                ),
                "Write the section the way the document is written: a short heading, then "
                "its content -- 2 or 3 paragraphs (kind text); or a list (kind list) when it "
                "is a list of items; or a table (kind table) for figures by group. Ranges and "
                "estimates as the text gives them; say they are estimates. Plain text only: "
                "no **, no #, no '- ' inside a paragraph.",
                f'{language} Return {{"section": ...}} only.',
            ]
        )
        schema = {
            "type": "object",
            "properties": {"section": DRAFT_SCHEMA["properties"]["sections"]["items"]},
            "required": ["section"],
        }
        reply = self.ask(prompt, schema, max_tokens=3000, temperature=0.3)
        section = reply.get("section") if isinstance(reply, dict) else None
        if not isinstance(section, dict) or not str(section.get("title", "")).strip():
            raise BadReply("no section came back")
        return section

    def tabulate(self, section: Any, *, arabic: bool = False) -> dict[str, Any]:
        """A table of the figures a section gives in its words -- only those, as written:
        {"columns": [...], "rows": [[...]]}."""
        text = "\n".join([*section.paragraphs, *section.items])
        prompt = "\n\n".join(
            [
                f'A section of a document, "{section.title}":\n{text[:4000]}',
                "Make ONE table of the figures this section gives: a first column naming each "
                "group or item, then its figure(s) (a share in %, a number) exactly as the text "
                "writes them. Only figures the text gives -- never a new one, never a total it "
                "does not give. Short column headings.",
                (
                    "Write the headings and names in ARABIC."
                    if arabic
                    else "Write in the section's language."
                )
                + ' Return {"columns": [...], "rows": [[...], ...]} only.',
            ]
        )
        schema = {
            "type": "object",
            "properties": {
                "columns": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
                "rows": {
                    "type": "array",
                    "maxItems": 15,
                    "items": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
                },
            },
            "required": ["columns", "rows"],
        }
        reply = self.ask(prompt, schema, max_tokens=1500, temperature=0.1)
        if not isinstance(reply, dict):
            raise BadReply("no table came back")
        return reply

    def sample_notes(
        self, request: str, *, arabic: bool = False, about: str = "", unnamed: bool = False
    ) -> str:
        """Notes about a made-up person or case, full and specific, for a sample document
        ("a cv filled with fake content"): what a real one would be filled from. `about`:
        what is known of the person already, kept as it is (the rest made up)."""
        kept = (
            f"The person is already given: {about.strip()}. Use these exactly as they are; "
            "make up everything else around them."
            if about.strip()
            else (
                "Leave the person's own name, email, phone, city and links OUT: they fill "
                "those in themselves. Start with the headline."
                if unnamed
                else "Make up the person: a full name, an email, a phone, a city."
            )
        )
        prompt = "\n\n".join(
            [
                f'Someone asked: "{request.strip()}"',
                kept,
                "Write the NOTES such a document would be made from: the facts themselves, "
                "jotted down -- NOT a description of the document. For a CV: a headline, a 2-3 "
                "sentence summary, 3 jobs (title, employer, city, dates, 3-4 achievements each "
                "with figures), 2-3 projects (name, dates, what it is, 2 details), 2 degrees "
                "(degree, school, dates), grouped skills, languages with levels, "
                "certifications with years. Give every employer, school and project a "
                "realistic name -- never 'Company A', 'University X', '[Name]' or a blank.",
                "Write each job as one line -- its title at its employer, the city, the "
                "dates, then its achievements separated by semicolons -- and the rest the "
                "same way, one line a thing.",
                ("Write the notes in ARABIC." if arabic else "Write the notes in English.")
                + ' Return {"notes": "..."}.',
            ]
        )
        for temperature in (0.7, 0.4):
            reply = self.ask(
                prompt,
                {
                    "type": "object",
                    "properties": {"notes": {"type": "string"}},
                    "required": ["notes"],
                },
                max_tokens=2500,
                temperature=temperature,
            )
            notes = reply.get("notes") if isinstance(reply, dict) else None
            if isinstance(notes, str) and len(notes.split()) >= 40 and not _DESCRIBED.search(notes):
                return notes.strip()
        raise BadReply("no sample notes came back")

    def draft(self, request: str, *, arabic: bool = False) -> DocState:
        """A whole document written from `request` (DOCUMENT_DRAFTING): its own sections
        and content, brackets where specifics are not given."""
        language = (
            "Write the whole document in ARABIC (Arabic script only)."
            if arabic
            else "Write the document in the language of the request."
        )
        prompt = "\n\n".join(
            [
                skill("DOCUMENT_DRAFTING"),
                f'## The request\n"{request.strip()}"',
                f"{language} Return the document as one JSON object.",
            ]
        )
        # An article is read for what it says: long enough to teach something (Ali,
        # 2026-11-06 evaluation: 250-380 words, a third of a real one).
        article = ARTICLE.search(request) is not None
        enough = 600 if article else 120
        if article:
            prompt += (
                "\n\nThis is an ARTICLE: 800 to 1000 words. Title, an introduction, 4 to 6 "
                "sections with headings, each 2 or 3 full paragraphs, and a conclusion. "
                "No author, date or references lines."
            )
        best: DocState | None = None
        for _ in (1, 2):
            reply = self.ask(prompt, DRAFT_SCHEMA, max_tokens=8192, temperature=0.4)
            if not isinstance(reply, dict):
                continue
            reply.pop("id", None)
            reply.update(role="document")
            try:
                state = trimmed(DocState.model_validate(reply), drafted=True).with_ids()
            except ValueError:
                continue
            words = sum(len(t.split()) for t in state.texts())
            if best is None or words > sum(len(t.split()) for t in best.texts()):
                best = state
            if len(state.sections) >= 4 and words >= enough:
                return state
            prompt += (
                f"\n\nYour last document had {len(state.sections)} sections and {words} words: "
                + (
                    "too short. Write 800 to 1000 words: every section 2 or 3 full paragraphs "
                    "with concrete explanations and examples."
                    if article
                    else "too thin. Write 6 to 10 sections with real content."
                )
            )
        if best is None or not best.sections:
            raise BadReply("the document has no sections")
        return best

    def design(
        self, request: str, example: str | None = "report", *, arabic: bool = False
    ) -> DocState:
        """A new template for what the request asks: a kind the library does not have
        (`example`: a library template, for the shape), or one of its kinds for a
        particular use (`example` None: the library's own would be copied, Ali
        2026-11-06 evaluation). `arabic`: every word of it in Arabic -- the field names
        stay short English (Arabic ones sent Qwen into names hundreds of letters long)."""
        language = (
            "The template is in ARABIC: write the title, every section title, label, column "
            "name, fixed sentence and hint in Arabic (Arabic script only). Placeholder "
            "names stay short English snake_case: {{organization_name}}."
            if arabic
            else "Write the template in the language of the request."
        )
        parts = [skill("TEMPLATE_CREATION")]
        if example is not None:
            parts.append(
                "## Another template, for the JSON shape only (not its sections)\n```json\n"
                + library.example(example)
                + "\n```"
            )
        parts.append(
            f'## The request\n"{request.strip()}"\n\n{language} '
            "Return the template as one JSON object."
        )
        prompt = "\n\n".join(parts)
        best: DocState | None = None
        for attempt in (1, 2):
            reply = self.ask(prompt, TEMPLATE_SCHEMA, max_tokens=6144)
            if not isinstance(reply, dict):
                continue
            reply.pop("id", None)
            reply.update(role="template")
            try:
                state = trimmed(DocState.model_validate(reply)).with_ids()
            except ValueError:
                continue
            # Too thin -- or run away: a field name of a whole sentence repeated.
            names = [*state.placeholders(), *(s.repeat or "" for s in state.sections)]
            thin = (
                len(state.sections) < 5
                or len(state.placeholders()) < 8
                or any(len(n) > _LONGEST_NAME for n in names)
            )
            if best is None or len(state.placeholders()) > len(best.placeholders()):
                best = state
            if not thin:
                return state
            # Too thin to use: asked once more, saying so.
            prompt += (
                f"\n\nYour last template had {len(state.sections)} section(s) and "
                f"{len(state.placeholders())} placeholder(s): too few for a real one. Give "
                "every section a real form of this kind has, each with the {{placeholders}} "
                "a person fills in."
            )
            del attempt
        if best is None or not best.sections:
            raise BadReply("the template has no sections")
        return best

    # --- filling -----------------------------------------------------------------------

    def extract(self, template: DocState, fields: list[Field], sources: str) -> dict[str, Any]:
        """The values of `fields` in `sources`, as the model reads them (not yet checked)."""
        prompt = "\n\n".join(
            [
                skill("TEMPLATE_FILLING"),
                f"## The template: {template.name or template.doc_type}\nFields:\n"
                + describe(fields, template)
                + (
                    "\n\nThe document is in ARABIC: write every field marked (write it) or "
                    "(write them), and the title, in Arabic. Copy names, numbers and dates "
                    "as the sources give them."
                    if template.language == "ar"
                    else ""
                ),
                "## The sources\n" + sources.strip(),
                "Return one JSON object with every field (null or [] when the sources do not give "
                "it).",
            ]
        )
        # Copying values: no room for the model's own words.
        reply = self.ask(prompt, schema(fields), max_tokens=self._max_tokens, temperature=0.0)
        return reply if isinstance(reply, dict) else {}

    # --- translating ---------------------------------------------------------------------

    def translate(self, state: DocState, language: str) -> tuple[DocState, int]:
        """Every piece of the document's text in `language` ("ar" or "en"), a batch at a
        time; [brackets] and {{fields}} kept as such, numbers kept. (The new state, how
        many pieces changed.) A piece that loses a number or a field stays as it was."""
        target = "Arabic (Arabic script only)" if language == "ar" else "English"
        pieces = [
            (owner, name, n, get_text(owner, name, n))
            for owner, name, n in walk_texts(state)
            if get_text(owner, name, n).strip()
            and not PLACEHOLDER.fullmatch(get_text(owner, name, n).strip())
            and not _written_in(get_text(owner, name, n), language)
        ]
        changed = state.model_copy(deep=True)
        position = {(id(o), f, i): k for k, (o, f, i) in enumerate(walk_texts(state))}
        targets = list(walk_texts(changed))
        count = 0
        batch: list[tuple[Any, str, int | None, str]] = []
        batches: list[list[tuple[Any, str, int | None, str]]] = []
        size = 0
        for piece in pieces:
            if batch and (len(batch) >= 30 or size + len(piece[3]) > 3500):
                batches.append(batch)
                batch, size = [], 0
            batch.append(piece)
            size += len(piece[3])
        if batch:
            batches.append(batch)
        texts_schema = {
            "type": "object",
            "properties": {"texts": {"type": "array", "items": {"type": "string"}}},
            "required": ["texts"],
        }
        retry: list[tuple[Any, str, int | None, str]] = []
        for round_ in (1, 2):
            for part in batches:
                listing = "\n".join(
                    f"{k}. {p[3]}"
                    + (
                        # Asked again for losing a number ("Q3" written "the third
                        # quarter"): the numbers to keep, named (2026-11-09).
                        f"  (keep as digits: {', '.join(sorted(set(re.findall(r'[0-9]+', p[3]))))})"
                        if round_ == 2 and re.search(r"[0-9]", p[3])
                        else ""
                    )
                    for k, p in enumerate(part, 1)
                )
                prompt = (
                    f"Translate each numbered piece of a document into {target}. Formal, "
                    "natural wording, not word for word. Keep {{fields}} exactly as they are; "
                    "keep [brackets] as brackets, with the words inside translated; keep every "
                    "number; keep **bold** marks. A heading stays a short heading. Use only "
                    f"{target.split(' (')[0]} -- no word in any other language or script.\n\n"
                    f"{listing}\n\n"
                    'Return {"texts": ["<1 translated>", "<2 translated>", ...]} -- the same '
                    "number, the same order."
                )
                reply = self.ask(prompt, texts_schema, max_tokens=6144, temperature=0.1)
                texts = reply.get("texts", []) if isinstance(reply, dict) else []
                for piece, after in zip(part, texts, strict=False):
                    owner, name, n, before = piece
                    after = unnumbered(str(after).strip(), before)
                    if not after or after == before:
                        continue
                    if FOREIGN_SCRIPT.search(after):
                        # Chinese or Hebrew slipped in ("经历了"): asked again,
                        # and on the second time only what is foreign is taken out.
                        if round_ == 1:
                            retry.append(piece)
                            continue
                        after = FOREIGN_SCRIPT.sub("", after).strip()
                    numbers = set(re.findall(r"\d+", after))
                    kept_numbers = set(re.findall(r"\d+", before)) <= numbers
                    kept_fields = set(PLACEHOLDER.findall(before)) <= set(
                        PLACEHOLDER.findall(after)
                    )
                    if not (kept_numbers and kept_fields):
                        if round_ == 1 and kept_fields:
                            retry.append(piece)  # once more, told which numbers to keep
                        continue
                    o, f, i = targets[position[(id(owner), name, n)]]
                    set_text(o, f, i, after)
                    count += 1
            if not retry:
                break
            batches, retry = [retry], []
        return changed, count

    # --- wording -----------------------------------------------------------------------

    def rewrite_section(
        self, state: DocState, ref: str, instruction: str
    ) -> tuple[DocState, list[str]]:
        """A section's words rewritten as `instruction` asks ("more punchy", "more formal",
        "shorter"), one piece at a time in the same order; (the new state, what changed).
        A piece whose new words bring a number or a name the document and the request do
        not have is left as it was."""
        from offline_analyzer.builder.fill import Sources

        section = state.section(ref)
        if section is None:
            raise BadReply(f"there is no section called {ref!r}")
        index = state.sections.index(section)
        pieces = [
            (owner, name, n, get_text(owner, name, n))
            for owner, name, n in walk_texts(state)
            if _in_section(state, section.id, owner)
            and name not in ("title", "org", "dates", "location", "label", "columns", "")
            and get_text(owner, name, n).strip()
        ]
        if not pieces:
            raise BadReply(f"{section.title or section.id} has no words to rewrite")
        listing = "\n".join(f"{n}. {p[3]}" for n, p in enumerate(pieces, 1))
        prompt = (
            "Rewrite each numbered piece of this document's section as asked. Keep every fact "
            "-- names, numbers, dates, companies, skills -- and add none. Same language. Plain "
            "words, no filler.\n\n"
            f"Section: {section.title or section.id}\n"
            f'Asked: "{instruction.strip()}"\n\n{listing}\n\n'
            'Return {"texts": ["<1 rewritten>", "<2 rewritten>", ...]} -- '
            "the same number, the same order."
        )
        texts_schema = {
            "type": "object",
            "properties": {"texts": {"type": "array", "items": {"type": "string"}}},
            "required": ["texts"],
        }
        allowed = Sources("\n".join(state.texts()) + "\n" + instruction)
        shorter = bool(
            re.search(r"\bshort|\bconcise|\btrim|\bcondense|\bbrief|\bcut", instruction, re.I)
        )
        changed = state.model_copy(deep=True)
        position = {(id(o), n, i): k for k, (o, n, i) in enumerate(walk_texts(state))}
        targets = list(walk_texts(changed))
        done: list[str] = []
        self.last_problem = ""
        if shorter:
            # A small model rewords a tight sentence at the same length: told how to cut.
            goals = "; ".join(
                f"piece {n}: at most {max(20, int(len(p[3]) * 0.75))} characters"
                for n, p in enumerate(pieces, 1)
            )
            prompt += (
                f"\n\nEach piece must get clearly SHORTER ({goals}). Cut words, not facts: a "
                "phrase instead of a sentence, no 'who'/'that'/'in order to', a colon or a "
                "comma instead of a verb. Example: 'Teacher who plans the lessons for primary "
                "classes and organises the school trips in Zahle.' -> 'Primary teacher: lesson "
                "plans, school trips in Zahle.'"
            )
        for attempt in (1, 2):
            reply = self.ask(prompt, texts_schema)
            texts = reply.get("texts", []) if isinstance(reply, dict) else []
            added: list[str] = []
            longer: list[tuple[str, str]] = []
            for (owner, name, n, before), after in zip(pieces, texts, strict=False):
                after = unnumbered(str(after).strip(), before)
                if not after or after == before:
                    continue
                if not allowed.written_from(after):
                    added.append(after)
                    continue
                if shorter and len(after) >= len(before):
                    longer.append((before, after))  # asked shorter, and it is not
                    continue
                o, f, i = targets[position[(id(owner), name, n)]]
                set_text(o, f, i, after)
                done.append(after)
            self.last_problem = "" if done else "facts" if added else "longer" if longer else ""
            if done or not (added or longer) or attempt == 2:
                break
            if added:
                prompt += (
                    "\n\nYour last version added facts the document does not have: "
                    + " | ".join(a[:120] for a in added[:2])
                    + ". Rewrite again using ONLY the facts already in the pieces: no new "
                    "numbers, names, companies, years or claims."
                )
            else:
                limits = "; ".join(
                    f"piece {pieces.index(p) + 1}: under {int(len(b) * 0.8)} characters"
                    for b, _ in longer[:3]
                    for p in pieces
                    if p[3] == b
                )
                prompt += (
                    "\n\nYour last version was not shorter. Each piece must be shorter than it "
                    f"is now ({limits}): cut filler words, keep every fact."
                )
        del index
        return changed, done

    # --- fitting -----------------------------------------------------------------------

    def condense(
        self, state: DocState, target: int, *, only: str | None = None
    ) -> tuple[DocState, list[str]]:
        """The longest pieces of text, shorter, every number and name kept; (the new
        state, one line per piece shortened). Pieces whose shorter version loses a fact
        are left as they were."""
        pieces = [
            (owner, name, index, get_text(owner, name, index))
            for owner, name, index in walk_texts(state)
            if len(get_text(owner, name, index)) > 60
            and name not in ("title", "columns", "")
            and (only is None or _in_section(state, only, owner))
        ]
        pieces.sort(key=lambda p: len(p[3]), reverse=True)
        pieces = pieces[:20]
        if not pieces:
            return state, []
        listing = "\n".join(f"{n}. {p[3]}" for n, p in enumerate(pieces, 1))
        prompt = "\n\n".join(
            [
                skill("LAYOUT_AND_FIT"),
                f"## Shorten each of these (the document must fit on {target} page(s))\n{listing}",
                'Return {"texts": ["<1 shorter>", "<2 shorter>", ...]} -- the same number, the '
                "same order.",
            ]
        )
        reply = self.ask(
            prompt,
            {
                "type": "object",
                "properties": {"texts": {"type": "array", "items": {"type": "string"}}},
                "required": ["texts"],
            },
        )
        shorter = reply.get("texts", []) if isinstance(reply, dict) else []
        done: list[str] = []
        changed = state.model_copy(deep=True)
        mapping = {id(o): o for o, *_ in walk_texts(state)}
        targets = list(walk_texts(changed))
        originals = list(walk_texts(state))
        position = {(id(o), n, i): k for k, (o, n, i) in enumerate(originals)}
        for (owner, name, index, before), after in zip(pieces, shorter, strict=False):
            after = unnumbered(str(after).strip(), before)
            if not after or len(after) >= len(before) or not keeps_facts(before, after):
                continue
            where = position.get((id(owner), name, index))
            if where is None:
                continue
            o, n, i = targets[where]
            set_text(o, n, i, after)
            done.append(f"{before[:40]}... -> {after[:40]}...")
        del mapping
        return changed, done


def _in_section(state: DocState, ref: str, owner: object) -> bool:
    section = state.section(ref)
    if section is None:
        return False
    return owner is section or owner in section.entries or owner in section.pairs


#: Scripts that are never right in an Arabic or English document: Chinese, Japanese,
#: Korean, Hebrew, Cyrillic, Greek, Thai, Indic ... -- Qwen slips into them now and then
#: (Thai in an Arabic article, 2026-11-06 evaluation).
FOREIGN_SCRIPT = re.compile(
    r"[\u0370-\u03ff\u0400-\u052f\u0530-\u05ff\u0900-\u0dff\u0e00-\u0e7f\u10a0-\u10ff"
    r"\u1200-\u137f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+"
)
#: A field name longer than this is the model running away, not a name.
_LONGEST_NAME = 40
#: An article or an essay asked for: "an article about ...", "اكتب مقالا عن ...".
ARTICLE = re.compile(
    r"\b(?:articles?|essays?|blog\s+posts?|op-?eds?)\b|(?<!\w)(?:ال)?مقال[اةه]?(?!\w)",
    re.IGNORECASE,
)


def unnumbered(after: str, before: str) -> str:
    """The model's text without the number it was listed under ("5. Introduction"), when
    the text it came from had none."""
    numbered = re.compile(r"^\s*\d{1,3}\s*[.)\-:]\s+")
    return after if numbered.match(before) else numbered.sub("", after, count=1)


def keeps_facts(before: str, after: str) -> bool:
    """Every number, and every capitalised name, of `before` is still in `after`."""
    numbers = set(re.findall(r"\d[\d,.]*\d|\d", before))
    if not all(n in after for n in numbers):
        return False
    names = {w for w in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][\w&+#.-]{2,}", before)}
    lowered = after.casefold()
    return all(n.casefold().strip(".") in lowered for n in names)


def outline(state: DocState, *, width: int = 160) -> str:
    """The document as the model sees it: its settings, then each section with its id
    and its numbered content."""
    t, layout = state.typography, state.layout
    lines = [
        f"{'Template' if state.role == 'template' else 'Document'}: "
        f"{state.name or state.doc_type} ({state.doc_type}, {state.language})",
        f"Typography: font {t.body_font}"
        f"{f' / headings {t.heading_font}' if t.heading_font else ''}, body {t.body_size:g} pt, "
        f"headings {t.heading_size:g} pt, title {t.title_size:g} pt, "
        f"line height {t.line_height:g}, "
        f"paragraph spacing {t.paragraph_spacing:g} pt, section spacing {t.section_spacing:g} pt, "
        f"align {t.align}, bullets {t.bullet}, dividers {'on' if t.dividers else 'off'}, "
        f"accent {t.accent or 'none'}",
        f"Page: {layout.page_size} {layout.orientation}, "
        f"margins {layout.margin_top:g}/{layout.margin_right:g}/"
        f"{layout.margin_bottom:g}/{layout.margin_left:g} cm, {layout.columns} column(s)",
        f"Header: title {state.header.title!r}, subtitle {state.header.subtitle!r}, "
        f"details {state.header.details}",
    ]
    for section in state.sections:
        extra = f", column {section.column}" if layout.columns == 2 else ""
        lines.append(f"[{section.id}] {section.title!r} ({section.kind}{extra})")
        for n, text in enumerate(section.paragraphs, 1):
            lines.append(f"  p{n}: {_cut(text, width)}")
        for n, text in enumerate(section.items, 1):
            lines.append(f"  item {n}: {_cut(text, width)}")
        for n, entry in enumerate(section.entries, 1):
            head = " | ".join(p for p in (entry.title, entry.org, entry.location, entry.dates) if p)
            lines.append(f"  entry {n}: {_cut(head, width)}")
            if entry.text:
                lines.append(f"    text: {_cut(entry.text, width)}")
            for b in entry.bullets:
                lines.append(f"    - {_cut(b, width)}")
        for pair in section.pairs:
            lines.append(f"  {pair.label}: {_cut(pair.value, width)}")
        if section.table is not None:
            lines.append(
                f"  table columns: {section.table.columns}; {len(section.table.rows)} rows"
            )
        for signer in section.signers:
            lines.append(f"  signer: {signer}")
    return "\n".join(lines)


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


_OP_PROPERTIES: dict[str, Any] = {
    name: {"type": kind}
    for name, kind in (
        ("scope", "string"), ("section", "string"), ("family", "string"), ("size", "number"),
        ("delta", "number"), ("bold", "boolean"), ("italic", "boolean"), ("upper", "boolean"),
        ("what", "string"), ("value", "number"), ("side", "string"), ("page_size", "string"),
        ("orientation", "string"), ("columns", "integer"), ("align", "string"),
        ("bullet", "string"), ("on", "boolean"), ("color", "string"), ("title", "string"),
        ("kind", "string"), ("text", "string"), ("index", "integer"), ("match", "string"),
        ("position", "string"), ("target", "string"), ("find", "string"), ("replace", "string"),
        ("field", "string"), ("part", "string"), ("pages", "integer"), ("column", "string"),
    )
}  # fmt: skip
_OP_PROPERTIES["items"] = {"type": "array", "items": {"type": "string"}}
_OP_PROPERTIES["rules"] = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {k: {"type": "string"} for k in ("target", "name", "prop", "value")},
    },
}
_OP_PROPERTIES["entry"] = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in ("title", "org", "location", "dates", "text")}
    | {"bullets": {"type": "array", "items": {"type": "string"}}},
}
_OPS_ALLOWED = [n for n in OP_NAMES if n not in ("undo", "rewrite")]
OPS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ops": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"op": {"type": "string", "enum": _OPS_ALLOWED}} | _OP_PROPERTIES,
                "required": ["op"],
            },
        },
        "question": {"type": "string"},
    },
    "required": ["ops"],
}

#: The most items each array of a reply may have, by its name: enough for any real
#: document, and a stop to a model repeating rows until it runs out of tokens.
_MOST = {
    "sections": 14, "details": 6, "paragraphs": 8, "items": 15, "entries": 3, "bullets": 6,
    "pairs": 15, "columns": 8, "rows": 3, "signers": 4, "ops": 12, "texts": 24, "rules": 16,
}  # fmt: skip


def bounded(
    schema: Any,
    name: str = "",
    most: dict[str, int] | None = None,
    default: int = 12,
    longest: int | None = None,
) -> Any:
    """`schema` with `maxItems` on every array: by its property's name, else `default`."""
    limits = _MOST if most is None else most
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "properties" and isinstance(value, dict):
            out[key] = {k: bounded(v, k, limits, default, longest) for k, v in value.items()}
        elif key in ("items", "additionalProperties"):
            out[key] = bounded(value, "", limits, default, longest)  # an array's own items
        else:
            out[key] = value
    if out.get("type") == "array":
        out.setdefault("maxItems", limits.get(name, default))
    if out.get("type") == "string" and longest is not None:
        out.setdefault("maxLength", longest)
    return out


def _in_its_kind(section: Any) -> None:
    """A section's content where its kind draws it: Qwen wrote a text section's
    {{introduction}} as an item, with a repeat name and a signer (2026-11-06
    evaluation: half the form's sections drawn empty)."""
    if section.kind == "text":
        if not section.paragraphs and section.items:
            section.paragraphs, section.items = list(section.items), []
        section.repeat = None
    elif section.kind == "list" and not section.items and section.paragraphs:
        section.items, section.paragraphs = list(section.paragraphs), []
    if section.kind != "signature":
        section.signers = []
    if section.kind not in ("list", "entries", "table"):
        section.repeat = None


def trimmed(state: DocState, *, drafted: bool = False) -> DocState:
    """A designed template tidied: one pattern for each repeating group, no item said
    twice, no list longer than a document needs. `drafted`: a written document, whose
    tables keep their rows."""
    for section in state.sections:
        _in_its_kind(section)
        section.items = list(dict.fromkeys(section.items))[:15]
        section.paragraphs = list(dict.fromkeys(section.paragraphs))[:8]
        if section.table is not None:
            rows: list[list[str]] = []
            for row in section.table.rows:
                if row not in rows:
                    rows.append(row)
            if drafted:
                section.table.rows = rows[:15]
            else:
                section.table.rows = rows[:1] if section.repeat or len(rows) > 3 else rows
        if section.repeat:
            section.entries = section.entries[:1]
            if section.kind == "list":
                section.items = section.items[:1]
        unique = []
        for pair in section.pairs:
            if pair not in unique:
                unique.append(pair)
        section.pairs = unique[:15]
    state.sections = state.sections[:14]
    return state


_ENTRY = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in ("title", "org", "location", "dates", "text")}
    | {"bullets": {"type": "array", "items": {"type": "string"}}},
}
TEMPLATE_SCHEMA: dict[str, Any] = {  # bounded below
    "type": "object",
    "properties": {
        "doc_type": {"type": "string"},
        "name": {"type": "string"},
        "header": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "subtitle": {"type": "string"},
                "details": {"type": "array", "items": {"type": "string"}},
            },
        },
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "kind": {
                        "type": "string",
                        "enum": ["text", "list", "entries", "pairs", "table", "signature"],
                    },
                    # Before the items, as the skill's examples write it: the schema's
                    # order is the order the model must write in, and with "repeat" last
                    # Qwen skipped the items and ran on in the name ("objectives_list_
                    # items_list_items...", Ali 2026-11-06 evaluation: empty sections).
                    "repeat": {"type": "string", "maxLength": _LONGEST_NAME},
                    "hide_title": {"type": "boolean"},
                    "paragraphs": {"type": "array", "items": {"type": "string"}},
                    "items": {"type": "array", "items": {"type": "string"}},
                    "entries": {"type": "array", "items": _ENTRY},
                    "pairs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "value": {"type": "string"},
                            },
                        },
                    },
                    "table": {
                        "type": "object",
                        "properties": {
                            "columns": {"type": "array", "items": {"type": "string"}},
                            "rows": {
                                "type": "array",
                                "items": {"type": "array", "items": {"type": "string"}},
                            },
                        },
                    },
                    "signers": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "kind"],
            },
        },
        "hints": {"type": "object", "additionalProperties": {"type": "string"}},
    },
    "required": ["doc_type", "name", "header", "sections"],
}


def _unbounded(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: _unbounded(v) for k, v in schema.items() if k not in ("maxItems", "maxLength")}
    return schema


#: A drafted document: the template's shape, with room for paragraphs and real lists.
DRAFT_SCHEMA = bounded(
    TEMPLATE_SCHEMA,
    longest=1500,
    most={
        "sections": 12,
        "details": 6,
        "paragraphs": 4,
        "items": 10,
        "pairs": 12,
        "columns": 6,
        "rows": 12,
        "signers": 4,
        "entries": 6,
        "bullets": 6,
    },
)
TEMPLATE_SCHEMA = bounded(TEMPLATE_SCHEMA, longest=240)
OPS_SCHEMA = bounded(OPS_SCHEMA)


#: Notes that describe a document instead of giving its facts ("The document is a CV ...,
#: three jobs are listed ..."; 2026-11-09): the facts were never written.
_DESCRIBED = re.compile(
    r"\bthe\s+(?:document|cv|resume)\s+(?:is|includes|contains|lists)\b"
    r"|\b(?:are|is)\s+(?:listed|included|described|noted)\b|\bcompany\s+[A-C]\b",
    re.IGNORECASE,
)


def _written_in(text: str, language: str) -> bool:
    """`text` is already in `language`: nothing to translate ("ar": more Arabic letters
    than Latin; "en": no Arabic at all)."""
    arabic = len(re.findall(r"[\u0600-\u06ff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if language == "ar":
        return arabic > latin
    return arabic == 0 and latin > 0
