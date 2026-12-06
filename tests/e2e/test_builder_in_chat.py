"""The document builder in the chat (Task 28): a template made by asking, changed in
place as often as asked, undone, explained, and filled into a new document -- one
Artifacts entry per document throughout."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.services.file_delivery import FileDelivery
from tests.builder_support import LINA_VALUES, ScriptedModel
from tests.e2e.conftest import App, MakeApp

pytestmark = pytest.mark.e2e
READY = "Ready: it is shown beside the chat."


def _app(make_app: MakeApp, kept: Path, model: ScriptedModel | None = None) -> App:
    builder = DocumentBuilder(model, counter=EstimatedPages())  # type: ignore[arg-type]
    return make_app(
        chat_files=kept,
        extra=lambda s: {"delivery": FileDelivery(s.documents, s.projects, None, builder=builder)},
    )


def _files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.is_file())


def _template(app: App) -> Path:
    app.ask("create a cv template")
    app.wait_card(READY, timeout=20000)  # made at once, plain: never asked first
    path = app.window.chat_screen.file_panel.path
    assert path is not None and path.name == "CV template.docx"
    return path


def test_a_template_is_made_by_asking(make_app: MakeApp, tmp_path: Path) -> None:
    kept = tmp_path / "chat"
    app = _app(make_app, kept)
    path = _template(app)
    assert "{{full_name}}" in "\n".join(p.text for p in Document(str(path)).paragraphs)
    chat = app.window.chat_screen
    chat.show_page("artifacts")
    assert [item.path for item in chat.artifacts_page.shown()] == [path]


def test_changes_are_made_in_place_and_artifacts_keeps_one_entry(
    make_app: MakeApp, tmp_path: Path
) -> None:
    kept = tmp_path / "chat"
    app = _app(make_app, kept)
    path = _template(app)
    chat = app.window.chat_screen
    for request in (
        "make the font Georgia",
        "tighter spacing",
        "move skills above experience",
        "make it one page",
    ):
        app.ask(request)
        app.wait_for(
            lambda: "Ready" in app.card_text() or "Nothing" in app.card_text(), timeout=20000
        )
        assert chat.file_panel.path == path
    assert _files(kept) == [path.name]
    assert Document(str(path)).styles["Normal"].font.name == "Georgia"
    chat.show_page("artifacts")
    assert [item.path for item in chat.artifacts_page.shown()] == [path]


def test_undo_and_what_changed_are_answered_from_the_log(make_app: MakeApp, tmp_path: Path) -> None:
    kept = tmp_path / "chat"
    app = _app(make_app, kept)
    path = _template(app)
    # The new CV (2026-11-10) is in Georgia already: another font, and undo brings its own back.
    own = Document(str(path)).styles["Normal"].font.name
    app.ask("make the font Verdana")
    app.wait_card(READY, timeout=20000)

    app.ask("what did you change?")
    app.wait_for(lambda: "Verdana" in app.answer_text(), timeout=20000)

    app.ask("undo")
    app.wait_card(READY, timeout=20000)
    assert Document(str(path)).styles["Normal"].font.name == own != "Verdana"
    assert _files(kept) == [path.name]


def test_filling_the_template_makes_a_new_document(make_app: MakeApp, tmp_path: Path) -> None:
    kept = tmp_path / "chat"
    app = _app(make_app, kept, ScriptedModel([LINA_VALUES]))
    template = _template(app)

    app.ask(
        "fill it with my details: Lina Haddad, data analyst in Beirut, Lebanon, "
        "lina.haddad@example.com, +961 70 123 456; Data Analyst at Cedar Retail 2021 - Present"
    )
    app.wait_card(READY, timeout=20000)
    document = app.window.chat_screen.file_panel.path
    assert document is not None and document != template and template.is_file()
    assert "Lina Haddad" in "\n".join(p.text for p in Document(str(document)).paragraphs)
