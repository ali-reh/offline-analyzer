"""Projects, artifacts and chat names (Ali, 2026-11-05: the chat "the same design as
Claude": projects with their own files and instructions, pinned projects, artifacts,
chats named by the AI)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.core.models import Artifact, ChatTurn
from offline_analyzer.services.chat_naming import ChatNamer, cleaned
from offline_analyzer.services.chat_service import ChatService
from offline_analyzer.storage.sqlite.chat_project_repository import SqliteChatProjects
from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository
from offline_analyzer.storage.sqlite.database import Database
from tests.fakes import FakeChatModel
from tests.unit.test_chat_service import LEASE, FakeRetriever


@pytest.fixture
def database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "db.sqlite3")
    database.migrate()
    return database


def test_a_project_holds_documents_and_instructions_and_pinned_ones_come_first(
    database: Database,
) -> None:
    projects = SqliteChatProjects(database)
    thesis = projects.create("Thesis")
    lease = projects.create("  Lease   review ")
    assert lease.name == "Lease review"
    projects.set_pinned(thesis.id, True)
    projects.set_instructions(lease.id, "  Answer in bullet points.  ")
    projects.add_documents(lease.id, ["d1", "d2", "d1"])
    projects.remove_document(lease.id, "d2")
    listed = projects.listed()
    assert [p.name for p in listed] == ["Thesis", "Lease review"]  # pinned first
    kept = projects.get(lease.id)
    assert kept is not None and kept.document_ids == ["d1"]
    assert kept.instructions == "Answer in bullet points."


def test_a_projects_chats_are_its_own_and_outlive_it(database: Database) -> None:
    projects, chats = SqliteChatProjects(database), SqliteChatRepository(database)
    project = projects.create("Lease review")
    inside = chats.create_session(project_id=project.id)
    outside = chats.create_session()
    chats.append(inside.id, ChatTurn(role="user", content="what is the rent?"))
    chats.append(outside.id, ChatTurn(role="user", content="hello"))
    assert [s.id for s in chats.list_sessions(project_id=project.id)] == [inside.id]
    projects.delete(project.id)
    assert projects.get(project.id) is None
    reloaded = chats.load(inside.id)
    assert reloaded is not None and reloaded.project_id is None  # back in the recents


def test_search_finds_a_chat_by_its_name_or_its_words(database: Database) -> None:
    chats = SqliteChatRepository(database)
    rent = chats.create_session()
    chats.append(rent.id, ChatTurn(role="user", content="What is the rent in 50%_lease?"))
    other = chats.create_session()
    chats.append(other.id, ChatTurn(role="user", content="hello"))
    assert [s.id for s in chats.search_sessions("RENT")] == [rent.id]
    assert [s.id for s in chats.search_sessions("50%_lease")] == [rent.id]  # taken as text
    assert chats.search_sessions("rent%x") == []  # % is a character, not "anything"
    assert len(chats.search_sessions("  ")) == 2  # nothing typed: every chat


def test_the_ai_names_a_chat_unless_the_person_did(database: Database) -> None:
    chats = SqliteChatRepository(database)
    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="user", content="i want you to send me everything"))
    assert chats.name_by_model(session.id, "Everything in my library")
    named = chats.load(session.id)
    assert named is not None and named.title == "Everything in my library"
    chats.rename(session.id, "My library")
    assert not chats.name_by_model(session.id, "Library overview")
    kept = chats.load(session.id)
    assert kept is not None and kept.title == "My library" and kept.title_source == "user"


def test_artifacts_are_listed_newest_first(database: Database, tmp_path: Path) -> None:
    projects = SqliteChatProjects(database)
    deck = projects.add_artifact(
        Artifact(kind="document", title="Q3 deck", path=tmp_path / "q3.pptx")
    )
    cv = projects.add_artifact(Artifact(kind="template", title="CV", template_id="t1"))
    assert [a.title for a in projects.artifacts()] == ["CV", "Q3 deck"]
    assert projects.artifacts()[1].path == tmp_path / "q3.pptx"
    projects.delete_artifact(deck.id)
    assert [a.id for a in projects.artifacts()] == [cv.id]


class _Namer:
    name = "namer"

    def __init__(self, reply: str) -> None:
        self.reply, self.prompts = reply, []

    def chat(self, messages: Any, **_: Any) -> str:
        self.prompts.append(messages[-1]["content"])
        if self.reply == "fail":
            raise RuntimeError("the model is not running")
        return json.dumps({"title": self.reply})


@pytest.mark.parametrize(
    ("reply", "name"),
    [
        ('"Chat about lease rent for 2024."', "Lease rent for 2024"),
        ("rent in the 2024 lease", "Rent in the 2024 lease"),
        # Not made of what the chat said: "hello" was named "Lease rent for 2024", the
        # prompt's own example (Ali, 2026-11-05).
        ("cv template, one page", None),
        ("", None),
        ("fail", None),
    ],
)
def test_a_chat_is_named_from_its_first_exchange(reply: str, name: str | None) -> None:
    model = _Namer(reply)
    assert ChatNamer(model).name("what is the rent in the 2024 lease?", "4500 USD") == name  # type: ignore[arg-type]
    if reply != "fail":
        assert "what is the rent in the 2024 lease?" in model.prompts[0]


def test_a_long_or_rambling_name_is_cut_or_refused() -> None:
    assert cleaned("word " * 12) is None
    long = cleaned("Quarterly warehouse throughput results for the northern distribution regions")
    assert long is not None and len(long) <= 60


def test_a_projects_instructions_reach_the_answer() -> None:
    model = FakeChatModel("Fake answer [1].")
    service = ChatService(retriever=FakeRetriever([LEASE]), model=model)  # type: ignore[arg-type]
    service.ask("What is the rent?", instructions="Answer in French.")
    service.ask("What is the rent?")
    told, plain = model.conversations[-2][0]["content"], model.conversations[-1][0]["content"]
    assert "Answer in French." in told and "standing instructions" in told
    assert "Answer in French." not in plain  # one chat's instructions are not another's


def test_a_greeting_is_not_named_yet() -> None:
    model = _Namer("Lease rent for 2024")
    assert ChatNamer(model).name("hello", "Hello! How can I help you today?") is None  # type: ignore[arg-type]
