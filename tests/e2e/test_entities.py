"""People & places (refactor.html, "Nothing is lost": Entities): the list and its kinds,
a record edited or deleted, and duplicates merged, merged by hand, kept separate --
reached from Documents → People & places and from the chat."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QPushButton

from offline_analyzer.core.models import HealthCheck, HealthReport, HealthState
from offline_analyzer.interfaces.gui.demo_data import DemoHealth
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.entities import EntitiesScreen
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.services.health_service import GRAPH
from tests.e2e.conftest import App, MakeApp

pytestmark = pytest.mark.e2e


def _entities(app: App) -> EntitiesScreen:
    """Documents → People & places, the list read."""
    app.menu("Documents", "entities")
    assert app.screen is ScreenId.ENTITIES
    screen = app.window.entities_screen
    app.wait_for(lambda: screen.profile is not None)
    return screen


def _show(app: App, screen: EntitiesScreen, name: str) -> None:
    """Click the record in the list, and wait for its profile."""
    row = next(i for i, r in enumerate(screen._rows) if r.name == name)
    screen.table.select_row(row)
    app.wait_for(
        lambda: screen.profile is not None and screen.profile.picture.entity.canonical_name == name
    )


def _names(screen: EntitiesScreen) -> list[str]:
    return [row.name for row in screen._all]


def _banner_button(banner: object, text: str) -> QPushButton:
    return next(b for b in banner.findChildren(QPushButton) if b.text() == text)  # type: ignore[attr-defined]


def _settled(app: App, screen: EntitiesScreen) -> None:
    app.wait_for(lambda: screen.state is ScreenState.READY and screen.profile is not None)


# --- Entities -----------------------------------------------------------------------


def test_list_people_organisations_and_places_and_filter_by_kind(app: App) -> None:
    screen = _entities(app)
    assert {r.kind for r in screen._rows} == {"Person", "Organization", "Place"}
    assert screen.table.model().rowCount() == len(screen._rows)

    segments = {segment.text(): segment for segment in screen.kind.segments()}
    app.qtbot.mouseClick(segments["People"], Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]

    assert screen._rows and {r.kind for r in screen._rows} == {"Person"}
    assert screen.table.model().rowCount() == len(screen._rows)
    app.qtbot.mouseClick(segments["Places"], Qt.MouseButton.LeftButton)  # type: ignore[attr-defined]
    assert screen._rows and {r.kind for r in screen._rows} == {"Place"}


def test_open_people_and_places_from_the_chat(app: App) -> None:
    app.ask("Open entities")
    assert app.screen is ScreenId.ENTITIES


def test_open_people_and_places_from_the_chat_by_its_menu_name(app: App) -> None:
    app.ask("Open People & places")
    assert app.screen is ScreenId.ENTITIES


def test_edit_a_record_renames_it_and_keeps_the_old_name(app: App) -> None:
    screen = _entities(app)
    _show(app, screen, "Khalid Haddad")
    entity_id = screen.profile.picture.entity.id  # type: ignore[union-attr]

    def answer() -> None:
        dialog = screen.edit_dialog
        dialog.name.setText("Khalid Al-Haddad")
        dialog.save_button.click()

    QTimer.singleShot(0, answer)
    screen.edit_button.click()

    app.wait_for(
        lambda: (
            screen.profile is not None
            and screen.profile.picture.entity.canonical_name == "Khalid Al-Haddad"
        )
    )
    entity = screen.profile.picture.entity  # type: ignore[union-attr]
    assert entity.id == entity_id and "Khalid Haddad" in entity.aliases
    assert "Saved Khalid Al-Haddad." in app.toasts


def test_delete_a_record_asks_first_and_it_is_not_found_again(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    screen = _entities(app)
    _show(app, screen, "Faisal Al-Rumaihi")
    asked: list[str] = []
    monkeypatch.setattr(screen, "confirm_delete", lambda name, n: asked.append(name) or False)
    screen.delete_button.click()  # "Keep it"
    assert asked == ["Faisal Al-Rumaihi"] and "Faisal Al-Rumaihi" in _names(screen)

    monkeypatch.setattr(screen, "confirm_delete", lambda name, n: True)  # "Delete"
    screen.delete_button.click()

    app.wait_for(lambda: "Faisal Al-Rumaihi" not in _names(screen))
    assert ("PERSON", "faisal al-rumaihi") in app.services.entities.rejected_names()
    assert "Deleted Faisal Al-Rumaihi." in app.toasts


def test_merge_the_duplicate_the_app_found_and_undo_it(app: App) -> None:
    screen = _entities(app)
    store = app.services.entities
    _show(app, screen, "Al-Mutawa Trading Company")
    assert screen.duplicate_banner is not None
    candidate = screen.profile.duplicate  # type: ignore[union-attr]
    assert candidate is not None
    keep, gone = candidate.entity_id, candidate.other_id
    before = store.mention_counts(keep)[0] + store.mention_counts(gone)[0]

    _banner_button(screen.duplicate_banner, "Merge").click()

    app.wait_for(lambda: all(r.id != gone for r in screen._all))
    app.wait_for(
        lambda: (
            screen.state is ScreenState.READY
            and screen.profile is not None
            and screen.profile.picture.entity.id == keep
        )
    )
    assert store.mention_counts(keep)[0] == before  # every mention kept
    assert "Merged. Every mention is kept." in app.toasts

    app.toast_button("Undo").click()
    app.wait_for(lambda: any(r.id == gone for r in screen._all))


def test_merge_a_record_into_another_by_hand(app: App) -> None:
    screen = _entities(app)
    store = app.services.entities
    _show(app, screen, "Khalid Haddad")
    merged_id = screen.profile.picture.entity.id  # type: ignore[union-attr]
    keeper = next(row for row in screen._all if row.id != merged_id)
    before = store.mention_counts(merged_id)[0] + store.mention_counts(keeper.id)[0]

    def edit() -> None:
        screen.edit_dialog.merge_button.click()  # Merge into…: the picker answers below

    def pick() -> None:
        picker = screen.edit_dialog.merge_dialog
        picker.search.setText(keeper.name)
        picker.list.setCurrentRow(0)
        picker.merge_button.click()

    QTimer.singleShot(0, edit)
    QTimer.singleShot(0, pick)
    screen.edit_button.click()

    app.wait_for(lambda: all(row.id != merged_id for row in screen._all))
    app.wait_for(
        lambda: (
            screen.state is ScreenState.READY
            and screen.profile is not None
            and screen.profile.picture.entity.id == keeper.id
        )
    )
    assert store.mention_counts(keeper.id)[0] == before
    assert any(said.startswith("Merged as") for said in app.toasts)


def test_keep_two_records_separate(app: App) -> None:
    screen = _entities(app)
    _show(app, screen, "Al-Mutawa Trading Company")
    assert screen.duplicate_banner is not None

    _banner_button(screen.duplicate_banner, "Keep separate").click()

    app.wait_for(lambda: screen.duplicate_banner is None and screen.profile is not None)
    assert "Al Mutawa Trading Co. W.L.L." in _names(screen)  # both still there
    _show(app, screen, "Al Mutawa Trading Co. W.L.L.")
    assert screen.duplicate_banner is None  # and not asked again


class _GraphDownUntilFixed(DemoHealth):
    """The demo's machine with Neo4j switched on and not reachable, until `fixed`."""

    def __init__(self) -> None:
        self.fixed = False

    def check_all(self) -> HealthReport:
        checks = super().check_all().checks
        if self.fixed:
            return HealthReport(checks=checks)
        down = HealthCheck(
            name=GRAPH,
            state=HealthState.FAILED,
            detail="not reachable at bolt://localhost:7687",
            fix="Start Neo4j, or set graph.enabled = false.",
        )
        return HealthReport(checks=[down if c.name == GRAPH else c for c in checks])


def test_check_again_once_neo4j_is_back(make_app: MakeApp) -> None:
    health = _GraphDownUntilFixed()
    app = make_app(health=health)
    screen = _entities(app)
    app.wait_for(lambda: screen.graph_banner is not None)
    assert "Start Neo4j" in screen.graph_banner.accessibleDescription()  # type: ignore[union-attr]
    _settled(app, screen)  # the screen still works without it

    health.fixed = True
    _banner_button(screen.graph_banner, "Check again").click()

    app.wait_for(lambda: screen.graph_banner is None)
