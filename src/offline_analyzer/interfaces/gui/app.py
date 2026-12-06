"""Start the Qt application. The CLI's `gui` command is the only caller.

gui                   the app, on this machine's library
gui --demo            the app on demo services: no models, OCR or database
gui --demo tokens     the design-token gallery
gui --demo components the component gallery
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QApplication, QMainWindow, QVBoxLayout, QWidget

from offline_analyzer.config.paths import resolve
from offline_analyzer.config.preferences import Preferences
from offline_analyzer.config.settings import get_settings
from offline_analyzer.interfaces.gui.i18n import install, language
from offline_analyzer.interfaces.gui.services import AppServices, from_container
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.tokens import METRIC
from offline_analyzer.interfaces.gui.widgets import (
    Action,
    BannerKind,
    Card,
    EmptyState,
    Icon,
    InlineBanner,
)
from offline_analyzer.interfaces.gui.widgets.skeleton import Shape, Skeleton
from offline_analyzer.interfaces.gui.workers import run_in_background

if TYPE_CHECKING:
    from offline_analyzer.bootstrap import Container

#: `--demo` with no name.
APP_DEMO = "app"


def _token_gallery() -> QWidget:
    from offline_analyzer.interfaces.gui.theme.gallery import TokenGallery

    return TokenGallery()


def _component_gallery() -> QWidget:
    from offline_analyzer.interfaces.gui.widgets.gallery import ComponentGallery

    return ComponentGallery()


def _demo_app() -> QWidget:
    from offline_analyzer.interfaces.gui.demo_data import demo_services

    return MainWindow(demo_services())


DEMOS: dict[str, Callable[[], QWidget]] = {
    APP_DEMO: _demo_app,
    "tokens": _token_gallery,
    "components": _component_gallery,
}


def run(demo: str | None = None) -> int:
    """Open the app (or one demo) and block until it closes. Returns Qt's exit code."""
    app = QApplication.instance() or QApplication(sys.argv[:1])
    assert isinstance(app, QApplication)
    app.setApplicationName("Offline Analyzer")
    apply_theme(app, _theme())
    install(_language())  # before any window: every text it sets is translated
    if demo is not None:
        window = DEMOS[demo]()
        window.show()
        return app.exec()
    session = _Session(app)
    session.start()
    return app.exec()


class _Session:
    """The one window and the services behind it.

    Saved preferences are put to use in place, while everything stays open: the
    services read their settings as they work, so changing those settings is the whole
    of it (bootstrap.apply_preferences), and a new theme restyles the window already on
    screen. Only a new data folder waits, while work is running in the old one.
    """

    def __init__(
        self,
        app: QApplication,
        build: Callable[[], object] | None = None,
        services_for: Callable[..., AppServices] = from_container,
        apply_to: Callable[..., bool] | None = None,
    ) -> None:
        self._app = app
        self._build = build or _build
        self._services_for = services_for
        self._apply_to = apply_to or _apply_preferences
        self.window: QWidget | None = None
        self.container: Container | None = None

    def start(self) -> None:
        self._show(_Starting(self._build, self._opened))

    def _opened(self, container: object) -> None:
        self.container = container  # type: ignore[assignment]
        self._show(MainWindow(self._services_for(container, apply_preferences=self.apply)))

    def apply(self, preferences: Preferences) -> str | None:
        """Use `preferences` now. Returns what has to wait for the next start, if
        anything: a new data folder, while work is running in the current one."""
        window, container = self.window, self.container
        assert isinstance(window, MainWindow) and container is not None
        settings = container.settings
        retheme = preferences.theme != settings.gui.theme
        moving = resolve(Path(preferences.data_folder)) != settings.paths.data
        wait = moving and window.busy()
        moved = self._apply_to(container, preferences, move_library=not wait)
        if retheme:
            apply_theme(self._app, preferences.theme)
        if moved:
            window.library_changed(str(settings.paths.data))
        if wait:
            return (
                "Work is running in the current library, so the new data folder is "
                "used the next time Offline Analyzer starts. Everything else is in use now."
            )
        if preferences.language != language():
            return (
                "The new interface language is used the next time Offline Analyzer "
                "starts. Everything else is in use now."
            )
        return None

    def _show(self, window: QWidget) -> None:
        old = self.window
        if old is not None:
            window.setGeometry(old.geometry())
        window.show()
        self.window = window
        if old is not None:
            old.close()
            old.deleteLater()


class _Starting(QMainWindow):
    """Shown while the real application is built, which loads models and can take a
    while; replaced by the main window, or by the reason it could not start."""

    def __init__(
        self,
        build: Callable[[], object],
        opened: Callable[[object], None],
    ) -> None:
        super().__init__()
        self._build, self._opened = build, opened
        self.setWindowTitle("Offline Analyzer")
        self.setMinimumSize(METRIC.window_min_width, METRIC.window_min_height)
        self.resize(METRIC.window_width, METRIC.window_height)
        # What it is doing, over the shape of the window to come.
        holder = QWidget()
        column = QVBoxLayout(holder)
        pad = METRIC.screen_padding
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(METRIC.section_gap)
        column.addWidget(
            EmptyState(
                Icon.SPINNER,
                "Opening your library",
                "Loading the models can take up to a minute the first time. "
                "Nothing leaves this machine.",
            )
        )
        for shape, count in ((Shape.CARDS, 4), (Shape.ROWS, 5)):
            card = Card()
            card.body.addWidget(Skeleton(shape, count))
            column.addWidget(card)
        column.addStretch(1)
        self.setCentralWidget(holder)
        run_in_background(self._build, on_done=self._opened, on_failed=self._fail, context=self)

    def _fail(self, error: Exception) -> None:
        holder = QWidget()
        column = QVBoxLayout(holder)
        pad = METRIC.screen_padding
        column.setContentsMargins(pad, pad, pad, pad)
        column.addWidget(
            InlineBanner(
                BannerKind.ERROR,
                "Offline Analyzer could not start",
                f"{str(error).rstrip('.')}. The details are in data/logs/offline-analyzer.log.",
                fix=Action("Close", self._quit),
            )
        )
        column.addStretch(1)
        self.setCentralWidget(holder)

    def _quit(self) -> None:
        self.close()


def _language() -> str:
    """The interface language saved in Settings; English when the config does not
    load."""
    from offline_analyzer.core.errors import ConfigurationError

    try:
        return get_settings().gui.language
    except ConfigurationError:
        return "en"


def _theme() -> str:
    """The theme saved in Settings. A config that does not load opens in the light
    one, and _Starting then says what is wrong with it."""
    from offline_analyzer.core.errors import ConfigurationError

    try:
        return get_settings().gui.theme
    except ConfigurationError:
        return "light"


def _apply_preferences(container: object, preferences: Preferences, *, move_library: bool) -> bool:
    from offline_analyzer.bootstrap import Container, apply_preferences

    assert isinstance(container, Container)
    return apply_preferences(container, preferences, move_library=move_library)


def _build() -> object:
    # Imported here: bootstrap pulls in every adapter, which `gui --demo` never needs.
    from offline_analyzer.bootstrap import build_container

    return build_container()
