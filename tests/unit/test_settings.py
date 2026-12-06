"""The settings that have to agree with each other (Task 11).

Most settings are independent and need no test. These few are arithmetic: a chat turn
has to fit the model's window, and a chunk has to fit one embedding pass. Both fail
silently when they do not -- the model drops the start of the prompt, which is where
its instructions are -- so each is checked at load time and each check is pinned here.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from offline_analyzer.config.settings import Settings


def build(**overrides: dict[str, object]) -> Settings:
    """Settings with sections overridden.

    Settings() always reads config/*.toml, so every arithmetic test below states all
    three chat numbers rather than inheriting any: otherwise editing the shipped
    config silently changes what these tests mean, which is how they broke the first
    time the numbers moved.
    """
    return Settings(**overrides)  # type: ignore[arg-type]


# --- a chat turn fits the window --------------------------------------------


def test_the_shipped_defaults_fit() -> None:
    """The first thing to break if someone raises one number and not the others."""
    settings = build()
    chat = settings.chat

    needed = chat.context_tokens + chat.max_tokens + chat.overhead_tokens
    assert needed <= settings.llm.n_ctx


def test_passages_larger_than_the_window_are_refused() -> None:
    with pytest.raises(ValidationError, match=r"chat\.context_tokens"):
        build(llm={"n_ctx": 8192}, chat={"context_tokens": 8000, "max_tokens": 2048})


def test_the_message_names_every_number_in_the_sum() -> None:
    """An offline app has no support page: the error has to be enough to act on."""
    with pytest.raises(ValidationError) as raised:
        build(llm={"n_ctx": 4096}, chat={"context_tokens": 4000, "max_tokens": 2048})

    message = str(raised.value)
    assert "4000" in message and "2048" in message and "4096" in message
    assert "Raise llm.n_ctx" in message


def test_the_answer_cap_counts_against_the_window() -> None:
    """The bug this catches: passages that fit on their own, and an answer that has
    nowhere to go."""
    room = {"context_tokens": 12000, "overhead_tokens": 1500}
    fits = build(llm={"n_ctx": 16384}, chat={**room, "max_tokens": 2048})
    assert fits.chat.max_tokens == 2048

    with pytest.raises(ValidationError):
        build(llm={"n_ctx": 16384}, chat={**room, "max_tokens": 8000})


def test_the_overhead_is_reserved_not_ignored() -> None:
    """The system prompt and the history are counted nowhere else -- the retriever's
    budget covers passages only -- so the reservation has to be real."""
    window, passages, answer = 10000, 8000, 1500

    assert build(
        llm={"n_ctx": window},
        chat={"context_tokens": passages, "max_tokens": answer, "overhead_tokens": 500},
    )
    with pytest.raises(ValidationError, match="overhead_tokens"):
        build(
            llm={"n_ctx": window},
            chat={"context_tokens": passages, "max_tokens": answer, "overhead_tokens": 2000},
        )


def test_exactly_filling_the_window_is_allowed() -> None:
    """The boundary is the window itself, not one token under it."""
    assert build(
        llm={"n_ctx": 10000},
        chat={"context_tokens": 7000, "max_tokens": 2000, "overhead_tokens": 1000},
    )


# --- chat has its own answer cap --------------------------------------------


def test_chat_and_summaries_have_separate_caps() -> None:
    """One number served both before Task 11, and at 1024 an answer listing seven
    documents stopped after three."""
    settings = build()

    assert settings.chat.max_tokens > settings.llm.max_tokens


def test_raising_the_summary_cap_does_not_shrink_a_chat_answer() -> None:
    settings = build(llm={"max_tokens": 4096})

    assert settings.chat.max_tokens == Settings().chat.max_tokens


# --- the other arithmetic, unchanged ----------------------------------------


def test_a_chunk_too_large_for_one_embedding_pass_is_refused() -> None:
    with pytest.raises(ValidationError, match="chunk_size_tokens"):
        build(processing={"chunk_size_tokens": 4096}, embeddings={"n_batch": 2048})


def test_local_toml_changes_only_the_keys_it_names(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A [chat] in local.toml holding only min_similarity used to replace default.toml's
    whole [chat]: chat ran on the code's 4500 tokens and 8 passages instead of the
    8000 and 10 set there. The files are merged key by key."""
    from offline_analyzer.config import settings as settings_module

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(
        "[llm]\nn_ctx = 16384\n"
        "[chat]\ntop_k = 10\ncontext_tokens = 8000\noverhead_tokens = 2500\n"
        "min_similarity = 0.30\n",
        encoding="utf-8",
    )
    (tmp_path / "config" / "local.toml").write_text(
        "[chat]\nmin_similarity = 0.15\n", encoding="utf-8"
    )
    monkeypatch.setattr(settings_module, "app_root", lambda: tmp_path)
    monkeypatch.delenv(settings_module.IGNORE_LOCAL_CONFIG, raising=False)

    chat = settings_module.Settings().chat

    assert chat.min_similarity == 0.15  # local.toml's own key
    assert (chat.top_k, chat.context_tokens, chat.overhead_tokens) == (10, 8000, 2500)
