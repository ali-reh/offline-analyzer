"""What can be done with a document in Documents (Task 32): open it, show it in its
folder, ask about it, summarize it again, change its category, remove it."""

from __future__ import annotations

import dataclasses
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    Chunk,
    Document,
    DocumentStatus,
    Entity,
    FileType,
    Mention,
)
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.documents import DocumentsScreen
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import remove_from
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import Toast
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.repositories import SqliteDocumentRepository

LEASE = "عقد إيجار المستودع الرئيسي — المراجعة الثانية.pdf"


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.show()
    shell.go(ScreenId.DOCUMENTS)
    qtbot.waitUntil(lambda: bool(shell.documents_screen._rows), timeout=5000)
    return shell


def _open(screen: DocumentsScreen, qtbot, title: str = LEASE) -> str:  # type: ignore[no-untyped-def]
    row = next(r for r in screen._rows if r.title == title)
    screen.select_document(row.id)
    qtbot.waitUntil(lambda: screen.title.text() == title, timeout=5000)
    return row.id


def _toasts(window: MainWindow) -> list[str]:
    return [
        toast.findChild(type(window.documents_screen.title)).text()
        for toast in window.findChildren(Toast)
    ]  # type: ignore[union-attr]


def _with(screen: DocumentsScreen, **changes: object) -> None:
    screen._services = dataclasses.replace(screen._services, **changes)  # type: ignore[arg-type]


# --- its file ----------------------------------------------------------------------


def test_open_and_show_in_folder_hand_over_the_documents_own_file(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    opened: list[Path] = []
    shown: list[Path] = []
    _with(screen, open_file=lambda p: opened.append(p) or True)
    _with(screen, show_in_folder=lambda p: shown.append(p) or True)

    screen.open_button.click()
    screen.folder_action.trigger()

    stored = window.services.documents.get(document_id)
    assert stored is not None and opened == shown == [stored.path]


def test_a_file_that_moved_is_said_so(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot)
    _with(screen, open_file=lambda p: False)
    screen.open_button.click()
    assert any("is not at" in text and "any more" in text for text in _toasts(window))


# --- a chat about it ---------------------------------------------------------------


def test_ask_about_it_opens_a_chat_about_this_document_only(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    document_id = _open(screen, qtbot)

    screen.ask_button.click()

    assert window.current_screen().screen_id is ScreenId.CHAT
    chat = window.chat_screen
    (scope,) = chat.scope.selected()
    assert scope.startswith("Only ") and "عقد إيجار" in scope
    filters = chat._filters()
    assert filters is not None and filters.document_ids == [document_id]


# --- changing it -------------------------------------------------------------------


def test_summarize_again_is_a_task_in_activity_while_it_runs(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    import threading

    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    release = threading.Event()
    asked: list[str] = []

    def again(did: str, check) -> None:  # type: ignore[no-untyped-def]
        asked.append(did)
        release.wait(5)

    _with(screen, summarize_again=again)
    screen._show_header(screen._detail)  # type: ignore[arg-type]  # enable it with services
    assert screen.summarize_action.isEnabled()

    screen.summarize_action.trigger()
    (task,) = window.activity.tasks()
    assert task.title.startswith("Summarizing ") and task.title.endswith(" again")
    assert "1 task running" in window.status_bar.activity.text()
    assert not screen.summarize_action.isEnabled()  # not twice at once

    release.set()
    qtbot.waitUntil(lambda: not window.activity.tasks(), timeout=5000)
    assert asked == [document_id] and screen.summarize_action.isEnabled()


def test_cancel_in_activity_stops_summarize_again(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    import threading

    screen = window.documents_screen
    _open(screen, qtbot)
    started, saved = threading.Event(), []

    def again(did: str, check) -> None:  # type: ignore[no-untyped-def]
        started.set()
        while True:  # the summarizer calls check before each model call
            check()
            threading.Event().wait(0.01)
        saved.append(did)

    _with(screen, summarize_again=again)
    screen._show_header(screen._detail)  # type: ignore[arg-type]
    screen.summarize_action.trigger()
    assert started.wait(5)
    (task,) = window.activity.tasks()
    window.activity.request_cancel(task)

    qtbot.waitUntil(lambda: not window.activity.tasks(), timeout=5000)
    assert task.cancelled and saved == []


def test_without_a_summary_model_summarize_again_says_what_it_needs(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot)  # the demo has no summary model
    assert not screen.summarize_action.isEnabled()
    assert "summary model" in screen.summarize_action.toolTip()


def test_a_new_category_is_kept_and_shown(window, qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    monkeypatch.setattr(screen, "choose_category", lambda title, current, options: "Leases")

    screen.category_action.trigger()

    documents = window.services.documents
    qtbot.waitUntil(lambda: documents.get(document_id).category == "Leases", timeout=5000)  # type: ignore[union-attr]
    qtbot.waitUntil(lambda: screen.title.text() == LEASE, timeout=5000)  # reopened


def test_changing_ones_mind_about_the_category_changes_nothing(window, qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    before = window.services.documents.get(document_id).category  # type: ignore[union-attr]
    monkeypatch.setattr(screen, "choose_category", lambda title, current, options: None)
    screen.category_action.trigger()
    qtbot.wait(100)
    assert window.services.documents.get(document_id).category == before  # type: ignore[union-attr]


# --- removing it -------------------------------------------------------------------


def test_removed_goes_at_once_and_undo_brings_it_back(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    count = len(screen._rows)

    screen.remove_action.trigger()
    assert len(screen._rows) == count - 1 and document_id in screen._removing
    assert any("Removed" in t and "not touched" in t for t in _toasts(window))

    screen._undo_removal(document_id)
    assert len(screen._rows) == count and document_id not in screen._removing
    assert window.services.documents.get(document_id) is not None  # never deleted


def test_removed_for_good_when_the_undo_runs_out(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    screen.remove_action.trigger()

    screen._removing[document_id][0].timeout.emit()  # the toast's time is up

    qtbot.waitUntil(lambda: window.services.documents.get(document_id) is None, timeout=5000)


def test_closing_the_window_removes_what_was_waiting(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    documents = window.services.documents
    screen.remove_action.trigger()

    window.close()

    assert documents.get(document_id) is None


# --- what removing takes, on a real database ----------------------------------------


def test_removing_takes_what_was_derived_and_leaves_the_file(settings: Settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    container = build_container(settings)
    documents = SqliteDocumentRepository(container.database)
    entities = SqliteEntityRepository(container.database)
    file = tmp_path / "lease.txt"
    file.write_text("The tenant is Omar Nassar.", encoding="utf-8")

    def add(document_id: str) -> str:
        documents.upsert(
            Document(
                id=document_id,
                path=file,
                sha256=document_id,
                file_type=FileType.TEXT,
                size_bytes=1,
                modified_at=datetime(2026, 1, 1, tzinfo=UTC),
                title=document_id,
                status=DocumentStatus.SUMMARIZED,
            )
        )
        documents.save_chunks(
            document_id,
            [
                Chunk(
                    document_id=document_id,
                    index=0,
                    text="Omar Nassar.",
                    page_start=1,
                    page_end=1,
                    token_count=3,
                )
            ],
        )
        return documents.get_chunks(document_id)[0].id

    gone_chunk, kept_chunk = add("gone"), add("kept")
    only_here = entities.upsert_entity(
        Entity(canonical_name="Omar Nassar", entity_type="PERSON", aliases=["Omar Nassar"])
    )
    shared = entities.upsert_entity(
        Entity(canonical_name="ACME", entity_type="ORGANIZATION", aliases=["ACME"])
    )
    entities.record_mentions(
        [
            Mention(
                text="Omar Nassar", entity_type="PERSON", document_id="gone", chunk_id=gone_chunk
            ),
            Mention(
                text="ACME", entity_type="ORGANIZATION", document_id="gone", chunk_id=gone_chunk
            ),
            Mention(
                text="ACME", entity_type="ORGANIZATION", document_id="kept", chunk_id=kept_chunk
            ),
        ],
        [only_here.id, shared.id, shared.id],
    )
    container.database.connection.execute(
        "INSERT INTO file_moves (document_id, source, destination, strategy, applied_at) "
        "VALUES ('gone', 'a', 'b', 'copy', '2026-01-01')"
    )

    remove_from(documents, container.semantic_search)("gone")

    assert documents.get("gone") is None and documents.get_chunks("gone") == []
    assert documents.get("kept") is not None
    names = {e.canonical_name for e in entities.list_entities()}
    assert names == {"ACME"}  # named only by the removed document: gone with it
    assert file.is_file()  # the file on disk is not touched
    assert documents.get_by_hash("gone") is None  # so importing it again brings it back
    assert not documents.delete("gone")  # nothing left to remove


def test_summarize_again_keeps_a_category_someone_chose(settings: Settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """The summarizer classifies as it summarizes; a category set by hand is not its
    to undo."""
    from types import SimpleNamespace

    from offline_analyzer.interfaces.gui.services import _summarize_again

    documents = SqliteDocumentRepository(build_container(settings).database)
    documents.upsert(
        Document(
            id="d",
            path=tmp_path / "d.txt",
            sha256="d",
            file_type=FileType.TEXT,
            size_bytes=1,
            modified_at=datetime(2026, 1, 1, tzinfo=UTC),
            category="Leases",
        )
    )

    def summarize(document: Document, *, check=None) -> None:  # type: ignore[no-untyped-def]
        document.category = "Contract"  # what the classifier would say
        documents.upsert(document)

    again = _summarize_again(SimpleNamespace(summarize=summarize, documents=documents))  # type: ignore[arg-type]
    assert again is not None
    again("d", lambda: None)
    assert documents.get("d").category == "Leases"  # type: ignore[union-attr]
    assert _summarize_again(SimpleNamespace(summarize=None, documents=documents)) is None  # type: ignore[arg-type]


# --- select all, and the right-click menu -------------------------------------------


def _action(menu, text: str):  # type: ignore[no-untyped-def]
    return next(a for a in menu.actions() if a.text() == text)


def test_select_all_picks_what_is_shown_and_then_unpicks_it(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    shown = {row.id for row in screen._shown}
    screen.select_all_button.click()
    assert all(document_id in screen.selection for document_id in shown)
    assert screen.select_all_button.text() == "Deselect all"
    screen.select_all_button.click()
    assert not any(document_id in screen.selection for document_id in shown)
    assert screen.select_all_button.text() == "Select all"


def test_select_all_leaves_what_a_filter_hides(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    screen._show(screen._rows)
    screen._shown = screen._shown[:2]  # as a filter would
    hidden = [row.id for row in screen._rows if row not in screen._shown]
    screen.select_all_shown()
    assert all(row.id in screen.selection for row in screen._shown)
    assert not any(document_id in screen.selection for document_id in hidden)


def test_right_click_acts_on_that_row_not_the_open_one(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    _open(screen, qtbot)
    other = next(r for r in screen._shown if r.title != LEASE)
    opened: list[Path] = []
    _with(screen, open_file=lambda p: opened.append(p) or True)

    menu = screen.row_menu(other)
    _action(menu, "Open").trigger()
    _action(menu, "Select for export").trigger()

    assert opened == [window.services.documents.get(other.id).path]  # type: ignore[union-attr]
    assert other.id in screen.selection


def test_several_picked_are_removed_together_and_undone_together(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    first, second = screen._shown[:2]
    count = len(screen._rows)
    screen.selection.set_many([(first.id, first.title), (second.id, second.title)], True)

    _action(screen.row_menu(first), "Remove 2 selected from library").trigger()
    assert len(screen._rows) == count - 2
    assert first.id not in screen.selection  # not for export once gone
    assert any("Removed 2 documents" in t for t in _toasts(window))

    screen._undo_removals([first.id, second.id])
    assert len(screen._rows) == count


def test_several_picked_get_one_category(window, qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    screen = window.documents_screen
    first, second = screen._shown[:2]
    screen.selection.set_many([(first.id, first.title), (second.id, second.title)], True)
    monkeypatch.setattr(screen, "choose_category", lambda title, current, options: "Archive")

    _action(screen.row_menu(first), "Change category of 2 selected…").trigger()

    documents = window.services.documents
    qtbot.waitUntil(
        lambda: all(documents.get(r.id).category == "Archive" for r in (first, second)),  # type: ignore[union-attr]
        timeout=5000,
    )


def test_summarize_again_shows_the_new_summary_in_place_of_the_old(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    """French in, English out (Task 34): the panel shows what was just written, not
    the summary it had read before."""
    from PySide6.QtWidgets import QLabel

    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    documents = window.services.documents

    def again(did: str, check) -> None:  # type: ignore[no-untyped-def]
        summary = documents.get_summary(did)
        assert summary is not None
        documents.save_summary(summary.model_copy(update={"short": "Now in English."}))

    _with(screen, summarize_again=again)
    screen._show_header(screen._detail)  # type: ignore[arg-type]
    screen.summarize_action.trigger()

    def shown() -> list[str]:
        return [label.text() for label in screen.summary_tab.findChildren(QLabel)]

    qtbot.waitUntil(lambda: "Now in English." in shown(), timeout=5000)
    assert documents.get_summary(document_id).short == "Now in English."  # type: ignore[union-attr]


def test_a_new_category_makes_modified_today(window, qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.screens.common import short_date

    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    monkeypatch.setattr(screen, "choose_category", lambda title, current, options: "Leases")
    today = short_date(datetime.now(UTC))

    screen.category_action.trigger()

    def modified() -> str:
        return next(r.modified for r in screen._rows if r.id == document_id)

    qtbot.waitUntil(lambda: modified() == today, timeout=5000)
    assert window.services.documents.get(document_id).changed_at is not None  # type: ignore[union-attr]


def test_summarize_again_makes_modified_today(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.screens.common import short_date

    screen = window.documents_screen
    document_id = _open(screen, qtbot)
    _with(screen, summarize_again=lambda did, check: None)
    screen._show_header(screen._detail)  # type: ignore[arg-type]
    screen.summarize_action.trigger()

    today = short_date(datetime.now(UTC))
    qtbot.waitUntil(
        lambda: next(r.modified for r in screen._rows if r.id == document_id) == today,
        timeout=5000,
    )
    assert today in screen.facts.text()
