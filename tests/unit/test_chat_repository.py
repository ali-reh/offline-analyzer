from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import ChatTrace, ChatTurn, ContextChunk, LlmCall
from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository, title_from


@pytest.fixture
def chats(settings: Settings) -> SqliteChatRepository:
    return SqliteChatRepository(build_container(settings).database)


def passage(n: int = 1, title: str = "lease_en", page: int = 1) -> ContextChunk:
    return ContextChunk(
        n=n,
        document_id=f"doc-{title}",
        title=title,
        page_start=page,
        page_end=page,
        text="The rent is 4500 USD per month.",
        tokens=9,
    )


def ask(chats: SqliteChatRepository, session_id: str, question: str, answer: str) -> None:
    chats.append(session_id, ChatTurn(role="user", content=question))
    chats.append(session_id, ChatTurn(role="assistant", content=answer))


# --- saving and loading -----------------------------------------------------


def test_a_conversation_comes_back_in_order(chats: SqliteChatRepository) -> None:
    """The order is the conversation: reversed, it is a different one."""
    session = chats.create_session()
    ask(chats, session.id, "What is the rent?", "4500 USD.")
    ask(chats, session.id, "And the notice period?", "Sixty days.")

    loaded = chats.load(session.id)

    assert loaded is not None
    assert [(t.role, t.content) for t in loaded.messages] == [
        ("user", "What is the rent?"),
        ("assistant", "4500 USD."),
        ("user", "And the notice period?"),
        ("assistant", "Sixty days."),
    ]


def test_citations_survive_the_round_trip(chats: SqliteChatRepository) -> None:
    """A reopened chat has to show its source chips, or the answer arrives with
    nothing to click and no way to check it."""
    session = chats.create_session()
    chats.append(
        session.id,
        ChatTurn(
            role="assistant",
            content="4500 USD [1][2].",
            citations=[passage(1), passage(2, "lease_ar", 3)],
        ),
    )

    loaded = chats.load(session.id)

    assert loaded is not None
    cited = loaded.messages[0].citations
    assert [(c.n, c.title, c.page_start) for c in cited] == [(1, "lease_en", 1), (2, "lease_ar", 3)]
    assert cited[0].text, "the passage text was dropped"


def test_an_answer_with_no_citations_loads_as_an_empty_list(
    chats: SqliteChatRepository,
) -> None:
    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="assistant", content="Hello."))

    loaded = chats.load(session.id)

    assert loaded is not None and loaded.messages[0].citations == []


def test_an_unknown_session_is_none_not_an_error(chats: SqliteChatRepository) -> None:
    assert chats.load("never-existed") is None


def test_a_new_session_has_no_messages(chats: SqliteChatRepository) -> None:
    session = chats.create_session()

    loaded = chats.load(session.id)

    assert loaded is not None and loaded.messages == []


# --- titles -----------------------------------------------------------------


def test_the_first_question_names_the_session(chats: SqliteChatRepository) -> None:
    """A sidebar of timestamps tells nobody which conversation was which."""
    session = chats.create_session()
    assert session.title is None

    ask(chats, session.id, "What is the rent?", "4500 USD.")

    loaded = chats.load(session.id)
    assert loaded is not None and loaded.title == "What is the rent?"


def test_later_questions_leave_the_title_alone(chats: SqliteChatRepository) -> None:
    session = chats.create_session()
    ask(chats, session.id, "What is the rent?", "4500 USD.")

    ask(chats, session.id, "And the notice period?", "Sixty days.")

    loaded = chats.load(session.id)
    assert loaded is not None and loaded.title == "What is the rent?"


def test_an_answer_never_names_the_session(chats: SqliteChatRepository) -> None:
    """Only a question titles it; an assistant turn arriving first must not."""
    session = chats.create_session()

    chats.append(session.id, ChatTurn(role="assistant", content="Hello, how can I help?"))

    loaded = chats.load(session.id)
    assert loaded is not None and loaded.title is None


def test_a_long_question_is_cut_for_the_title() -> None:
    long = "What does the lease say about " + "the premises " * 20

    assert len(title_from(long)) <= 61
    assert title_from(long).endswith("…")


def test_a_title_keeps_a_short_question_whole() -> None:
    assert title_from("  What is   the rent?  ") == "What is the rent?"


def test_a_session_can_be_renamed(chats: SqliteChatRepository) -> None:
    session = chats.create_session()
    ask(chats, session.id, "What is the rent?", "4500 USD.")

    chats.rename(session.id, "  Lease questions  ")

    loaded = chats.load(session.id)
    assert loaded is not None and loaded.title == "Lease questions"


def test_a_title_given_at_creation_is_kept(chats: SqliteChatRepository) -> None:
    session = chats.create_session(title="Imported thread")

    ask(chats, session.id, "What is the rent?", "4500 USD.")

    loaded = chats.load(session.id)
    assert loaded is not None and loaded.title == "Imported thread"


# --- the list ---------------------------------------------------------------


def test_the_most_recently_used_session_is_first(chats: SqliteChatRepository) -> None:
    """The chat someone is in the middle of belongs at the top, which means ordering
    by the last turn and not by when the session was made."""
    first = chats.create_session()
    second = chats.create_session()
    ask(chats, first.id, "Older thread", "ok")
    now = datetime.now(UTC)
    chats.append(
        second.id,
        ChatTurn(role="user", content="Newer thread", created_at=now + timedelta(minutes=5)),
    )

    listed = chats.list_sessions()

    assert [s.title for s in listed] == ["Newer thread", "Older thread"]


def test_a_listing_does_not_read_the_messages(chats: SqliteChatRepository) -> None:
    """Twenty chats in a sidebar should not mean reading every turn of all twenty."""
    session = chats.create_session()
    ask(chats, session.id, "What is the rent?", "4500 USD.")

    (listed,) = chats.list_sessions()

    assert listed.title == "What is the rent?"
    assert listed.messages == []


def test_the_listing_is_capped(chats: SqliteChatRepository) -> None:
    for index in range(5):
        session = chats.create_session()
        chats.append(session.id, ChatTurn(role="user", content=f"Thread {index}"))

    assert len(chats.list_sessions(limit=3)) == 3


def test_an_untitled_session_still_has_something_to_show(
    chats: SqliteChatRepository,
) -> None:
    chats.create_session()

    (listed,) = chats.list_sessions()

    assert listed.label == "New chat"


# --- deleting ---------------------------------------------------------------


def test_deleting_a_session_takes_its_messages_with_it(
    chats: SqliteChatRepository, settings: Settings
) -> None:
    """By the foreign key's cascade, not by a second statement that could be skipped."""
    session = chats.create_session()
    ask(chats, session.id, "What is the rent?", "4500 USD.")
    database = build_container(settings).database

    chats.delete(session.id)

    left = database.connection.execute(
        "SELECT COUNT(*) FROM chat_messages WHERE session_id = ?", (session.id,)
    ).fetchone()[0]
    assert left == 0
    assert chats.load(session.id) is None


def test_deleting_one_session_leaves_the_others(chats: SqliteChatRepository) -> None:
    keep = chats.create_session()
    drop = chats.create_session()
    ask(chats, keep.id, "Keep me", "ok")
    ask(chats, drop.id, "Drop me", "ok")

    chats.delete(drop.id)

    assert [s.title for s in chats.list_sessions()] == ["Keep me"]


def test_deleting_an_unknown_session_is_not_an_error(chats: SqliteChatRepository) -> None:
    chats.delete("never-existed")


# --- what each answer did (0020_chat_signal.sql, trainplan.md Phase 6) ---------------


def _trace() -> ChatTrace:
    return ChatTrace(
        model="qwen3:8b",
        question="And the notice period?",
        rewritten="What is the notice period in the lease?",
        intent="document_question",
        answer_path="document",
        retrieved=[passage(1), passage(2, "invoice_en")],
        cited_ns=[1],
        calls=[
            LlmCall(name="route", model="qwen3:8b", ms=300),
            LlmCall(name="answer", model="qwen3:8b", ms=1400),
        ],
        params={"top_k": 16},
        prompts={"chat_answer": "abc123def456"},
        entities=["Ali Haddad"],
        latency_ms=1750,
    )


def _signals(chats: SqliteChatRepository) -> list:  # type: ignore[type-arg]
    return chats._database.connection.execute("SELECT * FROM chat_signals").fetchall()


def _passages(chats: SqliteChatRepository) -> list:  # type: ignore[type-arg]
    return chats._database.connection.execute(
        "SELECT * FROM chat_signal_passages ORDER BY n"
    ).fetchall()


def test_an_answer_keeps_what_it_did_beside_it(chats: SqliteChatRepository) -> None:
    """The route is the router's dataset, the rewrite the rewriter's, the passages
    retrieved and not cited the retriever's hard negatives. They used to be thrown
    away with the trace."""
    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="user", content="And the notice period?"), _trace())
    chats.append(
        session.id,
        ChatTurn(role="assistant", content="Sixty days [1].", citations=[passage(1)]),
        _trace(),
    )

    (signal,) = _signals(chats)  # the question's trace is not kept: it has none of its own
    assert signal["rewritten"] == "What is the notice period in the lease?"
    assert signal["intent"] == "document_question" and signal["answer_path"] == "document"
    assert signal["latency_ms"] == 1750 and signal["rating"] is None
    assert [call["name"] for call in json.loads(signal["calls"])] == ["route", "answer"]
    assert json.loads(signal["entities"]) == ["Ali Haddad"]
    passages = _passages(chats)
    assert [(p["n"], p["title"], p["cited"]) for p in passages] == [
        (1, "lease_en", 1),
        (2, "invoice_en", 0),  # retrieved and not cited: a hard negative
    ]
    assert passages[0]["text"] == "The rent is 4500 USD per month."


def test_forgetting_the_signals_keeps_the_conversations(chats: SqliteChatRepository) -> None:
    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="user", content="Rent?"))
    chats.append(session.id, ChatTurn(role="assistant", content="4500 USD [1]."), _trace())

    assert chats.forget_signals() == 1

    assert _signals(chats) == [] and _passages(chats) == []
    loaded = chats.load(session.id)
    assert loaded is not None and [m.content for m in loaded.messages] == ["Rent?", "4500 USD [1]."]


def test_deleting_a_chat_deletes_what_its_answers_did(chats: SqliteChatRepository) -> None:
    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="assistant", content="4500 USD [1]."), _trace())

    chats.delete(session.id)

    assert _signals(chats) == [] and _passages(chats) == []


def test_a_rating_is_up_or_down_only(chats: SqliteChatRepository) -> None:
    import sqlite3

    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="assistant", content="4500 USD [1]."), _trace())
    connection = chats._database.connection
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE chat_signals SET rating = 2")


# --- thumbs (trainplan.md Phase 7) ---------------------------------------------------


def test_an_answer_is_rated_up_down_and_back(chats: SqliteChatRepository) -> None:
    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="user", content="Rent?"))
    seq = chats.append(session.id, ChatTurn(role="assistant", content="4500 USD [1]."), _trace())

    assert chats.rate(seq, -1)
    (signal,) = _signals(chats)
    assert signal["rating"] == -1 and signal["rated_at"] is not None
    assert chats.signal_counts() == (1, 1)

    assert chats.rate(seq, None)  # taken back
    (signal,) = _signals(chats)
    assert signal["rating"] is None and signal["rated_at"] is None
    assert chats.signal_counts() == (1, 0)


def test_a_reopened_chat_brings_its_ratings_back(chats: SqliteChatRepository) -> None:
    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="user", content="Rent?"))
    rated = chats.append(session.id, ChatTurn(role="assistant", content="4500 [1]."), _trace())
    chats.append(session.id, ChatTurn(role="assistant", content="Before signals."))
    chats.rate(rated, 1)

    loaded = chats.load(session.id)
    assert loaded is not None
    question, answer, older = loaded.messages
    assert not question.rateable
    assert (answer.seq, answer.rating, answer.rateable) == (rated, 1, True)
    # Saved with no record of what it did: nothing to rate it against.
    assert (older.rating, older.rateable) == (None, False)
    assert not chats.rate(older.seq or 0, 1)


def test_a_rating_is_up_down_or_none(chats: SqliteChatRepository) -> None:
    session = chats.create_session()
    seq = chats.append(session.id, ChatTurn(role="assistant", content="4500 [1]."), _trace())
    with pytest.raises(ValueError, match="1, -1 or None"):
        chats.rate(seq, 5)
