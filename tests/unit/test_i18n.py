"""The interface in Arabic (Localization of the app.txt): the catalog, the lookup with
values kept, and the whole window in Arabic, mirrored right to left."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from offline_analyzer.config.paths import package_root
from offline_analyzer.interfaces.gui import i18n

CATALOG = package_root() / "interfaces" / "gui" / "resources" / "i18n" / "ar.json"
ARABIC = re.compile("[؀-ۿ]")


@pytest.fixture
def arabic(monkeypatch: pytest.MonkeyPatch) -> None:
    """t() in Arabic, without patching Qt (that is for a process of its own)."""
    monkeypatch.setattr(i18n, "_language", "ar")


def test_the_catalog_keeps_every_placeholder() -> None:
    entries = json.loads(CATALOG.read_text(encoding="utf-8"))
    assert len(entries) > 500
    for english, arabic in entries.items():
        assert set(re.findall(r"\{\d+\}", english)) == set(re.findall(r"\{\d+\}", arabic)), english


def test_english_is_left_as_it_is() -> None:
    assert i18n.language() == "en" and i18n.t("Documents") == "Documents"


def test_known_text_is_translated_and_values_are_kept(arabic: None) -> None:
    assert ARABIC.search(i18n.t("Documents"))
    said = i18n.t("Started {0}, filled from this document.".replace("{0}", "My CV"))
    assert ARABIC.search(said) and "My CV" in said


def test_the_users_own_text_is_never_translated(arabic: None) -> None:
    for own in ("Lina Haddad", "Q3 invoice from Cedar Labs.pdf", "What is the notice period?"):
        assert i18n.t(own) == own


def test_the_whole_window_in_arabic(tmp_path: Path) -> None:
    """In a process of its own: install() patches Qt for the life of the process."""
    shot = tmp_path / "arabic.png"
    script = f"""
import os, re, json
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QAbstractButton
app = QApplication([])
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
apply_theme(app)
from offline_analyzer.interfaces.gui.i18n import install
install("ar")
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
window = MainWindow(demo_services(seconds_per_stage=0.01))
window.resize(1440, 900)
window.show()
seen = {{}}
for screen in ScreenId:
    window.go(screen)
    for _ in range(30):
        app.processEvents()
    texts = [w.text() for w in window.findChildren(QLabel) + window.findChildren(QAbstractButton)
             if w.isVisible() and w.text().strip() and any(c.isalpha() for c in w.text())]
    arabic = [t for t in texts if re.search("[\\u0600-\\u06ff]", t)]
    seen[screen.name] = [len(arabic), len(texts)]
window.go(ScreenId.OVERVIEW)
for _ in range(30):
    app.processEvents()
window.grab().save(r"{shot}")
print(json.dumps({{"rtl": app.layoutDirection() == Qt.LayoutDirection.RightToLeft, "seen": seen}}))
"""
    done = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=240,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["rtl"]
    for screen, (arabic, total) in result["seen"].items():
        # Most of what each screen says is Arabic; the rest is the user's own
        # content (demo document titles, names) and codes like PDF.
        assert arabic >= total * 0.5, (screen, arabic, total)
    assert shot.exists()
