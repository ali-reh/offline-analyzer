"""Bundled stroke icons, tinted from the tokens and drawn sharp at any scale.

    button.setIcon(icon(Icon.SEARCH))
    label.setPixmap(icon_pixmap(Icon.WARNING, COLOR.warning_fg, ICON.banner, dpr))

The engine re-renders the SVG at the exact size and device pixel ratio Qt asks for,
so an icon is crisp at 125% instead of a 100% bitmap stretched to fit. A disabled
control greys its icon without being told.
"""

from __future__ import annotations

from enum import StrEnum
from functools import cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPixmap, QShowEvent
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QWidget

from offline_analyzer.config.paths import package_root
from offline_analyzer.interfaces.gui.theme.tokens import COLOR, ICON, live


class Icon(StrEnum):
    ADD = "add"
    ACTIVITY = "activity"
    ARROW_RIGHT = "arrow-right"
    ATTACH = "attach"
    BRUSH = "brush"
    CHAT = "chat"
    CHECK = "check"
    CHEVRON_DOWN = "chevron-down"
    CHEVRON_LEFT = "chevron-left"
    CHEVRON_RIGHT = "chevron-right"
    CLOCK = "clock"
    CLOSE = "close"
    DOCUMENT = "document"
    DUPLICATE = "duplicate"
    ENTITIES = "entities"
    ERROR = "error"
    EXPORT = "export"
    FOLDER = "folder"
    FOLDER_OPEN = "folder-open"
    ID_CARD = "id-card"
    IMPORT = "import"
    INFO = "info"
    LIST = "list"
    MORE = "more"
    NO_NETWORK = "no-network"
    OVERVIEW = "overview"
    PEN = "pen"
    SEARCH = "search"
    SEARCH_EMPTY = "search-empty"
    SEND = "send"
    SETTINGS = "settings"
    SPARKLE = "sparkle"
    SPINNER = "spinner"
    TEMPLATE = "template"
    THUMBS_DOWN = "thumbs-down"
    THUMBS_UP = "thumbs-up"
    UNDO = "undo"
    WARNING = "warning"


def icons_dir() -> Path:
    return package_root() / "interfaces" / "gui" / "resources" / "icons"


@cache
def _source(name: Icon) -> str:
    return (icons_dir() / f"{name.value}.svg").read_text(encoding="utf-8")


@cache
def _renderer(name: Icon, color: str, stroke: float) -> QSvgRenderer:
    svg = _source(name).replace("currentColor", color)
    svg = svg.replace('stroke-width="2"', f'stroke-width="{stroke:g}"')
    return QSvgRenderer(QByteArray(svg.encode("utf-8")))


def _stroke_for(size: int) -> float:
    return ICON.stroke_light if size >= ICON.empty else ICON.stroke


def icon_pixmap(name: Icon, color: str, size: int, dpr: float = 1.0) -> QPixmap:
    """A pixmap for a QLabel. Pass the widget's devicePixelRatioF() for a sharp result."""
    pixmap = QPixmap(QSize(round(size * dpr), round(size * dpr)))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    _renderer(name, live(color), _stroke_for(size)).render(painter, QRectF(pixmap.rect()))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


class _SvgEngine(QIconEngine):
    def __init__(self, name: Icon, color: str) -> None:
        super().__init__()
        self._name, self._color = name, color

    def _color_for(self, mode: QIcon.Mode) -> str:
        return COLOR.text_subtle if mode == QIcon.Mode.Disabled else self._color

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        size = min(rect.width(), rect.height())
        renderer = _renderer(self._name, live(self._color_for(mode)), _stroke_for(size))
        renderer.render(painter, QRectF(rect))

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        return self.scaledPixmap(size, mode, state, 1.0)

    def scaledPixmap(
        self, size: QSize, mode: QIcon.Mode, state: QIcon.State, scale: float
    ) -> QPixmap:
        side = min(size.width(), size.height())
        return icon_pixmap(self._name, self._color_for(mode), side, scale)

    def clone(self) -> QIconEngine:
        return _SvgEngine(self._name, self._color)


def icon(name: Icon, color: str | None = None) -> QIcon:
    return QIcon(_SvgEngine(name, color or COLOR.text))


class IconLabel(QLabel):
    """A bare icon, re-rendered when the window moves to a screen with another scale."""

    def __init__(self, name: Icon, color: str, size: int, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._name, self._color, self._size = name, color, size
        self.setFixedSize(size, size)
        self._render()

    def _render(self) -> None:
        color = self._color if self.isEnabled() else COLOR.text_subtle
        self.setPixmap(icon_pixmap(self._name, color, self._size, self.devicePixelRatioF()))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.DevicePixelRatioChange, QEvent.Type.EnabledChange):
            self._render()

    def retheme(self) -> None:
        """Drawn again in the new theme: a pixmap does not follow it by itself."""
        self._render()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._render()
