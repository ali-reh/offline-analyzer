"""`chat ask` and `chat repl` from the command line, against a fake chat service."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from offline_analyzer.core.models import ChatAnswer, ContextChunk, Document, FileType
from offline_analyzer.interfaces.cli.main import app
from offline_analyzer.services.chat_service import NOT_FOUND

runner = CliRunner()

LEASE = ContextChunk(
    n=1,
    document_id="doc-lease",
    title="lease",
    page_start=1,
    page_end=2,
    text="The monthly rent is 4500 USD.",
    tokens=12,
)


class FakeChat:
    """Streams scripted answers in order and remembers how it was asked."""

    def __init__(self, *answers: ChatAnswer | Exception) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, object]] = []

    def ask(self, question, history=(), filters=None, on_token=None) -> ChatAnswer:
        self.calls.append({"question": question, "history": list(history), "filters": filters})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        for piece in re.findall(r"\s*\S+", answer.text):
            on_token(piece)
        return answer


def _document(name: str, doc_id: str) -> Document:
    return Document(
        id=doc_id,
        path=Path(f"/in/{name}"),
        sha256=f"sha-{doc_id}",
        file_type=FileType.TEXT,
        size_bytes=1,
        modified_at=datetime(2024, 5, 1, tzinfo=UTC),
        title=Path(name).stem,
    )


@pytest.fixture
def use(monkeypatch):
    """Point the CLI at a container holding this chat service."""

    def install(chat: FakeChat | None) -> FakeChat | None:
        library = [_document("lease.txt", "doc-lease"), _document("invoice.pdf", "doc-invoice")]
        container = SimpleNamespace(chat=chat, documents=SimpleNamespace(list_all=lambda: library))
        monkeypatch.setattr("offline_analyzer.bootstrap.build_container", lambda: container)
        return chat

    return install


RENT = ChatAnswer(text="The rent is 4500 USD [1].", citations=[LEASE])


def test_ask_prints_the_answer_and_its_sources(use) -> None:
    use(FakeChat(RENT))

    result = runner.invoke(app, ["chat", "ask", "What is the rent?"])

    assert result.exit_code == 0, result.output
    assert "The rent is 4500 USD [1]." in result.output
    assert "Sources:" in result.output
    assert "[1] lease, pages 1-2" in result.output


def test_not_found_has_no_sources_and_no_warning(use) -> None:
    use(FakeChat(ChatAnswer(text=NOT_FOUND["en"])))

    result = runner.invoke(app, ["chat", "ask", "What is the capital of France?"])

    assert result.exit_code == 0
    assert NOT_FOUND["en"] in result.output
    assert "Sources:" not in result.output
    assert "cites no passage" not in result.output


def test_an_answer_without_citations_is_flagged(use) -> None:
    use(FakeChat(ChatAnswer(text="Probably about 4500.")))

    result = runner.invoke(app, ["chat", "ask", "What is the rent?"])

    assert "cites no passage" in result.output


def test_doc_and_category_narrow_the_question(use) -> None:
    chat = use(FakeChat(RENT))

    narrowed = ["--doc", "lease.txt", "--doc", "doc-invoice", "--category", "Contract"]
    result = runner.invoke(app, ["chat", "ask", "Rent?", *narrowed])

    assert result.exit_code == 0, result.output
    filters = chat.calls[0]["filters"]
    assert filters.document_ids == ["doc-lease", "doc-invoice"]  # by file name, by id
    assert filters.categories == ["Contract"]


def test_an_unknown_doc_is_refused(use) -> None:
    chat = use(FakeChat(RENT))

    result = runner.invoke(app, ["chat", "ask", "Rent?", "--doc", "nothing.pdf"])

    assert result.exit_code == 1
    assert "No document called nothing.pdf" in result.output
    assert chat.calls == []


def test_without_a_model_chat_says_so(use) -> None:
    use(None)

    result = runner.invoke(app, ["chat", "ask", "Rent?"])

    assert result.exit_code == 1
    assert "needs a language model" in result.output


def test_an_unreachable_model_is_one_line_not_a_traceback(use) -> None:
    use(FakeChat(RuntimeError("Could not connect to Ollama at http://127.0.0.1:11434")))

    result = runner.invoke(app, ["chat", "ask", "Rent?"])

    assert result.exit_code == 1
    assert "Could not connect to Ollama" in result.output
    assert "Traceback" not in result.output


def test_the_repl_holds_a_conversation(use) -> None:
    chat = use(
        FakeChat(
            RENT,
            ChatAnswer(text="Twelve months [1].", citations=[LEASE]),
            ChatAnswer(text=NOT_FOUND["en"]),
        )
    )

    result = runner.invoke(
        app,
        ["chat", "repl"],
        input="What is the rent?\n\nHow long does it run?\nCapital of France?\nexit\n",
    )

    assert result.exit_code == 0, result.output
    assert [call["question"] for call in chat.calls] == [
        "What is the rent?",
        "How long does it run?",  # the blank line in between asked nothing
        "Capital of France?",
    ]
    # Each question carries the conversation before it.
    assert chat.calls[0]["history"] == []
    assert chat.calls[1]["history"] == [
        {"role": "user", "content": "What is the rent?"},
        {"role": "assistant", "content": RENT.text},
    ]
    assert len(chat.calls[2]["history"]) == 4
    assert "Twelve months [1]." in result.output
    assert NOT_FOUND["en"] in result.output


def test_the_repl_survives_an_unreachable_model(use) -> None:
    chat = use(FakeChat(RuntimeError("Could not connect to Ollama"), RENT))

    result = runner.invoke(app, ["chat", "repl"], input="First?\nSecond?\n")  # ends on EOF

    assert result.exit_code == 0, result.output
    assert len(chat.calls) == 2
    assert chat.calls[1]["history"] == []  # the failed turn is not remembered
    assert "The rent is 4500 USD [1]." in result.output
