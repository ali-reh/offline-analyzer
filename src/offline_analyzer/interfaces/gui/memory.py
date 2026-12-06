"""Where the person was in a document, kept across restarts (TF19).

Everything a document holds -- values, approval, messages, sources -- is already
written the moment it changes (ProjectService and FillChatService save as they go).
What is left is the place: which document was open, and which field was selected,
so that reopening the app goes back there. A small JSON file beside the library;
a missing or damaged file just means starting on the Overview as usual.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Place:
    project_id: str
    field_key: str | None = None


class PlaceMemory:
    """The last place, in `path`; with no path, only for as long as the app runs."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._place: Place | None = None

    def last(self) -> Place | None:
        if self._path is None:
            return self._place
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
            return Place(str(saved["project_id"]), saved.get("field_key") or None)
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def remember(self, place: Place) -> None:
        self._place = place
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps({"project_id": place.project_id, "field_key": place.field_key}),
                encoding="utf-8",
            )
        except OSError:  # a read-only library: the place is not worth an error
            logger.info("Could not keep the last place in %s", self._path, exc_info=True)

    def forget(self) -> None:
        self._place = None
        if self._path is not None:
            self._path.unlink(missing_ok=True)
