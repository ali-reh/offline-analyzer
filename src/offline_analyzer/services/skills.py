"""Skills: what makes each kind of document, kept as folders the app reads.

A skill is a folder holding a SKILL.md in the Agent Skills format (agentskills.io):
YAML front matter, then the instructions, ending with one short example::

    skills/minutes/SKILL.md
    ---
    name: minutes
    description: The record of a meeting ... Use when asked for minutes ...
    kind: minutes                 # the layout the design engine draws it with
    triggers: [minutes, meeting notes, محضر]
    length: 10-20 blocks          # optional
    format: docx                  # optional: when the request names none
    table: the actions, ...       # optional: the table it must have
    ---
    What goes in it, in order, and what to avoid.

    ## Example
    ```json
    {"kind": "minutes", ...}
    ```

The model is a 14B or 8B one, so it sees one kind's rules at a time (progressive
disclosure): a request that names its kind -- by a trigger word, or chosen on the chat
card -- gets that skill's instructions and example alone, and its kind is fixed. One
that names none gets the short list of kinds, as a description each, and the model
says which it is.

The app's own skills are in offline_analyzer/skills. The person's are in the
library's skills folder: a folder of a new name adds a kind of document (a
"quotation" drawn as an invoice), one of an existing name replaces the app's.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

from offline_analyzer.config.paths import package_root

logger = logging.getLogger(__name__)

#: The kinds the design engine draws; a skill names one of them as its `kind`.
ENGINE_KINDS = (
    "deck",
    "report",
    "proposal",
    "policy",
    "memo",
    "letter",
    "minutes",
    "contract",
    "invoice",
    "one_pager",
    "brochure",
)
FORMATS = ("pptx", "docx", "pdf")
_EXAMPLE = re.compile(r"^##\s*Example\b[^\n]*\n", re.MULTILINE | re.IGNORECASE)
_FENCE = re.compile(r"^```[a-z]*\s*\n(.*?)\n```", re.DOTALL | re.MULTILINE)
#: The request before its notes: "Board deck, 18 March ... Notes: - Phase 1 ...".
_NOTES = re.compile(r"\bnotes?\s*:|ملاحظات", re.IGNORECASE)


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    kind: str
    #: The instructions, without the example.
    rules: str
    #: The example's JSON, as the skill gives it; "" when it has none.
    example: str = ""
    triggers: tuple[str, ...] = ()
    length: str = ""
    format: str = ""
    table: str = ""
    path: Path | None = None

    @property
    def deck(self) -> bool:
        return self.kind == "deck"

    @property
    def title(self) -> str:
        """The name as the chat card shows it: "Cover letter", "One pager", "CV"."""
        if len(self.name) <= 3:
            return self.name.upper()
        return self.name.replace("-", " ").replace("_", " ").capitalize()


def read_skill(path: Path, kinds: Sequence[str] | None = ENGINE_KINDS) -> Skill | None:
    """The skill in SKILL.md at `path`; None, with a warning in the log, when it cannot
    be used: no front matter, no name or description, or a kind not in `kinds` (the
    engine's layouts; None for skills that draw nothing, like the template designer's).
    A skill written by hand must never stop the app."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        logger.warning("Skipped a skill that could not be read: %s", path)
        return None
    parts = text.split("---", 2)
    if len(parts) < 3 or parts[0].strip():
        logger.warning("Skipped a skill with no front matter: %s", path)
        return None
    try:
        meta = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        logger.warning("Skipped a skill whose front matter is not YAML: %s", path)
        return None
    if not isinstance(meta, dict):
        logger.warning("Skipped a skill whose front matter is not a mapping: %s", path)
        return None
    name, description = str(meta.get("name", "")).strip(), str(meta.get("description", ""))
    kind = str(meta.get("kind", name)).strip()
    if not name or not description.strip() or (kinds is not None and kind not in kinds):
        logger.warning("Skipped a skill without a name, description or known kind: %s", path)
        return None
    body = parts[2].strip()
    rules, example = body, ""
    split = _EXAMPLE.search(body)
    if split is not None:
        rules = body[: split.start()].strip()
        fenced = _FENCE.search(body[split.end() :])
        example = (fenced.group(1) if fenced else body[split.end() :]).strip()
    triggers = meta.get("triggers") or []
    fmt = str(meta.get("format", "")).strip().lower()
    return Skill(
        name=name,
        description=" ".join(description.split()),
        kind=kind,
        rules=rules,
        example=example,
        triggers=tuple(str(t).strip().lower() for t in triggers if str(t).strip())
        if isinstance(triggers, list)
        else (),
        length=str(meta.get("length", "")).strip(),
        format=fmt if fmt in FORMATS else "",
        table=" ".join(str(meta.get("table", "")).split()),
        path=path,
    )


class Skills:
    """The skills there are, by name, and which one a request asks for."""

    def __init__(self, skills: Iterable[Skill]) -> None:
        self._by_name: dict[str, Skill] = {}
        for skill in skills:
            self._by_name[skill.name] = skill  # a later folder replaces an earlier one

    @classmethod
    def load(cls, *folders: Path | None, kinds: Sequence[str] | None = ENGINE_KINDS) -> Skills:
        """Every <name>/SKILL.md in `folders`, in order; a folder that does not exist
        is skipped. `kinds` as for read_skill."""
        found = []
        for folder in folders:
            if folder is None or not folder.is_dir():
                continue
            for path in sorted(folder.glob("*/SKILL.md")):
                skill = read_skill(path, kinds)
                if skill is not None:
                    found.append(skill)
        return cls(found)

    @classmethod
    def builtin(cls, user: Path | None = None) -> Skills:
        """The app's own skills, then the person's from `user`."""
        return cls.load(package_root() / "skills", user)

    @classmethod
    def office(cls, user: Path | None = None) -> Skills:
        """The template designer's: Word know-how (`word`, always given) and the ways
        of each kind of template (a CV, a letter ...), from office_skills/ and the
        person's own in `user`."""
        return cls.load(package_root() / "office_skills", user, kinds=None)

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(sorted(self._by_name.values(), key=lambda s: (not s.deck, s.title)))

    def __len__(self) -> int:
        return len(self._by_name)

    def get(self, name: str | None) -> Skill | None:
        return self._by_name.get(name or "")

    def base(self, *, deck: bool) -> list[Skill]:
        """One skill per kind the engine draws -- the one named after it -- for the
        list a request that names no kind is shown."""
        return [s for s in self if s.name == s.kind and s.deck == deck]

    def pick(self, brief: str, *, deck: bool) -> Skill | None:
        """The skill the request names, by its trigger words, among the ones that fit
        (a deck, or a document): the one named first in the request line wins, the
        longer trigger on a tie ("grant proposal" over "proposal"). Words in the notes
        do not count: "Notes: - the minutes of March say ..." is no request for
        minutes. None when it names none."""
        request = _NOTES.split(brief, maxsplit=1)[0].lower()
        best: tuple[int, int, str] | None = None
        for skill in self:
            if skill.deck != deck:
                continue
            for trigger in skill.triggers:
                match = re.search(rf"(?<!\w){re.escape(trigger)}(?!\w)", request)
                if match is None:
                    continue
                rank = (match.start(), -len(trigger), skill.name)
                if best is None or rank < best:
                    best = rank
        return self._by_name[best[2]] if best is not None else None

    def fitting(self, name: str | None, *, deck: bool) -> Skill | None:
        """The skill called `name` when it fits the format (a deck skill for slides,
        a document skill otherwise); None otherwise."""
        skill = self.get(name)
        return skill if skill is not None and skill.deck == deck else None

    def names(self) -> Sequence[tuple[str, str]]:
        """(name, title) of every skill, decks first, for the chat card's list."""
        return [(s.name, s.title) for s in self]
