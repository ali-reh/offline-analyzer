"""Screenshots of every screen with Arabic content, for the Arabic and right-to-left
pass (OA-42). Run from the repository root:

    QT_QPA_PLATFORM=offscreen python scripts/rtl_screenshots.py [docs/ui/rtl]

Drives the demo (`offline-analyzer gui --demo`) to each screen with an Arabic document,
file name, entity or search open, and saves one PNG per view. On Windows the offscreen
platform needs QT_QPA_FONTDIR pointed at C:/Windows/Fonts, or every letter is a box;
this script sets it when the folder exists.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path

_FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
if _FONTS.is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", str(_FONTS))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from offline_analyzer.interfaces.gui.demo_data import DEMO_FOLDER, demo_services  # noqa: E402
from offline_analyzer.interfaces.gui.screens.entities import EntitiesScreen  # noqa: E402
from offline_analyzer.interfaces.gui.screens.ids import ScreenId  # noqa: E402
from offline_analyzer.interfaces.gui.shell.window import MainWindow  # noqa: E402
from offline_analyzer.interfaces.gui.theme.apply import apply_theme  # noqa: E402
from offline_analyzer.interfaces.gui.widgets import Toast  # noqa: E402

LEASE = "demo-lease"  # عقد إيجار المستودع الرئيسي — المراجعة الثانية.pdf
MINISTRY = "وزارة التجارة"


def wait(app: QApplication, ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()
    app.processEvents()


def until(app: QApplication, done: Callable[[], bool], limit_ms: int = 10_000) -> None:
    waited = 0
    while not done() and waited < limit_ms:
        wait(app, 50)
        waited += 50


def shown(entities: EntitiesScreen) -> str | None:
    profile = entities.profile
    return profile.picture.entity.id if profile is not None else None


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    apply_theme(app)
    window = MainWindow(demo_services(seconds_per_stage=0.05))
    window.resize(1440, 900)
    window.show()
    wait(app, 300)

    def shot(name: str) -> None:
        # A toast from an earlier step would cover what the picture is for.
        for toast in window.findChildren(Toast):
            toast.dismiss()
        wait(app, 250)
        window.grab().save(str(out / f"{name}.png"))
        print(out / f"{name}.png")

    window.go(ScreenId.OVERVIEW)
    wait(app, 800)
    shot("01-overview")

    documents = window.documents_screen
    window.open_document(LEASE, 3)
    until(app, lambda: documents.tabs.current() == "Text")
    wait(app, 500)
    documents.tabs.set_current("Text")
    shot("02-documents-text")
    documents.tabs.set_current("Summary")
    shot("03-documents-summary")
    documents.tabs.set_current("People")
    shot("04-documents-people")

    search = window.search_screen
    window.go(ScreenId.SEARCH)
    search.search_for("المستودع")
    until(app, lambda: not search.searching and bool(search._results))
    shot("05-search-arabic")
    search.search_for("warehouse lease")
    until(app, lambda: not search.searching and bool(search._results))
    shot("06-search-mixed")

    window.go(ScreenId.IMPORT)
    window.start_import(DEMO_FOLDER)
    until(app, lambda: not window._importing(), 20_000)
    shot("07-import")

    window.go(ScreenId.ORGANIZE)
    wait(app, 800)
    shot("08-organize")

    export = window.export_screen
    window.go(ScreenId.EXPORT)
    until(app, lambda: bool(export.preview.toPlainText()))
    shot("09-export-csv")

    entities = window.entities_screen
    window.go(ScreenId.ENTITIES)
    until(app, lambda: bool(entities._all))
    ministry = next(r.id for r in entities._all if r.name == MINISTRY)
    entities.select_entity(ministry)
    until(app, lambda: shown(entities) == ministry)
    shot("10-entities-arabic")
    mutawa = next(r.id for r in entities._all if r.name == "Al-Mutawa Trading Company")
    entities.select_entity(mutawa)
    until(app, lambda: shown(entities) == mutawa)
    shot("11-entities-mixed")

    window.go(ScreenId.SETTINGS)
    wait(app, 800)
    shot("12-settings")
    app.quit()


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/ui/rtl"))
