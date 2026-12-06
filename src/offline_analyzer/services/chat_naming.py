"""Chats named by the AI (Ali, 2026-11-05: "name chats using ai naming"), as Claude
names them: after the first exchange, a few words that say what it is about, in place
of the first question cut at 60 characters ("i want you to send me everything yo…").

A chat the person renamed is never named again (chat_sessions.title_source), and a
model that cannot answer leaves the first question as the name.
"""

from __future__ import annotations

import json
import logging
import re

from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.prompts.loader import render

logger = logging.getLogger(__name__)

#: The longest name kept, in characters; and how much of the answer the model reads.
MOST_CHARS = 60
_ANSWER_CHARS = 600
_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"title": {"type": "string", "maxLength": MOST_CHARS}},
    "required": ["title"],
}
_QUOTES = "\"'`" + "".join(map(chr, (0x201C, 0x201D, 0x2018, 0x2019, 0xAB, 0xBB)))


class ChatNamer:
    def __init__(self, model: LanguageModel) -> None:
        self._model = model

    def name(self, question: str, answer: str) -> str | None:
        """A short name for the chat that began with `question` and `answer`; None when
        the model gives nothing usable."""
        if not question.strip():
            return None
        prompt = render(
            "chat_title",
            question=question.strip()[:_ANSWER_CHARS],
            answer=answer.strip()[:_ANSWER_CHARS] or "(no answer yet)",
        )
        try:
            raw = self._model.chat(
                single_turn(prompt),
                json_schema=_SCHEMA,
                max_tokens=48,
                temperature=0.2,
                think=False,
            )
            title = str(json.loads(raw).get("title", ""))
        except Exception:  # a name is a nicety: the first question stays
            logger.info("The chat could not be named", exc_info=True)
            return None
        name = cleaned(title)
        if name is None or not _said_in(name, f"{question} {answer}"):
            # Measured (2026-11-05): "hello" was named "Lease rent for 2024", the
            # prompt's own example. A name is made of what the chat said.
            return None
        return name


def cleaned(title: str) -> str | None:
    """The model's name tidied: one line, no quotes or end stop, at most MOST_CHARS."""
    text = " ".join(title.split()).strip(_QUOTES).strip()
    text = re.sub(r"^(?:chat|conversation)\s+(?:about|on)\s+", "", text, flags=re.IGNORECASE)
    text = text.rstrip(".!?:;,").strip()
    # "Cover letter forCogdevelopers": a small word glued to the next (a name from a link).
    text = re.sub(r"\b(for|of|to|in|on|at|with|about|from|and|by)(?=[A-Z])", r"\1 ", text)
    if not text or len(text.split()) > 10:
        return None
    if len(text) > MOST_CHARS:
        text = text[:MOST_CHARS].rsplit(" ", 1)[0]
    return text[0].upper() + text[1:]


def _said_in(name: str, said: str) -> bool:
    """Whether a name holds a word of the conversation (three letters or more)."""
    words = {w.casefold() for w in re.findall(r"[^\W\d_]{3,}", said)}
    own = {w.casefold() for w in re.findall(r"[^\W\d_]{3,}", name)}
    return bool(own & words) or any(w[:5] in said.casefold() for w in own if len(w) > 5)
