"""Skeletons: the shapes shown where content is coming, wherever the user waits."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from offline_analyzer.interfaces.gui.demo_data import demo_services
from offline_analyzer.interfaces.gui.screens.base import ScreenState
from offline_analyzer.interfaces.gui.screens.chat_actions import ActionCard
from offline_analyzer.interfaces.gui.screens.ids import ScreenId
from offline_analyzer.interfaces.gui.shell.window import MainWindow
from offline_analyzer.interfaces.gui.theme.apply import apply_theme
from offline_analyzer.interfaces.gui.theme.tokens import METRIC, MOTION
from offline_analyzer.interfaces.gui.widgets.icons import Icon
from offline_analyzer.interfaces.gui.widgets.skeleton import (
    Shape,
    Skeleton,
    SkeletonCover,
    shine_running,
)


@pytest.fixture(scope="module")
def themed(qapp: QApplication) -> QApplication:
    apply_theme(qapp)
    return qapp


def _shown(skeleton: QWidget, qtbot, width: int = 600) -> QWidget:  # type: ignore[no-untyped-def]
    holder = QWidget()
    QVBoxLayout(holder).addWidget(skeleton)
    holder.resize(width, skeleton.sizeHint().height() + METRIC.card_padding)
    qtbot.addWidget(holder)
    holder.show()
    return holder


@pytest.mark.parametrize(
    ("shape", "count", "bones"),
    [
        (Shape.LINES, 3, 3),
        (Shape.ROWS, 4, 12),  # a mark, a title and a fact a row
        (Shape.CARDS, 4, 4),
        (Shape.PAGES, 4, 3),  # as many as fit in 600: three 170-wide pages
        (Shape.DETAIL, 3, 5),  # a title, a line of facts, three lines
    ],
)
def test_each_shape_draws_its_parts_inside_its_width(  # type: ignore[no-untyped-def]
    themed: QApplication, qtbot, shape: Shape, count: int, bones: int
) -> None:
    skeleton = Skeleton(shape, count)
    holder = _shown(skeleton, qtbot)  # noqa: F841 -- kept: the skeleton lives in it
    drawn = skeleton.bones()
    assert len(drawn) == bones
    assert all(r.left() >= 0 and r.right() <= skeleton.width() + 0.5 for r in drawn)
    assert skeleton.height() >= max(r.bottom() for r in drawn)


def test_lines_end_short_and_read_from_the_right_in_arabic(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    skeleton = Skeleton(Shape.LINES, 3)
    holder = _shown(skeleton, qtbot)  # noqa: F841 -- kept: the skeleton lives in it
    first, _, last = skeleton.bones()
    assert last.width() < first.width()
    assert first.left() == 0
    skeleton.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    first, _, last = skeleton.bones()
    assert last.right() == pytest.approx(skeleton.width())
    assert last.left() > 0


def test_a_skeleton_shows_only_after_a_moment_and_its_clock_stops_with_it(  # type: ignore[no-untyped-def]
    themed: QApplication, qtbot
) -> None:
    skeleton = Skeleton(Shape.LINES, 2)
    holder = _shown(skeleton, qtbot)
    assert not skeleton.ready  # a short wait shows nothing, not a flash
    assert shine_running()
    qtbot.waitUntil(lambda: skeleton.ready, timeout=MOTION.skeleton_delay_ms * 10)
    holder.hide()
    assert not shine_running()


def test_a_cover_lies_over_its_pane_while_it_loads(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    pane = QWidget()
    pane.resize(400, 300)
    qtbot.addWidget(pane)
    pane.show()
    cover = SkeletonCover(pane, Shape.DETAIL, 4)
    assert not cover.covering
    cover.start()
    assert cover.covering and cover.geometry() == pane.rect()
    pane.resize(500, 320)
    assert cover.geometry() == pane.rect()
    assert cover.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    cover.stop()
    assert not cover.covering


def test_a_chat_card_shows_the_pages_to_come_while_it_works(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    card = ActionCard(Icon.SPARKLE, "Make a presentation")
    qtbot.addWidget(card)
    card.show()
    card.working("Making the document…", skeleton=(Shape.PAGES, 4))
    skeleton = card.skeleton
    assert skeleton is not None and skeleton.shape is Shape.PAGES
    qtbot.waitUntil(skeleton.isVisible)
    card.done("Saved deck.pptx in Downloads.")
    assert card.skeleton is None


def test_a_loading_screen_shows_its_content_s_shape(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    window = MainWindow(demo_services(seconds_per_stage=0.01))
    qtbot.addWidget(window)
    window.show()
    window.go(ScreenId.OVERVIEW)
    overview = window.screens[ScreenId.OVERVIEW]
    overview.preview_state(ScreenState.LOADING)
    assert [s.shape for s in overview.skeletons] == [Shape.CARDS, Shape.ROWS]
    assert all(s.isVisible() for s in overview.skeletons)
    overview.show_ready()
    assert not any(s.isVisible() for s in overview.skeletons)


def test_an_answer_shows_its_shape_until_its_first_word(themed: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    from offline_analyzer.interfaces.gui.screens.chat import _Turn

    turn = _Turn("Answer")
    qtbot.addWidget(turn)
    turn.show()
    turn.wait("Searching your documents")
    assert turn.skeleton.isVisible()
    turn.add("The total is")
    assert not turn.skeleton.isVisible()
