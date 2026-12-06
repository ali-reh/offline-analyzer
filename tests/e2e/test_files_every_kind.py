"""The chat hands over files of every kind and changes, renames and removes documents,
asking when it is not clear (Ali, 2026-11-05: "make the model send files directly, all
kinds of files. if i need an md file it sends me. it should recognize what i want
create, delete, modify, add etc. if something is not clear let it ask")."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt

from offline_analyzer.services.document_editor import DocumentEditor
from offline_analyzer.services.file_delivery import FileDelivery
from offline_analyzer.services.house_style import look_changes
from tests.e2e.conftest import MakeApp
from tests.fakes import FakeChatModel

ENGAGEMENT = "demo-engagement"
#: What a card says once its file is made and shown beside the chat.
READY = "Ready: it is shown beside the chat."


def test_a_document_is_sent_as_markdown_at_once(make_app: MakeApp, tmp_path: Path) -> None:
    """Made at once and shown beside the chat, its words read; Download keeps a copy
    (Ali, 2026-11-05: "show it on the right with a top button for download")."""
    downloads, kept = tmp_path / "Downloads", tmp_path / "chat"
    app = make_app(downloads=downloads, chat_files=kept)

    app.ask("send me the engagement letter as an md file")
    app.wait_card(READY)

    sent = kept / "Engagement letter.md"
    assert sent.read_text(encoding="utf-8").startswith("# Engagement letter")
    panel = app.window.chat_screen.file_panel
    app.wait_for(lambda: panel.body.currentWidget() is panel.text)
    assert "Engagement letter" in panel.text.toPlainText()
    panel.download_button.click()
    assert (downloads / "Engagement letter.md").is_file()
    assert app.window.chat_screen._history[-1]["content"] == (
        "Here is Engagement letter.pdf as a Markdown file."
    )


def test_a_document_is_removed_from_the_library_after_a_yes(
    make_app: MakeApp, tmp_path: Path
) -> None:
    app = make_app(downloads=tmp_path / "Downloads")
    documents = app.services.documents
    path = documents.get(ENGAGEMENT).path  # type: ignore[union-attr]

    app.ask("delete the engagement letter")
    assert app.card_text().startswith("Remove Engagement letter.pdf from the library?")
    assert documents.get(ENGAGEMENT) is not None  # nothing until the yes
    app.press("Remove from library")
    app.wait_card("Removed Engagement letter.pdf from the library.")

    assert documents.get(ENGAGEMENT) is None
    assert Path(path).is_file()  # the file stays


def test_cancel_keeps_the_document(make_app: MakeApp, tmp_path: Path) -> None:
    app = make_app(downloads=tmp_path / "Downloads")

    app.ask("remove the engagement letter from my library")
    app.press("Cancel")

    assert "Nothing changed" in app.card_text()
    assert app.services.documents.get(ENGAGEMENT) is not None


def test_a_document_is_renamed_and_undone(make_app: MakeApp, tmp_path: Path) -> None:
    app = make_app(downloads=tmp_path / "Downloads")
    documents = app.services.documents

    app.ask("rename the engagement letter to Client engagement 2026")
    assert documents.get(ENGAGEMENT).title == "Client engagement 2026"  # type: ignore[union-attr]
    assert "It is called Client engagement 2026 now." in app.card_text()
    app.press("Undo")

    assert documents.get(ENGAGEMENT).title == "Engagement letter.pdf"  # type: ignore[union-attr]


def test_a_change_makes_a_changed_copy_and_says_what_changed(
    make_app: MakeApp, tmp_path: Path
) -> None:
    downloads = tmp_path / "chat"
    reply = {
        "edits": [{"action": "replace", "paragraph": 1, "text": "Dear Ali,", "heading": False}],
        "question": "",
    }
    editor = DocumentEditor(FakeChatModel(structured_reply=json.dumps(reply)))
    app = make_app(
        chat_files=downloads,
        extra=lambda s: {"delivery": FileDelivery(s.documents, s.projects, None, editor=editor)},
    )

    app.ask("change the client name to Ali in the engagement letter")
    said = app.wait_card(READY)

    assert "Changed:" in said and "Dear Ali," in said
    assert (downloads / "Engagement letter (changed).docx").is_file()


def test_a_change_with_nothing_said_is_asked_about(make_app: MakeApp, tmp_path: Path) -> None:
    editor = DocumentEditor(FakeChatModel())
    app = make_app(
        downloads=tmp_path / "Downloads",
        extra=lambda s: {"delivery": FileDelivery(s.documents, s.projects, None, editor=editor)},
    )

    app.ask("edit the engagement letter")

    assert app.answer_text() == "What should I change in Engagement letter.pdf?"


def test_an_unclear_request_asks_and_a_choice_does_it(make_app: MakeApp, tmp_path: Path) -> None:
    downloads = tmp_path / "chat"
    app = make_app(chat_files=downloads)

    app.ask("do something with the engagement letter")
    assert app.answer_text() == "What should I do with Engagement letter.pdf?"
    app.press("Send it to me")
    app.wait_for(lambda: not app.window.chat_screen.answering)
    app.wait_card(READY)

    assert (downloads / "Engagement letter.pdf").is_file()


def test_an_answer_asked_for_as_a_file_is_saved_as_one(make_app: MakeApp, tmp_path: Path) -> None:
    downloads = tmp_path / "chat"
    app = make_app(chat_files=downloads)

    app.ask("summarize the engagement letter and send it as a markdown file")
    app.wait_card(READY)

    made = list(downloads.glob("*.md"))
    assert len(made) == 1 and made[0].read_text(encoding="utf-8").strip()
    assert app.window.chat_screen.file_panel.isVisible()


def test_the_selected_documents_are_sent(make_app: MakeApp, tmp_path: Path) -> None:
    downloads = tmp_path / "chat"
    app = make_app(chat_files=downloads)
    app.window.selection.set_many(
        [(ENGAGEMENT, "Engagement letter.pdf"), ("demo-insurance", "Insurance")], True
    )

    app.ask("send me the selected documents as text files")
    app.wait_card("Made 2 files")

    assert sorted(p.suffix for p in downloads.iterdir()) == [".txt", ".txt"]


def test_a_category_is_changed_and_undone(make_app: MakeApp, tmp_path: Path) -> None:
    """Ali (2026-11-05, task 1): "change the category"."""
    app = make_app(downloads=tmp_path / "Downloads")
    documents = app.services.documents
    before = documents.get(ENGAGEMENT).category  # type: ignore[union-attr]

    app.ask("change the category of the engagement letter to Invoice")

    assert documents.get(ENGAGEMENT).category == "Invoice"  # type: ignore[union-attr]
    assert app.card_text().startswith("Engagement letter.pdf is under Invoice now")
    app.press("Undo")
    assert documents.get(ENGAGEMENT).category == before  # type: ignore[union-attr]


def test_this_document_is_the_one_the_chat_is_about(make_app: MakeApp, tmp_path: Path) -> None:
    """ "Only <document>" in the chat's scope: "this document" is that one."""
    kept = tmp_path / "chat"
    app = make_app(chat_files=kept)
    app.window.chat_screen.ask_about(ENGAGEMENT, "Engagement letter.pdf")

    app.ask("send this document to me as a text file")
    app.wait_card(READY)
    assert (kept / "Engagement letter.txt").is_file()


def test_an_app_command_is_run_by_its_name(make_app: MakeApp, tmp_path: Path) -> None:
    """Ali (2026-11-05, task 1): "full access onto actions" -- any command of the menus
    and Ctrl+K, by its name."""
    app = make_app(downloads=tmp_path / "Downloads")
    assert not app.window.popover.isVisible()

    app.ask("show tasks running")

    assert app.answer_text() == "Done: Show tasks running."
    assert app.window.popover.isVisible()


class _Namer:
    """Names nothing for a greeting, then the chat by its subject."""

    def __init__(self, *names: str | None) -> None:
        self.names, self.asked = list(names), []

    def name(self, question: str, answer: str) -> str | None:
        self.asked.append(question)
        return self.names.pop(0) if self.names else None


def test_a_greeting_is_named_later_from_the_chats_subject(
    make_app: MakeApp, tmp_path: Path
) -> None:
    """Ali (2026-11-05): "hello" was named after a lease."""
    namer = _Namer(None, "Indemnity clause")
    app = make_app(namer=namer)
    chat = app.window.chat_screen

    app.ask("hello")
    app.wait_for(lambda: namer.asked == ["hello"])
    assert chat.chat_title.text() == "hello"  # no name yet: no subject yet
    app.ask("What does the indemnity clause say?")
    app.wait_for(lambda: chat.chat_title.text() == "Indemnity clause")

    assert namer.asked == ["hello", "What does the indemnity clause say?"]


def test_an_answers_file_is_named_by_the_ai_without_a_title(
    make_app: MakeApp, tmp_path: Path
) -> None:
    """Ali (2026-11-05): "i dont want it to put my request as the title ... it should
    name the file as an ai generated logical name"."""
    from docx import Document as DocxDocument

    kept = tmp_path / "chat"
    namer = _Namer("Indemnity clause summary", "Indemnity clause summary")
    app = make_app(chat_files=kept, namer=namer)

    app.ask("summarize the indemnity clause in a word file")
    app.wait_card(READY)

    [made] = kept.glob("*.docx")
    assert made.name == "Indemnity clause summary.docx"
    words = [p.text for p in DocxDocument(str(made)).paragraphs if p.text.strip()]
    assert words and "in a word file" not in words[0]  # the request is not its title


def test_a_files_card_is_kept_with_the_chat_and_shows_it_again(
    make_app: MakeApp, tmp_path: Path
) -> None:
    """Ali (2026-11-05): "when restarting i dont want this rectangle to be gone keep it.
    and when its pressed it goes to the right"."""
    from offline_analyzer.interfaces.gui.screens.file_panel import FileChip

    kept = tmp_path / "chat"
    app = make_app(chat_files=kept)
    chat = app.window.chat_screen
    app.ask("send me the engagement letter as an md file")
    app.wait_card(READY)
    session = chat._session_id

    chat.new_chat()  # as after a restart: the chat read back from the database
    assert not chat.file_panel.isVisible()
    chat.open_chat(session)  # type: ignore[arg-type]

    def shown() -> list[FileChip]:
        return [c for c in chat.findChildren(FileChip) if c.isVisible()]

    app.wait_for(lambda: bool(shown()))
    chips = shown()

    assert [c.path.name for c in chips] == ["Engagement letter.md"]
    qtbot = app.qtbot
    qtbot.mouseClick(chips[0], Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]
    assert chat.file_panel.isVisible() and chat.file_panel.path == kept / "Engagement letter.md"


class _Writer:
    """The model, stood in for: the document it writes, then each version asked for."""

    name = "writer"

    def __init__(self, *specs: dict[str, object]) -> None:
        self.specs, self.prompts = list(specs), []

    def chat(self, messages, **options):  # type: ignore[no-untyped-def]
        self.prompts.append(messages[-1]["content"])
        return json.dumps(self.specs.pop(0) if self.specs else {})

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


def _greeting(title: str, theme: str = "ocean") -> dict[str, object]:
    return {
        "title": title,
        "kind": "letter",
        "theme": theme,
        "organization": "",
        "author": "",
        "date": "",
        "recipient": "Ali",
        "blocks": [{"type": "paragraph", "text": "Warm greetings and best wishes to you, Ali."}],
    }


def test_a_document_is_made_in_the_chat_and_changed_by_asking(
    make_app: MakeApp, tmp_path: Path
) -> None:
    """Ali (2026-11-05): "everything is in the chatbot. i can modify with the model as
    much as i want while talking ... everything is saved in the artifacts" -- no
    template asked about ("Shall I start a CV?")."""
    from docx import Document as DocxDocument

    from offline_analyzer.services.document_maker import DocumentMaker

    kept = tmp_path / "chat"
    writer = _Writer(_greeting("Hello, Ali!"), _greeting("Hello, Ali!", theme="royal"))
    app = make_app(
        chat_files=kept,
        extra=lambda s: {
            "delivery": FileDelivery(
                s.documents,
                s.projects,
                None,
                maker=DocumentMaker(writer, polish=False),  # type: ignore[arg-type]
            )
        },
    )
    chat = app.window.chat_screen

    app.ask("create me a word document greeting ali")
    assert "CV" not in app.answer_text()
    # Made at once, never asked styled or plain first (Ali, 2026-11-06).
    app.wait_card(READY, timeout=20000)
    first = kept / "Hello, Ali!.docx"
    assert first.is_file() and chat.file_panel.isVisible() and chat.file_panel.path == first

    app.ask("make the title blue")
    app.wait_card(READY, timeout=20000)
    second = kept / "Hello, Ali!.docx"  # changed in place: one document, one file (Task 28)
    assert second == first and chat.file_panel.path == second
    # A colour asked for is put on in code, not by the model (Ali, 2026-11-05: "make
    # the headers black" through the model changed nothing).
    assert all("make the title blue" not in prompt for prompt in writer.prompts)
    blue = look_changes("make the title blue")["heading_color"].lstrip("#")
    assert str(DocxDocument(str(second)).styles["Title"].font.color.rgb) == blue
    assert sorted(p.name for p in kept.iterdir() if p.is_file()) == ["Hello, Ali!.docx"]
    assert any("Warm greetings" in p.text for p in DocxDocument(str(second)).paragraphs)

    chat.show_page("artifacts")
    shown = [item.path for item in chat.artifacts_page.shown()]
    assert shown == [second]  # one entry for the one document


def test_plain_is_asked_for_and_kept_through_a_change(make_app: MakeApp, tmp_path: Path) -> None:
    """Ali (2026-11-05): "just ask if the model should style or keep it unstyled before
    starting". Plain, typed as the answer: Word's own look, and the next version keeps it."""
    from offline_analyzer.services.document_maker import DocumentMaker
    from offline_analyzer.services.file_delivery import kept_style

    kept = tmp_path / "chat"
    writer = _Writer(_greeting("Hello, Ali!"), _greeting("Hello, Ali!"))
    app = make_app(
        chat_files=kept,
        extra=lambda s: {
            "delivery": FileDelivery(
                s.documents,
                s.projects,
                None,
                maker=DocumentMaker(writer, polish=False),  # type: ignore[arg-type]
            )
        },
    )

    app.ask("create me a plain word document greeting ali")  # the look said with it
    assert app.card_text().startswith("Writing a Word document | Plain")
    app.wait_card(READY, timeout=20000)
    first = kept / "Hello, Ali!.docx"
    assert kept_style(first) == "plain"

    app.ask("add a line about the weekend")
    app.wait_card(READY, timeout=20000)
    assert kept_style(kept / "Hello, Ali!.docx") == "plain"  # in place
