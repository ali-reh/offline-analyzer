from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import ValidationError

from offline_analyzer.config.settings import EmbeddingsSection, LlmSection, Settings
from offline_analyzer.core.errors import AnalyzerError
from offline_analyzer.llm.llama_cpp import LlamaCppEmbedder, LlamaCppModel
from offline_analyzer.llm.ollama import OllamaModel


def _install_fake_llama(monkeypatch, captured: dict[str, object]) -> None:
    """A stand-in for llama_cpp.Llama that counts one token per word and, like the real
    one, refuses a text longer than n_batch when truncate=False."""

    class FakeLlama:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

        def embed(self, texts: list[str], truncate: bool = True) -> list[list[float]]:
            captured["truncate"] = truncate
            n_batch = int(captured["n_batch"])  # type: ignore[call-overload]
            for text in texts:
                if len(text.split()) > n_batch and not truncate:
                    raise ValueError(f"Requested tokens exceed batch size of {n_batch}")
            return [[1.0] for _ in texts]

    monkeypatch.setitem(sys.modules, "llama_cpp", ModuleType("llama_cpp"))
    sys.modules["llama_cpp"].Llama = FakeLlama  # type: ignore[attr-defined]


def _install_fake_chat_llama(monkeypatch, calls: list[dict[str, object]]) -> None:
    """A stand-in for llama_cpp.Llama's chat: a whole reply, or the same reply as the
    chunks llama-cpp-python streams (role first, then content, then a finish reason)."""

    class FakeLlama:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def create_chat_completion(self, **kwargs: object):
            calls.append(kwargs)
            if not kwargs.get("stream"):
                return {"choices": [{"message": {"content": "Twelve months."}}]}
            deltas = [{"role": "assistant"}, {"content": "Twelve"}, {"content": " months."}, {}]
            return iter({"choices": [{"delta": delta}]} for delta in deltas)

    monkeypatch.setitem(sys.modules, "llama_cpp", ModuleType("llama_cpp"))
    sys.modules["llama_cpp"].Llama = FakeLlama  # type: ignore[attr-defined]


def test_llama_chat_streams_content_pieces_in_order(monkeypatch, tmp_path: Path) -> None:
    calls: list[dict[str, object]] = []
    _install_fake_chat_llama(monkeypatch, calls)
    received: list[str] = []
    model = LlamaCppModel(tmp_path / "model.gguf", LlmSection(max_tokens=64))

    reply = model.chat([{"role": "user", "content": "How long?"}], on_token=received.append)

    assert received == ["Twelve", " months."]
    assert reply == "Twelve months."
    assert calls[0]["stream"] is True
    assert calls[0]["max_tokens"] == 64


def test_llama_complete_is_one_unstreamed_user_turn(monkeypatch, tmp_path: Path) -> None:
    calls: list[dict[str, object]] = []
    _install_fake_chat_llama(monkeypatch, calls)
    model = LlamaCppModel(tmp_path / "model.gguf", LlmSection())

    reply = model.complete("How long?", system="Be brief.", json_schema={"type": "object"})

    assert reply == "Twelve months."
    assert "stream" not in calls[0]
    assert calls[0]["messages"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "How long?"},
    ]
    assert calls[0]["response_format"] == {"type": "json_object", "schema": {"type": "object"}}


def test_llama_embedder_passes_context_batch_and_gpu_settings(monkeypatch, tmp_path: Path) -> None:
    captured: dict[str, object] = {}
    _install_fake_llama(monkeypatch, captured)
    cfg = EmbeddingsSection(n_ctx=16384, n_batch=1024, n_ubatch=1024, n_gpu_layers=7)

    result = LlamaCppEmbedder(tmp_path / "embedding.gguf", cfg).embed(["text"])

    assert result == [[1.0]]
    assert captured == {
        "model_path": str(tmp_path / "embedding.gguf"),
        "embedding": True,
        "n_ctx": 16384,
        "n_batch": 1024,
        "n_ubatch": 1024,
        "n_gpu_layers": 7,
        "verbose": False,
        "truncate": False,
    }


def test_llama_embedder_never_truncates_silently(monkeypatch, tmp_path: Path) -> None:
    captured: dict[str, object] = {}
    _install_fake_llama(monkeypatch, captured)
    cfg = EmbeddingsSection(n_batch=8, n_ubatch=8)
    too_long = " ".join(["word"] * 20)

    with pytest.raises(AnalyzerError, match="too long to embed"):
        LlamaCppEmbedder(tmp_path / "embedding.gguf", cfg).embed([too_long])


def test_default_batches_hold_a_whole_chunk() -> None:
    settings = Settings()

    assert settings.embeddings.n_batch >= settings.processing.chunk_size_tokens
    assert settings.embeddings.n_ubatch >= settings.processing.chunk_size_tokens


def test_settings_reject_chunks_bigger_than_the_embedding_batch() -> None:
    with pytest.raises(ValidationError, match="chunk_size_tokens"):
        Settings(processing={"chunk_size_tokens": 4096})


def test_ollama_sends_context_and_estimates_characters(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return json.dumps({"message": {"content": "summary"}}).encode()

    def fake_urlopen(request, timeout: int):
        captured["payload"] = json.loads(request.data)
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    cfg = LlmSection(backend="ollama", n_ctx=16384)
    model = OllamaModel(cfg)

    assert model.complete("long prompt") == "summary"
    assert model.count_tokens("abcdefgh") == 4
    assert captured["payload"]["options"]["num_ctx"] == 16384


def test_ollama_sends_image_to_vision_model(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return json.dumps({"message": {"content": "PURE GLOW\nOPEN"}}).encode()

    def fake_urlopen(request, timeout: int):
        captured["payload"] = json.loads(request.data)
        return Response()

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    cfg = LlmSection(backend="ollama", ollama_vision_model="llava:7b")

    result = OllamaModel(cfg).complete_image(b"image-bytes", "transcribe text")

    assert result == "PURE GLOW\nOPEN"
    assert captured["payload"]["model"] == "llava:7b"
    assert captured["payload"]["messages"][0]["images"]


def test_ollama_runs_on_the_cpu_only_when_gpu_use_is_off(monkeypatch) -> None:
    sent: list[dict[str, object]] = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return json.dumps({"message": {"content": "ok"}}).encode()

    def fake_urlopen(request, timeout: int):
        sent.append(json.loads(request.data)["options"])
        return Response()

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    OllamaModel(LlmSection(backend="ollama", n_gpu_layers=0)).complete("x")
    OllamaModel(LlmSection(backend="ollama")).complete("x")

    assert sent[0]["num_gpu"] == 0  # Settings' "CPU only"
    assert "num_gpu" not in sent[1]  # the default: Ollama uses the GPU as it sees fit


def _vision_payload(monkeypatch, cfg: LlmSection, **kwargs: object) -> dict[str, object]:
    """read_image against a faked server, returning the payload it would have sent."""
    captured: dict[str, object] = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return json.dumps({"message": {"content": "text"}}).encode()

    def fake_urlopen(request, timeout: int):
        captured["payload"] = json.loads(request.data)
        return Response()

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    OllamaModel(cfg).read_image(b"image-bytes", "read this", **kwargs)  # type: ignore[arg-type]
    return captured["payload"]  # type: ignore[return-value]


def test_the_vision_model_gets_its_own_context_not_the_chat_models(monkeypatch) -> None:
    """Reading a page used to be sent llm.n_ctx, so raising the chat context made
    Ollama load the vision model with it too. On a 12 GB card that was the difference
    between the page model fitting beside the chat model and not."""
    payload = _vision_payload(monkeypatch, LlmSection(backend="ollama", n_ctx=32768), n_ctx=8192)

    assert payload["options"]["num_ctx"] == 8192  # type: ignore[index]


def test_without_one_the_vision_model_falls_back_to_the_chat_context(monkeypatch) -> None:
    """Unset, the old behaviour: a caller that does not care keeps working."""
    payload = _vision_payload(monkeypatch, LlmSection(backend="ollama", n_ctx=4096))

    assert payload["options"]["num_ctx"] == 4096  # type: ignore[index]


def test_the_ocr_adapter_sends_the_ocr_window(monkeypatch) -> None:
    """The setting only helps if the adapter actually passes it, which is the step
    that was missing."""
    from io import BytesIO

    from PIL import Image

    from offline_analyzer.config.settings import OcrSection
    from offline_analyzer.ingestion.ocr.ollama_vision import OllamaVisionOcr

    # A real image: the adapter scales it to ocr.max_pixels before sending.
    buffer = BytesIO()
    Image.new("RGB", (40, 40), "white").save(buffer, format="PNG")

    captured: dict[str, object] = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return json.dumps({"message": {"content": "page text"}}).encode()

    monkeypatch.setattr(
        "offline_analyzer.llm.ollama.urlopen",
        lambda request, timeout: (captured.update(payload=json.loads(request.data)), Response())[1],
    )
    llm = LlmSection(backend="ollama", n_ctx=32768)
    ocr = OcrSection(n_ctx=8192, max_tokens=4096)

    OllamaVisionOcr(llm, ocr).image_to_text(buffer.getvalue())

    options = captured["payload"]["options"]  # type: ignore[index]
    assert options["num_ctx"] == 8192, "the page model inherited the chat window"
    assert options["num_predict"] == 4096


def test_an_ollama_answer_cut_at_its_token_cap_is_carried_on(monkeypatch) -> None:
    """Both chats stopped mid-sentence on a long answer: the stream just ended at
    num_predict. Now the words so far go back as the assistant's start, and Ollama
    carries on until it stops by itself."""
    sent: list[dict[str, object]] = []
    parts = [("The project was part", "length"), (" of a larger study.", "stop")]

    class Stream(list):  # type: ignore[type-arg]
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_urlopen(request, timeout: int):
        sent.append(json.loads(request.data))
        text, reason = parts[len(sent) - 1]
        lines = [
            json.dumps({"message": {"content": text}, "done": False}).encode(),
            json.dumps({"message": {"content": ""}, "done": True, "done_reason": reason}).encode(),
        ]
        return Stream(lines)

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    shown: list[str] = []

    reply = OllamaModel(LlmSection(backend="ollama")).chat(
        [{"role": "user", "content": "Write the report"}], on_token=shown.append
    )

    assert reply == "The project was part of a larger study."
    assert "".join(shown) == reply and len(sent) == 2
    assert sent[1]["messages"][-1] == {"role": "assistant", "content": "The project was part"}


def test_an_ollama_answer_that_keeps_hitting_the_cap_stops_after_three_more(monkeypatch) -> None:
    calls = []

    class Stream(list):  # type: ignore[type-arg]
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_urlopen(request, timeout: int):
        calls.append(1)
        done = {"message": {"content": ""}, "done": True, "done_reason": "length"}
        return Stream(
            [json.dumps({"message": {"content": "x"}}).encode(), json.dumps(done).encode()]
        )

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    OllamaModel(LlmSection(backend="ollama")).chat(
        [{"role": "user", "content": "go"}], on_token=lambda _p: None
    )
    assert len(calls) == 4


def test_a_llama_cpp_answer_cut_at_its_cap_is_carried_on(monkeypatch, tmp_path: Path) -> None:
    calls: list[dict[str, object]] = []
    rounds = [("The project was part", "length"), (" of a larger study.", "stop")]

    class FakeLlama:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def create_chat_completion(self, **kwargs: object):
            calls.append(dict(kwargs))
            text, reason = rounds[len(calls) - 1]
            chunks = [{"delta": {"content": text}}, {"delta": {}, "finish_reason": reason}]
            return iter({"choices": [chunk]} for chunk in chunks)

    monkeypatch.setitem(sys.modules, "llama_cpp", ModuleType("llama_cpp"))
    sys.modules["llama_cpp"].Llama = FakeLlama  # type: ignore[attr-defined]

    reply = LlamaCppModel(tmp_path / "m.gguf", LlmSection()).chat(
        [{"role": "user", "content": "Write"}], on_token=lambda _p: None
    )

    assert reply == "The project was part of a larger study." and len(calls) == 2
    assert calls[1]["messages"][-2] == {"role": "assistant", "content": "The project was part"}


def test_a_continuation_ends_where_qwen3_writes_think_end(monkeypatch) -> None:
    """Real qwen3:8b, its answer done, wrote "</think>" and started it over."""
    sent: list[dict[str, object]] = []
    rounds = [
        (["It was part"], "length"),
        ([" of a study.", "\n</thi", "nk>\n\nIt was part"], "length"),
    ]

    class Stream(list):  # type: ignore[type-arg]
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_urlopen(request, timeout: int):
        sent.append(json.loads(request.data))
        pieces, reason = rounds[len(sent) - 1]
        lines = [json.dumps({"message": {"content": p}}).encode() for p in pieces]
        lines.append(json.dumps({"done": True, "done_reason": reason}).encode())
        return Stream(lines)

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    shown: list[str] = []

    reply = OllamaModel(LlmSection(backend="ollama")).chat(
        [{"role": "user", "content": "go"}], on_token=shown.append
    )

    assert reply == "It was part of a study." == "".join(shown)
    assert len(sent) == 2  # no third round after the marker


class _EmbedResponse:
    def __init__(self, vectors: list[list[float]]) -> None:
        self._vectors = vectors

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return json.dumps({"embeddings": self._vectors}).encode()


def test_ollama_embedder_sends_the_model_window_and_no_truncation(monkeypatch) -> None:
    from offline_analyzer.llm.ollama import OllamaEmbedder

    captured: dict[str, object] = {}

    def fake_urlopen(request, timeout: int):
        captured["url"] = request.full_url
        captured["payload"] = json.loads(request.data)
        return _EmbedResponse([[0.5, 0.5], [1.0, 0.0]])

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    cfg = EmbeddingsSection(backend="ollama", ollama_model="emb", dimensions=2, n_ctx=8192)
    vectors = OllamaEmbedder(cfg, "http://127.0.0.1:11434/").embed(["a", "b"])

    assert vectors == [[0.5, 0.5], [1.0, 0.0]]
    assert captured["url"] == "http://127.0.0.1:11434/api/embed"
    payload = captured["payload"]
    assert payload["model"] == "emb"
    assert payload["input"] == ["a", "b"]
    assert payload["truncate"] is False
    assert payload["options"] == {"num_ctx": 8192}


def test_ollama_embedder_runs_on_the_cpu_only_when_gpu_use_is_off(monkeypatch) -> None:
    from offline_analyzer.llm.ollama import OllamaEmbedder

    sent: list[dict] = []

    def fake_urlopen(request, timeout: int):
        sent.append(json.loads(request.data)["options"])
        return _EmbedResponse([[1.0, 0.0]])

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    embedder = OllamaEmbedder(EmbeddingsSection(backend="ollama", dimensions=2), "http://x")
    embedder.embed(["a"])
    embedder.use_gpu_layers(0)
    embedder.embed(["a"])

    assert "num_gpu" not in sent[0]
    assert sent[1]["num_gpu"] == 0


def test_ollama_embedder_refuses_vectors_of_another_size(monkeypatch) -> None:
    from offline_analyzer.llm.ollama import OllamaEmbedder

    monkeypatch.setattr(
        "offline_analyzer.llm.ollama.urlopen", lambda request, timeout: _EmbedResponse([[1.0]])
    )
    embedder = OllamaEmbedder(EmbeddingsSection(backend="ollama", dimensions=2), "http://x")

    with pytest.raises(AnalyzerError, match="dimensions"):
        embedder.embed(["a"])


def test_ollama_embedder_says_how_to_make_a_missing_model(monkeypatch) -> None:
    import io
    from urllib.error import HTTPError

    from offline_analyzer.core.errors import ModelNotAvailableError
    from offline_analyzer.llm.ollama import OllamaEmbedder

    def fake_urlopen(request, timeout: int):
        body = io.BytesIO(b'{"error":"model \\"emb\\" not found, try pulling it first"}')
        raise HTTPError(request.full_url, 404, "Not Found", {}, body)  # type: ignore[arg-type]

    monkeypatch.setattr("offline_analyzer.llm.ollama.urlopen", fake_urlopen)
    embedder = OllamaEmbedder(
        EmbeddingsSection(backend="ollama", ollama_model="emb", dimensions=2), "http://x"
    )

    with pytest.raises(ModelNotAvailableError, match="ollama create"):
        embedder.embed(["a"])


def test_the_factory_builds_the_ollama_embedder_without_a_weights_file() -> None:
    from offline_analyzer.llm.factory import build_embedder
    from offline_analyzer.llm.ollama import OllamaEmbedder

    settings = Settings(embeddings={"backend": "ollama", "model_path": "nowhere.gguf"})

    assert isinstance(build_embedder(settings), OllamaEmbedder)
