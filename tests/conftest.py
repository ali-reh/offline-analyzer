from __future__ import annotations

import os
from pathlib import Path

import pytest

from offline_analyzer.config.settings import IGNORE_LOCAL_CONFIG, Settings

# Tests run on the shipped defaults, not on whatever this machine's config/local.toml
# says: a local switch (entity extraction on, OCR languages emptied) must not decide
# whether the suite passes.
os.environ[IGNORE_LOCAL_CONFIG] = "1"

# GUI tests run on the offscreen platform, which finds fonts only through
# QT_QPA_FONTDIR; without it every letter is a placeholder box. Where the system's
# fonts are, use them, so what a test measures is what a person sees.
_SYSTEM_FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
if _SYSTEM_FONTS.is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", str(_SYSTEM_FONTS))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings isolated to a temp data dir, with optional services off. A template
    added in a unit test is profiled by rules: never a call to a real model (TF18)."""
    return Settings(
        app={"data_dir": tmp_path / "data"},
        graph={"enabled": False},
        templates={"profile_with_model": False, "check_pages": False},
    )


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures" / "documents"


@pytest.fixture(autouse=True)
def _quit_without_asking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Closing a window mid-import asks "Stop it and quit?" in a modal box, and a
    test closing its window at teardown has nobody to answer it: the run would hang.
    Tests answer "Stop and quit"; the one that tests the question sets its own."""
    try:
        from offline_analyzer.interfaces.gui.shell.window import MainWindow
    except ImportError:  # a build without PySide6
        return
    monkeypatch.setattr(MainWindow, "confirm_quit", lambda self: True)
    # "Are you sure?" answered yes, and what was asked kept for the test to read.
    from offline_analyzer.interfaces.gui.widgets import dialogs

    monkeypatch.setattr(dialogs, "AUTO_ANSWER", True)
    monkeypatch.setattr(dialogs, "ASKED", [])
    monkeypatch.setattr(dialogs, "AUTO_CHOICE", None)
