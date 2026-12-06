"""Saved preferences put to use while the app stays open. Skipped without the gui extra."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from offline_analyzer.config.preferences import Preferences
from offline_analyzer.config.settings import Settings
from offline_analyzer.interfaces.gui.app import _Session
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, DARK_COLORS


@dataclasses.dataclass
class _Container:
    """What the session reads of a container: its settings."""

    settings: Settings = dataclasses.field(default_factory=Settings)


@pytest.fixture
def session(qapp: QApplication, qtbot):  # type: ignore[no-untyped-def]
    applied: list[tuple[Preferences, bool]] = []

    def apply_to(container: _Container, preferences: Preferences, *, move_library: bool) -> bool:
        applied.append((preferences, move_library))
        moving = Path(preferences.data_folder) != Path(container.settings.app.data_dir)
        if move_library and moving:
            container.settings.app.data_dir = Path(preferences.data_folder)
            return True
        return False

    def services_for(container: object, apply_preferences: object) -> AppServices:
        return dataclasses.replace(demo_services(), apply_preferences=apply_preferences)

    apply_theme(qapp)
    session = _Session(qapp, _Container, services_for, apply_to)
    session.applied = applied  # type: ignore[attr-defined]
    session.start()
    qtbot.waitUntil(lambda: isinstance(session.window, MainWindow), timeout=5000)
    yield session
    apply_theme(qapp)
    if session.window is not None:
        session.window.close()


def _now(session: _Session) -> Preferences:
    assert session.container is not None
    return Preferences.from_settings(session.container.settings)


def test_a_preference_is_in_use_in_the_same_window(session: _Session) -> None:
    window = session.window
    changed = dataclasses.replace(_now(session), use_gpu=not _now(session).use_gpu)
    assert session.apply(changed) is None
    assert session.window is window  # nothing closed, nothing rebuilt
    assert session.applied == [(changed, True)]  # type: ignore[attr-defined]


def test_a_new_theme_restyles_the_window_already_open(session: _Session) -> None:
    window = session.window
    assert session.apply(dataclasses.replace(_now(session), theme="dark")) is None
    assert session.window is window
    assert COLOR.surface == DARK_COLORS.surface
    assert DARK_COLORS.surface in QApplication.instance().styleSheet()  # type: ignore[union-attr]


def test_a_new_data_folder_reads_the_other_library_into_the_same_window(
    session: _Session, tmp_path: Path
) -> None:
    window = session.window
    assert isinstance(window, MainWindow)
    window.selection.add("doc-1", "lease")
    assert session.apply(dataclasses.replace(_now(session), data_folder=str(tmp_path))) is None
    assert session.window is window
    assert str(tmp_path) in window.windowTitle()
    assert len(window.selection) == 0  # picked in the old library, gone with it


def test_a_new_data_folder_waits_while_work_runs_and_the_rest_does_not(
    session: _Session, tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    window = session.window
    assert isinstance(window, MainWindow)
    monkeypatch.setattr(window, "busy", lambda: True)
    wanted = dataclasses.replace(_now(session), data_folder=str(tmp_path), theme="dark")
    waiting = session.apply(wanted)
    assert waiting is not None and "next time" in waiting
    assert session.applied == [(wanted, False)]  # type: ignore[attr-defined]
    assert COLOR.surface == DARK_COLORS.surface  # the theme did not wait
    assert str(tmp_path) not in window.windowTitle()
