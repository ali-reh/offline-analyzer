"""Summarise and classify documents that are CHUNKED but not yet SUMMARIZED."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Protocol

from offline_analyzer.analysis.classifier import Classifier
from offline_analyzer.analysis.summarizer import Summarizer
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import Document, Summary
from offline_analyzer.core.ports import DocumentRepository, LanguageModel

logger = logging.getLogger(__name__)


class SummarizeOne(Protocol):
    """Summarize one document; `check` raises to stop before anything is saved."""

    def __call__(self, document: Document, *, check: Callable[[], None] | None = None) -> None:
        """Summarize and classify `document`, and store both."""


class SummarizeService:
    """Summarise a document and file it, as the pipeline's `summarize` stage.

    Both halves are written in one transaction with the document: a summary stored
    without its category, or a category without the summary it was read from, would
    leave the screens showing two different things about the same file.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        documents: DocumentRepository,
        model: LanguageModel,
    ) -> None:
        self._settings = settings
        self._documents = documents
        self._summarizer = Summarizer(model, llm=settings.llm, summary=settings.summary)
        self._classifier = Classifier(model, llm=settings.llm, summary=settings.summary)

    def summarize(self, document: Document, *, check: Callable[[], None] | None = None) -> Summary:
        """Run for one document and store the result. Mutates `document.category`,
        which the job runner persists when it advances the stage."""
        chunks = self._documents.get_chunks(document.id)
        title = document.title or document.path.stem
        summary = self._summarizer.summarize(document.id, title, chunks, check=check)

        if check is not None:
            check()  # the classifier's call, and the save, are still to come
        verdict = self._classifier.classify(title, summary.short or summary.detailed)
        summary.confidence = verdict.confidence
        document.category = verdict.category
        # A person should check it when the category is a guess, or when the text it
        # was read from is: a scan read poorly is not a summary to rely on either.
        below = self._settings.ocr.review_below
        poor = [
            page.number
            for page in self._documents.get_pages(document.id)
            if page.ocr_confidence is not None and page.ocr_confidence < below
        ]
        summary.needs_review = verdict.needs_review or bool(poor)
        if verdict.needs_review:
            logger.info("%s needs review: %s", title, verdict.reason)
        if poor:
            logger.info("%s needs review: OCR under %.0f%% on pages %s", title, below * 100, poor)

        self._documents.save_summary(summary)
        self._documents.upsert(document)
        return summary

    def stage(self, document: Document, *, check: Callable[[], None] | None = None) -> None:
        """The pipeline stage. Returns nothing: the runner records the outcome, and a
        failure here must read the same as any other stage failure."""
        self.summarize(document, check=check)


def build_summarize_stage(
    settings: Settings, documents: DocumentRepository, model: LanguageModel | None
) -> SummarizeOne | None:
    """The stage function, or None when there is no model to run it with.

    `ingest --no-summarize` and a machine without the weights both arrive here, and
    build_pipeline leaves the stage out rather than failing every document on it.
    """
    if model is None:
        return None
    return SummarizeService(settings=settings, documents=documents, model=model).stage
