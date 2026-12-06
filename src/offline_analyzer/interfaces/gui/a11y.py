"""Accessibility checks that read the screen as a person sees it.

`contrast_pairs` measures every visible piece of text in a window from its rendered
pixels: the background is the colour most of the text's box is painted, the text
colour the one standing out from it most. Measured, not looked up, because what
reaches the eye is the stylesheet, the palette, a delegate's painting and a tinted
row all at once -- a list of token pairs can say a combination is fine that the
screen never draws, and miss one it does.

`tab_stops` walks the keyboard focus chain. Both serve tests/unit/test_gui_a11y.py
and scripts/a11y_report.py, which writes the contrast report in docs/ui/a11y/.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QEventLoop, QModelIndex, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QLabel,
    QLineEdit,
    QListView,
    QScrollArea,
    QWidget,
)

if TYPE_CHECKING:
    from offline_analyzer.interfaces.gui.shell.window import MainWindow

from offline_analyzer.interfaces.gui.theme.tokens import COLOR, RAMP, contrast_ratio, token_items

#: WCAG 2 AA: 4.5:1 for text, 3:1 for large text (24 pixels, or 18.66 pixels bold).
NORMAL, LARGE = 4.5, 3.0


@dataclass(frozen=True)
class ContrastPair:
    where: str  # the screen or state it was measured on
    kind: str  # Label, Button, cell, ...
    text: str
    foreground: str  # #RRGGBB as drawn
    background: str
    ratio: float
    needed: float

    @property
    def passes(self) -> bool:
        return self.ratio >= self.needed

    @property
    def tokens(self) -> str:
        """The pair in token names, where the colours are tokens."""
        return f"{token_name(self.foreground)} on {token_name(self.background)}"


_NAMES: dict[str, str] = {}


def token_name(colour: str) -> str:
    if not _NAMES:
        for name, value in [*token_items(RAMP), *token_items(COLOR)]:
            if len(str(value)) == 7:
                _NAMES[str(value).upper()] = name
    return _NAMES.get(colour.upper(), colour.upper())


def _colours(image: QImage) -> Counter[int]:
    counts: Counter[int] = Counter()
    for y in range(image.height()):
        for x in range(image.width()):
            counts[image.pixel(x, y)] += 1
    return counts


def measure(image: QImage) -> tuple[str, str, float] | None:
    """(text colour, background, ratio) for an image of text, or None for one with
    nothing in it. Anti-aliased edges are lighter than the text itself, so the
    darkest-against-the-background colour seen at least twice is the text's."""
    counts = _colours(image)
    if len(counts) < 2:
        return None
    background = QColor.fromRgb(counts.most_common(1)[0][0]).name().upper()
    best, ratio = None, 1.0
    for rgb, seen in counts.items():
        if seen < 2:
            continue
        colour = QColor.fromRgb(rgb).name().upper()
        r = contrast_ratio(colour, background)
        if r > ratio:
            best, ratio = colour, r
    return None if best is None else (best, background, ratio)


def _large(widget: QWidget) -> bool:
    font = widget.font()
    size = font.pixelSize() if font.pixelSize() > 0 else font.pointSizeF() * 96 / 72
    return size >= 24 or (size >= 18.66 and font.weight() >= 600)


def shown_part(widget: QWidget, window: QWidget) -> QRect | None:
    """The part of `widget` on screen, in window coordinates: a widget scrolled out of
    its viewport is "visible" to Qt and not to anyone looking."""
    region = widget.visibleRegion().boundingRect()
    if region.width() < 4 or region.height() < 4:
        return None
    return QRect(widget.mapTo(window, region.topLeft()), region.size())


def contrast_pairs(window: QWidget, where: str) -> list[ContrastPair]:
    """Every visible, enabled text in `window`, measured. Disabled controls are left
    out, as WCAG leaves them out: their faintness is how they say so."""
    QApplication.processEvents()
    shot = window.grab().toImage()
    pairs: list[ContrastPair] = []

    def add(kind: str, text: str, rect: QRect, needed: float) -> None:
        # A lone dash or dot is a line one pixel thick, greyed by anti-aliasing whatever
        # its colour; that colour is its row's, measured where the row has words.
        if not any(c.isalnum() for c in text):
            return
        measured = measure(shot.copy(rect))
        if measured is not None:
            pairs.append(ContrastPair(where, kind, text[:60], *measured, needed))

    widgets: list[QWidget] = [
        *window.findChildren(QLabel),
        *window.findChildren(QAbstractButton),
        *window.findChildren(QLineEdit),
    ]
    for widget in widgets:
        if not widget.isVisibleTo(window) or not widget.isEnabled():
            continue
        if isinstance(widget, QLineEdit):
            text = widget.text() or widget.placeholderText()
        else:
            text = widget.text()  # type: ignore[attr-defined]
        if not text.strip():
            continue
        rect = shown_part(widget, window)
        # Less than half in view, a control shows its edge and not its text, which is
        # centred: measuring that sliver measures the border.
        if rect is not None and rect.height() * 2 >= widget.height():
            add(type(widget).__name__, text, rect, LARGE if _large(widget) else NORMAL)

    for view in window.findChildren(QAbstractItemView):
        if not view.isVisibleTo(window) or not view.isEnabled():
            continue
        model = view.model()
        if model is None:
            continue
        viewport = view.viewport()
        columns = 1 if isinstance(view, QListView) else model.columnCount(QModelIndex())
        for row in range(model.rowCount(QModelIndex())):
            for column in range(columns):
                index = model.index(row, column)
                text = index.data(Qt.ItemDataRole.DisplayRole)
                if text is None or not str(text).strip():
                    continue  # a pill or checkbox is painted, and a control, not text
                cell = view.visualRect(index).intersected(viewport.rect())
                # Not the rule under the row, and only what is in view.
                cell = cell.adjusted(0, 0, 0, -2)
                if cell.width() < 4 or cell.height() < 4:
                    continue
                add(
                    "cell",
                    str(text),
                    QRect(viewport.mapTo(window, cell.topLeft()), cell.size()),
                    NORMAL,
                )
    return pairs


def tab_stops(window: QWidget, limit: int = 400) -> list[QWidget]:
    """The widgets Tab visits from the current focus, in order, until it comes round."""
    seen: list[QWidget] = []
    start = QApplication.focusWidget()
    for _ in range(limit):
        widget = QApplication.focusWidget()
        if widget is not None and widget is not start and widget in seen:
            break
        if widget is not None and widget not in seen:
            seen.append(widget)
        window.focusNextPrevChild(True)
        QApplication.processEvents()
    return seen


def name_of(widget: QWidget) -> str:
    """What a screen reader announces: the accessible name, else the visible text."""
    name = widget.accessibleName()
    if name:
        return name
    text = getattr(widget, "text", None)
    return text() if callable(text) else ""


__all__ = [
    "LARGE",
    "NORMAL",
    "ContrastPair",
    "clipped_text",
    "contrast_pairs",
    "demo_states",
    "measure",
    "name_of",
    "shown_part",
    "tab_stops",
    "token_name",
]


# --- the states worth measuring ---------------------------------------------------------


def _wait(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _until(ready: Callable[[], bool], limit_ms: int = 10_000) -> None:
    waited = 0
    while not ready() and waited < limit_ms:
        _wait(50)
        waited += 50
    _wait(150)  # the layout settles after the state lands


def demo_states(window: MainWindow) -> Iterator[tuple[str, QWidget]]:
    """Drive the demo through the states that put text on a background of its own:
    each screen, an open document's tabs, results with a selected and a hovered row,
    a finished import, banners, a toast and the dialogs. Yields (state, the window
    or dialog to measure) once each state has settled."""
    from offline_analyzer.interfaces.gui.demo_data import DEMO_FOLDER
    from offline_analyzer.interfaces.gui.screens.entities import EditEntityDialog
    from offline_analyzer.interfaces.gui.screens.ids import ScreenId
    from offline_analyzer.interfaces.gui.screens.settings import SummaryLanguageDialog
    from offline_analyzer.interfaces.gui.widgets import DataTable, Toast

    for screen in ScreenId:
        window.go(screen)
        _until(lambda: window.current_screen().state.name != "LOADING")
        yield screen.name.lower(), window

    documents = window.documents_screen
    window.open_document("demo-audit", 41)  # a scanned page with doubtful words
    _until(lambda: documents.tabs.current() == "Text")
    yield "documents: text with doubtful words", window
    for tab in ("Summary", "Entities"):
        documents.tabs.set_current(tab)
        _wait(200)
        yield f"documents: {tab.lower()}", window

    search = window.search_screen
    window.go(ScreenId.SEARCH)
    search.search_for("indemnity")
    _until(lambda: not search.searching and bool(search._results))
    yield "search: results, one selected", window

    window.go(ScreenId.DOCUMENTS)
    _wait(200)
    tables = [t for t in window.documents_screen.findChildren(DataTable) if t.isVisibleTo(window)]
    for table in tables:
        table.hover_row = 1
        table.viewport().update()
    yield "documents: a hovered row", window
    for table in tables:
        table.hover_row = -1

    window.go(ScreenId.IMPORT)
    window.start_import(DEMO_FOLDER)
    _until(lambda: not window._importing(), 30_000)
    yield "import: finished, with a protected file", window

    entities = window.entities_screen
    window.go(ScreenId.ENTITIES)
    _until(lambda: entities.duplicate_banner is not None)
    yield "entities: possible-duplicate banner", window

    window.go(ScreenId.SETTINGS)
    _wait(300)
    settings = window.settings_screen
    for scroll in settings.findChildren(QScrollArea):
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
    _wait(200)
    yield "settings: preferences", window

    Toast.show_in(window, "Saved changes on page 41.", undo=lambda: None)
    _wait(200)
    yield "a toast", window
    for toast in window.findChildren(Toast):
        toast.dismiss()

    dialog = SummaryLanguageDialog(settings.preferences().summary_languages, window)
    dialog.show()
    _wait(200)
    yield "summary-language pop-up", dialog
    dialog.close()

    editor = EditEntityDialog("Noura Al-Sabah", "PERSON", window)
    editor.show()
    _wait(200)
    yield "edit-entity pop-up", editor
    editor.close()


# --- text that does not fit ---------------------------------------------------------------


def clipped_text(window: QWidget) -> list[str]:
    """Every visible label or button shorter or narrower than its text needs -- the
    check tests/unit/test_gui_layout.py makes at 100%, for other scale factors. A
    pixel of rounding either way is not a crop."""
    found = []
    for widget in [*window.findChildren(QAbstractButton), *window.findChildren(QLabel)]:
        text = widget.text()  # type: ignore[attr-defined]
        if not widget.isVisible() or not text:
            continue
        wraps = isinstance(widget, QLabel) and widget.wordWrap()
        tall = widget.heightForWidth(widget.width()) if wraps else widget.sizeHint().height()
        capped = widget.minimumHeight() == widget.maximumHeight()
        if not capped and widget.height() + 1 < tall:
            found.append(f"{text[:40]!r}: {widget.height()} of {tall}px tall")
        if wraps or getattr(widget, "elides", False):
            continue
        if widget.width() + 1 < widget.sizeHint().width():
            found.append(f"{text[:40]!r}: {widget.width()} of {widget.sizeHint().width()}px")
    return sorted(set(found))
