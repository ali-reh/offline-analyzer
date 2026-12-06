"""The theme applied to real widgets. Skipped when the gui extra is not installed."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QApplication,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.focus import _Ring
from offline_analyzer.interfaces.gui.theme.fonts import font
from offline_analyzer.interfaces.gui.theme.gallery import TokenGallery
from offline_analyzer.interfaces.gui.theme.tokens import (
    COLOR,
    DARK_COLORS,
    FOCUS,
    METRIC,
    TYPE,
    Colors,
)


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


def test_gallery_builds_and_shows(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    gallery = TokenGallery()
    qtbot.addWidget(gallery)
    gallery.show()
    qtbot.waitExposed(gallery)
    assert "Rendering at" in gallery._scale.text()


def test_controls_come_out_at_token_heights(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    primary = QPushButton("Import")
    primary.setProperty("variant", "primary")
    secondary = QPushButton("Cancel")
    field = QLineEdit()
    for widget in (primary, secondary, field):
        layout.addWidget(widget)
    host.show()
    qtbot.waitExposed(host)

    assert primary.height() == METRIC.button_primary
    assert secondary.height() == METRIC.button_secondary
    assert field.height() == METRIC.input


def test_tabular_font_turns_on_tnum(themed: QApplication) -> None:
    from PySide6.QtGui import QFont

    assert font(TYPE.body, tabular=True).featureValue(QFont.Tag("tnum")) == 1
    assert not font(TYPE.body).isFeatureSet(QFont.Tag("tnum"))


def test_focus_ring_surrounds_a_keyboard_focused_control(
    themed: QApplication,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    pad = METRIC.screen_padding
    layout.setContentsMargins(pad, pad, pad, pad)
    first, second = QPushButton("First"), QPushButton("Second")
    layout.addWidget(first)
    layout.addWidget(second)
    host.show()
    qtbot.waitExposed(host)
    host.activateWindow()
    qtbot.waitUntil(host.isActiveWindow)  # focus given to an inactive window comes later

    second.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(lambda: second.hasFocus())

    rings = [ring for ring in host.findChildren(_Ring) if ring.isVisible()]
    assert len(rings) == 1
    grow = FOCUS.offset + FOCUS.width
    assert rings[0].geometry() == second.geometry().adjusted(-grow, -grow, grow, grow)

    second.clearFocus()
    assert not any(ring.isVisible() for ring in host.findChildren(_Ring))

    # Focus the app gives, or a click gives, draws no square (Ali, 2026-11-09: a square
    # around "File" with no Tab pressed).
    first.setFocus(Qt.FocusReason.OtherFocusReason)
    qtbot.waitUntil(lambda: first.hasFocus())
    assert not any(ring.isVisible() for ring in host.findChildren(_Ring))
    second.setFocus(Qt.FocusReason.MouseFocusReason)
    qtbot.waitUntil(lambda: second.hasFocus())
    assert not any(ring.isVisible() for ring in host.findChildren(_Ring))


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["gui", "--demo", "nope"], "Unknown gallery"),
        (["gui", "tokens"], "gui --demo tokens"),
    ],
)
def test_gui_command_refuses_what_it_cannot_open(args: list[str], message: str) -> None:
    from typer.testing import CliRunner

    from offline_analyzer.interfaces.cli.main import app

    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert message in result.output


def test_the_dark_theme_reaches_the_palette_and_the_sheet(qapp: QApplication) -> None:
    # The title bar is the platform's: offscreen has none, so it is not asserted here.
    try:
        apply_theme(qapp, "dark")
        assert COLOR.surface == DARK_COLORS.surface
        window = qapp.palette().color(QPalette.ColorRole.Window).name().upper()
        assert window == DARK_COLORS.ground
        assert DARK_COLORS.surface in qapp.styleSheet()
    finally:
        apply_theme(qapp)
    assert Colors() == COLOR


def test_a_new_theme_reaches_what_is_already_on_screen(qapp: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Switched in Settings, the theme restyles the open window: the icons kept as
    pixmaps, the search marks written into a label's HTML, the marks on a page."""
    from offline_analyzer.interfaces.gui.theme.tokens import DARK_RAMP, Ramp
    from offline_analyzer.interfaces.gui.widgets import Icon, IconLabel, Label
    from offline_analyzer.interfaces.gui.widgets.page_view import PageView

    apply_theme(qapp)
    holder = QWidget()
    column = QVBoxLayout(holder)
    mark = IconLabel(Icon.WARNING, COLOR.text_muted, METRIC.status_dot * 2)
    label = Label("rent is due")
    label.set_marks([(0, 4)])
    page = PageView()
    page.show_text("rent is due")
    page.mark([(0, 4)])
    for widget in (mark, label, page):
        column.addWidget(widget)
    qtbot.addWidget(holder)
    holder.show()

    def icon_colors() -> set[str]:
        image = mark.pixmap().toImage()
        return {
            image.pixelColor(x, y).name().upper()
            for x in range(image.width())
            for y in range(image.height())
            if image.pixelColor(x, y).alpha() == 255
        }

    def first_mark() -> str:
        cursor = page.textCursor()
        cursor.setPosition(1)
        return cursor.charFormat().background().color().name().upper()

    assert Colors().text_muted in icon_colors()
    assert Ramp().accent_300 == first_mark()  # the hit the reader is on
    try:
        apply_theme(qapp, "dark")
        assert DARK_COLORS.text_muted in icon_colors()
        assert Colors().text_muted not in icon_colors()
        assert DARK_COLORS.highlight in label.text()
        assert DARK_RAMP.accent_300 == first_mark()
    finally:
        apply_theme(qapp)
    assert Colors().text_muted in icon_colors()
