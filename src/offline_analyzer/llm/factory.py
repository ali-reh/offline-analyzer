"""Build the configured LanguageModel / Embedder. Heavy imports stay lazy so the
CLI starts fast and a build without the `llm` extra still runs."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from importlib.util import find_spec

from offline_analyzer.config.paths import resolve
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import AnalyzerError, ModelNotAvailableError
from offline_analyzer.core.ports import ChatMessage, Embedder, LanguageModel

logger = logging.getLogger(__name__)


def single_turn(prompt: str, system: str | None = None) -> list[ChatMessage]:
    """The conversation `complete()` stands for: an optional system message, then
    the prompt as the one user turn. Shared so both backends send it identically."""
    messages: list[ChatMessage] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    return messages


def build_language_model(settings: Settings) -> LanguageModel:
    cfg = settings.llm
    if cfg.backend == "llama_cpp":
        model_path = resolve(cfg.model_path)
        if not model_path.exists():
            raise ModelNotAvailableError(f"LLM weights not found: {model_path}")
        from offline_analyzer.llm.llama_cpp import LlamaCppModel

        return LlamaCppModel(model_path, cfg)
    from offline_analyzer.llm.ollama import OllamaModel

    return OllamaModel(cfg)


def estimate_tokens(text: str) -> int:
    """Token count without a tokenizer, for when the weights are not on the machine.

    Two characters per token deliberately *over*-counts Latin text (Qwen averages
    nearer four), because the number bounds a chunk: guessing high yields chunks
    smaller than configured, guessing low yields chunks that overflow the model's
    context. For Arabic, which tokenises far more densely, it is close to right.
    """
    return math.ceil(len(text) / 2)


def build_token_counter(settings: Settings) -> Callable[[str], int]:
    """The configured model's tokenizer, loaded on first use.

    Chunking needs token counts, but importing a folder should not require a 7B GGUF
    to be present: this falls back to `estimate_tokens` and says so once, rather than
    failing an import over text it could have chunked approximately.
    """
    model: LanguageModel | None = None
    unavailable = False

    def count(text: str) -> int:
        nonlocal model, unavailable
        if unavailable:
            return estimate_tokens(text)
        if model is None:
            try:
                model = build_language_model(settings)
            except (AnalyzerError, ImportError, OSError) as exc:
                unavailable = True
                logger.warning(
                    "No tokenizer available (%s); chunking with an estimate instead", exc
                )
                return estimate_tokens(text)
        return model.count_tokens(text)

    return count


def build_embedder(settings: Settings) -> Embedder:
    if settings.embeddings.backend == "ollama":
        from offline_analyzer.llm.ollama import OllamaEmbedder

        return OllamaEmbedder(settings.embeddings, settings.llm.ollama_url)
    model_path = resolve(settings.embeddings.model_path)
    if not model_path.exists():
        raise ModelNotAvailableError(f"Embedding weights not found: {model_path}")
    # LlamaCppEmbedder imports llama_cpp lazily, so it would build here and only fail
    # on the first embed. Checked now, while there is somewhere sensible to say it.
    if find_spec("llama_cpp") is None:
        raise ModelNotAvailableError(
            "llama-cpp-python is not installed (pip install 'offline-analyzer[llm]')"
        )
    from offline_analyzer.llm.llama_cpp import LlamaCppEmbedder

    return LlamaCppEmbedder(model_path, settings.embeddings)
