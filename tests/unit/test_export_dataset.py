"""What answers recorded, written out as training files (trainplan.md Phase 8)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import ChatTrace, ChatTurn, ContextChunk
from offline_analyzer.evaluation.questions import Question
from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository
from offline_analyzer.storage.sqlite.database import Database
from offline_analyzer.training.export import FILES, NOT_TRAINABLE, export_dataset


def _passage(n: int, title: str, text: str) -> ContextChunk:
    return ContextChunk(
        n=n,
        document_id=title,
        title=title,
        page_start=1,
        page_end=1,
        text=text,
        tokens=5,
        similarity=0.5,
    )


LEASE = _passage(1, "lease_en", "Ali Haddad pays 4500 USD a month.")
LEASE_AR = _passage(2, "lease_ar", "المستأجر سارة خليل.")
INVOICE = _passage(3, "invoice_en", "Invoice 2024-902: 780 EUR.")


@pytest.fixture
def library(settings: Settings) -> tuple[Database, SqliteChatRepository]:
    database = build_container(settings).database
    chats = SqliteChatRepository(database)
    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="user", content="Who is the tenant?"))
    first = chats.append(
        session.id,
        ChatTurn(role="assistant", content="Ali Haddad [1]."),
        ChatTrace(
            model="qwen3:8b",
            question="Who is the tenant?",
            intent="document_question",
            answer_path="document",
            retrieved=[LEASE, INVOICE],
            cited_ns=[1],
            prompts={"chat_answer": "abc"},
        ),
    )
    chats.rate(first, 1)
    chats.append(session.id, ChatTurn(role="user", content="من غيره؟"))
    chats.append(
        session.id,
        ChatTurn(role="assistant", content="سارة خليل [2]."),
        ChatTrace(
            model="qwen3:8b",
            question="من غيره؟",
            rewritten="من غير علي حداد يدفع الإيجار؟",
            intent="document_question",
            answer_path="document",
            retrieved=[LEASE, LEASE_AR],
            cited_ns=[2],
        ),
    )
    return database, chats


def _read(out: Path, name: str) -> list[dict]:  # type: ignore[type-arg]
    text = (out / f"{name}.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def test_every_recorded_answer_becomes_a_line_in_each_file_it_fits(library, tmp_path) -> None:  # type: ignore[no-untyped-def]
    database, _ = library
    counts = export_dataset(database, tmp_path)

    assert counts == {"route": 2, "rewrite": 1, "retrieval": 2, "answer": 2}
    route = _read(tmp_path, "route")
    # The follow-up is routed as what it was searched as.
    assert [r["question"] for r in route] == ["Who is the tenant?", "من غير علي حداد يدفع الإيجار؟"]
    assert {r["label"] for r in route} == {"router"}  # the router's own call: a weak label
    assert [r["rating"] for r in route] == [1, None]
    assert route[0]["prompts"] == {"chat_answer": "abc"} and route[0]["model"] == "qwen3:8b"


def test_a_rewrite_comes_with_the_conversation_it_was_asked_in(library, tmp_path) -> None:  # type: ignore[no-untyped-def]
    database, _ = library
    export_dataset(database, tmp_path)

    (rewrite,) = _read(tmp_path, "rewrite")
    assert rewrite["question"] == "من غيره؟"
    assert rewrite["rewritten"] == "من غير علي حداد يدفع الإيجار؟"
    assert rewrite["conversation"] == [
        {"role": "user", "content": "Who is the tenant?"},
        {"role": "assistant", "content": "Ali Haddad [1]."},
    ]


def test_retrieval_splits_the_cited_from_the_given_and_not_cited(library, tmp_path) -> None:  # type: ignore[no-untyped-def]
    database, _ = library
    export_dataset(database, tmp_path)

    first, second = _read(tmp_path, "retrieval")
    assert first["query"] == "Who is the tenant?"
    assert [p["document"] for p in first["positives"]] == ["lease_en"]
    assert [p["document"] for p in first["hard_negatives"]] == ["invoice_en"]
    assert first["positives"][0]["text"] == "Ali Haddad pays 4500 USD a month."
    assert [p["document"] for p in second["positives"]] == ["lease_ar"]


def test_no_answer_line_is_trainable_and_each_says_why(library, tmp_path) -> None:  # type: ignore[no-untyped-def]
    database, _ = library
    export_dataset(database, tmp_path)

    answers = _read(tmp_path, "answer")
    assert all(a["trainable"] is False and a["reason"] == NOT_TRAINABLE for a in answers)
    assert answers[0]["answer"] == "Ali Haddad [1]."
    assert len(answers[0]["passages"]) == 2


def test_rated_only_keeps_the_answers_a_person_rated(library, tmp_path) -> None:  # type: ignore[no-untyped-def]
    database, _ = library
    counts = export_dataset(database, tmp_path, rated_only=True)
    assert counts == {"route": 1, "rewrite": 0, "retrieval": 1, "answer": 1}


def test_known_routes_from_the_evaluation_set_are_gold_labels(library, tmp_path) -> None:  # type: ignore[no-untyped-def]
    database, _ = library
    gold = [
        Question(
            id="count", question="How many documents?", answerable=True, route="category_count"
        ),
        Question(id="plain", question="What is the rent?", answerable=True),  # no route
    ]
    export_dataset(database, tmp_path, gold=gold)

    golden = [r for r in _read(tmp_path, "route") if r["label"] == "gold"]
    assert golden == [
        {
            "source": "eval",
            "rating": None,
            "question": "How many documents?",
            "intent": "category_count",
            "subject": None,
            "label": "gold",
        }
    ]


def test_arabic_is_written_as_arabic(library, tmp_path) -> None:  # type: ignore[no-untyped-def]
    database, _ = library
    export_dataset(database, tmp_path)
    assert "سارة خليل" in (tmp_path / "answer.jsonl").read_text(encoding="utf-8")


def test_a_library_with_nothing_recorded_exports_empty_files(settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    database = build_container(settings).database
    counts = export_dataset(database, tmp_path)
    assert counts == dict.fromkeys(FILES, 0)
    assert all((tmp_path / f"{name}.jsonl").read_text(encoding="utf-8") == "" for name in FILES)


def test_the_export_does_not_change_the_database(library, tmp_path) -> None:  # type: ignore[no-untyped-def]
    database, _ = library
    before = database.connection.total_changes
    export_dataset(database, tmp_path)
    assert database.connection.total_changes == before
