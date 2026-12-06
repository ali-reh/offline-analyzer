"""Evaluation runs saved in the app as chats (Ali, 2026-11-06: "i want the tests to be
saved on db level and i can view them here")."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.evaluation.app_chats import EVALUATION_KIND, SavedCase, save_run
from offline_analyzer.storage.sqlite.chat_project_repository import SqliteChatProjects
from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository
from offline_analyzer.storage.sqlite.database import Database


@pytest.fixture
def stores(tmp_path: Path) -> tuple[SqliteChatRepository, SqliteChatProjects]:
    database = Database(tmp_path / "db.sqlite3")
    database.migrate()
    return SqliteChatRepository(database), SqliteChatProjects(database)


def _cases(folder: Path) -> list[SavedCase]:
    made = folder / "قالب مقترح بحثي.docx"
    real = folder / "source.docx"
    made.write_bytes(b"x")
    real.write_bytes(b"x")
    return [
        SavedCase(
            title="Eval 3/5: قالب مقترح بحثي لطالب ماجستير",
            prompt="قالب مقترح بحثي لطالب ماجستير",
            reply="هذا قالب مقترح بحثي: فيه 20 حقلًا لتعبئتها.",
            made=made,
            evaluation="**Evaluation** ... Overall 3",
            reference=real,
        ),
        SavedCase(
            title="Eval 2/5: مقال عن الأمن الغذائي",
            prompt="مقال عن الأمن الغذائي",
            reply="هذا «الأمن الغذائي».",
            made=None,
            evaluation="Not judged yet.",
        ),
    ]


def test_a_run_is_a_project_of_chats_with_its_files_under_the_answers(
    stores: tuple[SqliteChatRepository, SqliteChatProjects], tmp_path: Path
) -> None:
    chats, projects = stores
    project = save_run(chats, projects, "Evaluation: Arabic", _cases(tmp_path), "summary")

    sessions = chats.list_sessions(50, project_id=project.id)
    assert sessions[0].title == "Evaluation: Arabic: summary"  # on top
    case = next(s for s in sessions if s.title and s.title.startswith("Eval 3/5"))
    turns = chats.load(case.id).messages  # type: ignore[union-attr]
    assert [t.role for t in turns] == ["user", "assistant", "assistant"]
    assert turns[0].content == "قالب مقترح بحثي لطالب ماجستير"
    files = projects.turn_files(case.id)
    assert [a.path.name for a in files[turns[1].seq]] == ["قالب مقترح بحثي.docx"]  # type: ignore[index,union-attr]
    assert [a.path.name for a in files[turns[2].seq]] == ["source.docx"]  # type: ignore[index,union-attr]
    assert {a.kind for a in projects.artifacts()} == {EVALUATION_KIND}


def test_saving_a_run_again_replaces_its_chats(
    stores: tuple[SqliteChatRepository, SqliteChatProjects], tmp_path: Path
) -> None:
    chats, projects = stores
    mine = chats.create_session(title="my own chat")
    save_run(chats, projects, "Evaluation: Arabic", _cases(tmp_path), "summary")
    project = save_run(chats, projects, "Evaluation: Arabic", _cases(tmp_path), "summary")

    assert len([p for p in projects.listed() if p.name == "Evaluation: Arabic"]) == 1
    assert len(chats.list_sessions(50, project_id=project.id)) == 3
    assert len(projects.artifacts()) == 2  # not doubled
    assert chats.load(mine.id) is not None  # the person's own chats untouched


def test_evaluation_files_stay_out_of_the_artifacts_gallery(
    stores: tuple[SqliteChatRepository, SqliteChatProjects], tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from offline_analyzer.interfaces.gui.screens.artifacts_gallery import gallery_items

    chats, projects = stores
    save_run(chats, projects, "Evaluation: Arabic", _cases(tmp_path))
    assert gallery_items(SimpleNamespace(chat_projects=projects)) == []  # type: ignore[arg-type]
