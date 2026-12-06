"""Saved preferences put to use in a running container, with nothing built again."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from pathlib import Path

from offline_analyzer.bootstrap import apply_preferences, build_container
from offline_analyzer.config.preferences import Preferences
from offline_analyzer.config.settings import EmbeddingsSection, Settings
from offline_analyzer.core.models import Document, DocumentStatus, FileType
from offline_analyzer.llm.llama_cpp import _reload_with


class _Model:
    """Stands in for a loaded model: says what it was told."""

    def __init__(self) -> None:
        self.layers: list[int] = []

    def use_gpu_layers(self, layers: int) -> None:
        self.layers.append(layers)


def _document(document_id: str) -> Document:
    return Document(
        id=document_id,
        path=Path(f"{document_id}.txt"),
        sha256=document_id,
        file_type=FileType.TEXT,
        size_bytes=1,
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
        title=document_id,
        status=DocumentStatus.SUMMARIZED,
    )


def test_languages_and_gpu_are_changed_in_the_sections_the_services_hold(
    settings: Settings,
) -> None:
    container = build_container(settings)
    summary, ocr = container.settings.summary, container.settings.ocr
    model = _Model()
    container.models[:] = [model]
    wanted = dataclasses.replace(
        Preferences.from_settings(container.settings),
        summary_languages={"Arabic": "English", "other": "same"},
        ocr_languages=["Arabic"],
        use_gpu=False,
    )

    assert apply_preferences(container, wanted) is False  # the library stayed put

    # The same objects, changed: whatever was given them sees the new values.
    assert container.settings.summary is summary
    assert summary.output_languages == {"Arabic": "English", "other": "same"}
    assert ocr.languages == ["Arabic"]
    assert model.layers == [0]
    assert container.settings.llm.n_gpu_layers == 0
    assert container.settings.embeddings.n_gpu_layers == 0
    assert Preferences.from_settings(container.settings) == wanted


def test_a_new_data_folder_is_another_library_on_the_same_repositories(
    settings: Settings, tmp_path: Path
) -> None:
    container = build_container(settings)
    container.documents.upsert(_document("old-library"))
    other = tmp_path / "elsewhere"
    wanted = dataclasses.replace(
        Preferences.from_settings(container.settings), data_folder=str(other)
    )

    assert apply_preferences(container, wanted) is True

    assert container.settings.paths.data == other
    assert container.database.file == other / "db" / container.database.file.name
    assert container.documents.list_all() == []  # a new, empty library
    assert container.organize.base == container.settings.paths.organized
    assert container.export.out_dir == container.settings.paths.output
    container.documents.upsert(_document("new-library"))

    back = dataclasses.replace(wanted, data_folder=str(tmp_path / "data"))
    assert apply_preferences(container, back) is True
    assert [d.id for d in container.documents.list_all()] == ["old-library"]


def test_the_library_stays_when_told_to_wait(settings: Settings, tmp_path: Path) -> None:
    container = build_container(settings)
    before = container.settings.paths.data
    wanted = dataclasses.replace(
        Preferences.from_settings(container.settings), data_folder=str(tmp_path / "x")
    )
    assert apply_preferences(container, wanted, move_library=False) is False
    assert container.settings.paths.data == before


def test_a_model_lets_its_weights_go_only_when_the_offload_changes() -> None:
    class Loaded:
        closed = False

        def close(self) -> None:
            self.closed = True

    cfg = EmbeddingsSection(n_gpu_layers=-1)
    weights = Loaded()
    assert _reload_with(weights, cfg, -1) is weights  # the same: kept
    assert _reload_with(weights, cfg, 0) is None  # reloaded on the next call
    assert weights.closed and cfg.n_gpu_layers == 0
