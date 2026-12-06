"""The Settings & health screen, on the demo.

Done when: the missing OCR model shows the exact thing to install and how -- this
app's form of "the missing Arabic OCR pack": OCR is one multilingual Ollama vision
model, so there is no per-language file to copy -- and stopping Neo4j turns only its
row red.
"""

from __future__ import annotations

import dataclasses
import os
import threading
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from offline_analyzer.config.preferences import LocalTomlPreferences, Preferences, dumps
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import HealthCheck, HealthState
from offline_analyzer.interfaces.gui import demo_data
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.screens.settings import CPU, SettingsScreen
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets.health import HealthRow
from offline_analyzer.interfaces.gui.widgets.text import Label
from offline_analyzer.services.health_service import CHAT, GRAPH, OCR_MODEL


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


@pytest.fixture
def shell(themed: QApplication, qtbot) -> MainWindow:  # type: ignore[no-untyped-def]
    window = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window.go(ScreenId.SETTINGS)
    qtbot.waitUntil(lambda: bool(window.settings_screen.rows), timeout=5000)
    return window


def _row(screen: SettingsScreen, name: str):  # type: ignore[no-untyped-def]
    return next(row for row in screen.rows if row.check.name == name)


def _counts(shell: MainWindow) -> tuple[int, str, str]:
    count = shell.topbar.health_count.text()
    badge = int(count) if count else 0
    return badge, shell.overview_screen.health_count.text(), shell.settings_screen.summary.text()


# --- health rows ------------------------------------------------------------------------------


def test_every_check_is_a_row_with_its_state_detail_and_fix(shell: MainWindow) -> None:
    screen = shell.settings_screen
    assert [row.check.name for row in screen.rows] == [
        c.name for c in shell.services.health.check_all().checks
    ]
    ocr = _row(screen, OCR_MODEL)
    assert ocr.check.state is HealthState.WARNING
    # The exact thing to install, and how: the command, in the row's fix.
    assert "ollama pull qwen2.5vl:7b" in ocr.check.fix
    shown = " ".join(label.text() for label in ocr.findChildren(type(screen.summary)))
    assert "ollama pull qwen2.5vl:7b" in shown


def test_the_chat_status_is_on_the_screen(shell: MainWindow) -> None:
    """Task 9's "done when". The row needs no code of its own: HealthRow renders any
    check, so appearing in HealthService puts chat on the screen -- this is what
    proves that, rather than the widget being changed."""
    row = _row(shell.settings_screen, CHAT)

    assert row.check.detail
    assert row.check.state in set(HealthState)


def test_a_failed_chat_row_renders_the_pull_command(themed: QApplication) -> None:
    """With Ollama stopped the row has to tell a person what to type, in the row
    itself and not only in a log. Built straight from a failed check, because the
    demo shell has its own fixed health data and nothing to stop."""
    row = HealthRow(
        HealthCheck(
            name=CHAT,
            state=HealthState.FAILED,
            detail="Ollama not reachable at http://127.0.0.1:11434",
            fix="Start Ollama, then run `ollama pull qwen2.5:7b-instruct`.",
        )
    )

    shown = " ".join(label.text() for label in row.findChildren(Label))
    assert "ollama pull qwen2.5:7b-instruct" in shown
    assert "Ollama not reachable" in shown


def test_the_warning_count_matches_the_rail_and_the_overview(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    shell.overview_screen.load()
    qtbot.waitUntil(lambda: bool(shell.overview_screen.health_count.text()), timeout=5000)
    badge, overview, settings = _counts(shell)
    assert badge == 1
    assert overview == "1 warning"
    assert settings == "1 warning"


def test_stopping_neo4j_turns_only_its_row_red(
    shell: MainWindow,
    qtbot,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    screen = shell.settings_screen
    before = {row.check.name: row.check.state for row in screen.rows}
    stopped = HealthCheck(
        name=GRAPH,
        state=HealthState.FAILED,
        detail="not reachable at bolt://localhost:7687",
        fix="Start Neo4j, or set graph.enabled = false.",
    )
    real = demo_data.DemoHealth.check
    monkeypatch.setattr(
        demo_data.DemoHealth,
        "check",
        lambda self, name: stopped if name == GRAPH else real(self, name),
    )

    _row(screen, GRAPH).check_requested.emit(GRAPH)  # its own Check again
    qtbot.waitUntil(lambda: _row(screen, GRAPH).check.state is HealthState.FAILED, timeout=5000)

    after = {row.check.name: row.check.state for row in screen.rows}
    assert {name for name in after if after[name] != before[name]} == {GRAPH}
    # And the badge and the Overview were told: one more warning, everywhere.
    qtbot.waitUntil(lambda: _counts(shell)[0] == 2, timeout=5000)
    assert _counts(shell)[1:] == ("2 warnings", "2 warnings")


# --- preferences ------------------------------------------------------------------------------


def test_preferences_save_and_say_when_they_apply(shell: MainWindow) -> None:
    screen = shell.settings_screen
    assert not screen.save_button.isEnabled()  # nothing changed yet

    screen.set_summary_languages({"English": "same", "Arabic": "same", "other": "Arabic"})
    screen.gpu.set_current(CPU)
    screen.ocr.set_selected(["Arabic"])
    assert screen.save_button.isEnabled()
    screen.save_button.click()

    store = shell.services.preferences
    assert store.read() == Preferences(
        summary_languages={"English": "same", "Arabic": "same", "other": "Arabic"},
        use_gpu=False,
        ocr_languages=["Arabic"],
        data_folder="data",
    )
    assert "Restart" in screen.saved_note.text()
    assert not screen.save_button.isEnabled()


def test_the_theme_is_a_preference(shell: MainWindow) -> None:
    screen = shell.settings_screen
    assert screen.theme.current() == "Match Windows"  # the default: follow Windows
    screen.theme.set_current("Dark")
    assert screen.save_button.isEnabled()
    screen.save()
    assert shell.services.preferences.read().theme == "dark"
    assert "Restart" in screen.saved_note.text()


def test_saved_preferences_are_put_to_use_without_a_restart(shell: MainWindow) -> None:
    applied: list[Preferences] = []
    screen = shell.settings_screen
    screen._services = dataclasses.replace(
        screen._services, apply_preferences=lambda p: applied.append(p) or None
    )
    screen.theme.set_current("Dark")
    screen.save()
    assert [p.theme for p in applied] == ["dark"]
    assert screen.saved_note.text() == "Saved and in use."


def test_preferences_that_must_wait_say_so(shell: MainWindow) -> None:
    screen = shell.settings_screen
    screen._services = dataclasses.replace(
        screen._services, apply_preferences=lambda _: "The new data folder waits."
    )
    screen.theme.set_current("Dark")
    screen.save()
    assert screen.saved_note.text() == "Saved. The new data folder waits."


def test_a_new_data_folder_is_chosen_with_the_folder_picker(
    shell: MainWindow, tmp_path: Path
) -> None:
    screen = shell.settings_screen
    screen._services = dataclasses.replace(screen._services, choose_folder=lambda _: tmp_path)
    screen.choose_folder()
    assert screen.folder.text() == str(tmp_path)
    screen.save()
    assert shell.services.preferences.read().data_folder == str(tmp_path)


def test_saving_keeps_the_rest_of_local_toml(tmp_path: Path) -> None:
    local = tmp_path / "local.toml"
    local.write_text(
        dumps(
            {
                "llm": {"backend": "ollama", "ollama_model": "qwen2.5:7b-instruct"},
                "ner": {"enabled": True},
                "summary": {"language": ""},  # what the build before this wrote
            }
        ),
        encoding="utf-8",
    )
    store = LocalTomlPreferences(Settings(), local)
    rules = {"English": "same", "French": "English", "other": "English"}
    store.save(Preferences(summary_languages=rules, use_gpu=False, ocr_languages=["Arabic"]))

    import tomllib

    written = tomllib.loads(local.read_text(encoding="utf-8"))
    assert written["llm"]["backend"] == "ollama"  # kept
    assert written["ner"] == {"enabled": True}  # kept
    assert written["llm"]["n_gpu_layers"] == 0
    assert written["embeddings"]["n_gpu_layers"] == 0
    assert written["summary"] == {"output_languages": rules}  # the old key is gone
    # And the app reads it back as the same rules.
    assert list(written["summary"]["output_languages"]) == ["English", "French", "other"]
    assert written["ocr"]["languages"] == ["Arabic"]
    assert written["gui"] == {"theme": "system", "language": "en"}
    assert Settings(gui=written["gui"]).gui.theme == "system"  # and it reads back


# --- the summary-language pop-up ----------------------------------------------------------------


def test_the_pop_up_edits_the_rules_and_save_keeps_them(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtCore import QTimer

    screen = shell.settings_screen
    assert screen.rules_text.text() == (
        "English → English · Arabic → Arabic · French → French · Other languages → English"
    )

    def answer() -> None:
        dialog = screen.summary_dialog
        dialog.add_language("French")
        dialog.targets["French"].setCurrentText("English")
        dialog.targets["Arabic"].setCurrentText("English")
        dialog.other.setCurrentText("Same as the document")
        dialog.save_button.click()

    QTimer.singleShot(0, answer)
    screen.edit_summary_languages()

    assert screen.preferences().summary_languages == {
        "English": "same",
        "Arabic": "English",
        "French": "English",
        "other": "same",
    }
    assert screen.rules_text.text() == (
        "English → English · Arabic → English · French → English · Other languages → their own"
    )
    assert screen.save_button.isEnabled()


def test_cancel_leaves_the_rules_as_they_were(shell: MainWindow) -> None:
    from PySide6.QtCore import QTimer

    screen = shell.settings_screen
    before = screen.preferences().summary_languages

    def answer() -> None:
        screen.summary_dialog.remove_language("Arabic")
        screen.summary_dialog.reject()

    QTimer.singleShot(0, answer)
    screen.edit_summary_languages()
    assert screen.preferences().summary_languages == before
    assert not screen.save_button.isEnabled()


def test_a_removed_language_falls_under_every_other_language(shell: MainWindow) -> None:
    from offline_analyzer.interfaces.gui.screens.settings import SummaryLanguageDialog

    dialog = SummaryLanguageDialog({"English": "same", "Arabic": "same", "other": "English"})
    dialog.remove_language("Arabic")
    assert dialog.rules() == {"English": "same", "other": "English"}
    assert "Arabic" in [dialog.new_language.itemText(i) for i in range(dialog.new_language.count())]


# --- while a check is running again -------------------------------------------------------------


def test_a_row_says_it_is_checking_until_the_answer_comes_back(
    shell: MainWindow,
    qtbot,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    """Pressing Check again used to do nothing visible: the row kept the state it was
    about to replace. A check that has to reach a model which is not answering takes
    seconds to come back, and until it did there was no sign it had been asked."""
    screen = shell.settings_screen
    answered = threading.Event()
    real = demo_data.DemoHealth.check

    def slow(self: object, name: str) -> HealthCheck:
        if name == GRAPH:
            answered.wait(10)
        return real(self, name)  # type: ignore[arg-type]

    monkeypatch.setattr(demo_data.DemoHealth, "check", slow)

    _row(screen, GRAPH).check_requested.emit(GRAPH)
    qtbot.waitUntil(lambda: _row(screen, GRAPH).checking, timeout=5000)

    row = _row(screen, GRAPH)
    assert not row.again.isEnabled(), "a second run would land twice"
    assert row.accessibleDescription() == f"Checking {GRAPH}"
    # The other rows are untouched: one check is running, not all of them.
    assert [r.check.name for r in screen.rows if r.checking] == [GRAPH]

    answered.set()
    qtbot.waitUntil(lambda: not _row(screen, GRAPH).checking, timeout=10000)
    assert _row(screen, GRAPH).again.isEnabled()


def test_a_check_that_raises_stops_saying_it_is_checking(
    shell: MainWindow,
    qtbot,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    """Otherwise the row is left saying "Checking" for the rest of the session."""
    screen = shell.settings_screen

    def boom(self: object, name: str) -> HealthCheck:
        raise RuntimeError("the check itself broke")

    monkeypatch.setattr(demo_data.DemoHealth, "check", boom)

    _row(screen, GRAPH).check_requested.emit(GRAPH)
    qtbot.waitUntil(lambda: not any(r.checking for r in screen.rows), timeout=10000)

    assert screen._checking == set()


# --- what answers record (trainplan.md Phases 6 and 7) ---------------------------------


def test_settings_says_what_answers_recorded_and_forgets_it_on_request(
    shell: MainWindow, qtbot, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.core.models import ChatTrace, ChatTurn

    chats = shell.services.chats
    assert chats is not None
    session = chats.create_session()
    chats.append(session.id, ChatTurn(role="user", content="Rent?"))
    seq = chats.append(session.id, ChatTurn(role="assistant", content="4500 [1]."), ChatTrace())
    chats.rate(seq, 1)
    screen = shell.settings_screen
    screen.show_recorded()
    assert screen.recorded.text() == "1 answer recorded, 1 rated."

    monkeypatch.setattr(screen, "confirm_forget", lambda answers: False)
    screen.forget_button.click()
    assert chats.signal_counts() == (1, 1)  # "Keep it" keeps it

    monkeypatch.setattr(screen, "confirm_forget", lambda answers: True)
    screen.forget_button.click()
    assert chats.signal_counts() == (0, 0)
    assert screen.recorded.text() == "0 answers recorded, 0 rated."
    assert not screen.forget_button.isEnabled()
    loaded = chats.load(session.id)
    assert loaded is not None and len(loaded.messages) == 2  # the chat itself stays
