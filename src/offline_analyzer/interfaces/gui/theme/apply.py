from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from offline_analyzer.interfaces.gui.theme.focus import FocusRing
from offline_analyzer.interfaces.gui.theme.fonts import font
from offline_analyzer.interfaces.gui.theme.stylesheet import build_stylesheet
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, TYPE, use_theme

#: What `gui.theme` may say. "system" is Windows' own light or dark setting.
THEMES = ("system", "light", "dark")


def apply_theme(app: QApplication, theme: str = "light") -> None:
    """Style the whole application: once after creating the QApplication, and again
    whenever the theme changes, which restyles every window already open.

    Fusion is the base style because the native Windows 11 style draws some controls
    itself and ignores parts of a stylesheet, which would make the tokens a suggestion.
    """
    hints = app.styleHints()
    hints.unsetColorScheme()  # back to Windows' own, which is what "system" reads
    dark = is_dark(app, theme)
    use_theme(dark=dark)
    # Also what Windows draws the title bar in, so a dark window gets a dark frame.
    hints.setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    app.setStyle("Fusion")
    app.setPalette(_palette())
    body = font(TYPE.body)
    app.setFont(body)
    # Windows gives these classes their own system font (9pt Segoe UI), which wins
    # over the application font, so tables and menus came out smaller than the rest.
    for widget_class in _PLATFORM_FONT_CLASSES:
        # PySide's stub says bytes; the binding itself only accepts str.
        app.setFont(body, widget_class)  # type: ignore[arg-type]
    app.setStyleSheet(build_stylesheet())
    # Safe to call again (tests do): a second ring would draw twice around each control.
    if app.findChild(FocusRing) is None:
        FocusRing(app)
    # A change of theme while the app runs: the stylesheet and the palette restyle every
    # widget, and whatever paints reads the tokens again. What kept colors of its own --
    # an icon's pixmap, a search mark -- has a `retheme` that makes it again.
    for widget in app.allWidgets():
        if not isinstance(widget, QWidget):
            continue  # destroyed while the list is walked: no widget any more
        retheme = getattr(widget, "retheme", None)
        if callable(retheme):
            retheme()
        widget.update()


def is_dark(app: QApplication, theme: str) -> bool:
    """Whether `theme` comes out dark on this machine: for "system", whether Windows
    is set to dark apps."""
    if theme == "system":
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return theme == "dark"


_PLATFORM_FONT_CLASSES = (
    "QAbstractItemView",
    "QListView",
    "QListBox",
    "QHeaderView",
    "QMenu",
    "QMenuBar",
    "QTipLabel",
    "QStatusBar",
    "QMessageBox",
    "QPushButton",
    "QCheckBox",
    "QRadioButton",
    "QToolButton",
    "QComboMenuItem",
    "QComboLineEdit",
)


def _palette() -> QPalette:
    """For whatever the stylesheet does not reach: checkboxes, frames, text cursors."""
    role = QPalette.ColorRole
    palette = QPalette()
    for name, value in (
        (role.Window, COLOR.ground),
        (role.WindowText, COLOR.text),
        (role.Base, COLOR.surface),
        (role.AlternateBase, COLOR.hover),
        (role.Text, COLOR.text),
        (role.PlaceholderText, COLOR.text_subtle),
        (role.Button, COLOR.surface),
        (role.ButtonText, COLOR.text),
        (role.Highlight, COLOR.accent),
        (role.HighlightedText, COLOR.text_on_accent),
        (role.Link, COLOR.accent_strong),  # #007BC0 is under 4.5:1 off pure white
        (role.LinkVisited, COLOR.accent_pressed),
        (role.ToolTipText, COLOR.text_on_accent),
        (role.Mid, COLOR.border_strong),
        (role.Midlight, COLOR.border),
    ):
        palette.setColor(name, QColor(value))
    palette.setColor(QPalette.ColorGroup.Disabled, role.Text, QColor(COLOR.text_subtle))
    palette.setColor(QPalette.ColorGroup.Disabled, role.WindowText, QColor(COLOR.text_subtle))
    palette.setColor(QPalette.ColorGroup.Disabled, role.ButtonText, QColor(COLOR.text_subtle))
    return palette
