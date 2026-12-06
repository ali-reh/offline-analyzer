"""Settings & health (refactor.html, "Nothing is lost"): the health checks, the
preferences, what answers record, your saved details, the house style and restyling a
Word file -- reached from Tools, the top bar's icons and the chat."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.settings import CPU, SettingsScreen
from offline_analyzer.interfaces.gui.services import AppServices
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import Button
from offline_analyzer.services.health_service import GRAPH, OCR_MODEL
from tests.e2e.conftest import App, MakeApp

pytestmark = pytest.mark.e2e

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"


def _settings(app: App) -> SettingsScreen:
    assert app.screen is ScreenId.SETTINGS
    return app.window.settings_screen


def _tab(app: App, name: str) -> None:
    """Click one of Settings' tabs, as a person does."""
    screen = _settings(app)
    segments = {segment.text(): segment for segment in screen.tabs.segments()}
    app.qtbot.mouseClick(segments[name], Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]
    assert screen._tab_stack.currentWidget() is screen._tab_pages[name]


def _on_tab(app: App, name: str) -> bool:
    screen = _settings(app)
    return screen._tab_stack.currentWidget() is screen._tab_pages[name]


def _button(widget: QWidget, text: str) -> Button:
    return next(b for b in widget.findChildren(Button) if b.text() == text)


def _health_rows(app: App) -> list[str]:
    app.wait_for(lambda: bool(_settings(app).rows))
    return [row.check.name for row in _settings(app).rows]


def _word_file(tmp_path: Path) -> Path:
    copy = tmp_path / "cv_modern.docx"
    shutil.copyfile(TEMPLATES / "cv_modern.docx", copy)
    return copy


@pytest.fixture
def light_again(themed: QApplication):  # type: ignore[no-untyped-def]
    """A test that switches the theme leaves the app as it found it."""
    yield
    apply_theme(themed)


# --- Settings & health ----------------------------------------------------------------


def test_see_every_health_check_check_one_again_and_everything_again(app: App) -> None:
    app.menu("Tools", "settings")
    screen = _settings(app)
    assert _on_tab(app, "Health")
    assert _health_rows(app) == [c.name for c in app.services.health.check_all().checks]
    assert screen.summary.text() == "1 warning"

    row = next(r for r in screen.rows if r.check.name == GRAPH)
    row.again.click()
    app.wait_for(lambda: next(r for r in screen.rows if r.check.name == GRAPH).checking)
    app.wait_for(lambda: not any(r.checking for r in screen.rows))

    health = app.services.health
    real = health.check_all
    asked: list[bool] = []
    health.check_all = lambda: asked.append(True) or real()  # type: ignore[method-assign]
    _button(screen, "Check everything again").click()
    app.wait_for(lambda: bool(asked))
    app.wait_for(lambda: len(screen.rows) == len(real().checks))


def test_the_health_icon_top_right_says_what_to_fix_and_opens_the_checks(app: App) -> None:
    health = app.window.topbar.health
    app.wait_for(lambda: health.accessibleName() == "Health: 1 thing to fix")
    assert app.window.topbar.health_count.text() == "1"

    health.click()

    assert app.screen is ScreenId.SETTINGS and _on_tab(app, "Health")
    _health_rows(app)
    ocr = next(r for r in _settings(app).rows if r.check.name == OCR_MODEL)
    shown = " ".join(label.text() for label in ocr.findChildren(type(_settings(app).summary)))
    assert "ollama pull qwen2.5vl:7b" in shown  # how to fix it


def test_open_settings_from_the_chat(app: App) -> None:
    app.ask("Open settings")
    assert app.screen is ScreenId.SETTINGS


def test_summary_language_by_document_language_and_add_a_language(app: App) -> None:
    app.menu("Tools", "settings")
    _tab(app, "Preferences")
    screen = _settings(app)
    assert screen.rules_text.text() == (
        "English → English · Arabic → Arabic · French → French · Other languages → English"
    )

    def answer() -> None:
        dialog = screen.summary_dialog
        dialog.add_language("German")
        dialog.targets["German"].setCurrentText("English")
        dialog.targets["Arabic"].setCurrentText("English")
        dialog.save_button.click()

    QTimer.singleShot(0, answer)
    _button(screen._tab_pages["Preferences"], "Edit…").click()

    assert "German → English" in screen.rules_text.text()
    assert "Arabic → English" in screen.rules_text.text()
    screen.save_button.click()
    saved = app.services.preferences.read().summary_languages
    assert saved["German"] == "English" and saved["Arabic"] == "English"
    assert "Restart" in screen.saved_note.text()


def test_choose_gpu_or_cpu_the_ocr_languages_and_the_data_folder(app: App) -> None:
    app.menu("Tools", "settings")
    _tab(app, "Preferences")
    screen = _settings(app)
    assert not screen.save_button.isEnabled()  # nothing changed yet

    screen.gpu.set_current(CPU)
    screen.ocr.set_selected(["Arabic"])
    _button(screen._tab_pages["Preferences"], "Change…").click()  # the folder picker
    assert screen.folder.text() == str(app.folder)
    screen.save_button.click()

    saved = app.services.preferences.read()
    assert saved.use_gpu is False
    assert saved.ocr_languages == ["Arabic"]
    assert saved.data_folder == str(app.folder)
    assert not screen.save_button.isEnabled()


def test_choose_the_theme_and_the_interface_language_in_preferences(app: App) -> None:
    app.menu("Tools", "settings")
    _tab(app, "Preferences")
    screen = _settings(app)
    assert screen.theme.current() == "Match Windows"

    screen.theme.set_current("Dark")
    screen.language.set_current("العربية")
    screen.save_button.click()

    saved = app.services.preferences.read()
    assert (saved.theme, saved.language) == ("dark", "ar")
    assert "Restart" in screen.saved_note.text()


def test_use_the_dark_theme_by_asking_the_chat(app: App, light_again: None) -> None:
    """Done at once, with Undo (Ali, 2026-11-05: "full access onto actions")."""
    before = app.services.preferences.read().theme
    app.ask("Use dark theme")

    assert "Switched to the dark theme." in app.wait_card("Switched")
    assert app.window.settings_screen.theme.current() == "Dark"
    assert app.services.preferences.read().theme == "dark"
    app.press("Undo")
    assert app.services.preferences.read().theme == before


def test_change_language_alone_asks_which(app: App) -> None:
    app.ask("change language")
    assert app.answer_text() == "Which language should the app use?"

    app.press("Arabic")

    assert "laid out again from the next start" in app.wait_card("Switched")
    assert app.services.preferences.read().language == "ar"


def test_switch_the_interface_to_arabic_by_asking_the_chat(app: App) -> None:
    app.ask("Switch to Arabic")

    said = app.wait_card("Switched")
    assert "laid out again from the next start" in said
    assert app.window.settings_screen.language.current() == "العربية"
    assert app.services.preferences.read().language == "ar"


def test_see_what_answers_record_and_forget_it(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    app.ask("What does the indemnity clause say?")
    answer = app.window.chat_screen._answer
    assert answer is not None
    answer.thumbs_up.click()

    app.menu("Tools", "settings")
    _tab(app, "Memory")
    screen = _settings(app)
    assert screen.recorded.text() == "1 answer recorded, 1 rated."

    monkeypatch.setattr(screen, "confirm_forget", lambda answers: False)  # "Keep it"
    screen.forget_button.click()
    assert screen.recorded.text() == "1 answer recorded, 1 rated."

    monkeypatch.setattr(screen, "confirm_forget", lambda answers: True)  # "Forget it"
    screen.forget_button.click()
    assert screen.recorded.text() == "0 answers recorded, 0 rated."
    assert not screen.forget_button.isEnabled()
    assert "Forgot what 1 answer recorded." in app.toasts
    chats = app.services.chats
    assert chats is not None and len(chats.list_sessions()) == 1  # the chat itself stays


def _with_details(services: AppServices) -> dict[str, object]:
    """Details kept from an earlier document, before the app opened."""
    profile = services.user_profile
    assert profile is not None
    profile.set("full_name", "Full name", "Lina Haddad")
    profile.set("city", "City", "Tripoli")
    return {}


def _details(screen: SettingsScreen) -> list[str]:
    return [screen.details.item(i).text() for i in range(screen.details.count())]


def test_describe_your_house_style_see_the_sample_and_save_it(app: App) -> None:
    app.menu("Tools", "house_style")
    assert _on_tab(app, "House style")
    card = _settings(app).house_style_card
    house = app.services.house_style
    assert house is not None and not house.get().enabled
    assert not card.controls.isEnabled()  # off until it is set

    card.description.setText("Arial 12, navy headings, narrow margins, no page numbers")
    card.describe_button.click()
    app.wait_for(lambda: card.font_box.currentText() == "Arial")

    assert card.size_box.value() == 12 and card.margins.currentText() == "Narrow"
    assert card.enabled.isChecked() and "Arial" in card.sample.toHtml()
    assert not house.get().enabled  # nothing saved before Save
    card.save_button.click()
    saved = house.get()
    assert saved.enabled and (saved.font, saved.margins, saved.page_numbers) == (
        "Arial",
        "narrow",
        False,
    )
    assert "Your house style is saved." in app.toasts


def test_restyle_a_word_file_from_the_tools_menu(app: App, tmp_path: Path) -> None:
    source = _word_file(tmp_path)
    app.files = [source]

    app.menu("Tools", "restyle")

    assert _on_tab(app, "House style")
    app.wait_for(lambda: bool(app.shown), timeout=15000)
    made = app.shown[0]
    assert made.name == "cv_modern (styled).docx" and made.is_file()
    assert source.read_bytes() == (TEMPLATES / "cv_modern.docx").read_bytes()  # untouched


def test_restyle_a_word_file_by_asking_the_chat(make_app: MakeApp, tmp_path: Path) -> None:
    """Ali (2026-11-05): "after pressing restyle: from artifacts or choose file from
    device" -- a file from this computer, styled and shown beside the chat."""
    kept = tmp_path / "chat"
    app = make_app(chat_files=kept)
    app.files = [_word_file(tmp_path)]
    app.ask("Restyle a Word file")
    assert app.card_text().startswith("Restyle in your house style")

    app.press("Choose a file from this computer")

    app.wait_for(lambda: "Ready" in app.card_text(), timeout=15000)
    assert (kept / "cv_modern (house style).docx").is_file()
    assert app.window.chat_screen.file_panel.path == kept / "cv_modern (house style).docx"
