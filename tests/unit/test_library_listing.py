"""A large library asked to be shown is listed from its rows, at once: handed to the
model, 158 names took over a minute to write out and came back empty (Ali's hand test,
2026-11-11)."""

from __future__ import annotations

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.services.chat_router import (
    LISTED_BY_THE_MODEL,
    LISTED_PER_CATEGORY,
    ChatRouter,
    Intent,
    Route,
)
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository
from tests.unit.test_chat_router import RoutingFakeModel, make_document


def _router(settings: Settings, documents: int) -> tuple[ChatRouter, RoutingFakeModel]:
    database = build_container(settings).database
    store = SqliteDocumentRepository(database)
    for n in range(documents):
        category = "Invoice" if n % 3 else "Report"
        store.upsert(make_document(f"d{n}", f"file-{n:03}", category=category))
    model = RoutingFakeModel("{}")
    router = ChatRouter(model=model, documents=store, entities=SqliteEntityRepository(database))
    return router, model


def _asked(question: str) -> Route:
    return Route(Intent.LIBRARY_OVERVIEW, question=question)


@pytest.mark.parametrize(
    "question",
    ["شوف مل المستندات االموجوديك", "show me all the documents", "what files do I have?"],
)
def test_a_large_library_is_listed_from_its_rows_without_the_model(
    settings: Settings, question: str
) -> None:
    router, model = _router(settings, LISTED_BY_THE_MODEL + 20)

    answer = router.answer(_asked(question), "en")

    assert answer is not None
    assert answer.text.startswith("You have 60 documents in 2 categories:")
    assert "**Invoice** (40)" in answer.text and "**Report** (20)" in answer.text
    assert answer.text.count("- file-") == 2 * LISTED_PER_CATEGORY
    assert "... and 32 more" in answer.text and "... and 12 more" in answer.text
    assert model.prompts == [], "no model call"


def test_it_is_worded_in_the_question_language(settings: Settings) -> None:
    router, _ = _router(settings, LISTED_BY_THE_MODEL + 20)

    answer = router.answer(_asked("شوف كل المستندات"), "ar")

    assert answer is not None
    assert answer.text.startswith("لديك 60 مستندًا في 2 فئات:")


@pytest.mark.parametrize(
    "question",
    ["how many documents do I have?", "which categories do I have?", "كم مستند عندي؟"],
)
def test_a_narrower_question_about_the_library_still_goes_to_the_model(
    settings: Settings, question: str
) -> None:
    router, _ = _router(settings, LISTED_BY_THE_MODEL + 20)

    assert router.answer(_asked(question), "en") is None
    assert router.library_facts(_asked(question)) is not None


def test_a_small_library_still_goes_to_the_model(settings: Settings) -> None:
    router, _ = _router(settings, LISTED_BY_THE_MODEL)

    assert router.answer(_asked("show me all the documents"), "en") is None
