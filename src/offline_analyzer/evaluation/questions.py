"""The evaluation set: the questions Ask is measured on, and where they live."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from offline_analyzer.config.paths import app_root

FIXTURES = app_root() / "tests" / "fixtures" / "chat_eval"
DOCUMENTS = FIXTURES / "documents"
QUESTIONS = FIXTURES / "questions.yaml"

#: One fact the answer must contain: a string, or the ways it may be written --
#: ("Sara Khalil", "سارة خليل") -- any one of which will do.
Fact = str | tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    question: str
    answerable: bool
    document: str | None = None
    page: int | None = None
    facts: tuple[Fact, ...] = ()
    #: The route it has to take (a chat_router Intent value), when that is the point.
    route: str | None = None
    #: Words the answer must not contain: the other lease's rent, an invented category.
    forbid: tuple[str, ...] = ()
    #: At most this many list items: a list padded with what was not asked for.
    max_items: int | None = None
    #: The language the answer must be in, when not the question's own ("ar", "en", "fr").
    language: str | None = None
    #: The id of an earlier question this one follows up, asked first in the same
    #: conversation: "who else?" after "who is the tenant?".
    follows: str | None = None
    #: The facts are worked out from the documents -- a total, a difference, a count --
    #: rather than copied from them, so they are not looked for in the document text.
    computed: bool = False
    #: Other documents that hold the same text as `document` -- a copy imported under
    #: another name -- so retrieving or citing one of them is retrieving or citing it.
    #: Retrieval keeps one of two identical passages, whichever ranks first.
    copies: tuple[str, ...] = ()
    #: Answered from the library's own records (which documents mention a name, how
    #: many there are, a stored summary), not from passages: there is no page to cite,
    #: so only its facts and its checks are scored.
    library: bool = False
    #: The analysis benchmark (evaluation/analysis.py): what kind of question it is
    #: (fact, summary, cross, contradiction, aggregate, find, timeline, unanswerable,
    #: overview), every document the answer comes from, and the reference answer.
    kind: str = ""
    sources: tuple[str, ...] = ()
    gold: str = ""

    @property
    def documents(self) -> set[str]:
        """The document, its copies and the other documents it is answered from: any
        of them answers it."""
        found = {*self.copies, *self.sources}
        if self.document:
            found.add(self.document)
        return found


def load_questions(path: Path = QUESTIONS) -> list[Question]:
    # Imported here: PyYAML is a dev dependency, and the app imports this package
    # without ever reading a question set.
    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [
        Question(
            id=str(item["id"]),
            question=str(item["question"]),
            answerable=bool(item.get("answerable", True)),
            document=item.get("document"),
            page=item.get("page"),
            facts=tuple(_fact(f) for f in item.get("facts", [])),
            route=item.get("route"),
            forbid=tuple(str(word) for word in item.get("forbid", [])),
            max_items=item.get("max_items"),
            language=item.get("language"),
            follows=item.get("follows"),
            computed=bool(item.get("computed", False)),
            library=bool(item.get("library", False)),
            copies=tuple(str(name) for name in item.get("copies", [])),
            kind=str(item.get("kind", "")),
            sources=tuple(str(name) for name in item.get("documents", [])),
            gold=str(item.get("gold", "")),
        )
        for item in raw
    ]


def _fact(raw: Any) -> Fact:
    return tuple(str(way) for way in raw) if isinstance(raw, list) else str(raw)
