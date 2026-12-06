"""Buttons. One primary per screen; secondary for everything else that is a command;
ghost for low-stakes actions beside others; link for navigation inside text."""

from __future__ import annotations

from enum import StrEnum

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget

from offline_analyzer.interfaces.gui.i18n import t
from offline_analyzer.interfaces.gui.theme.fonts import font, set_text_style
from offline_analyzer.interfaces.gui.theme.tokens import ICON, TYPE, token
from offline_analyzer.interfaces.gui.widgets.icons import Icon, icon
from offline_analyzer.interfaces.gui.widgets.text import is_rtl, isolate


class Variant(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    GHOST = "ghost"
    LINK = "link"
    ICON = "icon"


#: Token names, looked up when the icon is drawn, so they follow the theme.
_ICON_COLOR = {
    Variant.PRIMARY: "text_on_accent",
    Variant.SECONDARY: "text",
    Variant.GHOST: "accent_strong",
    Variant.LINK: "accent_strong",
    Variant.ICON: "text_muted",
}


class Button(QPushButton):
    def __init__(
        self,
        text: str = "",
        variant: Variant = Variant.SECONDARY,
        *,
        icon_name: Icon | None = None,
        icon_color: str | None = None,
        compact: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setText(text)
        self.setProperty("variant", variant.value)
        if compact:
            self.setProperty("size", "compact")
        style = TYPE.strong if variant is Variant.PRIMARY else TYPE.body
        set_text_style(self, TYPE.small if compact else style)
        if icon_name is not None:
            self.setIcon(icon(icon_name, icon_color or token(_ICON_COLOR[variant])))
            self.setIconSize(QSize(ICON.control, ICON.control))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # Enter in a dialog must not press whichever button last had focus.
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def setText(self, text: str) -> None:
        # Qt reads "&" as a mnemonic marker: "Settings & health" would lose its "&"
        # and underline the space. Button text is always literal.
        super().setText(t(text).replace("&", "&&"))

    def text(self) -> str:
        return super().text().replace("&&", "&")


class IconButton(Button):
    """A square button with only an icon. `label` is required: it is the tooltip and
    what a screen reader says, because the icon alone says nothing to either."""

    def __init__(
        self,
        icon_name: Icon,
        label: str,
        *,
        icon_color: str | None = None,
        compact: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            "",
            Variant.ICON,
            icon_name=icon_name,
            icon_color=icon_color,
            compact=compact,
            parent=parent,
        )
        self.setToolTip(label)
        self.setAccessibleName(label)


class ToggleButton(QPushButton):
    """A small on/off option beside a field, as an editor's Find shows "Aa" for
    match case. `label` names it for screen readers and the tooltip; `keys`, when
    given, is the shortcut the tooltip mentions (the screen registers it)."""

    def __init__(
        self,
        text: str,
        label: str,
        *,
        keys: str = "",
        underline: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.setProperty("variant", "toggle")
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.label = label
        self._keys = keys
        style = font(TYPE.control_strong)
        style.setUnderline(underline)
        self.setFont(style)
        self.toggled.connect(self._describe)
        self._describe(False)

    def _describe(self, on: bool) -> None:
        state = "on" if on else "off"
        keys = f" ({self._keys})" if self._keys else ""
        self.setToolTip(f"{self.label}{keys}: {state}")
        self.setAccessibleName(self.label)
        self.setAccessibleDescription(state)


class LinkButton(Button):
    """Text that navigates: a source page, "Open in Documents". Keyboard-reachable,
    unlike a link inside a QLabel."""

    def __init__(self, text: str, *, small: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(text, Variant.LINK, parent=parent)
        set_text_style(self, TYPE.small if small else TYPE.body)
        self.setProperty("focusRadius", 0)
        self._direct(text)

    def setText(self, text: str) -> None:
        self._direct(t(text))

    def text(self) -> str:
        """What was set, without the isolate marks _direct shows it with."""
        return self._plain

    _plain = ""

    def _direct(self, text: str) -> None:
        # A link is often a name -- an entity, a file -- and an Arabic one must read
        # right to left, as the same name does in a Label, and sit at the left edge
        # like the rest (text.ARABIC_ALIGN). A right-to-left button cannot: Qt puts it
        # against its own leading edge, the right, and mirrors the stylesheet's
        # text-align. So the button stays left to right and the name is isolated: it
        # reads in its own direction as one unit, set from the left.
        self._plain = text
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        Button.setText(self, isolate(text) if is_rtl(text) else text)
