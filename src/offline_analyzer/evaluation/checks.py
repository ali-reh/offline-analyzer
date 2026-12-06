"""Checks for the ways Ask has actually gone wrong, one answer at a time.

The three numbers in scoring.py say whether the right page was found and cited and
the fact was there. What they cannot see is how the answers that went wrong went
wrong: in the QA audit (Task 17) and since, answers in the wrong language, prompt
markup copied into the reply, a list padded with what nobody asked for, the English
lease's rent in the answer about the Arabic one, and "how many people pay rent?"
answered with a count of documents by category. Each of those is a check here.

Three run on every question -- the language, the echo, and citations the app can
read -- because they can go wrong on any of them. The rest run when a question asks
for them in questions.yaml.

Pure: an answer and its trace in, the checks out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from offline_analyzer.core.models import ChatTrace
from offline_analyzer.evaluation.questions import Question
from offline_analyzer.services.chat_service import question_language


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    passed: bool
    #: Why it failed, for the list of misses. Empty when it passed.
    detail: str = ""


#: What the prompts show the model and an answer must never show the user: the tags
#: around passages and records, the form a question reached it in, and the machinery
#: chat_answer.md rule 8 forbids naming. Lower-cased; matched in the lower-cased answer.
ECHOES = (
    "<passage",
    "</passage",
    "<document",
    "<entities",
    "<entity",
    "<state",
    "<connection",
    "question:",
    "the passages",
    "the provided passages",
    "the provided documents",
    "entity record",
)

#: A line that is an item of a list: "- x", "* x", "• x", "1. x", "2) x".
_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S", re.MULTILINE)
#: Anything in square brackets, and the forms of it chat_service reads as a citation
#: (its _MARKER): numbers, one or several, split by a comma or an Arabic comma.
_BRACKET = re.compile(r"\[[^\[\]\n]{1,80}\]")
_CITATION = re.compile(r"\[\d+(?:\s*[,،]\s*\d+)*\]")


def check_answer(question: Question, answer: str, trace: ChatTrace | None) -> list[Check]:
    """Every check that applies to this question, in a fixed order."""
    checks = [_language(question, answer), _echo(answer), _citations(answer)]
    if question.route is not None:
        checks.append(_route(question.route, trace))
    if question.forbid:
        checks.append(_forbid(question.forbid, answer))
    if question.max_items is not None:
        checks.append(_list_length(question.max_items, answer))
    return checks


def _language(question: Question, answer: str) -> Check:
    """Answered in the question's language: an English question answered in Arabic
    because the passage was Arabic was one of the audit's failures."""
    wanted = question.language or question_language(question.question)
    # Judged on the first line, which is where an answer says what it is: a list of
    # names below an Arabic heading is mostly Latin letters, and still in Arabic.
    first = next((line for line in answer.splitlines() if line.strip()), "")
    got = question_language(first) if first else None
    if wanted is None or got is None or got == wanted:
        return Check("language", True)
    return Check("language", False, f"answered in {got}, asked in {wanted}")


def _echo(answer: str) -> Check:
    lowered = answer.casefold()
    found = [echo for echo in ECHOES if echo in lowered]
    if not found:
        return Check("echo", True)
    return Check("echo", False, f"repeats the prompt: {', '.join(found)}")


def _route(wanted: str, trace: ChatTrace | None) -> Check:
    """The router's own call, which is what a fine-tuned router would be trained on --
    even when a library answer declined it afterwards and retrieval answered."""
    got = trace.intent if trace is not None else None
    if got == wanted:
        return Check("route", True)
    detail = f"routed {got or 'nowhere'}, should be {wanted}"
    if trace is not None and got != trace.answer_path and trace.answer_path == "document":
        detail += " (declined, then answered by retrieval)"
    return Check("route", False, detail)


def _citations(answer: str) -> Check:
    """Every bracket is a citation the app can read: [1], [1][3], [1, 3]. Written
    ["سياسة الإجازات" 1], the right answer reached the screen with no source."""
    found = [mark for mark in _BRACKET.findall(answer) if not _CITATION.fullmatch(mark)]
    if not found:
        return Check("citations", True)
    return Check("citations", False, f"citations the app cannot read: {', '.join(found)}")


def _forbid(words: tuple[str, ...], answer: str) -> Check:
    lowered = answer.casefold()
    found = [word for word in words if word.casefold() in lowered]
    if not found:
        return Check("forbid", True)
    return Check("forbid", False, f"says what it must not: {', '.join(found)}")


def _list_length(most: int, answer: str) -> Check:
    items = len(_ITEM.findall(answer))
    if items <= most:
        return Check("list_length", True)
    return Check("list_length", False, f"{items} list items, at most {most} asked for")
