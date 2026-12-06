"""Semantic search through the real Qwen3-Embedding weights.

Needs the optional extras and the model file:

    pip install "offline-analyzer[search,llm]"
    python scripts/download_models.py          # or place the GGUF yourself
    pytest -m integration tests/integration/test_semantic_search.py

Loading the model costs seconds, so it is loaded once for the module and every test
searches the same small corpus.
"""

from __future__ import annotations

from collections.abc import Iterator
from importlib.util import find_spec
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container, build_extractor_registry
from offline_analyzer.config.paths import resolve
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.ports import DocumentRepository
from offline_analyzer.llm.factory import build_embedder, estimate_tokens
from offline_analyzer.search.semantic import SemanticSearch
from offline_analyzer.services.ingest_service import IngestService
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteJobRepository,
)
from tests.fakes import FakeOcr

pytestmark = pytest.mark.integration

# The claim this whole feature rests on: none of these three share a content word with
# the queries below, so a keyword index finds nothing and only meaning can tell them
# apart -- including across the language boundary.
LEASE_EN = (
    "LEASE AGREEMENT 2024-118\n\n"
    "This Lease is made between ACME Holding Ltd and the tenant.\n"
    "The premises are let for twelve months at 4500 USD per month.\n"
)
LEASE_AR = (
    "عقد إيجار\n"
    "أبرم هذا العقد بين شركة أكمي القابضة والمستأجر.\n"
    "مدة الإيجار اثنا عشر شهرا والأجرة 4500 دولار في الشهر.\n"
)
RECIPE = "Sponge cake: flour, butter, eggs and sugar. Bake for forty minutes.\n"


def _unavailable() -> str | None:
    for module, extra in (("sqlite_vec", "search"), ("llama_cpp", "llm")):
        if find_spec(module) is None:
            return f"{module} is not installed (pip install 'offline-analyzer[{extra}]')"
    return None


@pytest.fixture(scope="module")
def indexed(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[SemanticSearch, DocumentRepository]]:
    reason = _unavailable()
    if reason:
        pytest.skip(reason)

    root = tmp_path_factory.mktemp("semantic")
    settings = Settings(app={"data_dir": root / "data"}, graph={"enabled": False})
    if not resolve(settings.embeddings.model_path).exists():
        pytest.skip(f"embedding weights not found: {settings.embeddings.model_path}")

    folder = root / "documents"
    folder.mkdir()
    (folder / "lease_en.txt").write_text(LEASE_EN, encoding="utf-8")
    (folder / "lease_ar.txt").write_text(LEASE_AR, encoding="utf-8")
    (folder / "recipe.txt").write_text(RECIPE, encoding="utf-8")

    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    semantic = SemanticSearch(container.database, build_embedder(settings))
    IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
        vectors=semantic,
    ).ingest(folder)
    yield semantic, documents
    container.database.close()


def best(semantic: SemanticSearch, documents: DocumentRepository, query: str) -> str:
    hits = semantic.search_text(query, top_k=5)
    assert hits, f"no results for {query!r}"
    stored = documents.get(hits[0].document_id)
    assert stored is not None
    return stored.path.name


def test_a_paraphrase_finds_the_document(
    indexed: tuple[SemanticSearch, DocumentRepository],
) -> None:
    """The ticket's own example: the words "rental contract" appear in none of the
    documents, and a keyword search for them returns nothing at all.

    Which of the two leases comes first is left open on purpose. Both say the same
    thing in different languages, so their order is down to whatever the model makes
    of three lines of text; pinning one would be testing a coin toss. What has to
    hold is that a lease beats the cake recipe.
    """
    semantic, documents = indexed

    assert best(semantic, documents, "rental contract") in {"lease_en.txt", "lease_ar.txt"}


def test_an_english_query_finds_the_arabic_document(
    indexed: tuple[SemanticSearch, DocumentRepository],
) -> None:
    """Across the language boundary, which is the reason this app needs embeddings and
    not just a better tokenizer."""
    semantic, documents = indexed
    hits = semantic.search_text("rental contract", top_k=3)

    names = [documents.get(hit.document_id).path.name for hit in hits]  # type: ignore[union-attr]
    assert "lease_ar.txt" in names[:2], f"the Arabic lease ranked below the recipe: {names}"


def test_an_arabic_query_finds_the_english_document(
    indexed: tuple[SemanticSearch, DocumentRepository],
) -> None:
    semantic, documents = indexed
    hits = semantic.search_text("عقد استئجار", top_k=3)

    names = [documents.get(hit.document_id).path.name for hit in hits]  # type: ignore[union-attr]
    assert names[0] in {"lease_ar.txt", "lease_en.txt"}
    assert "recipe.txt" not in names[:2]


def test_an_unrelated_query_ranks_the_leases_last(
    indexed: tuple[SemanticSearch, DocumentRepository],
) -> None:
    """Guards the opposite failure: an index that returns the same document for
    everything would pass the tests above and be useless."""
    semantic, documents = indexed

    assert best(semantic, documents, "how long do I bake a sponge cake") == "recipe.txt"


def test_similarity_separates_the_relevant_from_the_rest(
    indexed: tuple[SemanticSearch, DocumentRepository],
) -> None:
    semantic, documents = indexed
    hits = semantic.search_text("rental contract", top_k=5)

    by_name = {documents.get(h.document_id).path.name: h.score for h in hits}  # type: ignore[union-attr]
    assert by_name["lease_en.txt"] > by_name["recipe.txt"]


def test_the_vector_width_matches_the_configured_dimensions(
    indexed: tuple[SemanticSearch, DocumentRepository], tmp_path: Path
) -> None:
    """The vec0 table is FLOAT[1024] and cannot be altered, so the real model has to
    agree with embeddings.dimensions or nothing can be stored at all."""
    semantic, _ = indexed
    settings = Settings()

    (vector,) = semantic.embed_documents(["a short passage"])

    assert len(vector) == settings.embeddings.dimensions
