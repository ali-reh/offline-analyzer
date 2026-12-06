from __future__ import annotations

import json
from urllib.error import URLError

import pytest

from offline_analyzer.config.settings import LlmSection
from offline_analyzer.llm.ollama import OllamaModel


class _StreamedResponse:
    """What urlopen returns for a streamed /api/chat: iterating it yields NDJSON lines."""

    def __init__(self, events: list[dict[str, object]]) -> None:
        self._lines = [json.dumps(event).encode() + b"\n" for event in events]

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def __iter__(self):
        return iter(self._lines)


def _piece(text: str) -> dict[str, object]:
    return {"message": {"role": "assistant", "content": text}, "done": False}


def test_chat_streams_pieces_in_order_and_returns_the_whole_reply(monkeypatch) -> None:
    sent: dict[str, object] = {}

    def fake_urlopen(request, timeout: int):
        sent.update(json.loads(request.data))
        return _StreamedResponse(
            [
                _piece("The rent "),
                _piece("is "),
                _piece("4500 USD."),
                {"message": {"role": "assistant", "content": ""}, "done": True},
            ]
        )

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    received: list[str] = []
    model = OllamaModel(LlmSection(backend="ollama", n_ctx=16384, n_gpu_layers=0))

    reply = model.chat(
        [
            {"role": "system", "content": "Answer from the documents."},
            {"role": "user", "content": "What is the rent?"},
        ],
        on_token=received.append,
    )

    assert received == ["The rent ", "is ", "4500 USD."]
    assert reply == "The rent is 4500 USD."
    assert sent["stream"] is True
    assert [message["role"] for message in sent["messages"]] == ["system", "user"]
    assert sent["options"]["num_ctx"] == 16384
    assert sent["options"]["num_gpu"] == 0
    assert sent["think"] is False  # Qwen3 would reason for ~30 s first


def test_chat_without_a_listener_asks_for_one_whole_reply(monkeypatch) -> None:
    sent: dict[str, object] = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return json.dumps({"message": {"content": "whole"}}).encode()

    def fake_urlopen(request, timeout: int):
        sent.update(json.loads(request.data))
        return Response()

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)

    reply = OllamaModel(LlmSection(backend="ollama")).chat([{"role": "user", "content": "hi"}])

    assert reply == "whole"
    assert sent["stream"] is False


def test_chat_reports_an_unreachable_server(monkeypatch) -> None:
    def fake_urlopen(request, timeout: int):
        raise URLError("[WinError 10061] connection refused")

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    model = OllamaModel(LlmSection(backend="ollama", ollama_url="http://127.0.0.1:11434"))

    with pytest.raises(RuntimeError, match=r"Could not connect to Ollama at http://127\.0\.0\.1"):
        model.chat([{"role": "user", "content": "hi"}], on_token=lambda _piece: None)


def test_chat_raises_when_the_stream_reports_an_error(monkeypatch) -> None:
    def fake_urlopen(request, timeout: int):
        return _StreamedResponse([_piece("Half an "), {"error": "model runner crashed"}])

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    received: list[str] = []

    with pytest.raises(RuntimeError, match="model runner crashed"):
        OllamaModel(LlmSection(backend="ollama")).chat(
            [{"role": "user", "content": "hi"}], on_token=received.append
        )
    assert received == ["Half an "]


class _Reply:
    """What urlopen returns for an unstreamed /api/chat."""

    def __init__(self, text: str) -> None:
        self._body = json.dumps({"message": {"role": "assistant", "content": text}}).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return self._body


def test_a_model_that_cannot_reason_is_asked_again_without_and_not_again(monkeypatch) -> None:
    """qwen2.5 answers 400 "does not support thinking" to think=True, which took down
    every count and library listing on the default model."""
    import io
    from urllib.error import HTTPError

    asked: list[object] = []

    def fake_urlopen(request, timeout: int):
        think = json.loads(request.data)["think"]
        asked.append(think)
        if think:
            body = io.BytesIO(b'{"error":"\\"qwen2.5:7b-instruct\\" does not support thinking"}')
            raise HTTPError(request.full_url, 400, "Bad Request", {}, body)  # type: ignore[arg-type]
        return _Reply("Two people pay rent.")

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    model = OllamaModel(LlmSection(backend="ollama", ollama_model="qwen2.5:7b-instruct"))
    question = [{"role": "user", "content": "How many people pay rent?"}]

    assert model.chat(question, think=True) == "Two people pay rent."  # type: ignore[arg-type]
    assert model.chat(question, think=True) == "Two people pay rent."  # type: ignore[arg-type]
    assert asked == [True, False, False]  # turned down once, then not offered again


def test_any_other_bad_request_is_still_an_error(monkeypatch) -> None:
    import io
    from urllib.error import HTTPError

    def fake_urlopen(request, timeout: int):
        body = io.BytesIO(b'{"error":"model not found"}')
        raise HTTPError(request.full_url, 404, "Not Found", {}, body)  # type: ignore[arg-type]

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    model = OllamaModel(LlmSection(backend="ollama"))
    with pytest.raises(RuntimeError, match="Could not connect to Ollama"):
        model.chat([{"role": "user", "content": "hi"}], think=True)  # type: ignore[list-item]
