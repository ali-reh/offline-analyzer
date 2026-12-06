"""Files attached to one chat (Ali, 2026-11-03: "this image is only available for
this chat and not for the whole app").

A file attached in a chat is read the way a document's source is -- the same
extractors, OCR included -- and its text is kept with that chat only. Nothing goes
into the library: no document, no chunks, no index, so no other chat and no search
ever sees it. When the chat is asked something, the parts of its files that best
match the question are given to the model first, as numbered passages it cites like
any other (ChatService).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from pathlib import Path

from offline_analyzer.core.errors import UnsupportedFileTypeError
from offline_analyzer.core.models import ChatAttachment, ContextChunk, ExtractionResult
from offline_analyzer.core.ports import ChatRepository

logger = logging.getLogger(__name__)

ReadSource = Callable[[Path], ExtractionResult]

#: A passage from an attached file carries this before the file's id where a
#: library passage carries its document's id, so a source link knows which it is.
ATTACHMENT = "attachment:"

#: How long one passage of an attached file is, at most. A page is cut into pieces
#: of about this many characters at paragraph breaks, so a long file can be searched
#: for the parts a question is about instead of only its first pages.
PASSAGE_CHARS = 1500

_WORD = re.compile(r"\w{3,}")


class ChatAttachments:
    def __init__(self, read: ReadSource, repository: ChatRepository) -> None:
        """`read` is the import's own reader, OCR included, used without importing."""
        self._read = read
        self._repository = repository

    def attach(self, session_id: str, path: Path) -> ChatAttachment:
        """Read `path` and keep its text with the chat. A file that cannot be read is
        kept too, with why, so its chip can say so rather than vanish."""
        pages: list[str] = []
        error: str | None = None
        try:
            pages = [page.text for page in self._read(path).pages]
        except UnsupportedFileTypeError:
            error = "This kind of file cannot be read. Try a PDF, Word file, image or text file."
        except FileNotFoundError:
            error = "The file is not there any more."
        except Exception:  # one unreadable file never stops the others
            logger.exception("Could not read %s for a chat", path)
            error = "The file could not be read."
        if error is None and not any(text.strip() for text in pages):
            error = "No text was found in this file."
        attachment = ChatAttachment(
            session_id=session_id, name=path.name, path=path, pages=pages, error=error
        )
        return self._repository.add_attachment(attachment)

    def list(self, session_id: str) -> list[ChatAttachment]:
        return self._repository.attachments(session_id)

    def remove(self, attachment_id: str) -> bool:
        return self._repository.remove_attachment(attachment_id)

    def send_with(self, attachments: Sequence[ChatAttachment], message_seq: int) -> None:
        """The files waiting over the question box go with the message just sent."""
        ids = [a.id for a in attachments]
        if ids:
            self._repository.attach_to_message(ids, message_seq)

    def put_back(
        self,
        attachments: Sequence[ChatAttachment],
        session_id: str,
        seqs: dict[int, int] | None = None,
    ) -> None:
        """Attach already-read files to a chat again (a deleted chat, undone). `seqs`
        maps each old message to the same message saved again."""
        seqs = seqs or {}
        for attachment in attachments:
            sent = attachment.message_seq
            self._repository.add_attachment(
                attachment.model_copy(
                    update={
                        "session_id": session_id,
                        "message_seq": seqs.get(sent) if sent is not None else None,
                    }
                )
            )


def attachment_passages(
    attachments: Sequence[ChatAttachment],
    question: str,
    budget_tokens: int,
    count_tokens: Callable[[str], int],
) -> list[ContextChunk]:
    """The parts of the attached files to give the model for `question`, in the
    files' own order. All of them when they fit `budget_tokens`; otherwise the parts
    sharing the most words with the question, with each file's opening first among
    equals. Numbered 0: the caller numbers them with whatever else it sends."""
    pieces: list[tuple[ChatAttachment, int, str, int]] = []
    for attachment in attachments:
        if attachment.error:
            continue
        for number, text in enumerate(attachment.pages, start=1):
            for piece in _pieces(text):
                pieces.append((attachment, number, piece, count_tokens(piece)))
    if not pieces:
        return []
    if sum(tokens for *_, tokens in pieces) > budget_tokens:
        wanted = {w.casefold() for w in _WORD.findall(question)}

        def score(index: int) -> tuple[int, int]:
            words = {w.casefold() for w in _WORD.findall(pieces[index][2])}
            return (-len(wanted & words), index)

        chosen, used = [], 0
        for index in sorted(range(len(pieces)), key=score):
            tokens = pieces[index][3]
            if used + tokens <= budget_tokens:
                chosen.append(index)
                used += tokens
        pieces = [pieces[i] for i in sorted(chosen)]
    return [
        ContextChunk(
            n=0,
            document_id=f"{ATTACHMENT}{attachment.id}",
            title=attachment.name,
            # Read as answering the question: a chat's own files are what it is about.
            similarity=1.0,
            page_start=number,
            page_end=number,
            text=text,
            tokens=tokens,
        )
        for attachment, number, text, tokens in pieces
    ]


def _pieces(text: str) -> list[str]:
    """A page cut at paragraph breaks into parts of at most PASSAGE_CHARS (a single
    longer paragraph is cut at the limit)."""
    parts: list[str] = []
    current = ""
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        paragraph = paragraph.strip()
        while len(paragraph) > PASSAGE_CHARS:
            if current:
                parts.append(current)
                current = ""
            parts.append(paragraph[:PASSAGE_CHARS])
            paragraph = paragraph[PASSAGE_CHARS:]
        if current and len(current) + len(paragraph) + 2 > PASSAGE_CHARS:
            parts.append(current)
            current = ""
        current = f"{current}\n\n{paragraph}" if current else paragraph
    if current.strip():
        parts.append(current)
    return parts
