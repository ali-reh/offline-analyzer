"""Use cases about files: what used to be the Import, Organize and Export screens.

Each is reached from the File menu, and -- where the chat can do it too -- by asking
the chat in plain words and pressing the card's button. The demo's files are real,
in a sandbox of its own, so Organize and Undo are checked on the disk; exports land
in the folder the test's folder picker answers with.
"""

from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from offline_analyzer.core.models import (
    Document,
    DocumentRewrite,
    ExportFormat,
    IngestStatus,
    RewriteLevel,
    RewriteReport,
)
from offline_analyzer.interfaces.gui.demo_data import DEMO_FOLDER, DEMO_PASSWORD
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.export import ExportScreen
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.import_screen import ImportScreen
from offline_analyzer.interfaces.gui.screens.organize import OrganizeScreen
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.services.file_delivery import FileDelivery
from tests.e2e.conftest import App, MakeApp

pytestmark = pytest.mark.e2e

MSA = "Master Services Agreement — Redline v4.pdf"
LOCKED = "Board pack — restricted.pdf"
DAMAGED = "scan_0041.pdf"
LETTER = "خطاب تفويض بالتوقيع (صورة ممسوحة).jpg"
#: What the demo's whole folder comes to.
WHOLE_RUN = "10 files · 6 imported · 2 skipped · 1 needs a password · 1 failed"


def _button(widget: QWidget, text: str) -> QPushButton:
    QApplication.processEvents()
    shown = [b for b in widget.findChildren(QPushButton) if b.text() == text]
    shown = [b for b in shown if b.isVisibleTo(widget)]
    assert shown, f"no {text!r} button showing"
    return shown[-1]


# --- Import -------------------------------------------------------------------------


def _import_screen(app: App) -> ImportScreen:
    app.menu("File", "import")
    assert app.screen is ScreenId.IMPORT
    return app.window.import_screen


def _statuses(screen: ImportScreen) -> dict[str, IngestStatus]:
    return {row.name: row.outcome.status for row in screen.rows()}


def _import_folder(app: App) -> ImportScreen:
    """File → Import…, Choose folder…, Import; until it is done."""
    screen = _import_screen(app)
    screen.options.choose.click()  # the folder picker answers with the test's folder
    assert screen.options.folder.text() == str(app.folder)
    screen.options.start.click()  # asks first: answered yes
    app.wait_for(lambda: screen.running)
    app.wait_for(lambda: not screen.running)
    return screen


def _select(screen: ImportScreen, name: str) -> None:
    screen.table.select_row(next(i for i, r in enumerate(screen.rows()) if r.name == name))


def test_import_a_folder_or_chosen_files_from_the_file_menu(app: App) -> None:
    screen = _import_folder(app)
    assert screen.summary.text() == WHOLE_RUN
    assert _statuses(screen)[MSA] is IngestStatus.PROCESSED

    app.files = [DEMO_FOLDER / MSA, DEMO_FOLDER / LETTER]
    screen.options.choose_files.click()
    assert screen.options.folder.text().startswith("2 files: Master Services Agreement")
    screen.options.start.click()
    app.wait_for(lambda: screen.running)
    app.wait_for(lambda: not screen.running)
    assert screen.summary.text() == "2 files · 2 imported"
    assert set(_statuses(screen)) == {MSA, LETTER}


def test_import_files_by_asking_the_chat(app: App) -> None:
    app.ask("Import files")
    assert app.card_text().startswith("Import files")
    app.files = [DEMO_FOLDER / MSA, DEMO_FOLDER / LOCKED, DEMO_FOLDER / LETTER]
    app.press("Choose files…")
    said = app.wait_card("Imported")
    assert "Imported 2 documents; 1 need a password." in said

    screen = app.window.import_screen
    assert _statuses(screen) == {
        MSA: IngestStatus.PROCESSED,
        LOCKED: IngestStatus.NEEDS_PASSWORD,
        LETTER: IngestStatus.PROCESSED,
    }
    app.press("Open Documents")
    assert app.screen is ScreenId.DOCUMENTS


def test_import_a_folder_by_asking_the_chat(app: App) -> None:
    app.ask("Import files")
    app.press("Choose a folder…")
    said = app.wait_card("Imported")
    assert "Imported 6 documents; 1 need a password; 1 could not be read." in said
    app.menu("File", "import")
    assert app.window.import_screen.summary.text() == WHOLE_RUN


def test_follow_an_import_and_cancel_it_under_tasks_running(make_app: MakeApp) -> None:
    app = make_app(pace=0.2)
    screen = _import_screen(app)
    screen.options.choose.click()
    screen.options.start.click()
    app.wait_for(lambda: IngestStatus.IMPORTING in _statuses(screen).values())
    assert screen.progress.isVisible()  # the import's own progress
    top = app.window.topbar
    app.wait_for(lambda: top.tasks_count.text() == "1")

    top.tasks.click()  # Tasks running, top right
    popover = app.window.popover
    assert popover.isVisible()
    _button(popover, "Cancel").click()
    app.wait_for(lambda: not screen.running)
    assert screen.summary.text().startswith("Import cancelled. 10 files")
    assert IngestStatus.CANCELLED in _statuses(screen).values()


def test_follow_an_import_in_the_chats_card(make_app: MakeApp) -> None:
    app = make_app(pace=0.1)
    app.ask("Import files")
    app.press("Choose a folder…")
    assert "Importing… you can follow it under Tasks running" in app.card_text()
    app.wait_for(lambda: app.window.topbar.tasks_count.text() == "1")
    assert "Imported 6 documents" in app.wait_card("Imported", timeout=20000)


def test_enter_a_password_for_a_protected_file_or_skip_it(app: App) -> None:
    screen = _import_folder(app)
    panel = screen.password_panel
    _select(screen, LOCKED)
    screen.password_button.click()  # Enter password…
    assert panel.isVisibleTo(screen)
    panel.field.setText("wrong")
    panel.unlock.click()
    app.wait_for(lambda: "did not open it" in panel.hint.text())
    panel.field.setText(DEMO_PASSWORD)
    app.qtbot.keyClick(panel.field, Qt.Key.Key_Return)  # type: ignore[attr-defined]
    app.wait_for(lambda: _statuses(screen)[LOCKED] is IngestStatus.PROCESSED)
    assert "7 imported" in screen.summary.text()

    # Imported again, the file is skipped this time.
    screen.options.start.click()
    app.wait_for(lambda: screen.running)
    app.wait_for(lambda: not screen.running)
    _select(screen, LOCKED)
    screen.password_button.click()
    panel.skip.click()
    assert _statuses(screen)[LOCKED] is IngestStatus.SKIPPED
    assert "3 skipped" in screen.summary.text()


def test_enter_a_password_from_the_chats_import_card(app: App) -> None:
    app.ask("Import files")
    app.files = [DEMO_FOLDER / LOCKED]
    app.press("Choose files…")
    app.wait_card("need a password")
    app.press("Enter password…", timeout=2000)

    # A wrong password changes nothing and says so; the right one imports the file.
    from PySide6.QtWidgets import QLineEdit

    def password_field() -> QLineEdit:
        [field] = [f for f in app._card().findChildren(QLineEdit) if f.isVisible()]
        return field

    password_field().setText("wrong")
    app.press("Open it")
    assert "did not open" in app.wait_card("did not open")
    app.press("Enter password…")
    password_field().setText(DEMO_PASSWORD)
    app.press("Open it")
    said = app.wait_card("Imported 1 document")
    assert "need a password" not in said


def test_try_again_after_a_failure(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    screen = _import_folder(app)
    _select(screen, DAMAGED)
    assert screen.retry_button.isVisibleTo(screen)
    importer = app.services.importer
    real = importer.retry
    tried: list[str] = []

    def recording(path: Path, **options: object) -> object:
        tried.append(path.name)
        return real(path, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(importer, "retry", recording)
    screen.retry_button.click()  # Try again
    app.wait_for(lambda: bool(tried) and screen.retry_button.isEnabled())
    assert tried == [DAMAGED]
    assert _statuses(screen)[DAMAGED] is IngestStatus.FAILED  # still damaged, and says so
    row = next(r for r in screen.rows() if r.name == DAMAGED)
    assert row.result == "The file is damaged and cannot be opened"


def test_try_again_from_the_chats_import_card(app: App) -> None:
    app.ask("Import files")
    app.files = [DEMO_FOLDER / DAMAGED, DEMO_FOLDER / MSA]
    app.press("Choose files…")
    app.wait_card("could not be read")
    app.press("Try again", timeout=2000)


def test_quit_while_importing_keep_importing_or_stop_and_quit(
    make_app: MakeApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app(pace=0.3)
    window = app.window
    screen = _import_screen(app)
    screen.options.choose.click()
    screen.options.start.click()
    app.wait_for(window._importing)

    answers = iter([False, True])  # Keep importing, then Stop and quit
    asked: list[bool] = []
    monkeypatch.setattr(window, "confirm_quit", lambda: asked.append(True) or next(answers))
    ended: list[bool] = []
    window.services.importer.events.subscribe(
        lambda event: ended.append(True) if event.kind.value == "run_finished" else None
    )
    window.close()
    assert window.isVisible() and screen.running  # kept importing
    window.close()
    assert not window.isVisible()  # stopped and quit
    assert asked == [True, True]
    app.wait_for(lambda: bool(ended))  # the import stops after its current file


# --- Organize -----------------------------------------------------------------------


def _organize(app: App) -> OrganizeScreen:
    app.menu("File", "organize")
    screen = app.window.organize_screen
    assert app.screen is ScreenId.ORGANIZE
    app.wait_for(lambda: screen.state is ScreenState.READY and bool(screen._rows))
    return screen


def _disk(app: App) -> set[Path]:
    """Every file in the demo's sandbox."""
    root = app.services.organize.base.parent
    return {path for path in root.rglob("*") if path.is_file()}


def _organized(app: App) -> set[Path]:
    base = app.services.organize.base
    return {path for path in base.rglob("*") if path.is_file()} if base.exists() else set()


def _settled(app: App, screen: OrganizeScreen, action) -> None:  # type: ignore[no-untyped-def]
    plan = screen._plan
    action()
    app.wait_for(lambda: screen._plan is not plan and screen.state is not ScreenState.LOADING)


def test_copy_documents_into_category_and_year_folders(app: App) -> None:
    screen = _organize(app)
    before = _disk(app)
    assert "Nothing on disk has changed" in screen.notice.text()
    assert screen.apply_button.text() == "Copy 16 files"
    _settled(app, screen, screen.apply_button.click)

    assert screen.last_run.text().startswith("Copied 16 files into ")
    copies = _organized(app)
    assert len(copies) == 16 and before <= _disk(app)  # the originals stay
    base = app.services.organize.base
    assert any(p.relative_to(base).parts[:2] == ("Contracts", "2026") for p in copies)


def test_organize_into_folders_by_asking_the_chat_and_undo_it(app: App) -> None:
    before = _disk(app)
    app.ask("Organize my documents by category and year")
    assert "nothing moves until you press the button" in app.wait_card("A plan first")
    app.press("Copy 16 files")
    said = app.wait_card("Copied")
    assert "Copied 16 files into" in said
    assert len(_organized(app)) == 16

    app.press("Undo")
    assert "Put back 16 files." in app.wait_card("Put back")
    assert _disk(app) == before


def test_see_the_plan_and_change_a_rows_category(app: App) -> None:
    screen = _organize(app)
    screen.table.select_row(0)
    row = screen._rows[0]
    screen.category.setCurrentText("Contracts")
    screen.category.lineEdit().returnPressed.emit()  # type: ignore[union-attr]
    assert screen._rows[0].item.category == "Contracts"
    assert screen._folder(screen._rows[0].item).startswith("Contracts")

    for other in range(1, len(screen._rows)):
        screen.table.model().toggle(other)  # this one alone
    assert screen.apply_button.text() == "Copy 1 file"
    _settled(app, screen, screen.apply_button.click)
    document = app.services.documents.get(row.item.document_id)
    assert document is not None and document.category == "Contracts"


def test_see_the_whole_plan_from_the_chats_card(app: App) -> None:
    app.ask("Organize my documents by category and year")
    text = app.wait_card("A plan first")
    assert "→" in text and "and 12 more" in text  # a few rows of the plan
    app.press("See the whole plan")
    screen = app.window.organize_screen
    assert app.screen is ScreenId.ORGANIZE
    app.wait_for(lambda: len(screen._rows) == 16)


def test_apply_a_move_and_finalize_it(app: App) -> None:
    screen = _organize(app)
    sources = [row.item.source for row in screen._rows]
    screen.mode.set_current("Move")
    assert screen.apply_button.text() == "Move 16 files"
    screen.apply_button.click()  # asks first, in place
    assert screen.confirm_text.text().startswith("Move 16 files out of their folders into ")
    _settled(app, screen, screen.confirm_button.click)
    assert screen.last_run.text().startswith("Moved 16 files into ")
    assert not any(source.exists() for source in sources)

    screen.done_button.click()  # finalize
    assert "cannot be reversed" in screen.finish_text.text()
    _settled(app, screen, screen.keep_button.click)
    assert screen.last_run.text().startswith("Finalized: 16 files stay where they are.")
    assert not screen.undo_button.isEnabled()
    assert not app.services.organize.can_undo()


def test_move_documents_into_folders_by_asking_the_chat(app: App) -> None:
    app.ask("Move my documents into folders")
    app.wait_card("A plan first")
    move = next(b for b in app._card_buttons() if b.text() == "Move")
    assert move.isChecked()  # the card took "move" from the words
    app.press("Move 16 files")
    assert "Moved 16 files into" in app.wait_card("Moved")
    assert len(_organized(app)) == 16


def test_undo_the_last_organize_from_the_file_menu(app: App) -> None:
    screen = _organize(app)
    before = _disk(app)
    _settled(app, screen, screen.apply_button.click)
    assert len(_disk(app)) == len(before) + 16

    app.menu("File", "undo_organize")
    app.wait_for(lambda: screen.last_run.text() == "Put back 16 files from the last run.")
    app.wait_for(lambda: _disk(app) == before)


def test_undo_the_last_organize_by_asking_the_chat(app: App) -> None:
    screen = _organize(app)
    before = _disk(app)
    _settled(app, screen, screen.apply_button.click)

    app.ask("Undo the last organize")
    app.press("Undo it")
    assert "Put back 16 files." in app.wait_card("Put back")
    assert _disk(app) == before


# --- Export -------------------------------------------------------------------------


def _export_screen(app: App) -> ExportScreen:
    app.menu("File", "export")
    screen = app.window.export_screen
    assert app.screen is ScreenId.EXPORT
    app.wait_for(lambda: screen.export_button.isEnabled() and screen._count > 0)
    return screen


def _choose_format(app: App, screen: ExportScreen, fmt: ExportFormat) -> None:
    card = screen.cards[fmt]
    app.qtbot.mouseClick(card, Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]
    assert card.property("selected") is True
    app.wait_for(lambda: screen.shown_ticket == screen._ticket)  # its preview is in


def _write(app: App, screen: ExportScreen) -> list[Path]:
    screen.last_files = []
    _button(screen, "Change…").click()  # where: the folder picker answers
    app.wait_for(lambda: screen.export_button.isEnabled())
    screen.export_button.click()
    app.wait_for(lambda: bool(screen.last_files) and screen.state is ScreenState.READY)
    return list(screen.last_files)


def _written(folder: Path) -> list[Path]:
    """The files an export wrote under `folder` (each export is a dated folder in it)."""
    return sorted(path for path in folder.rglob("*") if path.is_file())


def _csv_rows(path: Path) -> int:
    import csv

    with path.open(encoding="utf-8-sig", newline="") as handle:
        return sum(1 for _ in csv.DictReader(handle))


def test_export_everything_or_a_category_from_the_file_menu(app: App) -> None:
    screen = _export_screen(app)
    assert screen.export_button.text() == "Export 16 documents as CSV"
    [everything] = _write(app, screen)
    assert _csv_rows(everything) == 16

    screen.scope.set_current("One category")
    screen.category.setCurrentText("Contracts")
    app.wait_for(lambda: screen.export_button.text() == "Export 4 documents as CSV")
    [contracts] = _write(app, screen)
    assert contracts.is_relative_to(app.folder) and _csv_rows(contracts) == 4
    assert "Exported 4 documents." in app.toasts


def test_export_a_category_by_asking_the_chat(app: App) -> None:
    app.ask("Export the contracts")
    assert app.card_text().startswith("Export the Contracts documents")
    app.press("Export…")
    said = app.wait_card("Saved")
    assert "(4 documents)" in said
    [written] = _written(app.folder)
    assert _csv_rows(written) == 4
    app.press("Show in folder")
    assert app.shown == [written]


def test_choose_the_export_format(app: App) -> None:
    screen = _export_screen(app)
    _choose_format(app, screen, ExportFormat.JSONL)
    assert screen.export_button.text() == "Export 16 documents as JSONL"
    [jsonl] = _write(app, screen)
    lines = jsonl.read_text(encoding="utf-8").splitlines()
    assert jsonl.suffix == ".jsonl" and len(lines) == 16 and json.loads(lines[0])

    _choose_format(app, screen, ExportFormat.TXT)
    texts = _write(app, screen)
    assert len(texts) == 16 and {p.suffix for p in texts} == {".txt"}

    _choose_format(app, screen, ExportFormat.SQLITE)
    [database] = _write(app, screen)
    with sqlite3.connect(database) as connection:
        [count] = connection.execute("SELECT COUNT(*) FROM documents").fetchone()
    assert count == 16


def test_choose_the_export_format_in_the_chats_card(app: App) -> None:
    app.ask("Export the contracts as JSONL")
    jsonl = next(b for b in app._card_buttons() if b.text() == "JSONL")
    assert jsonl.isChecked()  # taken from the words
    app.press("Library copy")  # changed on the card
    app.press("Export…")
    app.wait_card("Saved")
    [written] = _written(app.folder)
    assert written.suffix == ".sqlite"


def _records(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_export_with_or_without_the_full_text(app: App) -> None:
    screen = _export_screen(app)
    _choose_format(app, screen, ExportFormat.JSONL)
    [with_text] = _write(app, screen)
    assert all(record["text"] for record in _records(with_text))

    screen.text_option.set_current("Without full text")
    app.wait_for(lambda: screen.shown_ticket == screen._ticket)
    [without] = _write(app, screen)
    assert all(record["text"] == "" for record in _records(without))
    assert without.stat().st_size < with_text.stat().st_size


def test_export_without_the_full_text_by_asking_the_chat(app: App) -> None:
    app.ask("Export everything as jsonl without the full text")
    without = next(b for b in app._card_buttons() if b.text() == "Without it")
    assert without.isChecked()
    app.press("Export…")
    assert "(16 documents)" in app.wait_card("Saved")
    [written] = _written(app.folder)
    assert written.suffix == ".jsonl"
    assert all(record["text"] == "" for record in _records(written))


def test_choose_where_the_export_is_saved(app: App) -> None:
    screen = _export_screen(app)
    default = screen.destination.text()
    assert str(app.folder) not in default
    _button(screen, "Change…").click()
    assert screen.destination.text() != default
    screen.export_button.click()
    app.wait_for(lambda: bool(screen.last_files))
    assert all(path.is_relative_to(app.folder) for path in screen.last_files)
    assert str(app.folder.name) in screen.written.text()


def test_the_chats_export_asks_where_to_save(make_app: MakeApp, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    asked: list[bool] = []
    app = make_app(choose_destination=lambda _parent: asked.append(True) or elsewhere)
    app.ask("Export my documents")
    app.press("Export…")
    app.wait_card("Saved")
    assert asked == [True]
    assert _written(elsewhere)  # written where it was told


# --- a document handed back in the chat ---------------------------------------------------


def test_send_a_document_back_from_the_chat(make_app: MakeApp, tmp_path: Path) -> None:
    """Ali (2026-11-04): "resend the documents in chat"; (2026-11-05) "show it on the
    right with a top button for download". Asked for, the copy is made at once and
    shown beside the chat; Download puts it in Downloads."""
    downloads, kept = tmp_path / "Downloads", tmp_path / "chat"
    app = make_app(downloads=downloads, chat_files=kept)

    app.ask("send me the engagement letter")
    assert app.card_text().startswith("Send Engagement letter.pdf")
    app.wait_card("Ready")

    panel = app.window.chat_screen.file_panel
    assert (kept / "Engagement letter.pdf").is_file() and panel.isVisible()
    assert panel.title.text() == "Engagement letter" and panel.kind.text() == "PDF"
    panel.download_button.click()
    assert (downloads / "Engagement letter.pdf").is_file()


def test_a_powerpoint_asked_for_as_a_pdf_without_libreoffice_says_why(
    make_app: MakeApp, tmp_path: Path
) -> None:
    app = make_app(downloads=tmp_path / "Downloads")

    app.ask("send me the procurement policy briefing as a pdf")
    assert "as a PDF" in app.card_text()
    app.wait_for(lambda: "did not work" in app.card_text())

    assert "A PDF cannot be made on this computer" in app.card_text()
    assert not any((tmp_path / "Downloads").glob("*"))


class _Rewriter:
    """The rewrite model, stood in for: its Markdown, and one sentence it made up."""

    def __init__(self) -> None:
        self.levels: list[RewriteLevel] = []

    def rewrite(self, document: Document, level: RewriteLevel) -> RewriteReport:
        self.levels.append(level)
        text = (
            "## 1. Attendance\n\nAll members were present.\n\n## 2. Decisions\n\n- Budget approved"
        )
        return RewriteReport(
            rewrite=DocumentRewrite(
                document_id=document.id, structured_text=text, level=level, model="m"
            ),
            invented=["The meeting ended early."],
        )


def test_rewrite_a_document_into_a_clean_structure_from_the_chat(
    make_app: MakeApp, tmp_path: Path
) -> None:
    """Ali: "reading documents, analysing and reorganizing them, and resend the
    documents in chat". One document rewritten, as a new Word file in Downloads; what
    the model made up is left out and said."""
    rewriter = _Rewriter()
    downloads = tmp_path / "Downloads"

    def with_rewriter(services: AppServices) -> dict[str, Any]:
        assert services.projects is not None
        return {
            "delivery": FileDelivery(
                services.documents,
                services.projects,
                None,
                rewriter=rewriter,  # type: ignore[arg-type]
            )
        }

    app = make_app(extra=with_rewriter, downloads=downloads, chat_files=downloads)
    app.ask("clean up the board minutes from 14 May 2026")
    assert app.card_text().startswith("Rewrite Board Minutes — 14 May 2026.docx")
    app.press("Numbered sections and clauses")
    app.press("Rewrite it")
    app.wait_for(lambda: "Ready" in app.card_text())

    made = downloads / "Board Minutes — 14 May 2026 (rewritten).docx"
    assert made.is_file() and rewriter.levels == [RewriteLevel.SECTIONS]
    assert "Left out 1 sentence the document does not say." in app.card_text()


def test_rewriting_without_a_model_says_so(app: App) -> None:
    app.ask("clean up the board minutes from 14 May 2026")

    assert "needs the assistant's model" in app.answer_text()


def test_give_a_library_document_the_house_style_from_the_chat(
    make_app: MakeApp, tmp_path: Path
) -> None:
    """ "apply my house style to the board minutes": a styled copy in Downloads, the
    library's own file left as it was."""
    from docx import Document as Word

    downloads = tmp_path / "Downloads"
    app = make_app(downloads=downloads, chat_files=downloads)
    minutes = next(
        d for d in app.window.services.documents.list_all() if "14 May 2026" in (d.title or "")
    )
    # The demo's Word files hold their text only; a real one in its place.
    word = Word()
    word.add_paragraph("The board approved the budget.")
    word.save(str(minutes.path))
    before = minutes.path.read_bytes()

    app.ask("apply my house style to the board minutes from 14 May 2026")
    assert "Board Minutes — 14 May 2026.docx" in app.card_text()
    app.wait_for(lambda: "Ready" in app.card_text())  # done at once, as asked

    styled = list(downloads.glob("* (styled).docx"))
    assert len(styled) == 1 and styled[0].stat().st_size > 0
    assert minutes.path.read_bytes() == before  # the library's own file is not changed


def test_a_pdf_cannot_take_the_house_style_and_the_chat_says_so(app: App) -> None:
    app.ask("restyle the engagement letter")

    assert "Only Word files can be given your house style" in app.answer_text()


class _DeckModel:
    """The model, stood in for: one deck spec for the request, then the editor's pass."""

    name = "scripted-deck"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def chat(self, messages: Any, **options: Any) -> str:
        prompt = str(messages[-1]["content"])
        self.prompts.append(prompt)
        if "editor of a slide deck" in prompt:
            return json.dumps({"slides": []})
        return json.dumps(
            {
                "kind": "deck",
                "theme": "royal",
                "organization": "GymBuddy",
                "author": "Lina Haddad, CEO",
                "date": "March 2026",
                "title": "GymBuddy launch: 30 gyms on day one",
                "subtitle": "Launch plan",
                "slides": [
                    {
                        "layout": "kpis",
                        "title": "Beta: 4,260 users in 12 weeks",
                        "kpis": [
                            {"value": "4,260", "label": "Users"},
                            {"value": "30", "label": "Partner gyms"},
                        ],
                    },
                    {
                        "layout": "chart",
                        "title": "Bookings grew every week",
                        "chart": {
                            "type": "line",
                            "categories": ["W1", "W2", "W3"],
                            "series": [{"name": "Bookings", "values": [310, 540, 820]}],
                        },
                    },
                    {"layout": "closing", "title": "Next steps", "bullets": ["Launch on 2 March"]},
                ],
            }
        )

    def complete(self, prompt: str, **options: Any) -> str:
        return self.chat([{"role": "user", "content": prompt}], **options)

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


def test_make_a_presentation_from_the_chat(make_app: MakeApp, tmp_path: Path) -> None:
    """Ali (2026-11-04): "reach a level near your documents, especially graphs, charts,
    the design of ppt and docx". Asked for a deck in the chat, the model writes it, the
    design engine draws it with a native chart, and it is saved in Downloads."""
    from offline_analyzer.services.document_maker import DocumentMaker

    model = _DeckModel()
    downloads = tmp_path / "Downloads"

    class _Pdf:
        """LibreOffice, stood in for: a two-page PDF of whatever it is given."""

        def unavailable(self) -> str | None:
            return None

        def to_pdf(self, source: Path, target: Path) -> None:
            import pymupdf

            pdf = pymupdf.open()
            for n in (1, 2):
                pdf.new_page().insert_text((72, 72), f"{source.stem} page {n}")
            pdf.save(str(target))

    def with_maker(services: AppServices) -> dict[str, Any]:
        return {
            "delivery": FileDelivery(
                services.documents,
                services.projects,
                _Pdf(),  # type: ignore[arg-type]
                maker=DocumentMaker(model),  # type: ignore[arg-type]
            )
        }

    app = make_app(extra=with_maker, downloads=downloads, chat_files=downloads)
    app.ask(
        "make a 5-slide presentation about the GymBuddy launch: beta 4,260 users in 12 "
        "weeks, bookings 310, 540, 820 in the first three weeks, 30 partner gyms"
    )
    # Made at once, never asked styled or plain first (Ali, 2026-11-06).
    app.wait_for(lambda: app.card_text().startswith("Writing a presentation"))
    app.wait_for(lambda: "Ready" in app.card_text(), timeout=30000)

    made = downloads / "GymBuddy launch_ 30 gyms on day one.pptx"  # named after its title
    assert made.is_file(), list(downloads.glob("*"))
    with zipfile.ZipFile(made) as package:
        assert any(n.startswith("ppt/charts/") for n in package.namelist())
    assert "4,260 users" in model.prompts[0]
    panel = app.window.chat_screen.file_panel  # shown beside the chat, its pages drawn
    assert panel.isVisible() and panel.kind.text() == "Presentation · PPTX"


def test_read_a_set_of_documents_together_from_the_chat(make_app: MakeApp, tmp_path: Path) -> None:
    """Ali (2026-11-04): "get these documents ... analyse them and show correlation between
    them". Asked how the invoices relate, the chat finds them, reads them together and
    saves the report; what disagrees is said in the chat."""
    from offline_analyzer.services.correlation import (
        Claim,
        Correlation,
        CorrelationService,
        Figure,
        Member,
        Shared,
    )

    seen: list[list[str]] = []

    class _Analyst(CorrelationService):
        def __init__(self) -> None:
            super().__init__(lambda: None)

        def analyse(self, document_ids: Any, **_: Any) -> Correlation:
            ids = list(document_ids)
            seen.append(ids)
            return Correlation(
                members=[Member(i, f"Invoice {n}", f"{i}.pdf") for n, i in enumerate(ids, 1)],
                similarity=[[1.0 if a == b else 0.7 for b in ids] for a in ids],
                groups=[ids],
                entities=[Shared("Office Depot", "ORGANIZATION", ids[:2])],
                figures=[
                    Figure(
                        "Total due", [Claim(ids[0], "$1,200"), Claim(ids[1], "$1,250")], agree=False
                    )
                ],
            )

    downloads = tmp_path / "Downloads"

    def with_analyst(services: AppServices) -> dict[str, Any]:
        return {
            "delivery": FileDelivery(
                services.documents, services.projects, None, correlation=_Analyst()
            )
        }

    app = make_app(extra=with_analyst, downloads=downloads, chat_files=downloads)
    app.ask("how do my invoice documents relate?")
    assert app.card_text().startswith("Read ")
    assert "documents about invoice together" in app.card_text()
    app.press("Analyse and write the report")
    app.wait_for(lambda: "Ready" in app.card_text(), timeout=30000)

    assert len(seen) == 1 and len(seen[0]) >= 2
    report = downloads / "How the documents about invoice relate.docx"
    assert report.is_file(), list(downloads.glob("*"))
    assert "Figures that disagree: Total due ($1,200 vs $1,250)." in app.card_text()


def test_make_a_presentation_from_the_file_sent_to_the_chat(
    make_app: MakeApp, tmp_path: Path
) -> None:
    """ "make a presentation from this", with a file of notes sent: the file's text is
    what the deck is made from."""
    from offline_analyzer.services.document_maker import DocumentMaker

    model = _DeckModel()
    notes = tmp_path / "launch notes.txt"
    notes.write_text(
        "Beta: 4,260 users in 12 weeks; 30 partner gyms; launch 2 March.", encoding="utf-8"
    )

    def with_maker(services: AppServices) -> dict[str, Any]:
        return {
            "delivery": FileDelivery(
                services.documents, services.projects, None, maker=DocumentMaker(model)
            ),  # type: ignore[arg-type]
        }

    app = make_app(extra=with_maker, downloads=tmp_path / "Downloads")
    chat = app.window.chat_screen
    app.window.go(ScreenId.CHAT)
    app.files = [notes]
    chat.upload_button.click()
    app.wait_for(lambda: bool(chat._attachments))
    app.ask("make a 5-slide presentation from this")
    # Made at once, never asked styled or plain first (Ali, 2026-11-06).
    app.wait_for(lambda: app.card_text().startswith("Writing a presentation"))
    app.wait_for(lambda: "Ready" in app.card_text(), timeout=30000)
    assert "4,260 users in 12 weeks; 30 partner gyms" in model.prompts[0]
