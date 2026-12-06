"""A screenshot of every screen in each of its four states, for docs/ui/screens/.

    python scripts/screen_screenshots.py [docs/ui/screens] [light|dark]

The same states tests/unit/test_gui_screens.py builds, on the demo, at the design's
default window size (1440 x 900). Rerun after changing a screen; the file names are
<screen>-<state>.png, so a diff of the folder shows which views moved.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
if _FONTS.is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", str(_FONTS))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from offline_analyzer.interfaces.gui.demo_data import demo_services  # noqa: E402
from offline_analyzer.interfaces.gui.screens.base import ScreenState  # noqa: E402
from offline_analyzer.interfaces.gui.screens.ids import ScreenId  # noqa: E402
from offline_analyzer.interfaces.gui.shell.window import MainWindow  # noqa: E402
from offline_analyzer.interfaces.gui.theme.apply import apply_theme  # noqa: E402
from offline_analyzer.interfaces.gui.widgets import Toast  # noqa: E402


def wait(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def main(out: Path, theme: str = "light") -> None:
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    apply_theme(app, theme)
    window = MainWindow(demo_services(seconds_per_stage=0.01))
    window.resize(1440, 900)
    window.show()
    wait(400)
    for screen_id in ScreenId:
        window.go(screen_id)
        screen = window.screens[screen_id]
        for state in (ScreenState.READY, ScreenState.LOADING, ScreenState.EMPTY, ScreenState.ERROR):
            screen.preview_state(state)
            waited = 0
            loading = state is ScreenState.READY
            while loading and screen.state is ScreenState.LOADING and waited < 5000:
                wait(50)
                waited += 50
            wait(600)
            for toast in window.findChildren(Toast):
                toast.dismiss()
            wait(100)
            path = out / f"{screen_id.name.lower()}-{state.name.lower()}.png"
            window.grab().save(str(path))
            print(path)
        screen.preview_state(ScreenState.READY)
    app.quit()


if __name__ == "__main__":
    main(
        Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/ui/screens"),
        sys.argv[2] if len(sys.argv) > 2 else "light",
    )
