"""Filling a template one question at a time (Ali, 2026-11-03: "guide the user while
filling a template ... like Claude and ChatGPT").

The guide is made in code, not by the model, so it is quick, never skips a field and
never claims to have filled one: it takes the open fields in the template's order,
asks about each in plain words (in the template's language), offers what is already
known -- a saved detail, or the values the user's files disagree on -- and stores
the answer as the user's own value. Every question and answer goes into the
project's conversation, so the chat reads like one.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from offline_analyzer.core.models import (
    FieldContent,
    FieldKind,
    FieldStatus,
    FieldValue,
    FillProject,
    ProjectMessage,
    TemplateField,
)
from offline_analyzer.core.ports import LanguageModel, ProjectRepository
from offline_analyzer.llm.prompts.loader import render
from offline_analyzer.services.fill_chat_service import (
    field_lines,
    language_of,
    template_language,
)
from offline_analyzer.services.project_service import ProjectService
from offline_analyzer.services.user_profile import UserProfileService

logger = logging.getLogger(__name__)

#: What the guide asks about: one answer in the chat can hold one of these. A table
#: is filled in the list of fields, a line to sign after printing.
GUIDED_KINDS = (FieldKind.TEXT, FieldKind.PARAGRAPH, FieldKind.DATE, FieldKind.LIST)

#: Answers that mean "leave this one for now".
SKIP_WORDS = {"skip", "next", "later", "pass", "تخطي", "تخطَّ", "التالي", "لاحقا", "لاحقًا"}

#: Between the first question's "how this works" and the question itself.
_BREAK = chr(10) * 2

_WORDS = {
    "English": {
        FieldKind.TEXT: 'What should go in "{label}"?',
        FieldKind.PARAGRAPH: 'What should "{label}" say? A few sentences are fine.',
        FieldKind.DATE: 'What is the date for "{label}"? Any way of writing it is fine.',
        FieldKind.LIST: 'What goes in "{label}"? Put each item on its own line or after a comma.',
        "disagree": (
            'Your files give different values for "{label}": {choices}. Which one is right?'
        ),
        "saved": "From your saved details: {value}",
        "step": "Question {number} of {total}",
        "expects": "It should be: {expects}.",
        "again": 'Let\'s change "{label}". It now says: {value}. What should it say instead?',
        "about": '"{label}" is one of the places this document needs filled in.',
        "type_it": "Type your answer when you are ready, or press Skip.",
        "summary": "That's every question. Here is where your document stands:",
        "none_filled": "Nothing is filled yet.",
        "still_empty": "Still empty: {fields}.",
        "next_empty": (
            'You can press "Write the rest for me" (under Your information) to fill '
            "what is empty, fill it yourself in the list on the right, or go on: "
            '"Approve", then "Generate", "Preview" and "Download", along the top.'
        ),
        "next_full": (
            'Everything is there. Press "Approve", then "Generate", "Preview" and '
            '"Download", along the top.'
        ),
        "nothing": "Nothing is left to ask: every field has a value.",
        "skipped": "Skipped for now.",
        "put": 'Put in "{label}": {value}',
        "welcome_back": (
            "Welcome back! Let's start again from the first question that still needs "
            "an answer." + _BREAK
        ),
        "intro": (
            "Let's fill this in together. I'll ask one question at a time; type your "
            "answer below, pick a suggestion, or press Skip." + _BREAK
        ),
    },
    "Arabic": {
        FieldKind.TEXT: "ماذا نكتب في «{label}»؟",
        FieldKind.PARAGRAPH: "ماذا يجب أن يقول «{label}»؟ بضع جمل تكفي.",
        FieldKind.DATE: "ما هو «{label}»؟ أي طريقة لكتابة التاريخ مقبولة.",
        FieldKind.LIST: "ما الذي يندرج تحت «{label}»؟ اكتب كل عنصر في سطر أو افصل بفاصلة.",
        "disagree": "ملفاتك تذكر قيمًا مختلفة لـ«{label}»: {choices}. أيّها الصحيح؟",
        "saved": "من بياناتك المحفوظة: {value}",
        "step": "السؤال {number} من {total}",
        "expects": "يجب أن يكون: {expects}.",
        "again": "لنغيّر «{label}». مكتوب فيه الآن: {value}. ماذا تريد أن نكتب بدلًا منه؟",
        "about": "«{label}» من الأماكن التي يجب تعبئتها في هذا المستند.",
        "type_it": "اكتب إجابتك عندما تكون جاهزًا، أو اضغط «تخطٍّ».",
        "summary": "انتهت الأسئلة. هذا ما وصل إليه مستندك:",
        "none_filled": "لم يُعبّأ شيء بعد.",
        "still_empty": "ما زال فارغًا: {fields}.",
        "next_empty": (
            "يمكنك الضغط على «اكتب الباقي عني» (تحت «معلوماتك») لتعبئة ما هو فارغ، أو "
            "تعبئته بنفسك من القائمة، أو المتابعة: «اعتماد» ثم «إنشاء» و«معاينة» و«تنزيل» "
            "في الأعلى."
        ),
        "next_full": "كل شيء جاهز. اضغط «اعتماد» ثم «إنشاء» و«معاينة» و«تنزيل» في الأعلى.",
        "nothing": "لا شيء آخر للسؤال عنه: لكل حقل قيمة.",
        "skipped": "تم التخطي حاليًا.",
        "put": "وُضع في «{label}»: {value}",
        "welcome_back": "أهلًا بعودتك! لنبدأ من جديد من أول سؤال ما زال بلا إجابة." + _BREAK,
        "intro": (
            "لنملأ هذا معًا. سأطرح سؤالًا واحدًا في كل مرة؛ اكتب إجابتك في الأسفل، أو اختر "
            "اقتراحًا، أو اضغط «تخطٍّ»." + _BREAK
        ),
    },
}


@dataclass(frozen=True)
class GuideStep:
    """One question: the field it is about and what can be offered as the answer."""

    key: str
    label: str
    kind: FieldKind
    #: The question as the chat shows it, in the template's language.
    question: str
    #: "Question 2 of 7".
    progress: str
    #: A value to offer with one click (a saved detail), or None.
    suggestion: FieldContent | None = None
    #: Where the suggestion is from, said in a few words.
    suggestion_from: str = ""
    #: The values the files disagree on, each one click.
    choices: list[str] = field(default_factory=list)
    language: str = "English"


@dataclass(frozen=True)
class Reading:
    """What a message typed while the guide waits means (2B)."""

    #: answer, skip, back, help, jump (to another field) or change (another
    #: field, with its new value).
    intent: str
    #: For jump and change: the field meant.
    key: str = ""
    #: For answer and change: what to write, as the model made it of the reply
    #: ("antonine" -> "Antonine University"). None: the reply as typed.
    value: FieldContent | None = None


@dataclass(frozen=True)
class Summary:
    """Where the document stands when the questions are done (2C)."""

    text: str
    filled: list[str]
    empty: list[str]


class FillGuide:
    def __init__(
        self,
        projects: ProjectService,
        repository: ProjectRepository,
        profile: UserProfileService | None = None,
        model: LanguageModel | None = None,
        *,
        max_tokens: int = 512,
        interface_language: Callable[[], str] | None = None,
    ) -> None:
        """`model` reads each reply ("antonine" -> "Antonine University") and explains
        a field when asked "what should I write here?"; without one, a reply is
        stored as typed and the explanation comes from the template's own notes.
        `interface_language` ("English" or "Arabic") is the language to ask in until
        the person has written something."""
        self._projects = projects
        self._repository = repository
        self._profile = profile
        self._model = model
        self._max_tokens = max_tokens
        self._interface_language = interface_language

    @property
    def reads_with_model(self) -> bool:
        """Whether replies are read by the model (and so take a moment)."""
        return self._model is not None

    def steps(self, project_ref: str, skipped: Iterable[str] = ()) -> list[str]:
        """The fields still to ask about, in the template's order."""
        project = self._projects.open(project_ref)
        left_out = set(skipped)
        return [
            item.key
            for item in self._guided(project)
            if item.key not in left_out and _open(project.values.get(item.key))
        ]

    def next(
        self, project_ref: str, skipped: Iterable[str] = (), *, key: str | None = None
    ) -> GuideStep | None:
        """The next question, or None when nothing is left to ask; with `key`, the
        question for that field again, even when it has an answer ("go back"). It is
        not saved to the conversation: `ask` does that."""
        project = self._projects.open(project_ref)
        left_out = set(skipped)
        guided = self._guided(project)
        # Answered fields keep their place, so the count stays "3 of 7" as you go.
        asked = [
            i
            for i in guided
            if _open(project.values.get(i.key))
            or i.key in left_out
            or _answered(project, i.key)
            or i.key == key
        ]
        if key is not None:
            todo = [i for i in asked if i.key == key]
        else:
            todo = [i for i in asked if i.key not in left_out and _open(project.values.get(i.key))]
        if not todo:
            return None
        item = todo[0]
        language = self.language(project)
        words = _WORDS[language]
        value = project.values.get(item.key)
        choices = list(value.candidates) if value and value.status is FieldStatus.UNCERTAIN else []
        if choices:
            question = words["disagree"].format(label=item.label, choices=" / ".join(choices))
        elif key is not None and value is not None and not _open(value):
            question = words["again"].format(label=item.label, value=_shown(value.value))
        else:
            question = words[item.kind].format(label=item.label)
        expects = self._expects(project, item.key)
        if expects:
            question += " " + words["expects"].format(expects=expects)
        suggestion = self._saved(project.id, item.key) if not choices else None
        return GuideStep(
            key=item.key,
            label=item.label,
            kind=item.kind,
            question=question,
            progress=words["step"].format(number=asked.index(item) + 1, total=len(asked)),
            suggestion=suggestion,
            suggestion_from=words["saved"].format(value=_shown(suggestion)) if suggestion else "",
            choices=choices,
            language=language,
        )

    def ask(
        self,
        project_ref: str,
        skipped: Iterable[str] = (),
        *,
        key: str | None = None,
        said: str | None = None,
        again: bool = False,
    ) -> GuideStep | None:
        """The next question (or `key`'s again), said in the conversation; `said` is
        the user's message that led to it ("go back"). `again`: the person is back
        after leaving, so the guide starts over, and says so. At the end, the
        summary of where the document stands (2C)."""
        project = self._projects.open(project_ref)
        if said:
            self._say(project.id, "user", said)
        step = self.next(project.id, skipped, key=key)
        if step is None:
            if any(m.role == "user" for m in self._repository.messages(project.id)):
                self._say(project.id, "assistant", self.summary(project.id).text)
            else:
                self._say(project.id, "assistant", _WORDS[self.language(project)]["nothing"])
            return None
        words = _WORDS[step.language]
        intro = words["welcome_back"] if again else ""
        if not self._repository.messages(project.id):
            intro = words["intro"]
        self._say(project.id, "assistant", f"{intro}({step.progress}) {step.question}")
        return step

    def answer(
        self,
        project_ref: str,
        key: str,
        text: FieldContent,
        value: FieldContent | None = None,
    ) -> FieldValue | None:
        """The user's answer to `key`'s question, stored as their own value: `value`
        when the model made one of it (`read`), else the reply as typed. When the two
        differ, the conversation says what was put in, so it can be corrected. A
        skip word stores nothing and returns None."""
        project = self._projects.open(project_ref)
        item = next((i for i in self._guided(project) if i.key == key), None)
        if item is None:
            raise KeyError(f"{key} is not a field the guide asks about")
        shown = _shown(text)
        if isinstance(text, str) and _skip(text):
            self._say(project.id, "user", shown)
            self._say(project.id, "assistant", _WORDS[self.language(project)]["skipped"])
            return None
        typed = _parsed(item, text)
        made = _parsed(item, value) if value not in (None, "", []) else typed
        # The field goes with the answer, so "go back" knows what was answered last.
        self._say(project.id, "user", shown, [key] if made not in ("", []) else [])
        if made in ("", []):
            return None
        stored = self._projects.set_value(project.id, key, made)
        if _plain(_shown(made)) != _plain(_shown(typed)):
            words = _WORDS[self.language(project)]
            self._say(
                project.id, "assistant", words["put"].format(label=item.label, value=_shown(made))
            )
        return stored

    def change(self, project_ref: str, key: str, text: str, value: FieldContent) -> FieldValue:
        """Another field changed from the middle of the questions ("change the city
        to Beirut"): stored as the user's, and said in the conversation."""
        project = self._projects.open(project_ref)
        item = next(i for i in self._guided(project) if i.key == key)
        made = _parsed(item, value)
        self._say(project.id, "user", text, [key])
        stored = self._projects.set_value(project.id, key, made)
        words = _WORDS[self.language(project)]
        self._say(
            project.id, "assistant", words["put"].format(label=item.label, value=_shown(made))
        )
        return stored

    def read(self, project_ref: str, key: str, text: str) -> Reading:
        """What a reply to `key`'s question means, and -- for an answer -- what to
        write, made by the model: completed, spelled and formatted for the document
        ("antonine" -> "Antonine University", "next friday" -> a full date). Plain
        commands ("skip", "go back", "?") are read without the model, and without a
        model the reply is the answer as typed."""
        quick = self.understand(project_ref, text)
        if quick.intent != "answer" or self._model is None:
            return quick
        project = self._projects.open(project_ref)
        guided = self._guided(project)
        item = next((i for i in guided if i.key == key), None)
        if item is None:
            return quick
        template = self._projects.template_of(project)
        step = self.next(project.id, key=key)
        expects = self._expects(project, key)
        prompt = render(
            "template_guide_answer",
            category=template.category or "document",
            template=template.name,
            today=date.today().isoformat(),
            label=item.label,
            kind=item.kind.value,
            expects=f"It should be: {expects}." if expects else "",
            question=step.question if step else item.label,
            message=text,
            fields=field_lines(guided, project, self._projects.profile(project)),
        )
        try:
            raw = self._model.chat(
                [{"role": "user", "content": prompt}],
                json_schema=_reading_schema(guided),
                max_tokens=self._max_tokens,
                think=False,
            )
            said = json.loads(raw)
        except Exception:  # the model is a help here, never a must
            logger.exception("Reading a reply failed; it is stored as typed")
            return quick
        if not isinstance(said, dict):
            return quick
        meaning = str(said.get("intent") or "answer")
        made = _made(said)
        if meaning == "change":
            other = str(said.get("field") or "")
            if other == key or other not in {i.key for i in guided}:
                return Reading("answer", key, made)
            return Reading("change", other, made) if made else Reading("jump", other)
        if meaning in ("skip", "back", "help"):
            return Reading(meaning)
        return Reading("answer", key, made)

    # --- understanding what is typed (2B) ---------------------------------------------

    def understand(self, project_ref: str, text: str) -> Reading:
        """What a message means while a question waits: an answer, or "skip", "go
        back", "what should I write here?", or "change the date"."""
        said = text.strip()
        if _skip(said):
            return Reading("skip")
        if _BACK.search(said):
            return Reading("back")
        if _HELP.search(said):
            return Reading("help")
        wanted = _CHANGE.match(said)
        if wanted:
            name = _plain(wanted.group("name") or wanted.group("ar") or "")
            project = self._projects.open(project_ref)
            for item in self._guided(project):
                if name and name in (_plain(item.label), _plain(item.key)):
                    return Reading("jump", item.key)
        return Reading("answer")

    def previous(self, project_ref: str, current: str | None = None) -> str | None:
        """The field answered last, other than `current`: where "go back" goes."""
        project = self._projects.open(project_ref)
        guided = {i.key for i in self._guided(project)}
        for message in reversed(self._repository.messages(project.id)):
            if message.role == "user":
                for key in message.field_updates:
                    if key != current and key in guided:
                        return key
        return None

    def help(
        self,
        project_ref: str,
        key: str,
        message: str,
        on_token: Callable[[str], None] | None = None,
    ) -> str:
        """What belongs in `key`, with an example: the model's words streamed through
        `on_token` when there is a model, else made from the template's own notes."""
        project = self._projects.open(project_ref)
        item = next(i for i in self._guided(project) if i.key == key)
        language = self.language(project)
        self._say(project.id, "user", message)
        expects = self._expects(project, key)
        reply = ""
        if self._model is not None:
            template = self._projects.template_of(project)
            known = [
                f"- {i.label}: {_shown(v.value)}"
                for i in self._guided(project)
                if (v := project.values.get(i.key)) is not None and not _open(v)
            ]
            prompt = render(
                "template_guide_help",
                category=template.category or "document",
                template=template.name,
                language=language,
                label=item.label,
                kind=item.kind.value,
                message=message,
                expects=expects or "(nothing more is said)",
                known="\n".join(known[:12]) or "(nothing yet)",
            )
            try:
                reply = self._model.chat(
                    [{"role": "user", "content": prompt}],
                    max_tokens=self._max_tokens,
                    on_token=on_token,
                    think=False,
                ).strip()
            except Exception:  # the model is optional here: fall back to the notes
                logger.exception("The guide's explanation failed; using the template's notes")
                reply = ""
        if not reply:
            words = _WORDS[language]
            reply = words["about"].format(label=item.label)
            if expects:
                reply += " " + words["expects"].format(expects=expects)
            reply += " " + words["type_it"]
            if on_token is not None:
                on_token(reply)
        self._say(project.id, "assistant", reply)
        return reply

    # --- the end (2C) -------------------------------------------------------------------

    def summary(self, project_ref: str) -> Summary:
        """Every guided field with what it says now, and what is still empty."""
        project = self._projects.open(project_ref)
        words = _WORDS[self.language(project)]
        filled, empty, lines = [], [], []
        for item in self._guided(project):
            value = project.values.get(item.key)
            if _open(value):
                empty.append(item.label)
            else:
                filled.append(item.label)
                lines.append(f"- {item.label}: {_short(_shown(value.value if value else ''))}")
        text = words["summary"] + _BREAK + ("\n".join(lines) or words["none_filled"])
        if empty:
            text += _BREAK + words["still_empty"].format(fields=", ".join(empty))
        text += _BREAK + (words["next_empty"] if empty else words["next_full"])
        return Summary(text=text, filled=filled, empty=empty)

    def language(self, project: FillProject) -> str:
        """The language to ask in: the one the person writes in; before they have
        written, the app's own; else the template's."""
        said = [
            m.content
            for m in self._repository.messages(project.id)
            if m.role == "user" and _LETTER.search(m.content)
        ]
        if said:
            return language_of(" ".join(said[-3:]))
        if self._interface_language is not None:
            chosen = self._interface_language()
            if chosen in _WORDS:
                return chosen
        template = self._projects.template_of(project)
        found = template_language(
            template.name, self._projects.fields(project), self._projects.profile(project)
        )
        return found if found in _WORDS else "English"

    # --- helpers -------------------------------------------------------------------

    def _guided(self, project: FillProject) -> list[TemplateField]:
        return [
            item
            for item in self._projects.fields(project)
            if item.kind in GUIDED_KINDS
            and not item.leave_blank
            and not _locked(project.values.get(item.key))
        ]

    def _expects(self, project: FillProject, key: str) -> str:
        profile = self._projects.profile(project)
        found = profile.fields.get(key) if profile else None
        if found is None:
            return ""
        said = [found.hint] if found.hint else []
        if found.max_words:
            said.append(f"at most {found.max_words} words")
        return "; ".join(said)

    def _saved(self, project_id: str, key: str) -> FieldContent | None:
        if self._profile is None:
            return None
        return next((s.value for s in self._profile.suggestions(project_id) if s.key == key), None)

    def _say(
        self,
        project_id: str,
        role: Literal["user", "assistant"],
        content: str,
        keys: list[str] | None = None,
    ) -> None:
        self._repository.append_message(
            project_id, ProjectMessage(role=role, content=content, field_updates=keys or [])
        )


def _made(said: dict[str, object]) -> FieldContent | None:
    """The value in the model's reading: its items for a list, else its text."""
    items = said.get("items")
    if isinstance(items, list) and any(str(v).strip() for v in items):
        return [str(v).strip() for v in items if str(v).strip()]
    value = str(said.get("value") or "").strip()
    return value or None


def _reading_schema(fields: Sequence[TemplateField]) -> dict[str, object]:
    return {
        "type": "object",
        "properties": {
            "intent": {"type": "string", "enum": ["answer", "skip", "back", "help", "change"]},
            "field": {"type": "string", "enum": ["", *(i.key for i in fields)]},
            "value": {"type": "string"},
            "items": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["intent", "field", "value", "items"],
    }


_LETTER = re.compile(r"[^\W\d_]")


def _skip(text: str) -> bool:
    return text.strip().casefold().strip(".! ") in SKIP_WORDS


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", " ", text.casefold()).strip()


def _short(text: str, limit: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


#: "go back", "previous", "undo that"; Arabic "رجوع", "ارجع", "السابق".
_BACK = re.compile(
    r"^\s*(go\s+)?back\b|^\s*previous\b|^\s*undo\b|^\s*(رجوع|ارجع|إرجع|عودة|السابق)",
    re.IGNORECASE,
)
#: "what should I write here?", "help", "an example?", "I don't know";
#: Arabic "ماذا أكتب", "مساعدة", "مثال", "لا أعرف".
_HELP = re.compile(
    r"^\s*(help|example|\?+)\s*[.!?]*\s*$"
    r"|^\s*(what|how|which|can you|could you|should i|do i)\b.*\?\s*$"
    r"|\b(i\s+don'?t\s+know|not\s+sure|no\s+idea|give\s+me\s+an\s+example)\b"
    r"|(ماذا\s+أكتب|ماذا\s+اكتب|مساعدة|مثال|لا\s+أعرف|لا\s+اعرف)",
    re.IGNORECASE,
)
#: "change the date", "edit my email", "fix Full name"; Arabic "غيّر"/"عدّل".
_CHANGE = re.compile(
    r"^\s*(change|edit|fix|correct|go\s+to|redo)\s+(the\s+|my\s+)?(?P<name>.+?)\s*[.!]*\s*$"
    r"|^\s*(غيّر|غير|عدّل|عدل|صحح|صحّح)\s+(?P<ar>.+?)\s*$",
    re.IGNORECASE,
)


def _open(value: FieldValue | None) -> bool:
    return value is None or (
        not value.approved and value.status in (FieldStatus.MISSING, FieldStatus.UNCERTAIN)
    )


def _answered(project: FillProject, key: str) -> bool:
    value = project.values.get(key)
    return value is not None and value.status is FieldStatus.USER_ENTERED


def _locked(value: FieldValue | None) -> bool:
    return value is not None and value.locked


def _shown(value: FieldContent | None) -> str:
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value or "")


def _parsed(item: TemplateField, text: FieldContent) -> FieldContent:
    if item.kind is not FieldKind.LIST:
        return _shown(text).strip()
    if isinstance(text, list):
        return [str(v).strip() for v in text if str(v).strip()]
    parts: Sequence[str] = text.replace("\n", ",").split(",")
    return [part.strip(" -•\t") for part in parts if part.strip(" -•\t")]
