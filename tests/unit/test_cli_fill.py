"""`templates fill` and `templates projects` (TF14): the whole template filler in the
terminal, with a stand-in model, on TF2's cover letter."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.interfaces.cli.main import app
from offline_analyzer.templates.docx_fields import DocxFieldReader

runner = CliRunner()
TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
KEYS = [f.key for f in DocxFieldReader().read(TEMPLATES / "cover_letter.docx")]


class _Model:
    """Extraction: reports "<key> value" for every field, wherever the prompt's source is
    (code then keeps only what the source really holds). Chat: changes nothing, and
    answers with one line."""

    name = "fake"

    def chat(
        self, messages: Any, *, json_schema: Any = None, on_token: Any = None, **_: Any
    ) -> str:
        prompt = messages[-1]["content"]
        if json_schema and "updates" in json_schema["properties"]:
            return json.dumps({"updates": [], "approve": [], "style": ""})
        if json_schema:
            source = re.search(r'<source id="([^"]+)"', prompt).group(1)  # type: ignore[union-attr]

            def seen(key: str) -> dict[str, Any]:
                quoted = f"{key} value"
                return {"value": quoted, "source": source, "page": 1, "quote": quoted}

            return json.dumps(
                {key: {"occurrences": [seen(key)]} for key in json_schema["required"]}
            )
        reply = "What else should I know?"
        if on_token:
            on_token(reply)
        return reply

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


@pytest.fixture(autouse=True)
def _wired(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setattr("offline_analyzer.bootstrap.get_settings", lambda: settings)
    monkeypatch.setattr("offline_analyzer.bootstrap._language_model", lambda _settings: _Model())
    build_container(settings).templates.add(TEMPLATES / "cover_letter.docx", name="Letter")


def _notes(tmp_path: Path, leave_out: tuple[str, ...] = ()) -> Path:
    notes = tmp_path / "notes.txt"
    notes.write_text("\n".join(f"{k} value" for k in KEYS if k not in leave_out), encoding="utf-8")
    return notes


def _fill(*args: str, typed: str) -> str:
    result = runner.invoke(app, ["templates", "fill", *args], input=typed, env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    return result.output


def test_from_template_to_exported_docx_in_the_terminal(tmp_path: Path) -> None:
    out = tmp_path / "out"

    shown = _fill(
        "Letter", "--source", str(_notes(tmp_path)), "--out", str(out), typed="/fields\n/approve\n"
    )

    assert "Read notes.txt" in shown and f"Found {len(KEYS)} values" in shown
    assert "recipient_name value" in shown  # the fields table
    assert "Assistant: What else should I know?" in shown  # the opening turn
    assert "Approved Letter" in shown and "Generated Draft 1" in shown
    exported = out / "Letter - Draft 1.docx"
    assert exported.exists() and f"Saved {exported}" in shown.replace("\n", "")


def test_approval_is_refused_until_the_missing_value_is_set(tmp_path: Path) -> None:
    out = tmp_path / "out"
    typed = "/approve\n/set letter_date=3 November 2026\n/approve\n"

    shown = _fill(
        "Letter",
        "--source",
        str(_notes(tmp_path, ("letter_date",))),
        "--out",
        str(out),
        typed=typed,
    )

    assert "Still needed: letter_date" in shown
    assert "cannot be approved yet: letter_date" in shown
    assert "Set letter_date." in shown and (out / "Letter - Draft 1.docx").exists()


def test_plain_text_goes_to_the_chat_and_quitting_keeps_the_project(tmp_path: Path) -> None:
    shown = _fill(
        "Letter", "--source", str(_notes(tmp_path)), typed="Please keep it short\n/quit\n"
    )

    assert shown.count("What else should I know?") == 2  # the opening, then the answer
    assert "The project is kept" in shown
    listed = runner.invoke(app, ["templates", "projects"], env={"COLUMNS": "200"}).output
    assert "Letter" in listed and "ready" in listed  # every field found, not yet approved


def test_a_template_with_projects_offers_to_continue_one(tmp_path: Path) -> None:
    _fill("Letter", "--name", "First", "--source", str(_notes(tmp_path)), typed="/quit\n")

    shown = _fill("Letter", typed="1\n/quit\n")

    assert "already has projects" in shown and "1. First" in shown
    assert "Started" not in shown  # it went back to First


def test_a_project_is_reopened_by_name(tmp_path: Path) -> None:
    _fill("Letter", "--name", "Mine", "--source", str(_notes(tmp_path)), typed="/quit\n")

    shown = _fill("--project", "Mine", typed="/quit\n")

    assert "Reopened Mine" in shown


def test_mistakes_in_the_conversation_are_said_and_it_carries_on(tmp_path: Path) -> None:
    typed = "/set nothing=1\n/set recipient_name\n/style loud\n/frobnicate\n/quit\n"

    shown = _fill("Letter", "--source", str(_notes(tmp_path)), typed=typed)

    assert "nothing is not a field" in shown and "Write it as /set key=value" in shown
    assert (
        "A style is one of formal, neutral, concise" in shown and "No command /frobnicate" in shown
    )


def test_with_no_model_the_chat_is_off_but_values_can_be_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("offline_analyzer.bootstrap._language_model", lambda _settings: None)

    shown = _fill(
        "Letter", "--source", str(_notes(tmp_path)), typed="hello\n/set position=Developer\n/quit\n"
    )

    assert "the chat is off" in shown.lower() and "Set position." in shown


def test_nothing_to_fill_is_one_line_and_exit_1() -> None:
    result = runner.invoke(app, ["templates", "fill", "Nope"])

    assert result.exit_code == 1 and "No template called" in result.output


def test_check_lists_what_to_settle_before_approving(tmp_path: Path) -> None:
    shown = _fill(
        "Letter",
        "--source",
        str(_notes(tmp_path, ("letter_date",))),
        "--out",
        str(tmp_path / "out"),
        typed="/check\n/set letter_date=3 November 2026\n/check\n/quit\n",
    )

    assert "blocking" in shown and "is required and has no value" in shown
    assert "was typed in and not confirmed" in shown
