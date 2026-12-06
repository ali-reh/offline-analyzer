"""Files of every kind from the chat (Ali, 2026-11-05: "make the model send files
directly, all kinds of files ... create, delete, modify, add"): a document's words as
Markdown, text, a web page, Word, its tables as Excel or CSV; an answer as a file; and a
changed copy that leaves the original and every unchanged paragraph as they were."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from docx import Document as DocxDocument

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import Document, DocumentStatus, ExtractedPage, FileType
from offline_analyzer.services.document_editor import DocumentEditor
from offline_analyzer.services.file_delivery import FileDelivery
from offline_analyzer.services.file_formats import (
    docx_markdown,
    markdown_html,
    markdown_tables,
    markdown_text,
    pages_markdown,
)
from tests.fakes import FakeChatModel


@pytest.fixture
def app(settings: Settings) -> Container:
    return build_container(settings)


def _lease(path: Path) -> Path:
    word = DocxDocument()
    word.add_heading("Lease agreement", level=1)
    word.add_paragraph("The tenant is Sara Khalil. The rent is 1,200 USD a month.")
    word.add_paragraph("Payment is due on the first of each month.", style="List Bullet")
    table = word.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Item", "Amount"
    table.rows[1].cells[0].text, table.rows[1].cells[1].text = "Deposit", "2,400"
    word.add_paragraph("Signed in Beirut.")
    word.save(str(path))
    return path


def _add(app: Container, path: Path, title: str, pages: list[str] | None = None) -> str:
    kind = {".docx": FileType.DOCX, ".pdf": FileType.PDF}.get(path.suffix, FileType.TEXT)
    document = Document(
        path=path,
        sha256=title,
        file_type=kind,
        size_bytes=path.stat().st_size,
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
        title=title,
        status=DocumentStatus.SUMMARIZED,
    )
    saved = app.documents.upsert(document)
    if pages:
        app.documents.save_pages(
            saved.id, [ExtractedPage(number=n, text=t) for n, t in enumerate(pages, 1)]
        )
    return saved.id


def test_a_word_file_reads_as_markdown_with_its_headings_lists_and_tables(tmp_path: Path) -> None:
    markdown = docx_markdown(_lease(tmp_path / "lease.docx"))

    assert markdown.startswith("## Lease agreement")
    assert "- Payment is due on the first of each month." in markdown
    assert "| Item | Amount |" in markdown and "| Deposit | 2,400 |" in markdown
    assert markdown_tables(markdown) == [[["Item", "Amount"], ["Deposit", "2,400"]]]


def test_a_pdfs_broken_lines_come_back_as_paragraphs() -> None:
    pages = [ExtractedPage(number=1, text="PAYMENT TERMS\nThe rent is paid\nmonthly in advance.\n")]

    assert pages_markdown(pages) == "## PAYMENT TERMS\n\nThe rent is paid monthly in advance.\n"


def test_markdown_becomes_text_and_a_web_page() -> None:
    markdown = (
        "# Facts\n\n- **Beirut** is the capital\n- Cedars\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
    )

    assert markdown_text(markdown).splitlines() == [
        "FACTS",
        "",
        "- Beirut is the capital",
        "- Cedars",
        "",
        "A\tB",
        "1\t2",
    ]
    page = markdown_html(markdown, "Facts")
    assert "<h1>Facts</h1>" in page and "<strong>Beirut</strong>" in page
    assert "<td>1</td>" in page and 'dir="ltr"' in page
    assert 'dir="rtl"' in markdown_html("# حقائق عن لبنان\n\nبيروت هي العاصمة", "حقائق")


@pytest.mark.parametrize("file_format", ["md", "txt", "html", "docx"])
def test_a_library_document_goes_in_the_format_asked(
    app: Container, tmp_path: Path, file_format: str
) -> None:
    pdf = tmp_path / "Lease.pdf"
    pdf.write_bytes(b"%PDF")
    document_id = _add(app, pdf, "Lease", ["The rent is 1,200 USD a month."])
    delivery = FileDelivery(app.documents, None, None)

    sent = delivery.document(document_id, tmp_path / "out", file_format)  # type: ignore[arg-type]

    assert sent.name == f"Lease.{file_format}"
    if file_format == "docx":
        words = " ".join(p.text for p in DocxDocument(str(sent)).paragraphs)
    else:
        words = sent.read_text(encoding="utf-8")
    assert "1,200 USD" in words
    assert pdf.read_bytes() == b"%PDF"  # only read


def test_a_documents_tables_go_to_excel_or_csv_and_none_says_so(
    app: Container, tmp_path: Path
) -> None:
    from openpyxl import load_workbook

    lease = _add(app, _lease(tmp_path / "lease.docx"), "Lease")
    plain = tmp_path / "note.pdf"
    plain.write_bytes(b"%PDF")
    note = _add(app, plain, "Note", ["Just words, no table."])
    delivery = FileDelivery(app.documents, None, None)

    book = load_workbook(str(delivery.document(lease, tmp_path, "xlsx")))
    rows = [[c.value for c in row] for row in book.active.iter_rows()]
    csv_text = delivery.document(lease, tmp_path, "csv").read_text(encoding="utf-8-sig")

    assert rows == [["Item", "Amount"], ["Deposit", 2400]]
    assert csv_text.splitlines() == ["Item,Amount", 'Deposit,"2,400"']
    with pytest.raises(ValueError, match="no tables"):
        delivery.document(note, tmp_path, "xlsx")


def test_a_file_already_in_the_format_asked_is_copied(app: Container, tmp_path: Path) -> None:
    lease = _lease(tmp_path / "lease.docx")
    document_id = _add(app, lease, "Lease")

    sent = FileDelivery(app.documents, None, None).document(document_id, tmp_path / "o", "docx")

    assert sent.read_bytes() == lease.read_bytes()


@pytest.mark.parametrize("file_format", ["md", "txt", "html", "docx"])
def test_an_answer_goes_as_a_file(app: Container, tmp_path: Path, file_format: str) -> None:
    answer = "## Seven facts\n\n1. Beirut is the capital.\n2. The cedar is on the flag."

    path = FileDelivery(app.documents, None, None).answer(
        answer,
        "give me 7 facts about lebanon in a word file",
        tmp_path,
        file_format,  # type: ignore[arg-type]
    )

    assert path.name == f"give me 7 facts about lebanon in a word file.{file_format}"
    text = (
        " ".join(p.text for p in DocxDocument(str(path)).paragraphs)
        if file_format == "docx"
        else path.read_text(encoding="utf-8")
    )
    assert "The cedar is on the flag." in text


def _editor(*edits: dict[str, object], question: str = "") -> tuple[DocumentEditor, FakeChatModel]:
    model = FakeChatModel(structured_reply=json.dumps({"edits": list(edits), "question": question}))
    return DocumentEditor(model), model


def test_a_word_file_is_changed_in_a_copy_keeping_the_rest(app: Container, tmp_path: Path) -> None:
    lease = _lease(tmp_path / "lease.docx")
    before = lease.read_bytes()
    document_id = _add(app, lease, "Lease")
    editor, model = _editor(
        {
            "action": "replace",
            "paragraph": 2,
            "text": "The tenant is Ali. The rent is 1,200 USD a month.",
            "heading": False,
        },
        {
            "action": "insert_after",
            "paragraph": 3,
            "text": "Late payment costs 75 USD.",
            "heading": False,
        },
        {"action": "delete", "paragraph": 4, "text": "", "heading": False},
    )
    delivery = FileDelivery(app.documents, None, None, editor=editor)

    edited = delivery.edit(document_id, "change the tenant name to Ali", tmp_path / "out", None)

    assert lease.read_bytes() == before  # the original is not touched
    assert edited.path is not None and edited.path.name == "Lease (changed).docx"
    texts = [p.text for p in DocxDocument(str(edited.path)).paragraphs if p.text.strip()]
    assert texts == [
        "Lease agreement",
        "The tenant is Ali. The rent is 1,200 USD a month.",
        "Payment is due on the first of each month.",
        "Late payment costs 75 USD.",
    ]
    assert edited.changes[0].startswith("Changed:") and "Ali" in edited.changes[0]
    assert any(line.startswith("Removed:") for line in edited.changes)
    assert edited.unchecked == ["75"]  # a figure neither the lease nor the request has
    assert "[2] The tenant is Sara Khalil." in model.structured[0][0]["content"]


def test_a_pdf_is_changed_into_a_word_copy(app: Container, tmp_path: Path) -> None:
    pdf = tmp_path / "Minutes.pdf"
    pdf.write_bytes(b"%PDF")
    document_id = _add(app, pdf, "Minutes", ["The meeting was on 3 April.\n\nAli chaired it."])
    editor, _ = _editor(
        {
            "action": "replace",
            "paragraph": 1,
            "text": "The meeting was on 4 April.",
            "heading": False,
        }
    )
    delivery = FileDelivery(app.documents, None, None, editor=editor)

    edited = delivery.edit(document_id, "change the date to 4 April", tmp_path, None)

    assert edited.path is not None and edited.path.suffix == ".docx"
    texts = [p.text for p in DocxDocument(str(edited.path)).paragraphs if p.text.strip()]
    assert "The meeting was on 4 April." in texts and "Ali chaired it." in texts


def test_an_unclear_change_is_asked_about_and_nothing_is_written(
    app: Container, tmp_path: Path
) -> None:
    document_id = _add(app, _lease(tmp_path / "lease.docx"), "Lease")
    editor, _ = _editor(question="Which part should be made better?")
    delivery = FileDelivery(app.documents, None, None, editor=editor)

    edited = delivery.edit(document_id, "make it better", tmp_path / "out", None)

    assert edited.path is None and edited.question == "Which part should be made better?"
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").iterdir())


def test_an_edit_outside_the_document_is_dropped(app: Container, tmp_path: Path) -> None:
    document_id = _add(app, _lease(tmp_path / "lease.docx"), "Lease")
    editor, _ = _editor({"action": "replace", "paragraph": 40, "text": "x", "heading": False})
    delivery = FileDelivery(app.documents, None, None, editor=editor)

    edited = delivery.edit(document_id, "change paragraph 40", tmp_path / "out", None)

    assert edited.path is None  # nothing it could apply: asked, not written
