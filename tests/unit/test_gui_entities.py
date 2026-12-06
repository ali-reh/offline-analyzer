"""The Entities screen, on the demo library.

Done when: an entity with three changes shows three timeline entries with sources, and
merging a duplicate keeps every mention.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from offline_analyzer.core.models import HealthCheck, HealthReport, HealthState
from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.entities import (
    EditEntityDialog,
    EntitiesScreen,
    MergeIntoDialog,
    initials,
)
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.widgets import LinkButton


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
    window.go(ScreenId.ENTITIES)
    qtbot.waitUntil(lambda: window.entities_screen.profile is not None, timeout=5000)
    return window


def _entity_id(screen: EntitiesScreen, name: str) -> str:
    return next(r.id for r in screen._all if r.name == name)


def _show(screen: EntitiesScreen, qtbot, name: str) -> None:  # type: ignore[no-untyped-def]
    screen.select_entity(_entity_id(screen, name))
    qtbot.waitUntil(
        lambda: screen.profile is not None and screen.profile.picture.entity.canonical_name == name,
        timeout=5000,
    )


# --- the list -----------------------------------------------------------------------------------


def test_the_kind_filter_keeps_one_kind(shell: MainWindow) -> None:
    screen = shell.entities_screen
    assert {r.kind for r in screen._rows} == {"Person", "Organization", "Place"}
    screen.kind.set_current("People")
    assert screen._rows
    assert {r.kind for r in screen._rows} == {"Person"}
    assert screen.table.model().rowCount() == len(screen._rows)


def test_asking_for_a_hidden_entity_shows_all_again(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    screen.kind.set_current("Places")
    _show(screen, qtbot, "Noura Al-Sabah")
    assert screen.kind.current() == "All"


# --- the profile --------------------------------------------------------------------------------


def test_the_profile_says_who_and_since_when(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    _show(screen, qtbot, "Noura Al-Sabah")
    assert initials("Noura Al-Sabah") == "NS"
    facts = screen.facts.text()
    assert "Person" in facts
    assert "First seen 3 Jun 2021" in facts
    mentions, documents = shell.services.entities.mention_counts(screen.profile.picture.entity.id)  # type: ignore[union-attr]
    assert f"{mentions} mentions in {documents} documents" in facts


# --- done when: three changes, three entries, each with its source ------------------------------


def test_three_changes_are_three_entries_with_sources(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    _show(screen, qtbot, "Noura Al-Sabah")
    assert screen.timeline is not None
    sources = screen.timeline.findChildren(LinkButton)
    assert len(sources) == 3
    assert all(", page " in link.text() for link in sources)

    # The appointment is on page 41 of the audit report: the source opens it there.
    with qtbot.waitSignal(screen.open_document) as opened:
        sources[1].click()
    assert opened.args == ["demo-audit", 41]
    assert shell.current_screen() is shell.documents_screen


def test_a_related_entity_opens_its_profile(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    _show(screen, qtbot, "Noura Al-Sabah")
    link = next(b for b in screen.related if b.text() == "Khalid Haddad")
    link.click()
    qtbot.waitUntil(
        lambda: screen.profile.picture.entity.canonical_name == "Khalid Haddad",  # type: ignore[union-attr]
        timeout=5000,
    )


# --- done when: merging a duplicate keeps every mention -----------------------------------------


def test_merging_keeps_every_mention(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    store = shell.services.entities
    _show(screen, qtbot, "Al-Mutawa Trading Company")
    assert screen.duplicate_banner is not None
    candidate = screen.profile.duplicate  # type: ignore[union-attr]
    assert candidate is not None
    keep, gone = candidate.entity_id, candidate.other_id
    before = store.mention_counts(keep)[0] + store.mention_counts(gone)[0]

    screen.merge(candidate)
    qtbot.waitUntil(lambda: all(r.id != gone for r in screen._all), timeout=5000)
    qtbot.waitUntil(
        lambda: (
            screen.state is ScreenState.READY
            and screen.profile is not None
            and screen.profile.picture.entity.id == keep
            and screen.profile.duplicate is None
        ),
        timeout=5000,
    )
    assert store.mention_counts(keep)[0] == before
    assert screen.duplicate_banner is None


def test_keep_separate_stops_asking(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    _show(screen, qtbot, "Al-Mutawa Trading Company")
    candidate = screen.profile.duplicate  # type: ignore[union-attr]
    assert candidate is not None
    screen.keep_separate(candidate)
    qtbot.waitUntil(lambda: screen.duplicate_banner is None, timeout=5000)
    assert any(r.name == "Al Mutawa Trading Co. W.L.L." for r in screen._all)


# --- Neo4j off ----------------------------------------------------------------------------------


def test_neo4j_unreachable_explains_the_fix_and_the_screen_keeps_working(
    shell: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    screen = shell.entities_screen
    down = HealthReport(
        checks=[
            HealthCheck(
                name="Neo4j graph",
                state=HealthState.FAILED,
                detail="not reachable at bolt://localhost:7687",
                fix="Start Neo4j, or set graph.enabled = false.",
            )
        ]
    )
    screen.show_health(down)
    assert screen.graph_banner is not None
    assert "Start Neo4j" in screen.graph_banner.accessibleDescription()
    with qtbot.waitSignal(screen.health_check_requested):
        next(
            b
            for b in screen.graph_banner.findChildren(object)
            if getattr(b, "text", None) and callable(b.text) and b.text() == "Check again"
        ).click()

    # Still a working screen: the list is there and a profile opens.
    assert screen.state is ScreenState.READY
    _show(screen, qtbot, "Khalid Haddad")

    screen.show_health(HealthReport(checks=[]))
    assert screen.graph_banner is None


# --- a person's corrections (answers.md #2) ------------------------------------------------------


def test_edit_renames_and_retypes_and_keeps_the_old_name(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtCore import QTimer

    screen = shell.entities_screen
    _show(screen, qtbot, "Khalid Haddad")
    entity_id = screen.profile.picture.entity.id  # type: ignore[union-attr]

    def answer() -> None:
        dialog = screen.edit_dialog
        dialog.name.setText("Khalid Al-Haddad")
        dialog.save_button.click()

    QTimer.singleShot(0, answer)
    screen.edit_button.click()

    qtbot.waitUntil(
        lambda: (
            screen.profile is not None
            and screen.profile.picture.entity.canonical_name == "Khalid Al-Haddad"
        ),
        timeout=5000,
    )
    entity = screen.profile.picture.entity  # type: ignore[union-attr]
    assert entity.id == entity_id  # the same record, mentions and all
    assert "Khalid Haddad" in entity.aliases


def test_delete_asks_first_and_cancel_keeps_it(
    shell: MainWindow,
    qtbot,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    screen = shell.entities_screen
    _show(screen, qtbot, "Faisal Al-Rumaihi")
    asked: list[tuple[str, int]] = []
    monkeypatch.setattr(screen, "confirm_delete", lambda n, m: asked.append((n, m)) or False)

    screen.delete_button.click()

    assert asked and asked[0][0] == "Faisal Al-Rumaihi"
    assert any(r.name == "Faisal Al-Rumaihi" for r in screen._all)


def test_delete_removes_it_and_it_stays_rejected(
    shell: MainWindow,
    qtbot,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    screen = shell.entities_screen
    _show(screen, qtbot, "Faisal Al-Rumaihi")
    monkeypatch.setattr(screen, "confirm_delete", lambda n, m: True)

    screen.delete_button.click()

    qtbot.waitUntil(lambda: all(r.name != "Faisal Al-Rumaihi" for r in screen._all), timeout=5000)
    assert ("PERSON", "faisal al-rumaihi") in shell.services.entities.rejected_names()


# --- closing during an import (answers.md #3) ----------------------------------------------------


def test_closing_during_an_import_asks_first(
    themed: QApplication,
    qtbot,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    from offline_analyzer.interfaces.gui.demo_data import DEMO_FOLDER

    window = MainWindow(demo_services(seconds_per_stage=0.5))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window.start_import(DEMO_FOLDER)
    qtbot.waitUntil(window._importing, timeout=5000)

    answers = iter([False, True])
    asked: list[bool] = []

    def confirm() -> bool:
        asked.append(True)
        return next(answers)

    monkeypatch.setattr(window, "confirm_quit", confirm)
    ended: list[bool] = []
    window.services.importer.events.subscribe(
        lambda event: ended.append(True) if event.kind.value == "run_finished" else None
    )
    window.close()
    assert window.isVisible()  # "Keep importing"
    window.close()
    assert not window.isVisible()  # "Stop and quit"
    assert len(asked) == 2
    # The import stops after its current file; let it, before the window is deleted.
    qtbot.waitUntil(lambda: bool(ended), timeout=10_000)


def test_closing_with_no_import_running_does_not_ask(
    shell: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shell, "confirm_quit", lambda: pytest.fail("asked for no reason"))
    shell.close()
    assert not shell.isVisible()


# --- a merge a person asks for -------------------------------------------------------------------


def test_merge_from_the_edit_dialog_folds_one_record_into_another(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """The app proposes a merge only for the pairs its resolver matched. This is the
    other half: two records a person can see are the same thing, said so by hand."""
    from PySide6.QtCore import QTimer

    screen = shell.entities_screen
    store = shell.services.entities
    _show(screen, qtbot, "Khalid Haddad")
    merged_id = screen.profile.picture.entity.id  # type: ignore[union-attr]
    keeper = next(row for row in screen._all if row.id != merged_id)
    before = store.mention_counts(merged_id)[0] + store.mention_counts(keeper.id)[0]

    def answer() -> None:
        dialog = screen.edit_dialog
        dialog.merge_button.click()  # opens the picker, which answers itself below

    def pick() -> None:
        picker = screen.edit_dialog.merge_dialog
        picker.search.setText(keeper.name)
        picker.list.setCurrentRow(0)
        picker.merge_button.click()

    QTimer.singleShot(0, answer)
    QTimer.singleShot(0, pick)
    screen.edit_button.click()

    qtbot.waitUntil(lambda: all(row.id != merged_id for row in screen._all), timeout=5000)
    qtbot.waitUntil(
        lambda: (
            screen.state is ScreenState.READY
            and screen.profile is not None
            and screen.profile.picture.entity.id == keeper.id
        ),
        timeout=5000,
    )
    assert store.mention_counts(keeper.id)[0] == before, "a mention was lost in the merge"


def test_the_merge_picker_leaves_out_the_record_being_merged(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Merging a record into itself raises; it should never be offered."""
    screen = shell.entities_screen
    _show(screen, qtbot, "Khalid Haddad")
    entity = screen.profile.picture.entity  # type: ignore[union-attr]
    others = [row for row in screen._all if row.id != entity.id]

    dialog = EditEntityDialog(entity.canonical_name, entity.entity_type, None, others=others)

    assert dialog.merge_into is None
    assert dialog.merge_button.isEnabled()
    picker = MergeIntoDialog(entity.canonical_name, others, None)
    assert [row.id for row in picker._shown] == [row.id for row in others]
    assert entity.id not in {row.id for row in picker._shown}


def test_the_only_entity_in_the_library_has_nothing_to_merge_into(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    _show(screen, qtbot, "Khalid Haddad")
    entity = screen.profile.picture.entity  # type: ignore[union-attr]

    dialog = EditEntityDialog(entity.canonical_name, entity.entity_type, None, others=[])

    assert not dialog.merge_button.isEnabled()


def test_the_picker_searches_by_name(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """A library of four hundred names is not a list to scroll."""
    screen = shell.entities_screen
    _show(screen, qtbot, "Khalid Haddad")
    others = [row for row in screen._all if row.id != screen.profile.picture.entity.id]  # type: ignore[union-attr]
    wanted = others[0].name

    picker = MergeIntoDialog("Khalid Haddad", others, None)
    picker.search.setText(wanted[:4])

    assert picker._shown, "the search found nothing it should have found"
    assert all(wanted[:4].casefold() in row.name.casefold() for row in picker._shown)
    picker.search.setText("no such entity anywhere")
    assert picker._shown == [] and not picker.merge_button.isEnabled()


def test_the_merge_offers_both_names_and_keeps_the_one_picked(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    """Which record the mentions move to and what the result is called are two
    questions. The record picked is not always the one named best."""
    from PySide6.QtCore import QTimer

    screen = shell.entities_screen
    store = shell.services.entities
    _show(screen, qtbot, "Khalid Haddad")
    merged_id = screen.profile.picture.entity.id  # type: ignore[union-attr]
    keeper = next(row for row in screen._all if row.id != merged_id)
    before = store.mention_counts(merged_id)[0] + store.mention_counts(keeper.id)[0]
    offered: list[str] = []

    def answer() -> None:
        screen.edit_dialog.merge_button.click()

    def pick() -> None:
        picker = screen.edit_dialog.merge_dialog
        picker.search.setText(keeper.name)
        picker.list.setCurrentRow(0)
        offered.extend(picker.merged_as.itemText(i) for i in range(picker.merged_as.count()))
        picker.merged_as.setCurrentIndex(1)  # keep the merged record's name instead
        picker.merge_button.click()

    QTimer.singleShot(0, answer)
    QTimer.singleShot(0, pick)
    screen.edit_button.click()

    # Keeping the other name folds the other way: the record whose name was chosen is
    # the one that survives, because an entity cannot take a name another still holds.
    qtbot.waitUntil(lambda: all(row.id != keeper.id for row in screen._all), timeout=5000)
    qtbot.waitUntil(
        lambda: screen.state is ScreenState.READY and screen.profile is not None, timeout=5000
    )
    assert offered == [keeper.name, "Khalid Haddad"], "both names should be on offer"
    survivor = store.entity_picture(merged_id).entity
    assert survivor.canonical_name == "Khalid Haddad"
    assert keeper.name in survivor.aliases, "the name not kept stays as a spelling"
    assert store.mention_counts(merged_id)[0] == before, "a mention was lost in the merge"


def test_the_name_defaults_to_the_record_being_merged_into(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    _show(screen, qtbot, "Khalid Haddad")
    others = [row for row in screen._all if row.id != screen.profile.picture.entity.id]  # type: ignore[union-attr]

    picker = MergeIntoDialog("Khalid Haddad", others, None)
    picker.list.setCurrentRow(0)

    assert picker.merged_name() == picker.chosen().name  # type: ignore[union-attr]
    assert picker.merged_as.itemText(1) == "Khalid Haddad"


def test_changing_the_chosen_record_offers_that_record_s_name(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    _show(screen, qtbot, "Khalid Haddad")
    others = [row for row in screen._all if row.id != screen.profile.picture.entity.id]  # type: ignore[union-attr]
    if len(others) < 2:
        pytest.skip("needs two other entities to switch between")

    picker = MergeIntoDialog("Khalid Haddad", others, None)
    picker.list.setCurrentRow(0)
    first = picker.merged_name()
    picker.list.setCurrentRow(1)

    assert picker.merged_name() != first
    assert picker.merged_name() == others[1].name


def test_keeping_the_other_name_never_renames_over_a_name_still_in_use(
    shell: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    """The bug the real library caught: renaming the survivor to the folded record's
    name breaks the unique (type, name) pair. The merge had already committed, so the
    mentions moved and the name quietly did not. The direction carries the name now,
    and both records keep theirs -- one as the name, one as a spelling."""
    screen = shell.entities_screen
    store = shell.services.entities
    _show(screen, qtbot, "Khalid Haddad")
    shown_id = screen.profile.picture.entity.id  # type: ignore[union-attr]
    other = next(row for row in screen._all if row.id != shown_id)

    screen.merge_into(shown_id, other, "Khalid Haddad")
    qtbot.waitUntil(lambda: all(row.id != other.id for row in screen._all), timeout=5000)

    survivor = store.entity_picture(shown_id).entity
    assert survivor.canonical_name == "Khalid Haddad"
    assert other.name in survivor.aliases


def test_undoing_a_merge_brings_both_records_back(shell: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    screen = shell.entities_screen
    store = shell.services.entities
    _show(screen, qtbot, "Khalid Haddad")
    shown_id = screen.profile.picture.entity.id  # type: ignore[union-attr]
    other = next(row for row in screen._all if row.id != shown_id)

    screen.merge_into(shown_id, other)  # the default: keep the other record's name
    qtbot.waitUntil(lambda: all(row.id != shown_id for row in screen._all), timeout=5000)

    screen._separate(shown_id)
    qtbot.waitUntil(lambda: any(row.id == shown_id for row in screen._all), timeout=5000)

    assert store.entity_picture(shown_id).entity.canonical_name == "Khalid Haddad"
    assert store.entity_picture(other.id).entity.canonical_name == other.name
