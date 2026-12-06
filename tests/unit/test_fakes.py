from __future__ import annotations

from offline_analyzer.core.ports import Embedder, LanguageModel, OcrEngine
from tests.fakes import FakeEmbedder, FakeLanguageModel, FakeOcr

# The GraphStore line is commented out with the rest of Neo4j (OA-25 runs on SQLite,
# ADR-0002). Restore it alongside FakeGraphStore in tests/fakes.py.
#     graph: GraphStore = FakeGraphStore()
#     assert graph.find_entities("missing") == []


def test_fakes_satisfy_service_protocols() -> None:
    language_model: LanguageModel = FakeLanguageModel()
    ocr: OcrEngine = FakeOcr()
    embedder: Embedder = FakeEmbedder()

    assert language_model.complete("prompt") == "fake summary"
    assert ocr.image_to_text(b"image").text == "fake OCR text"
    assert embedder.embed(["text"]) == [[0.0, 1.0, 2.0]]
