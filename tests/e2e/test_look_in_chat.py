"""Styling templates and documents by asking, in the chat (Ali, 2026-11-06: "i want to
be able to edit template and document styling by prompts"; "make the headers black" on
his template said "Say which field to add, remove or rename")."""

from __future__ import annotations

from pathlib import Path

from docx import Document

from tests.e2e.conftest import MakeApp

READY = "Ready: it is shown beside the chat"


def _heading_colour(path: Path) -> str | None:
    document = Document(str(path))
    colours = {
        str(run.font.color.rgb)
        for p in document.paragraphs
        if p.style is not None and p.style.name.startswith(("Heading", "Title"))
        for run in p.runs
        if run.font.color.type is not None
    }
    style = document.styles["Heading 1"].font.color
    if style.type is not None:
        colours.add(str(style.rgb))
    return colours.pop() if len(colours) == 1 else None


def _word(path: Path) -> Path:
    document = Document()
    document.add_paragraph("Offer letter", style="Title")
    document.add_paragraph("Terms", style="Heading 1")
    document.add_paragraph("We offer you the role of {{position}} from {{start_date}}.")
    document.save(str(path))
    return path


def test_a_template_of_theirs_is_restyled_and_kept_as_its_new_version(
    make_app: MakeApp, tmp_path: Path
) -> None:
    kept = tmp_path / "chat"
    app = make_app(chat_files=kept)
    templates = app.services.templates
    assert templates is not None
    cv = next(t for t in templates.list_templates() if t.name == "CV")
    versions = len(templates.get(cv.id).versions)

    app.ask("make the headers of my cv template black")

    app.wait_card(READY, timeout=20000)
    styled = kept / "CV (styled).docx"
    assert styled.is_file()
    assert app.window.chat_screen.file_panel.path == styled
    assert "Changed the look: headings black." in app.card_text()
    app.press("Save as a new version")
    assert len(templates.get(cv.id).versions) == versions + 1
    assert "Saved as version" in app.card_text()


def test_a_word_file_of_theirs_picked_then_changed_in_arabic_and_undone(
    make_app: MakeApp, tmp_path: Path
) -> None:
    kept = tmp_path / "chat"
    app = make_app(chat_files=kept)
    source = _word(tmp_path / "Offer.docx")
    app.files = [source]

    app.ask("make the headers black")
    assert app.answer_text().startswith("Which document should I change?")
    app.press("Choose a file from this computer")
    app.wait_card(READY, timeout=20000)
    copy = kept / "Offer (styled).docx"
    assert _heading_colour(copy) == "000000"
    assert _heading_colour(source) != "000000"  # theirs untouched

    app.ask("اجعل العناوين حمراء")  # the copy is open: changed in place
    app.wait_card(READY, timeout=20000)
    assert _heading_colour(copy) == "C00000"
    assert not (kept / "Offer (styled) (2).docx").exists()

    app.ask("undo")
    app.wait_card(READY, timeout=20000)
    assert _heading_colour(copy) == "000000"


def test_modifying_a_template_opens_it_to_change(make_app: MakeApp, tmp_path: Path) -> None:
    kept = tmp_path / "chat"
    app = make_app(chat_files=kept)

    app.ask("modify the cv template")

    assert "is open beside the chat" in app.answer_text()
    app.wait_card(READY, timeout=20000)
    assert app.window.chat_screen.file_panel.path == kept / "CV (styled).docx"

    app.ask("font Arial 12")
    app.wait_card(READY, timeout=20000)
    normal = Document(str(kept / "CV (styled).docx")).styles["Normal"].font
    assert normal.name == "Arial" and normal.size.pt == 12


def test_modify_a_template_asks_which(make_app: MakeApp, tmp_path: Path) -> None:
    app = make_app(chat_files=tmp_path / "chat")
    app.ask("modify a template")
    assert app.answer_text() == "Which template should I open to change?"
    app.press("CV")
    app.wait_card(READY, timeout=20000)
