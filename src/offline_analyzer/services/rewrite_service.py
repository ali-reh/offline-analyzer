"""Rewrite a document into a clean structure, beside the original (OA-52).

The original is never modified. A rewrite is a new row linked to the document it came
from, so both can be read side by side and a person can see what changed -- which is
the only way anyone could sign off a restructured contract.

Two open decisions sit on this, both for the business rather than the code: how far a
rewrite may go (layout only, or renumbering clauses), and who checks a rewritten
contract before it is used. The first is why `RewriteLevel` is a parameter stored with
the result rather than a constant; the second this cannot answer at all, and a rewrite
is deliberately never marked reviewed.
"""

from __future__ import annotations

import logging

from offline_analyzer.analysis.rewrite import Rewriter
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import AnalyzerError
from offline_analyzer.core.models import (
    Document,
    DocumentRewrite,
    RewriteLevel,
    RewriteReport,
)
from offline_analyzer.core.ports import DocumentRepository, LanguageModel, RewriteRepository
from offline_analyzer.processing.language import detect_language

logger = logging.getLogger(__name__)


class RewriteService:
    def __init__(
        self,
        *,
        settings: Settings,
        documents: DocumentRepository,
        rewrites: RewriteRepository,
        model: LanguageModel,
    ) -> None:
        self._settings = settings
        self._documents = documents
        self._rewrites = rewrites
        self._rewriter = Rewriter(model, llm=settings.llm)

    def rewrite(self, document: Document, level: RewriteLevel = RewriteLevel.TIDY) -> RewriteReport:
        """Restructure one document and store the result beside it.

        Reads the document's chunks rather than its pages: they are already cut to
        fit the model's context, which is what makes length stop being a limit.
        """
        chunks = self._documents.get_chunks(document.id)
        if not chunks:
            raise AnalyzerError(f"{document.path.name} has no chunks to rewrite. Import it first.")

        title = document.title or document.path.stem
        text, invented, tables = self._rewriter.rewrite(title, chunks, level)
        if invented:
            # Named, not merely dropped. Invention that is silently deleted is
            # invention nobody learns about, and the model that did it is still in use.
            logger.warning(
                "Dropped %d unsupported sentence(s) rewriting %s: %s",
                len(invented),
                document.id,
                "; ".join(sentence[:60] for sentence in invented[:3]),
            )

        rewrite = self._rewrites.save(
            DocumentRewrite(
                document_id=document.id,
                structured_text=text,
                level=level,
                # From the rewrite, not copied from the document: if a model has
                # translated despite being told not to, the record should say so
                # rather than repeat what the original claimed.
                language=detect_language(text) or document.language,
                model=self._rewriter.model_name,
            )
        )
        return RewriteReport(
            rewrite=rewrite,
            chunks=len(chunks),
            invented=invented,
            uncertain_words=self._uncertain_words(document),
            tables_kept=tables,
        )

    def rewrites_of(self, document_id: str) -> list[DocumentRewrite]:
        """Every rewrite of one document, newest first, for reading side by side."""
        return self._rewrites.list_for(document_id)

    def _uncertain_words(self, document: Document) -> list[str]:
        """The words the reader was unsure of, carried through from the pages.

        A rewrite moves text, so the character offsets on a mention cannot survive
        it. Which words were doubtful can, and is what the UI needs to keep
        underlining them in the restructured copy.
        """
        threshold = self._settings.ocr.min_confidence
        seen: dict[str, None] = {}
        for page in self._documents.get_pages(document.id):
            for word in page.ocr_words:
                if word.confidence < threshold:
                    seen.setdefault(word.text, None)
        return list(seen)


def build_rewrite_service(
    settings: Settings,
    documents: DocumentRepository,
    rewrites: RewriteRepository,
    model: LanguageModel | None,
) -> RewriteService | None:
    """The service, or None on a machine with no language model.

    Ordinary configuration rather than a wiring bug, like summarising: without a
    model there is nothing to rewrite with, and every other feature carries on.
    """
    if model is None:
        return None
    return RewriteService(settings=settings, documents=documents, rewrites=rewrites, model=model)
