"""Templates being worked on, kept between sessions (Ali, 2026-11-05: "when I'm
working on a template I need it to be saved so I can continue later").

Each draft is a folder in the library's template_drafts folder: draft.json (what was
asked, the structure when the designer made it, the conversation, which library
template it changes, if any) and draft.docx, the file as it is now. The designer saves
it after every change; it is gone when saved to the library or thrown away.
"""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from offline_analyzer.core.models import TemplateStructure

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class KeptDraft:
    """A kept draft as the list of drafts shows it."""

    id: str
    title: str
    updated_at: datetime
    #: The library template it changes; None for a new one.
    template_id: str | None = None


class DraftStore:
    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def save(self, draft: Any) -> None:
        """Keep `draft` (template_generation.Draft) as it is now: its file is copied, so
        it outlives the scratch folder it was built in."""
        if not draft.id or draft.path is None or not Path(draft.path).is_file():
            return
        home = self._folder / draft.id
        home.mkdir(parents=True, exist_ok=True)
        target = home / "draft.docx"
        if Path(draft.path).resolve() != target.resolve():
            shutil.copyfile(draft.path, target)
        record = {
            "id": draft.id,
            "title": _title(draft),
            "request": draft.request,
            "structure": draft.structure.model_dump(mode="json") if draft.structure else None,
            "history": list(draft.history),
            "template_id": draft.template_id,
            "found": list(draft.found),
            "missing": list(draft.missing),
            "extra": list(draft.extra),
            "outline": draft.outline,
            "fit": draft.fit,
            "limit": draft.limit,
            "room": draft.room,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        (home / "draft.json").write_text(json.dumps(record, indent=1), encoding="utf-8")

    def listed(self) -> list[KeptDraft]:
        """Every kept draft, the last worked on first. One whose record cannot be
        read is left out (and stays on disk)."""
        kept = []
        for record in self._records():
            try:
                kept.append(
                    KeptDraft(
                        id=str(record["id"]),
                        title=str(record.get("title") or "Untitled template"),
                        updated_at=datetime.fromisoformat(str(record["updated_at"])),
                        template_id=record.get("template_id"),
                    )
                )
            except (KeyError, ValueError):
                continue
        return sorted(kept, key=lambda d: d.updated_at, reverse=True)

    def load(self, draft_id: str) -> dict[str, Any]:
        """What was kept of the draft: its fields as saved, the structure parsed, and
        `path` its file. KeyError when there is no such draft."""
        home = self._folder / draft_id
        try:
            record: dict[str, Any] = json.loads((home / "draft.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise KeyError(draft_id) from error
        structure = record.get("structure")
        record["structure"] = (
            TemplateStructure.model_validate(structure) if isinstance(structure, dict) else None
        )
        record["path"] = home / "draft.docx"
        return record

    def delete(self, draft_id: str) -> None:
        shutil.rmtree(self._folder / draft_id, ignore_errors=True)

    def file(self, draft_id: str) -> Path:
        """The draft's Word file as kept."""
        return self._folder / draft_id / "draft.docx"

    def rename(self, draft_id: str, title: str) -> None:
        """The name the draft is listed under. KeyError when there is no such draft."""
        record_path = self._folder / draft_id / "draft.json"
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise KeyError(draft_id) from error
        record["title"] = " ".join(title.split()) or record.get("title")
        record_path.write_text(json.dumps(record, indent=1), encoding="utf-8")

    def _records(self) -> list[dict[str, Any]]:
        if not self._folder.is_dir():
            return []
        records = []
        for path in self._folder.glob("*/draft.json"):
            try:
                records.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                logger.warning("A kept template draft could not be read: %s", path)
        return records


def _title(draft: Any) -> str:
    if draft.structure is not None and draft.structure.title:
        return str(draft.structure.title)
    return " ".join(str(draft.request).split())[:80] or "Untitled template"
