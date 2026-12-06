from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import ChatSection, Settings
from offline_analyzer.services.chat_service import ChatService

# --- settings ---------------------------------------------------------------


def test_chat_defaults_match_the_shipped_config() -> None:
    # Settings() reads config/default.toml (the suite leaves local.toml out), so this
    # also checks the file and the code agree.
    assert Settings().chat == ChatSection(
        top_k=16,
        context_tokens=9500,
        max_tokens=2048,
        overhead_tokens=2500,
        history_turns=6,
        temperature=0.1,
        min_similarity=0.30,
        model=None,
    )


def test_chat_settings_take_environment_overrides(monkeypatch) -> None:
    monkeypatch.setenv("OA_CHAT__TOP_K", "3")
    monkeypatch.setenv("OA_CHAT__MODEL", "qwen3:8b")

    chat = Settings().chat

    assert chat.top_k == 3
    assert chat.model == "qwen3:8b"
    assert chat.context_tokens == 9500  # untouched values keep their defaults


def test_passages_and_answer_must_fit_the_context_window() -> None:
    """The message names every number in the sum, because an offline app has nowhere
    to send someone who hits it."""
    with pytest.raises(ValidationError, match=r"chat\.context_tokens=7500") as raised:
        Settings(
            chat={"context_tokens": 7500, "max_tokens": 2048, "overhead_tokens": 1500},
            llm={"n_ctx": 8192},
        )

    message = str(raised.value)
    assert "chat.max_tokens=2048" in message
    assert "chat.overhead_tokens=1500" in message
    assert "llm.n_ctx is 8192" in message


# --- wiring -----------------------------------------------------------------


def _settings(tmp_path: Path, **sections: object) -> Settings:
    # Ollama builds without the server running, so the container gets a model on any
    # machine; nothing here sends it a request.
    llm = {"backend": "ollama", **sections.pop("llm", {})}  # type: ignore[dict-item]
    return Settings(app={"data_dir": tmp_path / "data"}, llm=llm, **sections)


def test_the_container_has_a_chat_service(tmp_path: Path) -> None:
    container = build_container(_settings(tmp_path))

    assert isinstance(container.chat, ChatService)
    assert container.chat._model.name == container.settings.llm.ollama_model


def test_chat_is_built_without_semantic_search(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "sqlite_vec", None)  # a build without the extra

    container = build_container(_settings(tmp_path))

    assert container.semantic_search is None
    assert isinstance(container.chat, ChatService)
    assert container.chat._retriever._semantic is None  # keyword-only retrieval


def test_no_language_model_means_no_chat(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path, llm={"backend": "llama_cpp", "model_path": tmp_path / "missing.gguf"}
    )

    assert build_container(settings).chat is None


def test_chat_can_use_its_own_model(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path, llm={"ollama_model": "qwen2.5:7b-instruct"}, chat={"model": "qwen3:8b"}
    )

    container = build_container(settings)

    assert container.chat is not None
    assert container.chat._model.name == "qwen3:8b"
    assert container.settings.llm.ollama_model == "qwen2.5:7b-instruct"  # others unchanged


def test_chat_settings_reach_the_service(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        chat={"top_k": 3, "context_tokens": 2000, "history_turns": 2, "temperature": 0.0},
    )

    chat = build_container(settings).chat

    assert chat is not None
    assert chat._retriever._max_chunks == 3
    assert chat._budget_tokens == 2000
    assert chat._history_turns == 2
    assert chat._temperature == 0.0
