"""Card and section header: the two ways a screen groups things."""

from __future__ import annotations

from enum import Enum

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from offline_analyzer.interfaces.gui.theme.tokens import METRIC, SPACE, TYPE, TextStyle
from offline_analyzer.interfaces.gui.widgets.text import Label


class Card(QFrame):
    """A white panel with a hairline border. With a title it gets a header row
    (`METRIC.column_header` tall), ruled off from the body; `trailing` sits at the
    header's right (a count, an action).

    Add content to `card.body`. Pass `padded=False` when the content brings its own
    edges, like a table or a list of rows that are ruled to the card's border.
    """

    def __init__(
        self,
        title: str | None = None,
        *,
        trailing: QWidget | None = None,
        padded: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        if title is not None:
            header = QFrame(self)
            header.setProperty("rule", "bottom")
            header.setFixedHeight(METRIC.column_header)
            row = QHBoxLayout(header)
            row.setContentsMargins(METRIC.card_padding, 0, METRIC.card_padding, 0)
            row.setSpacing(SPACE.xs)
            row.addWidget(Label(title, TYPE.strong))
            row.addStretch(1)
            if trailing is not None:
                row.addWidget(trailing)
            outer.addWidget(header)

        content = QWidget(self)
        self.body = QVBoxLayout(content)
        pad = METRIC.card_padding if padded else 0
        self.body.setContentsMargins(pad, pad, pad, pad)
        self.body.setSpacing(SPACE.sm)
        outer.addWidget(content)


class HeaderLevel(Enum):
    SCREEN = TYPE.display
    SECTION = TYPE.subtitle

    @property
    def style(self) -> TextStyle:
        return self.value


class SectionHeader(QWidget):
    """A heading with an optional one-line description, and actions on the right.

    At SCREEN level it is the top of a screen: title left, that screen's primary action
    right. At SECTION level it heads a group inside a screen.
    """

    def __init__(
        self,
        title: str,
        description: str | None = None,
        *,
        level: HeaderLevel = HeaderLevel.SECTION,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE.md)

        # A screen's title and its one-line description share a row (the redesign):
        # the menus across the top took a row's height, and the screen gives it back.
        screen = level is HeaderLevel.SCREEN
        text = QHBoxLayout() if screen else QVBoxLayout()
        text.setSpacing(SPACE.sm if screen else SPACE.xxs)
        self.title = Label(title, level.style)
        text.addWidget(
            self.title, 0, Qt.AlignmentFlag.AlignBaseline if screen else Qt.AlignmentFlag(0)
        )
        if description:
            self.description = Label(description, TYPE.small, tone="muted", wrap=True)
            text.addWidget(
                self.description,
                1,
                Qt.AlignmentFlag.AlignVCenter if screen else Qt.AlignmentFlag(0),
            )
        row.addLayout(text, 1)

        self._actions = QHBoxLayout()
        self._actions.setSpacing(SPACE.xs)
        row.addLayout(self._actions)

    def add_action(self, widget: QWidget) -> None:
        self._actions.addWidget(widget)
