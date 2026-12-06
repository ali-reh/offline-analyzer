"""A person checking what OCR read, one doubtful word at a time.

The reader leaves a confidence on every word it read. A word under `threshold` is a
doubt: the Documents screen marks it and asks about it, and a person answers in one
of two ways --

* **it's correct**: the word stays as read, and its confidence becomes certain, so
  it is not asked about again;
* **it should say something else**: the word is replaced on the page, the other
  words keep their confidences, and the document is re-chunked and re-indexed so
  search finds the fix.

Either answer is a change to the page, recorded like a correction (by whom, when),
and undone the same way: `undo_page` puts back the text *and* its doubts.

`save` is a checkpoint. Until a document is saved, Undo goes back to what the reader
produced; saving makes the changes so far permanent, and from then on Undo goes back
to the save and no further. `finish` records that a person has reviewed the
document, taking it out of "Needs review".
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

from offline_analyzer.core.models import Document, DoubtfulWord, ExtractedPage, OcrWord
from offline_analyzer.core.ports import DocumentRepository

#: What a person's answer makes a word's confidence: they have looked at it.
CERTAIN = 1.0


def _edge(char: str) -> bool:
    """Punctuation or space at the edge of an OCR token: not part of the word. Vowel
    marks are kept -- a tanween is part of the word it sits on."""
    return unicodedata.category(char)[0] in "PZS"


def _core(word: str) -> tuple[int, int]:
    """Where the word itself sits inside an OCR token like `"lease,"`."""
    start, end = 0, len(word)
    while start < end and _edge(word[start]):
        start += 1
    while end > start and _edge(word[end - 1]):
        end -= 1
    return start, end


def locate_words(page: ExtractedPage) -> list[tuple[int, int, int]]:
    """Each OCR word's place in the page text: (index into ocr_words, start, end).

    The reader lists its words in reading order, so each is looked for after the one
    before it; the same word twice on a page is two different places. A word the
    text no longer holds (cleaned away, corrected) is simply not placed.
    """
    placed: list[tuple[int, int, int]] = []
    taken: set[int] = set()
    cursor = 0
    for index, word in enumerate(page.ocr_words):
        lead, tail = _core(word.text)
        core = word.text[lead:tail]
        if not core:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(core)}(?!\w)")
        found = pattern.search(page.text, cursor)
        if found is None:
            # Out of order (a column read before its neighbour): the first place
            # for it that no earlier word has claimed.
            found = next((m for m in pattern.finditer(page.text) if m.start() not in taken), None)
        if found is None:
            continue
        placed.append((index, found.start(), found.end()))
        taken.add(found.start())
        cursor = found.end()
    return placed


class ReviewService:
    def __init__(
        self,
        documents: DocumentRepository,
        *,
        reindex: Callable[[Document], None],
        threshold: float,
    ) -> None:
        self._documents = documents
        self._reindex = reindex
        self.threshold = threshold

    # --- what to check --------------------------------------------------------

    def doubts_on(self, page: ExtractedPage) -> list[DoubtfulWord]:
        """The doubtful words on one page, in reading order."""
        return [
            DoubtfulWord(
                page=page.number,
                start=start,
                end=end,
                text=page.text[start:end],
                confidence=page.ocr_words[index].confidence,
            )
            for index, start, end in locate_words(page)
            if page.ocr_words[index].confidence < self.threshold
        ]

    def doubts(self, document: Document) -> list[DoubtfulWord]:
        """Every doubtful word in the document, page by page."""
        return [
            doubt
            for page in self._documents.get_pages(document.id)
            for doubt in self.doubts_on(page)
        ]

    # --- answers -------------------------------------------------------------------

    def keep_word(
        self, document: Document, number: int, start: int, end: int, *, by: str
    ) -> ExtractedPage:
        """The word at [start, end) is right as read. Nothing to re-index: the text
        does not change, only what is known about it."""
        page = self._page(document, number)
        words = list(page.ocr_words)
        index = self._word_at(page, start, end)
        if index is None:
            return page
        words[index] = OcrWord(text=words[index].text, confidence=CERTAIN)
        return self._documents.correct_page(
            document.id, number, page.text, corrected_by=by, ocr_words=words
        )

    def correct_word(
        self,
        document: Document,
        number: int,
        start: int,
        end: int,
        replacement: str,
        *,
        by: str,
    ) -> ExtractedPage:
        """Replace the word at [start, end) with `replacement`, keep every other
        word's confidence, and re-index so search finds the fix."""
        replacement = replacement.strip()
        if not replacement:
            raise ValueError("A correction needs the word it should be.")
        page = self._page(document, number)
        words = list(page.ocr_words)
        index = self._word_at(page, start, end)
        if index is not None:
            words[index] = OcrWord(text=replacement, confidence=CERTAIN)
        text = page.text[:start] + replacement + page.text[end:]
        fixed = self._documents.correct_page(
            document.id, number, text, corrected_by=by, ocr_words=words
        )
        self._reindex(document)
        return fixed

    def undo_page(self, document: Document, number: int) -> ExtractedPage | None:
        """Put the page back as it was at the last save (as the reader left it, if
        never saved): its text and its doubts. None when it has no changes since."""
        before = self._page(document, number)
        restored = self._documents.restore_page(document.id, number)
        if restored is not None and restored.text != before.text:
            # Only a change to the text moved the chunks; answering "it's correct"
            # did not, and re-indexing would cost the document its mentions for
            # nothing (they cascade with the chunks).
            self._reindex(document)
        return restored

    # --- the save checkpoint -----------------------------------------------------

    def changes(self, document: Document) -> list[ExtractedPage]:
        """The pages changed since the last save: what Save keeps, and Undo takes
        back."""
        return [page for page in self._documents.get_pages(document.id) if page.unsaved]

    def save(self, document: Document, *, by: str) -> int:
        """Make the changes since the last save permanent. The number of pages
        saved; they can no longer be undone."""
        return self._documents.save_changes(document.id, saved_by=by)

    def undo_changes(self, document: Document) -> list[int]:
        """Put every page changed since the last save back as it was then. The
        numbers of the pages undone. Re-indexed once, and only if a text moved."""
        undone, moved = [], False
        for page in self.changes(document):
            restored = self._documents.restore_page(document.id, page.number)
            if restored is not None:
                undone.append(page.number)
                moved = moved or restored.text != page.text
        if moved:
            self._reindex(document)
        return undone

    def finish(self, document: Document) -> None:
        """A person has reviewed the document: it leaves "Needs review"."""
        self._documents.mark_reviewed(document.id)

    # --- helpers --------------------------------------------------------------------

    def _page(self, document: Document, number: int) -> ExtractedPage:
        page = self._documents.get_page(document.id, number)
        if page is None:
            raise KeyError(f"No page {number} in document {document.id!r}.")
        return page

    @staticmethod
    def _word_at(page: ExtractedPage, start: int, end: int) -> int | None:
        """The OCR word placed at [start, end), or overlapping it."""
        for index, word_start, word_end in locate_words(page):
            if word_start < end and start < word_end:
                return index
        return None
