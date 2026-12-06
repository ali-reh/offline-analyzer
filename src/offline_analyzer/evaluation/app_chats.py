"""Evaluation runs kept in the app itself (Ali, 2026-11-06: "i want the tests to be saved
on db level and i can view them here"): one project per run, one chat per case -- the
prompt as asked, the app's reply with the file it made under it, then the evaluation
(the judges' scores, what is missing or wrong, the real document to compare) -- and a
summary chat on top.

Saving a run again under the same name replaces its chats, so a re-run never doubles
them. The files are kept as artifacts of kind "evaluation": they show under their answers
in the chat, not in the Artifacts gallery, which is for what the person made."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from offline_analyzer.core.models import Artifact, ChatProject, ChatSession, ChatTurn

#: The kind of the files an evaluation chat shows: not listed in Artifacts.
EVALUATION_KIND = "evaluation"


@dataclass(frozen=True)
class SavedCase:
    """One case of a run, as its chat shows it."""

    title: str
    prompt: str
    #: What the app said back, as the chat would have shown it.
    reply: str
    #: The file the app made, shown under the reply.
    made: Path | None
    #: The evaluation, in markdown: scores, verdict, what is missing, measurements.
    evaluation: str
    #: The real document the case is judged against, shown under the evaluation.
    reference: Path | None = None


class _Chats(Protocol):
    def create_session(
        self, title: str | None = None, project_id: str | None = None
    ) -> ChatSession: ...
    def append(self, session_id: str, turn: ChatTurn) -> int: ...
    def list_sessions(
        self, limit: int = 50, project_id: str | None = None
    ) -> list[ChatSession]: ...
    def delete(self, session_id: str) -> None: ...


class _Projects(Protocol):
    def create(self, name: str, instructions: str = "") -> ChatProject: ...
    def listed(self) -> list[ChatProject]: ...
    def add_artifact(self, artifact: Artifact) -> Artifact: ...
    def artifacts(self, limit: int = 200) -> list[Artifact]: ...
    def delete_artifact(self, artifact_id: str) -> None: ...


def save_run(
    chats: _Chats,
    projects: _Projects,
    name: str,
    cases: Sequence[SavedCase],
    summary: str = "",
) -> ChatProject:
    """`cases` as chats of the project `name` (made when there is none; its chats
    replaced when there is), with `summary` as a chat of its own, listed first."""
    project = next((p for p in projects.listed() if p.name == name), None)
    if project is None:
        project = projects.create(name)
    else:
        _cleared(chats, projects, project)
    for case in cases:
        session = chats.create_session(title=case.title, project_id=project.id)
        chats.append(session.id, ChatTurn(role="user", content=case.prompt))
        replied = chats.append(session.id, ChatTurn(role="assistant", content=case.reply))
        _show(projects, case.made, session.id, replied)
        judged = chats.append(session.id, ChatTurn(role="assistant", content=case.evaluation))
        _show(projects, case.reference, session.id, judged)
    if summary:
        # Made last, so the newest: on top of the project's chats.
        session = chats.create_session(title=f"{name}: summary", project_id=project.id)
        chats.append(session.id, ChatTurn(role="user", content="How did this run do?"))
        chats.append(session.id, ChatTurn(role="assistant", content=summary))
    return project


def _show(projects: _Projects, path: Path | None, session_id: str, seq: int) -> None:
    if path is None:
        return
    projects.add_artifact(
        Artifact(
            kind=EVALUATION_KIND,
            title=path.stem,
            path=path,
            session_id=session_id,
            message_seq=seq,
        )
    )


def _cleared(chats: _Chats, projects: _Projects, project: ChatProject) -> None:
    """The project's chats and their file entries gone (the files stay on disk)."""
    sessions = {s.id for s in chats.list_sessions(10_000, project_id=project.id)}
    for artifact in projects.artifacts(limit=100_000):
        if artifact.session_id in sessions:
            projects.delete_artifact(artifact.id)
    for session_id in sessions:
        chats.delete(session_id)
