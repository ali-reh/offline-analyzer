"""The chat in Claude's design (Ali, 2026-11-05): the sidebar (New chat, Search,
Projects, Artifacts, Customize, Pinned, Recents in a smaller font), projects with
files and instructions, artifacts, and chats named by the AI."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from offline_analyzer.core.models import Artifact
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.tokens import TYPE
from tests.unit.test_gui_chat import QUESTION, _ask, _ask_screen, _window


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    from offline_analyzer.interfaces.gui.theme.apply import apply_theme

    apply_theme(qapp)
    return qapp


class _Namer:
    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    def name(self, question: str, answer: str) -> str:
        self.asked.append((question, answer))
        return "Indemnity clause"


class _Spy:
    """The chat service, watched: what each answer was asked with."""

    def __init__(self, chat: Any) -> None:
        self._chat, self.calls = chat, []

    def ask(self, question: str, **options: Any) -> Any:
        self.calls.append(options)
        return self._chat.ask(question, **{k: v for k, v in options.items() if k != "instructions"})

    def __getattr__(self, name: str) -> Any:
        return getattr(self._chat, name)


def test_the_sidebar_leads_everywhere_in_a_smaller_font(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, demo_services(seconds_per_stage=0.01))
    screen = _ask_screen(window, qtbot)
    bar = screen.sidebar
    words = [
        b.text()
        for b in (
            bar.new_button,
            bar.search_button,
            bar.projects_button,
            bar.artifacts_button,
        )
    ]
    assert words == ["New chat", "Search", "Projects", "Artifacts"]  # no Customize (2026-11-09)
    assert not hasattr(bar, "customize_button")
    assert bar.projects_button.font().pointSizeF() <= TYPE.body.size
    bar.artifacts_button.click()
    assert screen.pages.currentWidget() is screen.artifacts_page
    assert bar.artifacts_button.isChecked()
    bar.new_button.click()
    assert screen.pages.currentWidget() is screen.chat_page
    assert not screen.header.isVisible()  # no screen header: the chat's own title row


def test_search_finds_a_chat_by_its_words(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, demo_services(seconds_per_stage=0.01))
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, QUESTION)
    screen.new_chat()
    _ask(screen, qtbot, "Who signed the Harbourside lease?")
    assert len(screen._sessions) == 2
    screen.sidebar.search_button.click()
    screen.sidebar.search_field.setText("harbourside")  # in the second chat only
    assert [s.title for s in screen._sessions] == ["Who signed the Harbourside lease?"]
    screen.sidebar.search_button.click()  # closed: every chat again
    assert len(screen._sessions) == 2


def test_a_chat_in_a_project_follows_its_files_and_instructions(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    services = demo_services(seconds_per_stage=0.01)
    spy = _Spy(services.chat)
    services = replace(services, chat=spy)
    store = services.chat_projects
    assert store is not None
    document = services.documents.list_all()[0]
    project = store.create("Lease review")
    store.add_documents(project.id, [document.id])
    store.set_instructions(project.id, "Answer in two sentences.")
    store.set_pinned(project.id, True)
    window = _window(qtbot, services)
    screen = _ask_screen(window, qtbot)
    assert [b.text() for b in screen.sidebar.pinned_buttons] == ["Lease review"]
    screen.sidebar.pinned_buttons[0].click()
    assert screen.pages.currentWidget() is screen.project_page
    screen.project_page.new_chat_button.click()
    assert screen.pages.currentWidget() is screen.chat_page
    assert screen.project_label.text() == "Lease review /"
    _ask(screen, qtbot, QUESTION)
    asked = spy.calls[-1]
    assert asked["instructions"] == "Answer in two sentences."
    assert asked["filters"].document_ids == [document.id]
    chats = services.chats
    assert chats is not None
    assert [s.id for s in chats.list_sessions(project_id=project.id)] == [screen._session_id]


def test_a_new_chat_is_named_by_the_ai_after_its_first_answer(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    namer = _Namer()
    services = replace(demo_services(seconds_per_stage=0.01), namer=namer)
    window = _window(qtbot, services)
    screen = _ask_screen(window, qtbot)
    _ask(screen, qtbot, QUESTION)
    qtbot.waitUntil(lambda: screen.chat_title.text() == "Indemnity clause", timeout=5000)
    assert namer.asked[0][0] == QUESTION and namer.asked[0][1]
    assert screen._sessions[0].label == "Indemnity clause"
    _ask(screen, qtbot, "and who signed it?")
    assert len(namer.asked) == 1  # named once


def test_artifacts_show_what_the_chats_made_as_cards(themed, qtbot, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Ali (2026-11-05): every document made, in Artifacts, as Claude shows them; a
    click shows it beside the chat. A version replaced by a newer one, and a template,
    are not cards."""
    services = demo_services(seconds_per_stage=0.01)
    store = services.chat_projects
    assert store is not None
    deck = tmp_path / "Q3 results.pptx"
    deck.write_bytes(b"pptx")
    old = tmp_path / "Greeting.docx"
    old.write_bytes(b"docx")
    store.add_artifact(Artifact(kind="document", title="Q3 results", path=deck))
    store.add_artifact(Artifact(kind="document", title="Greeting", path=old))
    store.supersede(old)
    store.add_artifact(Artifact(kind="template", title="Invoice", template_id="t-1"))
    opened: list[Any] = []
    services = replace(services, open_file=lambda path: opened.append(path) or True)
    window: MainWindow = _window(qtbot, services)
    screen = _ask_screen(window, qtbot)
    screen.sidebar.artifacts_button.click()
    page = screen.artifacts_page
    assert screen.pages.currentWidget() is page
    assert [card.item.title for card in page.cards] == ["Q3 results"]
    assert page.cards[0].meta.text().startswith("Presentation · PPTX")
    page.set_filter("Documents")
    assert page.cards == []
    page.set_filter("All")
    qtbot.mouseClick(page.cards[0], Qt.MouseButton.LeftButton)
    assert screen.pages.currentWidget() is screen.chat_page
    assert screen.file_panel.isVisible() and screen.file_panel.path == deck
    assert screen._current_file == deck  # what the chat changes next
    screen.file_panel.open_button.click()
    assert opened == [deck]


def test_make_something_new_begins_the_request(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = _window(qtbot, demo_services(seconds_per_stage=0.01))
    screen = _ask_screen(window, qtbot)
    screen.show_page("artifacts")
    screen.artifacts_page.make_buttons["docx"].click()
    assert screen.pages.currentWidget() is screen.chat_page
    assert screen.field.text() == "Write a Word document about "


def test_a_new_chat_is_titled_new_chat_not_the_last_one(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Ali (2026-11-09): opening a new chat showed the last chat's title over it."""
    window = _window(qtbot, demo_services(seconds_per_stage=0.01))
    screen = _ask_screen(window, qtbot)
    screen.chat_title.setText("Lease questions")
    screen._session_id = "an-old-chat"
    screen.new_chat()
    assert screen.chat_title.text() == "New chat"


def test_choice_buttons_wrap_and_keep_their_words(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Ali's screenshot (2026-11-05): six template names in one row, each cut at both
    ends. Now each is as wide as its words, and they wrap onto more lines."""
    from PySide6.QtWidgets import QPushButton

    from offline_analyzer.interfaces.gui.screens.chat_actions import ActionCard
    from offline_analyzer.interfaces.gui.widgets.icons import Icon

    names = [
        "CV",
        "Python AI Project Proposal",
        "Template_InternshipReport_2026",
        "تقرير عن التنوع السكاني في لبنان",
        "C++ Project Template",
        "Java Project Proposal",
        "A template whose name is much longer than any button should be",
    ]
    card = ActionCard(Icon.DOCUMENT, "Write a document", "Which template?")
    card.choices(names, "", lambda _: None)
    qtbot.addWidget(card)
    card.resize(640, 400)
    card.show()
    qtbot.waitExposed(card)
    buttons = [b for b in card.findChildren(QPushButton) if b.property("choice")]

    for button in buttons:
        words = button.fontMetrics().horizontalAdvance(button.text())
        assert button.width() >= words, button.text()
    assert len({b.y() for b in buttons}) > 1  # onto a second line
    long = buttons[-1]
    assert long.text().endswith("…") and long.toolTip() == names[-1]
    assert long.accessibleName() == names[-1]


def test_the_chat_name_has_the_row_to_itself(themed, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Ali's screenshot: "Lease rent for 20…" with the row empty beside it."""
    window = _window(qtbot, demo_services(seconds_per_stage=0.01))
    screen = _ask_screen(window, qtbot)
    title = "Lease rent for 2024 and the deposit returned in March"
    screen.chat_title.setText(title)
    qtbot.wait(50)

    assert screen.chat_title.width() >= screen.chat_title.fontMetrics().horizontalAdvance(title)
    assert not screen.project_label.isVisible()
