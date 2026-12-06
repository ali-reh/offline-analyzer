"""Status pills and tags.

A pill says where a document is in the pipeline, with colors fixed by the design; a
tag labels a property (match type, OCR). Both carry their meaning in words as well
as color, so neither depends on telling tints apart.
"""

from __future__ import annotations

from enum import Enum

from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from offline_analyzer.interfaces.gui.theme.paint import paint_pill, pill_size
from offline_analyzer.interfaces.gui.theme.tokens import Tone


class Status(Enum):
    """Document statuses as the user reads them, each with the design's tone."""

    ANALYZED = ("Analyzed", Tone.ACCENT)
    ANALYZING = ("Analyzing", Tone.ACCENT)
    QUEUED = ("Queued", Tone.NEUTRAL)
    SKIPPED = ("Skipped", Tone.NEUTRAL)
    NEEDS_REVIEW = ("Needs review", Tone.WARNING)
    NEEDS_PASSWORD = ("Needs password", Tone.WARNING)
    FAILED = ("Failed", Tone.DANGER)
    # A template field's value (TF16).
    FIELD_FOUND = ("Found", Tone.ACCENT)
    FIELD_YOURS = ("Yours", Tone.NEUTRAL)
    FIELD_UNCERTAIN = ("Check", Tone.WARNING)
    FIELD_MISSING = ("Missing", Tone.DANGER)
    # The model's suggestion (TF32): never a fact, so never a field status.
    SUGGESTION = ("Suggestion", Tone.NEUTRAL)

    @property
    def label(self) -> str:
        return self.value[0]

    @property
    def tone(self) -> Tone:
        return self.value[1]


class _Pill(QWidget):
    def __init__(
        self, text: str, tone: Tone, *, outline: bool, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._text, self._tone, self._outline = text, tone, outline
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(text)

    def sizeHint(self) -> QSize:
        return pill_size(self._text, strong=not self._outline)

    def paintEvent(self, event: QPaintEvent) -> None:
        paint_pill(
            QPainter(self),
            QRectF(self.rect()),
            self._text,
            self._tone,
            outline=self._outline,
            enabled=self.isEnabled(),
        )

    def _set(self, text: str, tone: Tone) -> None:
        self._text, self._tone = text, tone
        self.setAccessibleName(text)
        self.updateGeometry()
        self.update()


class StatusPill(_Pill):
    def __init__(self, status: Status, parent: QWidget | None = None) -> None:
        super().__init__(status.label, status.tone, outline=False, parent=parent)
        self.status = status

    def set_status(self, status: Status) -> None:
        self.status = status
        self._set(status.label, status.tone)


class Tag(_Pill):
    """An outlined label. `filled` makes it a solid tint instead, for a tag that
    should stand out, like the match type on a search result."""

    def __init__(
        self,
        text: str,
        tone: Tone = Tone.NEUTRAL,
        *,
        filled: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, tone, outline=not filled, parent=parent)
