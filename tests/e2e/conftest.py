"""End-to-end use cases (the 2026-11 redesign): each test does one thing a person does
with the app, through its windows -- the menus across the top, the chat, the screens --
on the demo library, with the file pickers answered by the test.

`App` is the window plus what the test answered and what the app tried to open, so a
test can say "File → Export…, CSV, save" and then look at the folder.

`make_app` builds one with a slower import (`pace`) or with services the demo leaves
out (a model stood in for, a list filler): `make_app(extra=lambda s: {...})` gets the
demo's services and returns the ones to add or replace.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import Toast

pytestmark = pytest.mark.e2e


@dataclass
class App:
    window: MainWindow
    qtbot: object
    folder: Path
    #: Files the app opened or showed in their folder.
    opened: list[Path] = field(default_factory=list)
    shown: list[Path] = field(default_factory=list)
    #: What the file pickers hand back next.
    files: list[Path] = field(default_factory=list)
    #: Every toast ("Done" message) the app showed, oldest first.
    toasts: list[str] = field(default_factory=list)

    @property
    def screen(self) -> ScreenId:
        return self.window.current_screen().screen_id

    @property
    def services(self) -> AppServices:
        return self.window.services

    def menu(self, title: str, command: str) -> None:
        """Open a menu across the top and click one of its entries, as a person does."""
        from PySide6.QtCore import QEvent

        bar = self.window.topbar
        # Resting the pointer on a title opens its menu; a click goes to its screen
        # (Ali, 2026-11-09).
        QApplication.sendEvent(bar.titles[title], QEvent(QEvent.Type.Enter))
        self.qtbot.waitUntil(lambda: bar.open_name == title, timeout=2000)  # type: ignore[attr-defined]
        assert bar.open_name == title, f"{title} did not open"
        entry = next(e for e in bar.drops[title].entries if e.entry.command == command)
        entry.click()
        assert bar.open_name is None
        self.settle()

    def settle(self, timeout: int = 8000) -> None:
        """Until the screen on show has finished loading."""
        qtbot = self.qtbot
        qtbot.waitUntil(  # type: ignore[attr-defined]
            lambda: self.window.current_screen().state is not ScreenState.LOADING,
            timeout=timeout,
        )
        QApplication.processEvents()

    def ask(self, text: str, timeout: int = 15000) -> None:
        """Type in the chat and press Enter; wait for the answer or the card."""
        chat = self.window.chat_screen
        if self.screen is not ScreenId.CHAT:
            self.window.go(ScreenId.CHAT)
        chat.field.setText(text)
        self.qtbot.keyClick(chat.field, Qt.Key.Key_Return)  # type: ignore[attr-defined]
        self.qtbot.waitUntil(lambda: not chat.answering, timeout=timeout)  # type: ignore[attr-defined]
        QApplication.processEvents()

    def _card(self) -> Any:
        from offline_analyzer.interfaces.gui.screens.chat_actions import ActionCard

        QApplication.processEvents()
        cards = [c for c in self.window.chat_screen.findChildren(ActionCard) if c.isVisible()]
        assert cards, "no action card in the chat"
        return cards[-1]

    def _card_buttons(self) -> list[QPushButton]:
        card = self._card()
        return [b for b in card.findChildren(QPushButton) if b.isVisibleTo(card)]

    def card_button(self, text: str) -> QPushButton:
        """A button on the newest action card in the chat."""
        buttons = self._card_buttons()
        found = [b for b in buttons if b.text() == text]
        assert found, f"no {text!r} on the card; it has " + ", ".join(b.text() for b in buttons)
        return found[0]

    def press(self, text: str, timeout: int = 10000) -> None:
        """Wait for a button on the newest card, and click it."""
        self.wait_for(lambda: any(b.text() == text for b in self._card_buttons()), timeout)
        self.card_button(text).click()
        QApplication.processEvents()

    def card_text(self) -> str:
        """What the newest action card says now, its lines joined by " | "."""
        from offline_analyzer.interfaces.gui.widgets import Label

        card = self._card()
        return " | ".join(
            label.text() for label in card.findChildren(Label) if label.isVisibleTo(card)
        )

    def wait_card(self, words: str, timeout: int = 10000) -> str:
        """Until the newest card says `words`; what it says then."""
        self.wait_for(lambda: words in self.card_text(), timeout)
        return self.card_text()

    def answer_text(self) -> str:
        """The newest answer in the chat, as shown."""
        answer = self.window.chat_screen._answer
        assert answer is not None, "no answer in the chat"
        return str(answer.text.text())

    def toast_button(self, text: str) -> QPushButton:
        """A button (Undo) on a toast showing now."""
        QApplication.processEvents()
        for toast in self.window.findChildren(Toast):
            if not toast.isVisible():
                continue
            for button in toast.findChildren(QPushButton):
                if button.text() == text and button.isVisible():
                    return button
        raise AssertionError(f"no toast with {text!r}; toasts said: {self.toasts}")

    def wait_toast(self, words: str, timeout: int = 10000) -> str:
        """Until a toast saying `words` has been shown; the whole of it."""
        self.wait_for(lambda: any(words in said for said in self.toasts), timeout)
        return next(said for said in reversed(self.toasts) if words in said)

    def activate(self) -> None:
        """Keys go to the active window only: after other tests' windows have come and
        gone, wait until this one is it, as before a person types."""
        self.window.raise_()
        self.window.activateWindow()
        self.wait_for(self.window.isActiveWindow, 3000)

    def wait_for(self, check: Callable[[], object], timeout: int = 10000) -> None:
        self.qtbot.waitUntil(check, timeout=timeout)  # type: ignore[attr-defined]


@pytest.fixture(scope="session")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


MakeApp = Callable[..., App]


@pytest.fixture
def make_app(
    themed: QApplication, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> MakeApp:  # type: ignore[no-untyped-def]
    """A window on a fresh demo library. `pace`: seconds each import stage takes (a
    slow import to watch or cancel). `extra`: given the demo's services, the ones to
    add or replace -- a model stood in for, a list filler. Keyword arguments replace
    services outright."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    said: list[str] = []
    real_show = Toast.show_in.__func__  # type: ignore[attr-defined]

    def recording(cls: type[Toast], window: object, message: str, **kwargs: object) -> Toast:
        said.append(message)
        return real_show(cls, window, message, **kwargs)  # type: ignore[no-any-return]

    monkeypatch.setattr(Toast, "show_in", classmethod(recording))

    def make(
        pace: float = 0.01,
        extra: Callable[[AppServices], dict[str, Any]] | None = None,
        **overrides: Any,
    ) -> App:
        holder: dict[str, App] = {}
        services = replace(
            demo_services(seconds_per_stage=pace),
            choose_files=lambda _parent: list(holder["app"].files),
            choose_folder=lambda _parent: out,
            choose_destination=lambda _parent: out,
            open_file=lambda path: holder["app"].opened.append(path) or True,
            show_in_folder=lambda path: holder["app"].shown.append(path) or True,
        )
        if extra is not None:
            services = replace(services, **extra(services))
        if overrides:
            services = replace(services, **overrides)
        window = MainWindow(services)
        qtbot.addWidget(window)
        window.resize(1440, 900)
        window.show()
        qtbot.waitExposed(window)
        running = App(window, qtbot, out, toasts=said)
        holder["app"] = running
        running.settle()
        return running

    return make


@pytest.fixture
def app(make_app: MakeApp) -> App:
    return make_app()
