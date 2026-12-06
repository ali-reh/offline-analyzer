"""Keyboard, contrast and scaling (OA-43), on the demo.

Done when: a keyboard-only run of import, search, open, organize and export succeeds,
with a contrast report for every text and background pair.

* Contrast is measured from the pixels of every visible text in every state the demo
  walks (interfaces/gui/a11y.py); `scripts/a11y_report.py` writes the same measurements
  out as docs/ui/a11y/contrast-report.md.
* The keyboard run presses keys and nothing else: shortcuts, Tab, Space, Enter and
  typing. Where it needs a control it tabs to it.
* Scaling runs the app in a fresh process at 125% and 150% (QT_SCALE_FACTOR), the
  window at its 1180px minimum, and looks for text that no longer fits.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QComboBox,
    QLineEdit,
    QWidget,
)

from offline_analyzer.interfaces.gui.a11y import (
    NORMAL,
    contrast_pairs,
    demo_states,
    name_of,
    tab_stops,
)
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.focus import _Ring
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, FOCUS, contrast_ratio
from offline_analyzer.interfaces.gui.widgets import SegmentedControl


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture
def window(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    shell = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(shell)
    shell.resize(1440, 900)
    shell.show()
    qtbot.waitExposed(shell)
    _activate(shell, qtbot)
    return shell


def _activate(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    # Keyboard focus goes to the active window only; offscreen, a window can lose that
    # to a popup it opened and closed.
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow, timeout=2000)


# --- contrast ----------------------------------------------------------------------------------


def test_every_text_and_background_pair_meets_wcag_aa(window: MainWindow) -> None:
    pairs = []
    states = []
    for state, target in demo_states(window):
        states.append(state)
        pairs.extend(contrast_pairs(target, state))

    assert len(states) >= 20  # the 9 screens, and 11 states with backgrounds of their own
    assert len(pairs) > 500
    failing = [
        f"{p.where}: {p.text!r} {p.tokens} {p.ratio:.2f} < {p.needed}"
        for p in pairs
        if not p.passes
    ]
    assert failing == []


def test_the_accent_is_darkened_wherever_it_is_small_text() -> None:
    # The indigo accent (2026-11) clears 4.5:1 on every background the app paints, so
    # links and small accent text can use it; the darker step clears it too.
    backgrounds = [COLOR.surface, COLOR.ground, COLOR.hover, COLOR.selection, COLOR.info_bg]
    for background in backgrounds:
        assert contrast_ratio(COLOR.accent, background) >= NORMAL
        assert contrast_ratio(COLOR.accent_strong, background) >= NORMAL
        assert contrast_ratio(COLOR.text_on_accent, COLOR.accent_hover) >= NORMAL
    # The focus ring is a control's outline: 3:1 against what it sits on.
    for background in backgrounds:
        assert contrast_ratio(FOCUS.color, background) >= 3.0


# --- keyboard: every control reachable, named, and ringed -----------------------------------

_CONTROLS = (QAbstractButton, QLineEdit, QComboBox, QAbstractItemView, SegmentedControl)


def _controls(window: MainWindow) -> list[QWidget]:
    return [
        widget
        for widget in window.findChildren(QWidget)
        if isinstance(widget, _CONTROLS)
        and widget.isVisibleTo(window)
        and widget.isEnabled()
        and widget.focusPolicy() & Qt.FocusPolicy.TabFocus
        and not widget.visibleRegion().isEmpty()
    ]


def _enter_screen(window: MainWindow, qtbot, screen: ScreenId) -> None:  # type: ignore[no-untyped-def]
    window.go(screen)
    qtbot.waitUntil(lambda: window.current_screen().state is not ScreenState.LOADING)
    qtbot.wait(300)
    _activate(window, qtbot)
    window.topbar.titles["File"].setFocus(Qt.FocusReason.TabFocusReason)


@pytest.mark.parametrize("screen", list(ScreenId), ids=lambda s: s.name.lower())
def test_tab_reaches_every_control_and_each_has_a_name(
    window: MainWindow,
    qtbot,
    screen: ScreenId,  # type: ignore[no-untyped-def]
) -> None:
    _enter_screen(window, qtbot, screen)
    stops = tab_stops(window)

    missed = [
        f"{type(c).__name__} {name_of(c)!r}"
        for c in _controls(window)
        if c not in stops and not any(stop.isAncestorOf(c) for stop in stops)
    ]
    assert missed == []
    unnamed = [type(stop).__name__ for stop in stops if not name_of(stop).strip()]
    assert unnamed == []


def _ring_around(window: MainWindow, target: QWidget) -> bool:
    box = QRect(target.mapTo(window, QPoint(0, 0)), target.size())
    for ring in window.findChildren(_Ring):
        if ring.isVisible():
            drawn = QRect(ring.mapTo(window, QPoint(0, 0)), ring.size())
            if drawn.contains(box):
                return True
    return False


@pytest.mark.parametrize("screen", [ScreenId.SEARCH, ScreenId.EXPORT, ScreenId.SETTINGS])
def test_keyboard_focus_shows_a_ring(window: MainWindow, qtbot, screen: ScreenId) -> None:  # type: ignore[no-untyped-def]
    _enter_screen(window, qtbot, screen)
    without = []
    for _ in range(12):
        _key(window, Qt.Key.Key_Tab)
        qtbot.wait(20)
        focused = QApplication.focusWidget()
        if focused is None or focused.property("focusRing") is False:
            continue  # draws its own focus, as a table's current row does
        if not _ring_around(window, focused):
            without.append(name_of(focused))
    assert without == []


# --- the keyboard-only run ---------------------------------------------------------------------


def _key(window: MainWindow, key: Qt.Key) -> None:
    """A key press to whatever has focus. Never to None: Qt crashes on that."""
    QTest.keyClick(QApplication.focusWidget() or window, key)


def _tab_to(
    window: MainWindow, qtbot, wanted: Callable[[QWidget], bool], limit: int = 120
) -> QWidget:  # type: ignore[no-untyped-def]
    """Press Tab until `wanted` has focus, as a person looking for a button would."""
    for _ in range(limit):
        focused = QApplication.focusWidget()
        if focused is not None and wanted(focused):
            return focused
        _key(window, Qt.Key.Key_Tab)
        qtbot.wait(10)
    focused = QApplication.focusWidget()
    where = f"{type(focused).__name__} {name_of(focused)!r}" if focused else "nothing"
    raise AssertionError(f"Tab never reached it; focus is on {where}, {window.current_screen()}")


def _named(text: str) -> Callable[[QWidget], bool]:
    return lambda w: isinstance(w, QAbstractButton) and w.text().startswith(text)


def _shortcut(window: MainWindow, key: Qt.Key) -> None:
    QTest.keyClick(window, key, Qt.KeyboardModifier.ControlModifier)


def test_import_search_open_organize_and_export_by_keyboard_alone(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    # Import: Ctrl+4, Tab to "Choose folder…", Space; Tab to "Import", Space.
    _shortcut(window, Qt.Key.Key_4)
    assert window.current_screen() is window.import_screen
    QTest.keyClick(_tab_to(window, qtbot, _named("Choose folder")), Qt.Key.Key_Space)
    start = _tab_to(window, qtbot, lambda w: _named("Import")(w) and w.isEnabled())
    QTest.keyClick(start, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: window._importing(), timeout=5000)
    qtbot.waitUntil(lambda: not window._importing(), timeout=30_000)
    _activate(window, qtbot)

    # Search: Ctrl+F, type, Enter.
    _shortcut(window, Qt.Key.Key_F)
    search = window.search_screen
    assert window.current_screen() is search
    field = QApplication.focusWidget()
    assert isinstance(field, QLineEdit)
    QTest.keyClicks(field, "indemnity")
    QTest.keyClick(field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: not search.searching and bool(search._results), timeout=5000)

    # Open: Tab to "Open in Documents", Space.
    title = search._results[0].title
    QTest.keyClick(_tab_to(window, qtbot, _named("Open in Documents")), Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: window.current_screen() is window.documents_screen, timeout=5000)
    qtbot.waitUntil(lambda: window.documents_screen.title.text() == title, timeout=5000)

    # Organize: Ctrl+5, Tab to "Copy N files", Space.
    _activate(window, qtbot)
    _shortcut(window, Qt.Key.Key_5)
    organize = window.current_screen()
    qtbot.waitUntil(lambda: organize.state is ScreenState.READY, timeout=5000)
    _activate(window, qtbot)
    QTest.keyClick(_tab_to(window, qtbot, _named("Copy ")), Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: organize.undo_button.isEnabled(), timeout=10_000)  # type: ignore[attr-defined]

    # Export: Ctrl+6, Tab to "Export N documents as CSV", Space.
    _activate(window, qtbot)
    _shortcut(window, Qt.Key.Key_6)
    export = window.export_screen
    qtbot.waitUntil(lambda: export.export_button.isEnabled(), timeout=5000)
    _activate(window, qtbot)
    QTest.keyClick(_tab_to(window, qtbot, _named("Export ")), Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: bool(export.last_files), timeout=10_000)
    assert all(path.exists() for path in export.last_files)


# --- scaling -----------------------------------------------------------------------------------

_AT_SCALE = """
import json, os, sys
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from offline_analyzer.interfaces.gui.a11y import clipped_text
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.tokens import METRIC

app = QApplication([])
apply_theme(app)
window = MainWindow(demo_services(seconds_per_stage=0.01))
window.resize(METRIC.window_min_width, METRIC.window_min_height)
window.show()
found = {"ratio": window.devicePixelRatioF(), "width": window.width(), "clipped": {}}
for screen in ScreenId:
    window.go(screen)
    loop = QEventLoop(); QTimer.singleShot(700, loop.quit); loop.exec()
    clipped = clipped_text(window)
    if clipped:
        found["clipped"][screen.name] = clipped
print(json.dumps(found))
"""


@pytest.mark.parametrize("scale", ["1.25", "1.5"])
def test_layouts_hold_at_125_and_150_percent_at_the_minimum_width(scale: str) -> None:
    env = {**os.environ, "QT_SCALE_FACTOR": scale, "QT_QPA_PLATFORM": "offscreen"}
    run = subprocess.run(
        [sys.executable, "-c", _AT_SCALE],
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        cwd=Path(__file__).parents[2],
        check=False,
    )
    assert run.returncode == 0, run.stderr[-2000:]
    found = json.loads(run.stdout.strip().splitlines()[-1])
    assert found["ratio"] == pytest.approx(float(scale))
    assert found["width"] == 1180
    assert found["clipped"] == {}
