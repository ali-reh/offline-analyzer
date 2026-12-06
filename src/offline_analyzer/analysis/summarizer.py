"""Map-reduce summarisation: summarise each chunk, then combine the chunk summaries
into a document Summary. Keeps within llm.n_ctx for arbitrarily long documents.

A one-prompt summary works until someone imports a 300-page contract, then fails on
exactly the documents worth summarising. Here every prompt is built from a bounded
number of chunks, and if the combined summaries are still too long they are combined
again, so the prompt size stops depending on the document's.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Sequence

from offline_analyzer.config.preferences import OTHER, SAME
from offline_analyzer.config.settings import LlmSection, SummarySection
from offline_analyzer.core.errors import AnalyzerError
from offline_analyzer.core.models import Chunk, Summary
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.processing.language import detect

logger = logging.getLogger(__name__)

SYSTEM = "You summarize documents accurately and do not invent facts."

#: What summarize_document.md must return. Passed to the model as a grammar, so the
#: reply parses instead of being coaxed into shape afterwards.
DOCUMENT_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "short": {"type": "string"},
        "detailed": {"type": "string"},
        "key_points": {"type": "array", "items": {"type": "string"}},
        "keywords": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["short", "detailed", "key_points", "keywords"],
}


def _strings(value: object) -> list[str]:
    """A list of non-empty strings, whatever the model sent. The grammar asks for an
    array of strings; a model that ignores it must not take the whole summary down."""
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


# Words nearly every French or English page uses and the other language does not:
# enough to tell the two apart on a paragraph, where the script alone cannot.
_FRENCH = (
    "le la les des du de et est une un pour par dans sur au aux avec que qui ce "
    "cette sont il elle pas ne nous vous leur été être chaque entre"
)
_FRENCH_WORDS = frozenset(_FRENCH.split())
_ENGLISH = (
    "the and of to is in for with that this are be by it as at from or an was "
    "were each between which shall"
)
_ENGLISH_WORDS = frozenset(_ENGLISH.split())
_WORD = re.compile(r"[a-zà-ÿœæ']+")


def written_in(text: str) -> str | None:
    """The language a document is written in, as the summary rules name it: English,
    Arabic, French, OTHER for another script, or None when there is too little to say.

    The import's detector reads scripts, so French is "en" to it. The summary rules
    are the one place the two must be told apart, and common words do it.
    """
    language = detect(text).language
    if language is None:
        return None
    if language == "ar":
        return "Arabic"
    if language != "en":
        return OTHER
    words = _WORD.findall(text[:20_000].lower())
    french = sum(word in _FRENCH_WORDS for word in words)
    english = sum(word in _ENGLISH_WORDS for word in words)
    if not french and not english:
        return None
    return "French" if french > english else "English"


def language_instruction(rules: dict[str, str], language: str | None) -> str:
    """The one sentence on the answer's language every step of a summary gets.

    The language is settled here, once, not left to the model: given "French: write
    in English" beside a French excerpt, qwen3:8b wrote French, and the steps after,
    told to keep the language of what they read, kept it French to the end.
    """
    if language is None:
        # Not enough text to tell: the rule for the rest, else the text's own.
        target = rules.get(OTHER, SAME)
        return _keep_or_write(target, "the text's")
    target = rules.get(language, rules.get(OTHER, SAME))
    if target in (SAME, language):
        known = language if language != OTHER else "the text's own language"
        return f"Write in {known}, the language of the text."
    source = language if language != OTHER else "another language"
    return (
        f"Write in {target}. The text is in {source}: translate what it says into "
        f"{target}, keeping names, numbers and dates exactly as written."
    )


def _keep_or_write(target: str, whose: str) -> str:
    if target == SAME:
        return f"Answer in {whose} own language."
    return f"Write in {target}, translating if the text is in another language."


def _carry_on() -> None:
    return None


class Summarizer:
    def __init__(
        self,
        model: LanguageModel,
        *,
        llm: LlmSection,
        summary: SummarySection,
    ) -> None:
        self._model = model
        self._llm = llm
        self._summary = summary
        self._check: Callable[[], None] = _carry_on

    def summarize(
        self,
        document_id: str,
        title: str,
        chunks: Sequence[Chunk],
        *,
        check: Callable[[], None] | None = None,
    ) -> Summary:
        """`check` is called before each model call and raises to stop: Cancel, for a
        summary run on its own from Documents. The import stops between files."""
        self._check = check or _carry_on
        if not chunks:
            raise AnalyzerError(f"Nothing to summarize: {title} has no chunks.")
        language = language_instruction(
            self._summary.output_languages,
            written_in("\n".join(chunk.text for chunk in chunks[:8])),
        )
        sections = [self._summarize_chunk(title, chunk, language) for chunk in chunks]
        return self._combine(document_id, title, sections, language)

    # --- map ----------------------------------------------------------------

    def _summarize_chunk(self, title: str, chunk: Chunk, language: str) -> str:
        prompt = render("summarize_chunk", title=title, text=chunk.text, language=language)
        return self._complete(prompt).strip()

    # --- reduce -------------------------------------------------------------

    def _combine(
        self, document_id: str, title: str, sections: Sequence[str], language: str
    ) -> Summary:
        """Reduce the section summaries until they fit one prompt, then write the
        document summary from them.

        Rounds, not one pass: a document long enough that its *summaries* overflow the
        context is exactly the case a single combine prompt gets wrong.
        """
        current = list(sections)
        for round_number in range(self._summary.max_rounds):
            if len(current) <= self._summary.combine_batch and self._fits(title, current):
                break
            current = self._reduce_once(title, current, language)
            logger.debug("Combine round %d left %d section(s)", round_number + 1, len(current))
        else:
            # Out of rounds and still too long: summarise what fits rather than fail,
            # and say so, because a truncated summary that claims to be whole is worse
            # than a short one that does not.
            logger.warning(
                "%s did not reduce in %d rounds; summarising the sections that fit",
                title,
                self._summary.max_rounds,
            )
            current = self._fitting_prefix(title, current)

        prompt = render(
            "summarize_document", title=title, text=self._joined(current), language=language
        )
        payload = self._complete(prompt, json_schema=DOCUMENT_SCHEMA)
        try:
            return self._parse(document_id, payload)
        except AnalyzerError:
            # Cut off at max_tokens: a dense deck's key points ran past 1,024 tokens and
            # the import failed the whole document over its summary. Once more, with room.
            logger.info("The summary of %s was cut off; asking again with more room", title)
            payload = self._complete(
                prompt, json_schema=DOCUMENT_SCHEMA, max_tokens=self._llm.max_tokens * 2
            )
            return self._parse(document_id, payload)

    def _reduce_once(self, title: str, sections: Sequence[str], language: str) -> list[str]:
        """One round: each batch of section summaries becomes a single summary."""
        batch = self._summary.combine_batch
        groups = [sections[start : start + batch] for start in range(0, len(sections), batch)]
        if len(groups) == 1 and len(groups[0]) == 1:
            # Nothing left to merge; another round would loop forever.
            return list(sections)
        return [
            self._complete(
                render("summarize_chunk", title=title, text=self._joined(group), language=language)
            )
            for group in groups
        ]

    def _fitting_prefix(self, title: str, sections: Sequence[str]) -> list[str]:
        kept: list[str] = []
        for section in sections:
            if not self._fits(title, [*kept, section]):
                break
            kept.append(section)
        return kept or [sections[0]]

    # --- budget -------------------------------------------------------------

    def _fits(self, title: str, sections: Sequence[str]) -> bool:
        """Does the combine prompt leave the model room to answer?

        The reply comes out of the same context window as the prompt, so the budget is
        n_ctx minus what the answer may need, not n_ctx.
        """
        prompt = render("summarize_document", title=title, text=self._joined(sections))
        return self._model.count_tokens(SYSTEM + prompt) <= self.prompt_budget

    @property
    def prompt_budget(self) -> int:
        return max(1, self._llm.n_ctx - self._llm.max_tokens)

    @staticmethod
    def _joined(sections: Sequence[str]) -> str:
        return "\n\n".join(sections)

    # --- model ---------------------------------------------------------------

    def _complete(
        self,
        prompt: str,
        json_schema: dict[str, object] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        self._check()
        return self._model.complete(
            prompt,
            system=SYSTEM,
            max_tokens=max_tokens or self._llm.max_tokens,
            temperature=self._llm.temperature,
            json_schema=json_schema,
        )

    def _parse(self, document_id: str, payload: str) -> Summary:
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise AnalyzerError(f"The model did not return JSON: {payload[:200]!r}") from exc
        if not isinstance(data, dict):
            raise AnalyzerError(f"Expected a JSON object, got {type(data).__name__}")
        return Summary(
            document_id=document_id,
            short=str(data.get("short", "")).strip(),
            detailed=str(data.get("detailed", "")).strip(),
            key_points=_strings(data.get("key_points")),
            keywords=_strings(data.get("keywords")),
            model=self._model.name,
        )
