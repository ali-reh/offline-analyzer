"""The house style put on a document from the chat (Ali, 2026-11-05: "this restyle can be
applied to an artifact ... after pressing restyle: from artifacts or choose file from
device")."""

from __future__ import annotations

from pathlib import Path

from docx import Document as DocxDocument

from offline_analyzer.services.file_delivery import FileDelivery, kept_style
from tests.e2e.conftest import MakeApp
from tests.e2e.test_files_every_kind import READY, _greeting, _Writer


def _app(make_app: MakeApp, kept: Path, styled: list[Path]):  # type: ignore[no-untyped-def]
    from offline_analyzer.services.document_maker import DocumentMaker

    writer = _Writer(_greeting("Hello, Ali!"), _greeting("Hello, Ali!"))
    return make_app(
        chat_files=kept,
        extra=lambda s: {
            "delivery": FileDelivery(
                s.documents,
                s.projects,
                None,
                maker=DocumentMaker(writer, polish=False),  # type: ignore[arg-type]
                house_styler=styled.append,
            )
        },
    )


def test_the_open_document_is_put_in_the_house_style(make_app: MakeApp, tmp_path: Path) -> None:
    """ "convert it into my house styles" said "Done: House style." -- the menu command."""
    kept, styled = tmp_path / "chat", []
    app = _app(make_app, kept, styled)
    app.ask("create me a plain word document greeting ali")
    app.wait_card(READY, timeout=20000)

    app.ask("convert it into my house styles")

    assert app.card_text().startswith("Hello, Ali! in your house style")
    app.wait_card(READY, timeout=20000)
    same = kept / "Hello, Ali!.docx"  # restyled in place (Task 28)
    assert styled == [same] and kept_style(same) == "house"
    assert app.window.chat_screen.file_panel.path == same


def test_with_nothing_open_one_is_picked_from_artifacts(make_app: MakeApp, tmp_path: Path) -> None:
    kept, styled = tmp_path / "chat", []
    app = _app(make_app, kept, styled)
    app.ask("create me a plain word document greeting ali")
    app.wait_card(READY, timeout=20000)
    app.window.chat_screen.new_chat()  # nothing open now

    app.ask("restyle a document")
    assert app.answer_text().startswith("Which document should I put in your house style?")
    app.press("From Artifacts")
    app.press("Hello, Ali!")

    app.wait_card(READY, timeout=20000)
    assert styled == [kept / "Hello, Ali!.docx"]


def test_or_a_word_file_from_this_computer(make_app: MakeApp, tmp_path: Path) -> None:
    kept, styled = tmp_path / "chat", []
    app = _app(make_app, kept, styled)
    source = tmp_path / "Offer.docx"
    word = DocxDocument()
    word.add_paragraph("We are glad to offer you the role.")
    word.save(str(source))
    app.files = [source]

    app.ask("apply my house style to a file")
    app.press("Choose a file from this computer")

    app.wait_card(READY, timeout=20000)
    assert styled == [kept / "Offer (house style).docx"]  # their file: a styled copy


def test_a_change_sent_while_a_version_is_made_goes_to_the_new_one(
    make_app: MakeApp, tmp_path: Path
) -> None:
    """A change typed while v4 was still being made went to v3 (Ali, 2026-11-05)."""
    kept, styled = tmp_path / "chat", []
    app = _app(make_app, kept, styled)
    app.ask("create me a plain word document greeting ali")
    app.wait_card(READY, timeout=20000)
    chat = app.window.chat_screen
    chat.chat_actions.file_jobs = 1  # as while a new version is still being made

    chat.field.setText("make the headers black")
    chat.ask()

    assert chat._held == ["make the headers black"] and not chat.field.text()
    chat.chat_actions.file_jobs = 0
    chat.chat_actions.files_ready.emit()  # the new version is there
    from offline_analyzer.services.file_delivery import kept_look

    same = kept / "Hello, Ali!.docx"
    app.wait_for(lambda: kept_look(same).get("heading_color") == "#000000", timeout=20000)
    assert chat._held == [] and kept_style(same) == "plain"
