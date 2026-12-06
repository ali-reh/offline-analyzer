"""The sidebar's Templates (Ali, 2026-11-10: "templates section i choose from one ... real
templates"; "Qwen asks, then writes it"): the library's templates and those made in the
chat, listed beside the chats; one picked is asked about first, in the box under the chat,
and the answers write the document in it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.services.file_delivery import FileDelivery
from tests.e2e.conftest import App, MakeApp

pytestmark = pytest.mark.e2e
READY = "Ready: it is shown beside the chat."


def _app(make_app: MakeApp, kept: Path) -> App:
    builder = DocumentBuilder(None, counter=EstimatedPages())
    return make_app(
        chat_files=kept,
        extra=lambda s: {"delivery": FileDelivery(s.documents, s.projects, None, builder=builder)},
    )


def _titles(app: App) -> list[str]:
    shown = app.window.chat_screen.sidebar.templates_list
    return [shown.item(i).text() for i in range(shown.count())]


def _pick(app: App, title: str) -> None:
    sidebar = app.window.chat_screen.sidebar
    sidebar.templates_button.setChecked(True)
    shown = sidebar.templates_list
    item = next(shown.item(i) for i in range(shown.count()) if shown.item(i).text() == title)
    sidebar._template_clicked(item)


def test_the_templates_are_listed_and_shut_until_asked_for(
    make_app: MakeApp, tmp_path: Path
) -> None:
    app = _app(make_app, tmp_path / "chat")
    sidebar = app.window.chat_screen.sidebar
    assert not sidebar.templates_button.isHidden() and sidebar.templates_list.isHidden()
    sidebar.templates_button.setChecked(True)
    assert not sidebar.templates_list.isHidden()
    assert "Invoice" in _titles(app) and "CV / resume (one column)" in _titles(app)


def test_a_template_picked_is_asked_about_then_written_in_it(
    make_app: MakeApp, tmp_path: Path
) -> None:
    app = _app(make_app, tmp_path / "chat")
    chat = app.window.chat_screen
    made: list[dict[str, Any]] = []

    def make(brief: str, folder: Path, *args: Any, **kwargs: Any) -> Any:
        made.append({"brief": brief, **kwargs})
        raise ValueError("stopped here: what was asked for is what is checked")

    chat.chat_actions._services.delivery.make = make  # type: ignore[union-attr]
    _pick(app, "Invoice")
    # Shown first, beside the chat -- no questions box before anything is seen (Ali).
    app.wait_for(lambda: chat.file_panel.path is not None, timeout=10000)
    assert chat.question_sheet.isHidden() and chat._current_file is None
    assert "[invoice number]" in "\n".join(
        p.text for p in __import__("docx").Document(str(chat.file_panel.path)).paragraphs
    )
    assert chat.sidebar.templates_list.isHidden()  # shut: the chat shows what follows
    asked = [m["content"] for m in chat._history if m["role"] == "user"]
    _pick(app, "Invoice")  # a second click at once: not asked again
    assert [m["content"] for m in chat._history if m["role"] == "user"] == asked
    app.ask("Client: Cedar Labs, Beirut\nItems: 3 laptops at 900 each")
    app.wait_for(lambda: bool(made), timeout=10000)
    assert made[0]["template"] == "invoice"
    assert made[0]["brief"].startswith("I picked the Invoice template")
    assert "Cedar Labs" in made[0]["brief"]


def test_a_template_made_in_the_chat_joins_the_list(make_app: MakeApp, tmp_path: Path) -> None:
    app = _app(make_app, tmp_path / "chat")
    app.ask("create a cv template")
    app.wait_card(READY, timeout=20000)
    assert "CV template" in _titles(app)
    made = app.window.chat_screen.file_panel.path
    _pick(app, "CV template")
    chat = app.window.chat_screen
    app.wait_for(lambda: chat.file_panel.path not in (None, made), timeout=10000)
    assert chat.chat_actions._template_pick is not None
    assert chat.chat_actions._template_pick[0] == made
