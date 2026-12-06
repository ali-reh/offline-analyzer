"""In-process GGUF inference via llama-cpp-python.

Uses the model's chat template; json_schema is enforced with llama.cpp
grammar-constrained decoding. `llama_cpp` is imported lazily so the package
works without the `llm` extra installed.

A llama.cpp context is not thread-safe, and the job runner calls these from a pool
of workers. Both classes below serialise every call into the model behind a lock:
without it two threads share one decoding state and llama_decode returns -1, which
surfaces as whole documents failing their stage for no visible reason.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from offline_analyzer.config.settings import EmbeddingsSection, LlmSection
from offline_analyzer.core.errors import AnalyzerError
from offline_analyzer.core.ports import ChatMessage
from offline_analyzer.llm.factory import single_turn
from offline_analyzer.llm.loops import Repeats, without_circle

#: How many times a streamed answer that hit its token cap is carried on.
CONTINUATIONS = 3
CARRY_ON = "Continue exactly where you stopped, mid-sentence if need be. Do not repeat anything."


class LlamaCppModel:
    def __init__(self, model_path: Path, cfg: LlmSection) -> None:
        self.name = model_path.stem
        self._model_path = model_path
        self._cfg = cfg
        self._model: Any = None
        # Reentrant: _load() is called from inside the locked section.
        self._lock = threading.RLock()

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                from llama_cpp import Llama

                self._model = Llama(
                    model_path=str(self._model_path),
                    n_ctx=self._cfg.n_ctx,
                    n_gpu_layers=self._cfg.n_gpu_layers,
                    verbose=False,
                )
            return self._model

    def use_gpu_layers(self, layers: int) -> None:
        """Offload `layers` (-1 all, 0 none) from the next call on, without a restart."""
        with self._lock:
            self._model = _reload_with(self._model, self._cfg, layers)

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
    ) -> str:
        return self.chat(
            single_turn(prompt, system),
            max_tokens=max_tokens,
            temperature=temperature,
            json_schema=json_schema,
        )

    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, object] | None = None,
        on_token: Callable[[str], None] | None = None,
        think: bool | None = None,
    ) -> str:
        kwargs: dict[str, Any] = {
            "messages": list(messages),
            "max_tokens": max_tokens or self._cfg.max_tokens,
            "temperature": temperature if temperature is not None else self._cfg.temperature,
        }
        if json_schema is not None:
            kwargs["response_format"] = {"type": "json_object", "schema": json_schema}
        # `think` is ignored: llama.cpp has no reasoning mode to turn on, and a
        # caller asking for one should still get an answer.
        with self._lock:
            if on_token is None:
                response = self._load().create_chat_completion(**kwargs)
                whole = str(response["choices"][0]["message"]["content"])
                return whole if json_schema is not None else without_circle(whole)
            # The lock is held for the whole stream, not per piece: the generator
            # decodes on the shared context between yields, so another caller slipping
            # in there would corrupt both replies. on_token runs inside it, too.
            pieces: list[str] = []
            # A reply saying the same lines over again is stopped there (llm/loops.py).
            watch = Repeats()
            for _round in range(1 + CONTINUATIONS):
                stopped = None
                stream = self._load().create_chat_completion(**kwargs, stream=True)
                for chunk in stream:
                    # The first delta carries only the role, the last only a finish reason.
                    choice = chunk["choices"][0]
                    piece = choice["delta"].get("content")
                    stopped = choice.get("finish_reason") or stopped
                    if piece:
                        pieces.append(piece)
                        on_token(piece)
                        if json_schema is None and watch.feed(piece):
                            stream.close()
                            return watch.kept()
                if stopped != "length" or json_schema is not None:
                    break
                # Hit the token cap mid-answer: ask it to go on from there, so the
                # answer does not end mid-sentence.
                kwargs["messages"] = [
                    *messages,
                    {"role": "assistant", "content": "".join(pieces)},
                    {"role": "user", "content": CARRY_ON},
                ]
        return "".join(pieces)

    def count_tokens(self, text: str) -> int:
        with self._lock:
            return len(self._load().tokenize(text.encode("utf-8")))


class LlamaCppEmbedder:
    def __init__(self, model_path: Path, cfg: EmbeddingsSection) -> None:
        self.dimensions = cfg.dimensions
        self._model_path = model_path
        self._cfg = cfg
        self._model: Any = None
        self._lock = threading.RLock()

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                from llama_cpp import Llama

                self._model = Llama(
                    model_path=str(self._model_path),
                    embedding=True,
                    n_ctx=self._cfg.n_ctx,
                    n_batch=self._cfg.n_batch,
                    n_ubatch=self._cfg.n_ubatch,
                    n_gpu_layers=self._cfg.n_gpu_layers,
                    verbose=False,
                )
            return self._model

    def use_gpu_layers(self, layers: int) -> None:
        """Offload `layers` (-1 all, 0 none) from the next call on, without a restart."""
        with self._lock:
            self._model = _reload_with(self._model, self._cfg, layers)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        # truncate=False: by default llama.cpp silently cuts each text to n_batch tokens,
        # and the cut-off end of every chunk would never be found by meaning search.
        try:
            with self._lock:
                vectors: list[list[float]] = self._load().embed(list(texts), truncate=False)
        except ValueError as exc:
            raise AnalyzerError(
                f"A text is too long to embed in one pass of {self._cfg.n_batch} tokens "
                f"({exc}). Lower processing.chunk_size_tokens or raise embeddings.n_batch "
                "and embeddings.n_ubatch."
            ) from exc
        return vectors


def _reload_with(model: Any, cfg: LlmSection | EmbeddingsSection, layers: int) -> Any:
    """What a class above keeps after `layers` is set: the same model when nothing
    changed, otherwise none -- the next call loads the weights again, offloaded as now
    told. Let go first, explicitly, so the old copy leaves the GPU before a new one
    arrives: the card does not hold two."""
    if cfg.n_gpu_layers == layers:
        return model
    cfg.n_gpu_layers = layers
    if model is not None:
        close = getattr(model, "close", None)
        if callable(close):
            close()
    return None
