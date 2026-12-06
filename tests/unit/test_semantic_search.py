from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container, build_extractor_registry
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import ConfigurationError
from offline_analyzer.core.models import SearchMode
from offline_analyzer.core.ports import DocumentRepository
from offline_analyzer.llm.factory import estimate_tokens
from offline_analyzer.llm.llama_cpp import LlamaCppEmbedder
from offline_analyzer.search.semantic import QUERY_INSTRUCTION, SemanticSearch, as_query, serialize
from offline_analyzer.services.ingest_service import IngestService
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteJobRepository,
)
from tests.fakes import BagOfWordsEmbedder, FakeOcr

pytest.importorskip("sqlite_vec", reason="semantic search needs the 'search' extra")

LEASE = (
    "LEASE AGREEMENT 2024-118\n\n"
    "This Lease is made between ACME Holding Ltd and the tenant.\n"
    "The lease runs for twelve months and the rent is 4500 USD per month.\n"
)
INVOICE = "INVOICE 2024-902\nParts, freight and assembly labour.\nTotal due: 780 EUR.\n"
RECIPE = "Sponge cake: flour, butter, eggs, sugar. Bake forty minutes.\n"


@pytest.fixture
def indexed(
    tmp_path: Path, settings: Settings
) -> tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder]:
    """Documents through the real ingest pipeline, with the embedding stage wired in,
    so the vectors are the ones an import would have written."""
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "lease.txt").write_text(LEASE, encoding="utf-8")
    (folder / "invoice.txt").write_text(INVOICE, encoding="utf-8")
    (folder / "recipe.txt").write_text(RECIPE, encoding="utf-8")

    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    embedder = BagOfWordsEmbedder()
    semantic = SemanticSearch(container.database, embedder)
    IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
        vectors=semantic,
    ).ingest(folder)
    return semantic, documents, embedder


def document_name(documents: DocumentRepository, document_id: str) -> str:
    stored = documents.get(document_id)
    assert stored is not None
    return stored.path.name


# --- the ticket's unit test -------------------------------------------------


def test_the_nearest_chunk_comes_back_first(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder],
) -> None:
    semantic, documents, _ = indexed

    hits = semantic.search_text("lease agreement tenant")

    assert document_name(documents, hits[0].document_id) == "lease.txt"
    assert hits[0].mode is SearchMode.SEMANTIC


def test_results_are_ordered_by_similarity(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder],
) -> None:
    """Cosine distance counts up as things get further apart; the score is flipped so
    callers sort descending like every other score in the app."""
    semantic, _, _ = indexed

    hits = semantic.search_text("lease agreement tenant")

    assert [hit.score for hit in hits] == sorted((hit.score for hit in hits), reverse=True)


def test_an_unrelated_query_does_not_rank_the_lease_first(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder],
) -> None:
    semantic, documents, _ = indexed

    hits = semantic.search_text("flour butter eggs sugar")

    assert document_name(documents, hits[0].document_id) == "recipe.txt"


def test_top_k_limits_the_results(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder],
) -> None:
    semantic, _, _ = indexed

    assert len(semantic.search_text("lease", top_k=1)) == 1
    assert len(semantic.search_text("lease", top_k=10)) == 3


def test_every_chunk_gets_a_vector_during_import(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder], settings: Settings
) -> None:
    _, documents, _ = indexed
    database = build_container(settings).database

    chunks = sum(len(documents.get_chunks(d.id)) for d in documents.list_documents(limit=100))
    stored = database.connection.execute("SELECT COUNT(*) FROM chunk_vectors").fetchone()[0]

    assert chunks > 0
    assert stored == chunks


# --- the Qwen3 instruction --------------------------------------------------


def test_a_query_carries_the_instruction() -> None:
    assert as_query("rental contract") == (f"Instruct: {QUERY_INSTRUCTION}\nQuery: rental contract")


def test_the_instruction_goes_on_queries_and_not_on_passages(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder],
) -> None:
    """Qwen3-Embedding is instruction-tuned. Prefixing a passage too would push every
    stored vector toward the instruction's own meaning instead of the document's."""
    semantic, _, embedder = indexed
    during_import = [text for call in embedder.inputs for text in call]
    assert during_import, "nothing was embedded during the import"
    assert not any(text.startswith("Instruct:") for text in during_import)

    semantic.search_text("rental contract")

    assert embedder.inputs[-1] == [f"Instruct: {QUERY_INSTRUCTION}\nQuery: rental contract"]


def test_chunks_are_embedded_in_batches(tmp_path: Path, settings: Settings) -> None:
    """One call per chunk would make a large folder take hours; the batch size is what
    keeps it to minutes."""
    folder = tmp_path / "documents"
    folder.mkdir()
    # Long enough to chunk into several pieces at a small chunk size.
    settings.processing.chunk_size_tokens = 40
    settings.processing.chunk_overlap_tokens = 5
    (folder / "long.txt").write_text(LEASE * 12, encoding="utf-8")

    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    embedder = BagOfWordsEmbedder()
    IngestService(
        settings=settings,
        registry=build_extractor_registry(settings, FakeOcr()),
        documents=documents,
        jobs=SqliteJobRepository(container.database),
        count_tokens=estimate_tokens,
        vectors=SemanticSearch(container.database, embedder),
        embed_batch=4,
    ).ingest(folder)

    chunks = len(documents.get_chunks(documents.list_documents(limit=1)[0].id))
    assert chunks > 4, "the fixture did not split into enough chunks to batch"
    assert all(len(call) <= 4 for call in embedder.inputs)
    assert len(embedder.inputs) < chunks, "the chunks were embedded one at a time"


def test_the_llama_embedder_serialises_concurrent_calls(tmp_path: Path) -> None:
    """A llama.cpp context is not thread-safe, and the job runner embeds from a pool
    of workers. Four of them sharing one model made whole documents fail their index
    stage with "llama_decode returned -1" -- silently, since the runner records a
    failure and moves on. The model is stubbed here so the lock can be tested without
    loading 600MB of weights.
    """
    inside = 0
    overlaps = 0
    guard = threading.Lock()

    class _Model:
        def embed(self, texts: list[str], truncate: bool = True) -> list[list[float]]:
            nonlocal inside, overlaps
            with guard:
                inside += 1
                if inside > 1:
                    overlaps += 1
            # Long enough that another thread would land inside this window if the
            # adapter were not serialising.
            time.sleep(0.02)
            with guard:
                inside -= 1
            return [[0.0] * 4 for _ in texts]

    embedder = LlamaCppEmbedder(tmp_path / "unused.gguf", Settings().embeddings)
    embedder._load = _Model  # type: ignore[method-assign]

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda index: embedder.embed([f"text {index}"]), range(8)))

    assert overlaps == 0, "two threads were inside the model at once"


# --- storage behaviour ------------------------------------------------------


def test_re_embedding_replaces_rather_than_duplicates(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder], settings: Settings
) -> None:
    """chunks.seq is a rowid and SQLite reuses the numbers of deleted rows, so a stale
    vector left behind could attach itself to an unrelated chunk."""
    semantic, documents, embedder = indexed
    database = build_container(settings).database
    before = database.connection.execute("SELECT COUNT(*) FROM chunk_vectors").fetchone()[0]

    document = documents.list_documents(limit=100)[0]
    chunks = documents.get_chunks(document.id)
    semantic.add(chunks, embedder.embed([c.text for c in chunks]))

    after = database.connection.execute("SELECT COUNT(*) FROM chunk_vectors").fetchone()[0]
    assert after == before


def test_a_vector_whose_chunk_is_gone_cannot_surface(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder], settings: Settings
) -> None:
    """vec0 tables take no foreign keys, so deleting a document leaves its vectors
    behind. The search joins back to chunks, which is what keeps them invisible."""
    semantic, documents, _ = indexed
    database = build_container(settings).database
    document = documents.list_documents(limit=100)[0]

    with database.connection:
        database.connection.execute("DELETE FROM chunks WHERE document_id = ?", (document.id,))

    hits = semantic.search_text("lease agreement tenant invoice recipe", top_k=20)

    assert all(hit.document_id != document.id for hit in hits)


def test_removing_a_document_drops_its_vectors(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder], settings: Settings
) -> None:
    semantic, documents, _ = indexed
    database = build_container(settings).database
    document = documents.list_documents(limit=100)[0]

    semantic.remove_document(document.id)

    remaining = database.connection.execute(
        "SELECT COUNT(*) FROM chunk_vectors WHERE chunk_seq IN "
        "(SELECT seq FROM chunks WHERE document_id = ?)",
        (document.id,),
    ).fetchone()[0]
    assert remaining == 0


def test_adding_nothing_is_allowed(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder],
) -> None:
    semantic, _, _ = indexed

    semantic.add([], [])  # must not raise


def test_a_vector_of_the_wrong_width_is_refused(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder],
) -> None:
    """A vec0 table's width is fixed when it is created, so this is a configuration
    problem and the message has to name both numbers."""
    semantic, _, _ = indexed

    with pytest.raises(ConfigurationError, match="3 dimensions"):
        semantic.search([0.1, 0.2, 0.3])


def test_mismatched_chunk_and_vector_counts_are_refused(
    indexed: tuple[SemanticSearch, DocumentRepository, BagOfWordsEmbedder],
) -> None:
    semantic, documents, _ = indexed
    chunks = documents.get_chunks(documents.list_documents(limit=1)[0].id)

    with pytest.raises(ValueError, match="vectors"):
        semantic.add(chunks, [])


def test_serialize_packs_little_endian_float32() -> None:
    """What sqlite-vec reads: four bytes per value, little-endian, no header. Pinned
    against the literal bytes rather than struct, which would just restate the code."""
    assert serialize([1.0, 0.0]) == b"\x00\x00\x80\x3f\x00\x00\x00\x00"
    assert len(serialize([0.5] * 1024)) == 4096


# --- availability -----------------------------------------------------------


def test_the_container_reports_semantic_search_as_unavailable_without_weights(
    settings: Settings, tmp_path: Path
) -> None:
    """A missing 600MB download is a normal first-run state, not a crash."""
    settings.embeddings.model_path = tmp_path / "not-downloaded.gguf"

    assert build_container(settings).semantic_search is None


def test_the_vector_table_exists_once_the_migration_has_run(settings: Settings) -> None:
    database = build_container(settings).database

    assert database.has_vectors is True
