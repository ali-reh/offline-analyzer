"""Where a built document's state lives: beside its one file.

`Name.docx` keeps its state in `.builder/Name.docx.json`: the current state (the single
source of truth), the states before it (for "undo"; the person never sees them as
files), the states undone (for "redo") and the change log. There is one file per
document and one id; an edit rewrites both in place.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from offline_analyzer.builder.state import Change, DocState

SIDECAR = ".builder"
#: The most states kept for undo.
HISTORY = 60


@dataclass
class Record:
    state: DocState
    history: list[DocState] = field(default_factory=list)
    redo: list[DocState] = field(default_factory=list)
    log: list[Change] = field(default_factory=list)

    def logged(self, request: str, done: list[str]) -> Change:
        change = Change(
            n=(self.log[-1].n + 1) if self.log else 1,
            request=request,
            done=done,
            at=datetime.now().isoformat(timespec="seconds"),
        )
        self.log.append(change)
        return change

    def push(self, before: DocState) -> None:
        """`before` kept for undo; whatever was undone can no longer be redone."""
        self.history.append(before.model_copy(deep=True))
        del self.history[:-HISTORY]
        self.redo.clear()


def sidecar(path: Path) -> Path:
    return path.parent / SIDECAR / f"{path.name}.json"


def is_built(path: Path) -> bool:
    return sidecar(path).is_file()


def load(path: Path) -> Record | None:
    """The record kept for `path`; None when it has none or it cannot be read."""
    kept = sidecar(path)
    if not kept.is_file():
        return None
    try:
        raw = json.loads(kept.read_text(encoding="utf-8"))
        return Record(
            DocState.model_validate(raw["state"]),
            [DocState.model_validate(s) for s in raw.get("history", [])],
            [DocState.model_validate(s) for s in raw.get("redo", [])],
            [Change.model_validate(c) for c in raw.get("log", [])],
        )
    except (ValueError, KeyError, TypeError):
        return None


def save(path: Path, record: Record) -> None:
    kept = sidecar(path)
    kept.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "state": record.state.model_dump(mode="json"),
        "history": [s.model_dump(mode="json") for s in record.history],
        "redo": [s.model_dump(mode="json") for s in record.redo],
        "log": [c.model_dump(mode="json") for c in record.log],
    }
    handle, temporary = tempfile.mkstemp(prefix=".state-", suffix=".json", dir=kept.parent)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(payload, out, ensure_ascii=False)
    os.replace(temporary, kept)


def move(old: Path, new: Path) -> None:
    """The record follows its file to a new name (a new format: `.docx` -> `.pdf`)."""
    source, target = sidecar(old), sidecar(new)
    if source.is_file() and source != target:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)


def forget(path: Path) -> None:
    sidecar(path).unlink(missing_ok=True)
