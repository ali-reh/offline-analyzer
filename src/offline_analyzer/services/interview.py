"""Questions the chat asks in the box under it, before it acts (Ali, 2026-11-09: "when the
model has anything unclear it should give a pop up from down, like the one Claude offers,
so it can finalize answers with the user").

Two uses:

- before making a document the person asked to be questioned about ("make me a CV ...
  ask me some questions and when the answers are final create it"): a few questions
  with likely answers to click (`questions_for`); the answers go back to the chat as one
  message ("My answers: ..."), and the document is made with them;
- when the chat cannot tell what is meant ("which document?", "change it or make a new
  one?"): one question whose choices each send their own message (`choosing`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

logger = logging.getLogger(__name__)

#: At most this many questions before a document: enough to write it, few enough to answer.
MOST_QUESTIONS = 5


@dataclass(frozen=True)
class Question:
    """One question: a short header ("Role"), the question, the likely answers to click,
    and whether more than one can be picked. `sends`: in a choice, the message each
    option sends (as typed)."""

    header: str
    question: str
    options: tuple[str, ...] = ()
    multi: bool = False
    sends: tuple[str, ...] = ()


@dataclass(frozen=True)
class Asking:
    """What the box asks: its questions, and what the answers become -- "answers": one
    message with every answer; "choice": the message of the option picked (or the words
    typed in its place)."""

    questions: tuple[Question, ...]
    mode: Literal["answers", "choice", "details"] = "answers"
    arabic: bool = False
    #: What the chat says above the box ("A few questions before I write your CV").
    intro: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


QUESTIONS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "maxItems": MOST_QUESTIONS,
            "items": {
                "type": "object",
                "properties": {
                    "header": {"type": "string", "maxLength": 24},
                    "question": {"type": "string", "maxLength": 160},
                    "options": {
                        "type": "array",
                        "maxItems": 4,
                        "items": {"type": "string", "maxLength": 60},
                    },
                    "multi": {"type": "boolean"},
                },
                "required": ["header", "question", "options", "multi"],
            },
        }
    },
    "required": ["questions"],
}

_PROMPT = """Someone asked for a document, and wants you to ask them a few questions first
and write it once they have answered:

"{request}"

{kind}You work offline and cannot open links: when the request gives a website, ask for
what you would have read there (what the company does, the role). Ask only about this
document, for what you need to write it that the request does
not already say. First the facts only they know: the names, roles, places, dates,
numbers and points it must hold (for example, for a CV: the job it is for, their work
experience, education, skills and contact details; for a letter: who it is to, what it
asks or says, who signs it; for a recommendation: who is recommended, for what, how the
writer knows them, and their strengths). Ask about tone, length or purpose only when the
request leaves them truly open, and last. Never ask what the request already says.

At most {most} questions, the most useful first. For each: a header of one or two words,
the question in one short sentence, and up to 4 likely answers to click -- only where
there are a few usual answers (a level, a choice, a field); none for names, dates,
places, contact details or anything only they know, which they type. multi is true when
several answers can be picked together. {language}
Reply with the JSON object only."""

#: When there is no model, or it gives nothing usable: what a document of the kind needs.
_DEFAULTS: dict[str, list[tuple[str, str, tuple[str, ...], bool]]] = {
    "cv": [
        (
            "Role",
            "What job or field is this CV for?",
            ("Software engineer", "Data analyst", "Project manager"),
            False,
        ),
        (
            "Experience",
            "Where have you worked, in what role, and when?",
            ("No experience yet", "Internships only"),
            False,
        ),
        (
            "Education",
            "What did you study, where, and when did you graduate?",
            ("Bachelor's degree", "Master's degree", "Still studying"),
            False,
        ),
        (
            "Skills",
            "Which skills should it show?",
            ("Programming", "Languages", "Leadership", "Design tools"),
            True,
        ),
        ("Contact", "Which email, phone and city should it show?", (), False),
    ],
    "letter": [
        ("To", "Who is the letter to (name, role, organisation)?", (), False),
        ("Purpose", "What should the letter ask for or say?", (), False),
        (
            "Tone",
            "How formal should it be?",
            ("Formal", "Friendly but professional", "Warm"),
            False,
        ),
        ("Sender", "Whose name, role and contact go at the end?", (), False),
    ],
}
_GENERIC = [
    ("Purpose", "What is it for, and who will read it?", (), False),
    ("Key points", "What must it say? List the main points.", (), False),
    ("Details", "Which names, dates, places or amounts should it use?", (), False),
    (
        "Length",
        "How long should it be?",
        ("One page", "Two to three pages", "As long as needed"),
        False,
    ),
    ("Tone", "Which tone?", ("Formal", "Neutral", "Persuasive"), False),
]
_ARABIC_DEFAULTS = {
    "cv": [
        ("الوظيفة", "لأي وظيفة أو مجال هذه السيرة الذاتية؟", (), False),
        ("الخبرة", "أين عملت، وبأي منصب، ومتى؟", ("لا خبرة بعد", "تدريب فقط"), False),
        ("التعليم", "ماذا درست، وأين، ومتى تخرجت؟", ("بكالوريوس", "ماجستير", "ما زلت أدرس"), False),
        ("المهارات", "ما المهارات التي تريد إظهارها؟", ("البرمجة", "اللغات", "القيادة"), True),
        ("التواصل", "ما البريد والهاتف والمدينة؟", (), False),
    ],
}
_ARABIC_GENERIC = [
    ("الغرض", "ما الغرض منه ومن سيقرؤه؟", (), False),
    ("النقاط", "ما النقاط الأساسية التي يجب أن يتضمنها؟", (), False),
    ("التفاصيل", "ما الأسماء والتواريخ والأماكن أو المبالغ؟", (), False),
    ("الطول", "ما الطول المناسب؟", ("صفحة واحدة", "صفحتان أو ثلاث", "حسب الحاجة"), False),
]


#: The builder's kinds, said in words for the prompt.
_KIND_NAMES = {
    "cv": "a CV", "cv_two_column": "a CV", "cover_letter": "a cover letter", "letter": "a letter",
    "invoice": "an invoice", "meeting_notes": "meeting minutes", "report": "a report",
    "project_proposal": "a project proposal", "certificate": "a certificate", "memo": "a memo",
    "internship_report": "an internship report",
}  # fmt: skip


def questions_for(
    request: str, model: Any | None, kind: str | None, *, arabic: bool = False
) -> list[Question]:
    """The questions to ask before making what `request` asks for: the model's, about
    this request; else what a document of its kind needs. `model` is the builder's
    (BuilderModel: `.ask(prompt, schema)`)."""
    if model is not None:
        prompt = _PROMPT.format(
            request=request.strip()[:1500],
            kind=f"It is {_KIND_NAMES[kind]}. " if kind in _KIND_NAMES else "",
            most=MOST_QUESTIONS,
            language=(
                "Write the headers, questions and answers in Arabic."
                if arabic
                else "Write them in the language of the request."
            ),
        )
        try:
            raw = model.ask(prompt, QUESTIONS_SCHEMA, max_tokens=1200, temperature=0.2)
            found = _from_reply(raw, request)
            if found:
                return found
        except Exception:  # the model is a help here: the defaults stand in
            logger.exception("The model's questions could not be used; the usual ones instead")
    key = (
        "cv"
        if kind in ("cv", "cv_two_column")
        else "letter"
        if kind in ("letter", "cover_letter")
        else ""
    )
    table = (
        (_ARABIC_DEFAULTS.get(key) or _ARABIC_GENERIC)
        if arabic
        else (_DEFAULTS.get(key) or _GENERIC)
    )
    return [Question(h, q, o, m) for h, q, o, m in table][:MOST_QUESTIONS]


def _from_reply(raw: object, request: str) -> list[Question]:
    items = raw.get("questions") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []
    found: list[Question] = []
    for item in items[:MOST_QUESTIONS]:
        if not isinstance(item, dict):
            continue
        question = " ".join(str(item.get("question") or "").split())
        if len(question) < 5:
            continue
        header = " ".join(str(item.get("header") or "").split())[:24] or question.split("?")[0][:24]
        options = tuple(
            dict.fromkeys(
                " ".join(str(o).split())[:60]
                for o in (item.get("options") or [])
                if isinstance(o, str) and o.strip()
            )
        )[:4]
        found.append(Question(header, question, options, bool(item.get("multi"))))
    return found


def choosing(question: str, choices: Sequence[tuple[str, str]], *, arabic: bool = False) -> Asking:
    """One question whose choices each send their own message: (shown, sent)."""
    return Asking(
        questions=(
            Question(
                "سؤال" if arabic else "Question",
                question,
                tuple(shown for shown, _ in choices),
                False,
                tuple(sent for _, sent in choices),
            ),
        ),
        mode="choice",
        arabic=arabic,
    )


def details_asked(fields: Sequence[tuple[str, str]], *, arabic: bool = False) -> Asking:
    """The fields a document made still has empty, asked one by one: "Full name",
    "Email" ... -- the answers fill them ("My details: ..."), in code."""
    from offline_analyzer.builder.arabic import field_in_arabic

    questions = []
    for name, hint in fields[: MOST_QUESTIONS + 1]:
        said = name.split(".")[-1].replace("_", " ").strip()
        header = said[:1].upper() + said[1:]
        if arabic:
            # «رقم الفاتورة؟», not «ما هو Invoice number؟» (Ali, 2026-11-10); the answer
            # comes back under this name, and the builder reads it (_details_given).
            header = field_in_arabic(name.split(".")[-1])
            question = f"{header}؟"
        else:
            question = f"{header}?" + (f" ({hint})" if hint and len(hint) < 80 else "")
        questions.append(Question(header, question))
    intro = (
        "بقيت هذه الحقول فارغة في المستند:" if arabic else "These are still empty in the document:"
    )
    return Asking(tuple(questions), "details", arabic, intro)


def free_answer(question: str, prefix: str, *, arabic: bool = False) -> Asking:
    """A question with no answers to pick, typed in the box: what is typed is sent after
    `prefix` ("In Cover letter: add some content -- ")."""
    return Asking(
        (Question("سؤال" if arabic else "Question", question),),
        "choice",
        arabic,
        extra={"prefix": prefix},
    )


def answers_message(asking: Asking, answers: Sequence[Sequence[str]]) -> str:
    """The answers as one message to the chat: "My answers:" and a line each; a question
    skipped is said to be skipped, so nothing is made up for it."""
    lines = []
    for question, picked in zip(asking.questions, answers, strict=False):
        said = ", ".join(a.strip() for a in picked if a.strip())
        if not said and asking.mode == "details":
            continue  # a field skipped stays empty
        if not said:
            said = "لا إجابة" if asking.arabic else "(skipped)"
        lines.append(f"- {question.header}: {said}")
    if asking.mode == "details":
        head = "My details:"
        if not lines:
            return ""
    else:
        head = "إجاباتي:" if asking.arabic else "My answers:"
    return head + "\n" + "\n".join(lines)


def is_arabic(text: str) -> bool:
    letters = re.findall(r"[^\W\d_]", text)
    return bool(letters) and sum("؀" <= c <= "ۿ" for c in letters) / len(letters) > 0.4
