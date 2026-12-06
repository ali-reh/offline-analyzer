"""Design tokens: the only place the GUI's colors, type and sizes are written down.

Values come from the 2026-11 redesign (docs/design/ui-review/refactor.html): neutral greys and one
indigo accent, used only for the main action, the current place and focus. Screens and
widgets read these names; a hex code, font name or pixel number outside `theme/` is a
bug, and a test looks for them.

There are two sets of colors, light (the defaults below) and DARK_COLORS / DARK_RAMP;
`use_theme` picks one at start-up. Sizes, type and spacing are the same in both.

Sizes are device-independent pixels. Qt multiplies them by the screen's scale
factor, so 36 here is 36 physical pixels at 100% and 54 at 150%.

This module does not import Qt, so tests and tools can read the tokens without it.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from enum import Enum
from typing import Any


@dataclass(frozen=True)
class Colors:
    # Surfaces
    ground: str = "#F6F6F7"  # window background behind cards and panels
    surface: str = "#FFFFFF"  # cards, panels, tables, inputs
    hover: str = "#F1F1F3"  # hovered rows and ghost buttons
    # A skeleton's shapes where content is coming, and the shine that runs over them.
    skeleton: str = "#E9E9EC"
    skeleton_shine: str = "#F5F5F7"
    selection: str = "#EEF0FF"  # selected rows, active rail item

    # Text. Muted is for metadata; subtle is for placeholders and hints only, because
    # it is below 4.5:1 on white and must not carry anything the user has to read.
    text: str = "#18181B"
    text_secondary: str = "#3F3F46"  # explanations under a heading: empty states, health
    text_muted: str = "#52525B"
    text_subtle: str = "#71717A"
    text_on_accent: str = "#FFFFFF"

    # Accent: primary actions, focus, links, the selection bar
    accent: str = "#4F46E5"
    accent_hover: str = "#4338CA"
    accent_pressed: str = "#3730A3"
    # accent_strong is for small accent text on ground, where plain accent is under 4.5:1
    accent_strong: str = "#3730A3"

    # Lines
    border: str = "#E6E6E9"  # hairlines between rows and around cards
    border_strong: str = "#D4D4D8"  # inputs and dividers that must read
    header: str = "#F6F6F7"  # column headers and the status bar

    highlight: str = "#E0E7FF"  # a search match inside a snippet or page
    doubt: str = "#F9E2B2"  # a word the OCR was unsure of, behind warning_fg text

    # Feedback. Info shares the accent family; there is no separate blue.
    info_bg: str = "#EEF0FF"
    info_fg: str = "#1E1B4B"
    info_border: str = "#C7D2FE"
    danger: str = "#E5484D"  # icons and indicators, never text
    danger_bg: str = "#FDECEC"
    danger_fg: str = "#A11D23"  # text on danger_bg
    danger_border: str = "#F5B5B7"
    warning_bg: str = "#FFF7E6"
    warning_fg: str = "#7A4D00"
    warning_border: str = "#F1CF8E"
    toast: str = "#18181B"  # the one dark surface: toasts float over any screen
    # Dims the window behind the command palette: neutral 900 at 45%, as #AARRGGBB.
    scrim: str = "#6609090B"


@dataclass(frozen=True)
class Ramp:
    """Neutral and accent steps, for status pills and tints that have no semantic name."""

    neutral_100: str = "#FFFFFF"
    neutral_200: str = "#F4F4F5"
    neutral_300: str = "#E4E4E7"
    neutral_400: str = "#D4D4D8"
    neutral_500: str = "#A1A1AA"
    neutral_600: str = "#71717A"
    neutral_700: str = "#52525B"
    neutral_800: str = "#3F3F46"
    neutral_900: str = "#18181B"
    accent_100: str = "#EEF0FF"
    accent_200: str = "#E0E7FF"
    accent_300: str = "#C7D2FE"
    accent_400: str = "#818CF8"
    accent_500: str = "#4F46E5"
    accent_600: str = "#4338CA"
    accent_700: str = "#3730A3"
    accent_800: str = "#312E81"
    accent_900: str = "#1E1B4B"


class FontFamily(Enum):
    """Fallback lists, first installed wins. Segoe UI Variable ships with Windows 11;
    Segoe UI covers Windows 10 and Arabic; Source Sans 3 is the bundled fallback (D3).
    """

    TEXT = ("Segoe UI Variable Text", "Segoe UI", "Source Sans 3")
    DISPLAY = ("Segoe UI Variable Display", "Segoe UI", "Source Sans 3")
    MONO = ("Cascadia Mono", "Consolas")


@dataclass(frozen=True)
class TextStyle:
    size: float  # px
    weight: int  # CSS weight, 100-900, which is also Qt 6's QFont.Weight scale
    line_height: float = 1.0  # multiple of size; applied to reading text documents
    family: FontFamily = FontFamily.TEXT


@dataclass(frozen=True)
class Typography:
    display: TextStyle = TextStyle(22, 600, family=FontFamily.DISPLAY)  # screen titles
    title: TextStyle = TextStyle(18, 600, family=FontFamily.DISPLAY)  # panel titles
    subtitle: TextStyle = TextStyle(15, 600)  # section headings
    body: TextStyle = TextStyle(14, 400, line_height=1.6)
    strong: TextStyle = TextStyle(14, 600, line_height=1.6)
    small: TextStyle = TextStyle(12.5, 400)  # captions and metadata; the floor for text
    small_strong: TextStyle = TextStyle(12.5, 600)  # pills, timeline dates
    control: TextStyle = TextStyle(13, 400)  # filter chips
    control_strong: TextStyle = TextStyle(13, 600, family=FontFamily.DISPLAY)  # segments
    mono: TextStyle = TextStyle(13, 400, family=FontFamily.MONO)  # paths and commands


@dataclass(frozen=True)
class Spacing:
    """The 4px scale. Gaps and margins pick from here rather than inventing a number."""

    xxs: int = 4
    xs: int = 8
    sm: int = 12
    md: int = 16
    lg: int = 24
    xl: int = 32
    xxl: int = 48
    xxxl: int = 64


@dataclass(frozen=True)
class Metrics:
    title_bar: int = 36
    top_bar: int = 48  # the menus across the top (the new UI, replacing the rail)
    menu_width: int = 372  # a top-bar menu, with its icons and one-line descriptions
    menu_item: int = 48  # one entry: a title over a one-line description
    menu_icon: int = 32  # the tinted square an entry's icon sits in
    top_search_width: int = 280  # "Search or run a command", top right
    rail: int = 248
    rail_collapsed: int = 56
    rail_item: int = 40
    screen_padding: int = 24
    card_padding: int = 16
    section_gap: int = 24
    column_header: int = 36
    table_row: int = 40
    cell_padding_x: int = 12
    button_primary: int = 36
    button_secondary: int = 32  # also filter chips and icon buttons
    button_compact: int = 28  # buttons inside popovers and progress rows
    button_padding_x: int = 16  # primary
    button_padding_x_secondary: int = 12  # secondary, ghost and chips
    segment_padding_x: int = 14
    input: int = 36
    input_padding_x: int = 12
    status_bar: int = 28
    selection_bar: int = 3  # the accent bar on the active rail item and selected row
    border: int = 1
    pill_padding_x: int = 8
    pill_padding_y: int = 1
    progress_bar: int = 6
    skeleton_line: int = 12  # one line of text in a skeleton
    sheet_dash: int = 18  # one question's dash in the question box's progress
    sheet_dash_height: int = 4
    skeleton_title: int = 20  # a title, or a card's figure
    page_thumb: int = 170  # a page picture's width: made documents in the chat
    chat_column: int = 780  # the conversation and its message box, centred (Claude's)
    timeline_date: int = 96  # width of the date column
    timeline_dot: int = 8
    avatar: int = 48  # the initials badge on an entity profile
    health_dot: int = 20
    status_dot: int = 8  # the state marks in the status bar
    badge: int = 18  # the warning count on Settings & health
    popover_width: int = 380  # the activity popover
    palette_width: int = 620  # the command palette
    palette_top: int = 120  # the palette's distance from the top of the window
    palette_header: int = 52
    toast_max_width: int = 480
    reading_column_ch: int = 78  # measured in widths of "0" in the body font
    message_column_ch: int = 70  # banners and health details
    empty_column_ch: int = 62  # the explanation in an empty state
    window_min_width: int = 1180
    window_min_height: int = 740
    window_width: int = 1440
    window_height: int = 900


@dataclass(frozen=True)
class Radii:
    control: int = 8  # buttons, inputs, cards
    popover: int = 12  # menus, tooltips, the activity popover
    tag: int = 6  # tags, pills, badges


@dataclass(frozen=True)
class Focus:
    """The keyboard focus ring is drawn outside the control, not as a border change,
    so it reads on every background and never shifts the layout."""

    width: int = 2
    offset: int = 2
    color: str = Colors.accent


@dataclass(frozen=True)
class IconSizes:
    """Icons are 24-unit stroke drawings scaled to these sizes."""

    inline: int = 13  # chevrons, health ticks, next to small text
    control: int = 16  # inside buttons and fields
    banner: int = 18  # banners, progress cards, the rail and the palette
    empty: int = 40  # empty states
    stroke: float = 2.0
    stroke_light: float = 1.4  # large icons, which look heavy at the normal stroke


@dataclass(frozen=True)
class Motion:
    toast_ms: int = 6000  # long enough to reach Undo
    #: Search-as-you-type waits this long after the last key, so a word typed at
    #: speed is one search, not one per letter.
    search_debounce_ms: int = 350
    max_animation_ms: int = 150
    #: A skeleton stays blank this long, so a wait shorter than it shows nothing.
    skeleton_delay_ms: int = 200
    skeleton_cycle_ms: int = 1600  # the shine crossing the window once
    skeleton_frame_ms: int = 40


#: The dark theme. Same names, same jobs: each value is the one that does that token's
#: job on a dark window, so a screen never asks which theme it is in. Two rules make
#: that hold. Accent is a light blue there, so text on it (text_on_accent) is dark.
#: And the toast stays the inverse of the window -- light here -- because it has to
#: stand out from whatever screen it floats over.
DARK_COLORS = Colors(
    ground="#09090B",
    surface="#141417",
    hover="#1C1C21",
    skeleton="#222227",
    skeleton_shine="#2E2E35",
    selection="#1F2044",
    text="#ECECEF",
    text_secondary="#C4C4CC",
    text_muted="#A1A1AA",
    text_subtle="#7C7C86",
    text_on_accent="#0B0B10",
    accent="#8B8CF8",
    accent_hover="#A5A6FB",
    accent_pressed="#C4C5FD",
    accent_strong="#A5A6FB",
    border="#26262B",
    border_strong="#36363D",
    header="#0E0E11",
    highlight="#2E2F66",
    doubt="#4A3A12",
    info_bg="#1A1B3A",
    info_fg="#E0E7FF",
    info_border="#3B3D7A",
    danger="#FF6369",
    danger_bg="#3A1618",
    danger_fg="#FFB4B4",
    danger_border="#7A2A2E",
    warning_bg="#33280F",
    warning_fg="#F2C66D",
    warning_border="#6E5520",
    toast="#ECECEF",
    scrim="#A6000000",
)

#: The steps turned round: 100 is still the one nearest the surface and 900 the one
#: furthest from it, so a 100 tint behind 900 text reads in either theme.
DARK_RAMP = Ramp(
    neutral_100="#141417",
    neutral_200="#1C1C21",
    neutral_300="#26262B",
    neutral_400="#36363D",
    neutral_500="#52525B",
    neutral_600="#71717A",
    neutral_700="#C4C4CC",
    neutral_800="#D4D4D8",
    neutral_900="#ECECEF",
    accent_100="#1F2044",
    accent_200="#272A5C",
    accent_300="#343878",
    accent_400="#5458C8",
    accent_500="#8B8CF8",
    accent_600="#A5A6FB",
    accent_700="#C4C5FD",
    accent_800="#D9DAFE",
    accent_900="#E0E7FF",
)

COLOR = Colors()
RAMP = Ramp()
TYPE = Typography()
SPACE = Spacing()
METRIC = Metrics()
RADIUS = Radii()
FOCUS = Focus()
ICON = IconSizes()
MOTION = Motion()


class TokenColor(str):
    """A color token's value that remembers which token it is.

    It is the hex string everywhere a string goes. What it adds is for whatever keeps
    a color to draw with later -- an icon made in `text_muted` -- which asks `live` for
    that token's value in the theme in use when it draws, and so follows a change of
    theme without being made again.
    """

    token: str

    def __new__(cls, value: str, token: str) -> TokenColor:
        color = super().__new__(cls, value)
        color.token = token
        return color


def use_theme(*, dark: bool) -> None:
    """Fill COLOR, RAMP and the focus ring with one theme's values.

    In place, because every module took `COLOR` by name when it was imported; a new
    object would reach none of them. What reads a token when it draws picks the new
    value up at once; what kept one keeps a TokenColor, and `live` turns it into the
    new value. apply_theme then has everything on screen drawn again.
    """
    for target, source in (
        (COLOR, DARK_COLORS if dark else Colors()),
        (RAMP, DARK_RAMP if dark else Ramp()),
    ):
        for f in fields(source):
            object.__setattr__(target, f.name, TokenColor(getattr(source, f.name), f.name))
    object.__setattr__(FOCUS, "color", COLOR.accent)


def token(name: str) -> str:
    """A color token by name, from COLOR or RAMP, as the current theme has it."""
    return getattr(COLOR, name, None) or getattr(RAMP, name)  # type: ignore[no-any-return]


def live(color: str) -> str:
    """`color` in the theme in use now: a token's current value, or a color that is
    not a token as it is."""
    return token(color.token) if isinstance(color, TokenColor) else color


class Tone(Enum):
    """Filled color pairs for pills, tags and banners: (background, foreground, border).

    Held as token names and looked up when drawn, so a tone follows the theme.
    """

    NEUTRAL = ("neutral_200", "neutral_800", "neutral_400")
    ACCENT = ("accent_100", "accent_900", "accent_300")
    WARNING = ("warning_bg", "warning_fg", "warning_border")
    DANGER = ("danger_bg", "danger_fg", "danger_border")

    @property
    def background(self) -> str:
        return token(self.value[0])

    @property
    def foreground(self) -> str:
        return token(self.value[1])

    @property
    def border(self) -> str:
        return token(self.value[2])


def token_items(group: Any) -> list[tuple[str, Any]]:
    """(name, value) pairs of a token group, in declaration order, for the gallery."""
    return [(f.name, getattr(group, f.name)) for f in fields(group)]


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG 2 contrast between two #RRGGBB colors, 1.0 to 21.0."""
    lighter, darker = sorted(
        (_relative_luminance(foreground), _relative_luminance(background)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def _relative_luminance(color: str) -> float:
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


# Light until apply_theme says otherwise, held as TokenColors from the start: a color
# kept before the first change of theme has to know its token as well.
use_theme(dark=False)
