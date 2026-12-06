"""Settings → Memory (Ali, 2026-11-09: "list the assistant's memory and the user chooses
what to forget ... remove answers in tools and add memory so the user can add and delete
memory"): what it remembers about the person, added and deleted one by one; the answers it
recorded, forgotten one by one; the chat filling a document from it and keeping what is
answered in its questions."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("PySide6")

from offline_analyzer.core.models import ProfileEntry
from offline_analyzer.interfaces.gui.screens.chat_actions import (
    _remembered_details,
    remember_details,
)
from offline_analyzer.interfaces.gui.shell.topbar import MENUS


@pytest.fixture(scope="module")
def themed(qapp):  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.theme.apply import apply_theme

    apply_theme(qapp)
    return qapp


class _Profile:
    def __init__(self) -> None:
        self.saved: dict[str, ProfileEntry] = {}

    def entries(self) -> list[ProfileEntry]:
        return list(self.saved.values())

    def set(self, key: str, label: str, value: Any) -> ProfileEntry:
        entry = ProfileEntry(key=key, label=label, value=value)
        self.saved[key] = entry
        return entry

    def delete(self, key: str) -> bool:
        return self.saved.pop(key, None) is not None


class _Services:
    def __init__(self) -> None:
        self.user_profile = _Profile()


def test_details_answered_in_the_box_are_remembered_and_a_no_is_not() -> None:
    services = _Services()
    kept = remember_details(
        services,
        "My details:\n- Full name: Ali Darwish\n- Email: alidarwish1221@gmail.com\n"
        "- Links: no links\n- Summary: a long text that is not a detail of his own",
    )
    assert kept == ["Full name", "Email"]
    assert {e.key for e in services.user_profile.entries()} == {"full_name", "email"}


def test_a_document_is_filled_from_what_is_remembered() -> None:
    services = _Services()
    services.user_profile.set("full_name", "Full name", "Ali Darwish")
    services.user_profile.set("email", "Email", "alidarwish1221@gmail.com")
    said = _remembered_details(services, [("full_name", ""), ("phone", ""), ("email", "")])
    assert said == "My details:\n- full_name: Ali Darwish\n- email: alidarwish1221@gmail.com"
    assert _remembered_details(services, [("phone", "")]) == ""


def test_tools_has_memory() -> None:
    tools = dict(MENUS)["Tools"]
    assert "memory" in [e.command for e in tools if e is not None]


def test_the_memory_tab_adds_deletes_and_forgets_one_answer(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.core.models import ChatTrace, ChatTurn
    from offline_analyzer.interfaces.gui.demo_data import demo_services
    from offline_analyzer.interfaces.gui.shell.window import MainWindow

    window = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(window)
    services = window.services
    assert services.user_profile is not None and services.chats is not None
    window.run_command("memory")
    screen = window.settings_screen
    assert screen.tabs.current() == "Memory"
    assert "Answers" not in screen._tab_pages

    screen.memory_what.setText("LinkedIn")
    screen.memory_value.setText("linkedin.com/in/alidarwish")
    screen.remember_button.click()
    entry = next(e for e in services.user_profile.entries() if e.label == "LinkedIn")
    assert entry.value == "linkedin.com/in/alidarwish"
    screen.forget_remembered(entry.key)
    assert not any(e.label == "LinkedIn" for e in services.user_profile.entries())

    chats = services.chats
    session = chats.create_session()
    kept, gone = [], []
    for question in ("Rent?", "Deposit?"):
        chats.append(session.id, ChatTurn(role="user", content=question))
        seq = chats.append(session.id, ChatTurn(role="assistant", content="4500."), ChatTrace())
        (kept if question == "Rent?" else gone).append(seq)
    screen.show_recorded()
    screen.forget_one(gone[0])  # only the one chosen
    left = [a.message_seq for a in chats.recorded_answers()]
    assert kept[0] in left and gone[0] not in left
