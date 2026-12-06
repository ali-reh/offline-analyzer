"""Assign a category (and optional sub-category) per document from its summary.

The model is allowed to be unsure. Anything below summary.min_category_confidence is
filed under "Needs review" instead of being presented as a fact, because a document
silently filed in the wrong category is worse than one waiting for a person: the
first is found by nobody, the second is a queue.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from offline_analyzer.config.settings import LlmSection, SummarySection
from offline_analyzer.core.models import NEEDS_REVIEW
from offline_analyzer.core.ports import LanguageModel
from offline_analyzer.llm.prompts.loader import render

logger = logging.getLogger(__name__)

SYSTEM = "You classify documents. You answer with one category and how sure you are."

CATEGORY_SCHEMA: dict[str, object] = {
    "type": "object",
    # Order matters: the model writes the fields in the order they are listed here,
    # so the reason comes first and the category follows from it. Listed after it,
    # the reason can only justify a choice already made.
    "properties": {
        "reason": {"type": "string"},
        "category": {"type": "string"},
        "confidence": {"type": "number"},
    },
    "required": ["reason", "category", "confidence"],
}


@dataclass(frozen=True, slots=True)
class Classification:
    category: str
    confidence: float
    reason: str = ""

    @property
    def needs_review(self) -> bool:
        return self.category == NEEDS_REVIEW


class Classifier:
    def __init__(self, model: LanguageModel, *, llm: LlmSection, summary: SummarySection) -> None:
        self._model = model
        self._llm = llm
        self._summary = summary

    def classify(self, title: str, summary_text: str) -> Classification:
        prompt = render(
            "classify",
            title=title,
            summary=summary_text,
            categories=", ".join(self._summary.categories),
        )
        payload = self._model.complete(
            prompt,
            system=SYSTEM,
            max_tokens=self._llm.max_tokens,
            temperature=self._llm.temperature,
            json_schema=CATEGORY_SCHEMA,
        )
        return self._verdict(payload)

    def _verdict(self, payload: str) -> Classification:
        """A model that answers with nonsense is treated as an unsure model, not as a
        crash: the document still gets filed, under "Needs review"."""
        try:
            data = json.loads(payload)
            category = str(data["category"]).strip()
            confidence = float(data["confidence"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            logger.warning("Could not read a category from %r", payload[:200])
            return Classification(category=NEEDS_REVIEW, confidence=0.0, reason="unreadable reply")

        reason = str(data.get("reason", "")).strip()
        # Clamp rather than trust: a model asked for 0..1 sometimes answers 95.
        confidence = min(max(confidence, 0.0), 1.0)
        if not category or confidence < self._summary.min_category_confidence:
            return Classification(
                category=NEEDS_REVIEW,
                confidence=confidence,
                # The category it did propose is kept in the reason, so a person
                # reviewing has the model's guess to accept or reject.
                reason=f"{category or 'no category'} at {confidence:.2f}",
            )
        return Classification(category=category, confidence=confidence, reason=reason)
