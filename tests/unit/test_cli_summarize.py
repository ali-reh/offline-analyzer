from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from offline_analyzer.config.settings import Settings
from offline_analyzer.interfaces.cli.main import app
from tests.fakes import FakeLanguageModel

runner = CliRunner()


def test_summarize_reports_empty_text_without_calling_model(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "empty.txt"
    source.write_text("\n  ", encoding="utf-8")

    def fail_if_built(_settings: Settings) -> FakeLanguageModel:
        raise AssertionError("empty documents must not build the model")

    monkeypatch.setattr("offline_analyzer.llm.factory.build_language_model", fail_if_built)

    result = runner.invoke(app, ["summarize", str(source)])

    assert result.exit_code == 1
    assert "No text found. This file may be a scan that needs OCR." in result.output


def test_summarize_rejects_prompt_that_cannot_fit(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "long.txt"
    source.write_text("x" * 200, encoding="utf-8")
    model = FakeLanguageModel()
    settings = Settings(
        llm={"n_ctx": 100, "max_tokens": 10},
        # Scaled to the tiny window too: a chat turn has to fit it as well,
        # and Settings refuses to load otherwise.
        chat={"context_tokens": 50, "max_tokens": 20, "overhead_tokens": 20},
    )

    monkeypatch.setattr("offline_analyzer.interfaces.cli.main.get_settings", lambda: settings)
    monkeypatch.setattr(
        "offline_analyzer.llm.factory.build_language_model", lambda _settings: model
    )

    result = runner.invoke(app, ["summarize", str(source)])

    assert result.exit_code == 1
    assert "too long" in result.output
    assert model.prompts == []


def test_summarize_calls_model_for_normal_file(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "normal.txt"
    source.write_text("A short document.", encoding="utf-8")
    model = FakeLanguageModel()
    settings = Settings(
        llm={"n_ctx": 100, "max_tokens": 10},
        # Scaled to the tiny window too: a chat turn has to fit it as well,
        # and Settings refuses to load otherwise.
        chat={"context_tokens": 50, "max_tokens": 20, "overhead_tokens": 20},
    )

    monkeypatch.setattr("offline_analyzer.interfaces.cli.main.get_settings", lambda: settings)
    monkeypatch.setattr(
        "offline_analyzer.llm.factory.build_language_model", lambda _settings: model
    )

    result = runner.invoke(app, ["summarize", str(source)])

    assert result.exit_code == 0
    assert result.output.strip().endswith("fake summary")
    assert len(model.prompts) == 1
    assert "A short document." in model.prompts[0]
