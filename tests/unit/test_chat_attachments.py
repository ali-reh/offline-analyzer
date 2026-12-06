"""Files attached to one chat: read for it only, never imported, and answered from
first (Ali, 2026-11-03)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import UnsupportedFileTypeError
from offline_analyzer.core.models import (
    ChatAttachment,
    ChatTrace,
    ExtractedPage,
    ExtractionResult,
)
from offline_analyzer.services.chat_attachments import (
    ATTACHMENT,
    ChatAttachments,
    attachment_passages,
)
from offline_analyzer.services.chat_service import ChatService
from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository
from tests.fakes import FakeChatModel
from tests.unit.test_chat_service import LEASE, FakeRetriever


@pytest.fixture
def chats(settings: Settings) -> SqliteChatRepository:
    return SqliteChatRepository(build_container(settings).database)


def _reader(pages: dict[str, list[str]]):  # type: ignore[no-untyped-def]
    def read(path: Path) -> ExtractionResult:
        if path.name not in pages:
            raise UnsupportedFileTypeError(path.suffix)
        return ExtractionResult(
            pages=[ExtractedPage(number=n, text=t) for n, t in enumerate(pages[path.name], 1)]
        )

    return read


def test_a_file_is_kept_with_its_chat_only_and_goes_with_it(chats: SqliteChatRepository) -> None:
    files = ChatAttachments(
        _reader({"invoice.pdf": ["Total due: 1200 USD", "Paid by card"]}), chats
    )
    mine, other = chats.create_session(), chats.create_session()

    attached = files.attach(mine.id, Path("C:/files/invoice.pdf"))

    assert [a.name for a in files.list(mine.id)] == ["invoice.pdf"]
    assert files.list(mine.id)[0].pages == ["Total due: 1200 USD", "Paid by card"]
    assert files.list(other.id) == []  # another chat never sees it
    chats.delete(mine.id)
    assert files.list(mine.id) == []  # deleted with its chat
    assert attached.error is None


def test_a_file_that_cannot_be_read_says_why(chats: SqliteChatRepository) -> None:
    files = ChatAttachments(_reader({"scan.png": ["   "]}), chats)
    session = chats.create_session()

    odd = files.attach(session.id, Path("song.mp3"))
    blank = files.attach(session.id, Path("scan.png"))

    assert odd.error is not None and odd.error.startswith("This kind of file cannot be read")
    assert blank.error == "No text was found in this file."
    assert files.remove(odd.id) and [a.name for a in files.list(session.id)] == ["scan.png"]


def _attached(*pages: str, name: str = "notes.txt") -> ChatAttachment:
    return ChatAttachment(session_id="s", name=name, path=Path(name), pages=list(pages))


def test_all_of_a_small_file_is_given_in_order() -> None:
    passages = attachment_passages(
        [_attached("Page one.", "Page two.")], "anything", 1000, lambda t: len(t) // 4
    )
    assert [(p.page_start, p.text) for p in passages] == [(1, "Page one."), (2, "Page two.")]
    assert all(p.document_id.startswith(ATTACHMENT) and p.title == "notes.txt" for p in passages)


def test_a_long_file_gives_the_parts_the_question_is_about() -> None:
    filler = "Nothing to see here at all. " * 40
    file = _attached(filler, filler, "The warranty lasts 24 months from delivery.", filler)

    passages = attachment_passages([file], "How long is the warranty?", 400, lambda t: len(t) // 4)

    assert 3 in [p.page_start for p in passages]  # the page that answers it
    assert sum(p.tokens for p in passages) <= 400
    assert [p.page_start for p in passages] == sorted(p.page_start for p in passages)


def test_the_chat_answers_from_its_files_first_and_cites_them() -> None:
    model = FakeChatModel("The total due is 1200 USD [1].")
    retriever = FakeRetriever([LEASE.model_copy(update={"similarity": 0.2})])
    service = ChatService(retriever=retriever, model=model, budget_tokens=2000)  # type: ignore[arg-type]
    trace = ChatTrace()
    invoice = _attached("Total due: 1200 USD", name="invoice.pdf")

    answer = service.ask("how much is due?", attached=[invoice], trace=trace)

    prompt = model.conversations[-1][-1]["content"]
    assert '<passage n="1" doc="invoice.pdf"' in prompt and "1200 USD" in prompt
    assert "4500" not in prompt  # a weak library match is left out
    assert answer.citations[0].document_id == f"{ATTACHMENT}{invoice.id}"
    assert trace.answer_path == "attached"


def test_a_clear_library_match_is_given_after_the_chat_files() -> None:
    model = FakeChatModel("ok [2].")
    retriever = FakeRetriever([LEASE.model_copy(update={"similarity": 0.6})])
    service = ChatService(retriever=retriever, model=model, budget_tokens=2000)  # type: ignore[arg-type]

    service.ask("rent?", attached=[_attached("Total due: 1200 USD", name="invoice.pdf")])

    prompt = model.conversations[-1][-1]["content"]
    assert prompt.index('doc="invoice.pdf"') < prompt.index('doc="lease"')
    assert '<passage n="2" doc="lease"' in prompt


def test_without_files_the_chat_is_as_before() -> None:
    model = FakeChatModel("Rent is 4500 [1].")
    service = ChatService(retriever=FakeRetriever([LEASE]), model=model)  # type: ignore[arg-type]
    trace = ChatTrace()

    service.ask("rent?", trace=trace)

    assert trace.answer_path == "document"
    unread = _attached(name="song.mp3").model_copy(update={"error": "cannot be read"})
    service.ask("rent?", attached=[unread], trace=(second := ChatTrace()))
    assert second.answer_path == "document"  # a file that was not read changes nothing


# --- a file goes with the message it was sent with (Ali, 2026-11-03) -----------------


def test_a_file_waits_then_goes_with_the_message(chats: SqliteChatRepository) -> None:
    from offline_analyzer.core.models import ChatTurn

    files = ChatAttachments(_reader({"readme.md": ["How to install."]}), chats)
    session = chats.create_session()
    waiting = files.attach(session.id, Path("readme.md"))
    assert files.list(session.id)[0].message_seq is None  # over the box, not sent

    seq = chats.append(session.id, ChatTurn(role="user", content="explain"))
    files.send_with([waiting], seq)

    assert files.list(session.id)[0].message_seq == seq


def test_the_file_sent_with_the_question_comes_first_and_is_named() -> None:
    model = FakeChatModel("It explains how to install the app [1].")
    service = ChatService(retriever=FakeRetriever([]), model=model, budget_tokens=2000)  # type: ignore[arg-type]
    older = _attached("Old meeting notes.", name="notes.txt")
    readme = _attached("How to install: run setup.exe.", name="README.md")

    answer = service.ask("explain", attached=[older, readme], fresh=[readme.id])

    prompt = model.conversations[-1][-1]["content"]
    assert '<passage n="1" doc="README.md"' in prompt  # sent now: first
    assert 'The user attached "README.md" to this message' in prompt
    assert '"explain", "summarize" or "what is this" is about it' in prompt
    assert 'Attached earlier in this conversation: "notes.txt"' in prompt
    assert answer.citations[0].title == "README.md"


def test_explain_with_a_file_is_never_small_talk() -> None:
    """With history, "explain" can be read as conversation; a file sent with it
    makes it a question about the file."""
    reading = json.dumps({"kind": "conversation", "question": "explain"})
    model = FakeChatModel("It is a README [1].", structured_reply=reading)
    service = ChatService(retriever=FakeRetriever([]), model=model)  # type: ignore[arg-type]
    readme = _attached("How to install.", name="README.md")
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Hello!"}]
    trace = ChatTrace()

    service.ask("explain", history=history, attached=[readme], fresh=[readme.id], trace=trace)

    assert trace.answer_path == "attached"


def test_a_later_question_still_answers_from_an_earlier_file() -> None:
    model = FakeChatModel("Run setup.exe [1].")
    service = ChatService(retriever=FakeRetriever([]), model=model)  # type: ignore[arg-type]
    readme = _attached("How to install: run setup.exe.", name="README.md")
    trace = ChatTrace()

    service.ask("how do I install it?", attached=[readme], fresh=[], trace=trace)

    assert trace.answer_path == "attached"
    assert "setup.exe" in model.conversations[-1][-1]["content"]
