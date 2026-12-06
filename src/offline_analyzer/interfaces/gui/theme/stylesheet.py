"""The application stylesheet, generated from the tokens.

It styles Qt's stock widgets so an unstyled control already looks like the design,
and it holds the rules the components in widgets/ select with dynamic properties.
Variants are chosen with properties, never object names or per-widget sheets:

    button.setProperty("variant", "primary")   # primary | secondary (default) | ghost
                                               # | link | icon
    button.setProperty("size", "compact")      # 28px, inside popovers and progress rows
    label.setProperty("tone", "muted")         # secondary | muted | subtle | accent
                                               # | danger | warning
    frame.setProperty("card", True)            # a surface panel with a hairline border
    frame.setProperty("rule", "bottom")        # a hairline under a header or row
    line_edit.setProperty("invalid", True)     # danger border

Fonts are not set here (see fonts.py), and neither is the focus ring (see focus.py):
the stylesheet only turns off Qt's own dotted focus rectangle. Every :hover and :focus
rule also answers to the `showHover` / `showFocus` property, generated below, so a
gallery can show those looks on controls that have neither the mouse nor focus.
"""

from __future__ import annotations

import re

from offline_analyzer.interfaces.gui.theme.tokens import (
    COLOR,
    ICON,
    METRIC,
    RADIUS,
    RAMP,
    SPACE,
    Colors,
    Metrics,
    Radii,
)


def build_stylesheet(
    colors: Colors = COLOR, metrics: Metrics = METRIC, radii: Radii = RADIUS
) -> str:
    c, m, r = colors, metrics, radii
    # Qt's min-height on a styled control sets its content box, so the box plus its
    # top and bottom border has to come out at the token height.
    inner = m.border * 2
    button_2nd = m.button_secondary - inner
    button_1st = m.button_primary - inner
    button_compact = m.button_compact - inner
    field = m.input - inner
    # A chip's chevron is painted in its right padding.
    chip_right = m.button_padding_x_secondary + ICON.inline + SPACE.xs
    fields = "QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit"

    def each(selector_suffix: str) -> str:
        return ", ".join(f"{name}{selector_suffix}" for name in fields.split(", "))

    return _with_forced_states(f"""
QWidget {{
    color: {c.text};
    selection-background-color: {c.selection};
    selection-color: {c.text};
}}

QMainWindow, QDialog {{
    background: {c.ground};
}}

QFrame[card="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.control}px;
}}
QFrame[rule="bottom"] {{
    background: transparent;
    border: none;
    border-bottom: {m.border}px solid {c.border};
    border-radius: 0;
}}

QLabel[tone="secondary"] {{ color: {c.text_secondary}; }}
QLabel[tone="muted"] {{ color: {c.text_muted}; }}
QLabel[tone="subtle"] {{ color: {c.text_subtle}; }}
QLabel[tone="danger"] {{ color: {c.danger_fg}; }}
QLabel[tone="warning"] {{ color: {c.warning_fg}; }}
QLabel[tone="accent"] {{ color: {c.accent_strong}; }}
QLabel[tone="info"] {{ color: {c.info_fg}; }}
QLabel:disabled {{ color: {c.text_subtle}; }}

QLabel[kbd="true"] {{
    color: {c.text_muted};
    background: {c.header};
    border-radius: {r.tag}px;
    padding: {SPACE.xxs // 2}px {SPACE.xxs + SPACE.xxs // 2}px;
}}

QToolTip {{
    color: {c.text_on_accent};
    background: {c.toast};
    border: none;
    border-radius: {r.popover}px;
    padding: {SPACE.xxs}px {SPACE.xs}px;
}}

/* Buttons */

QPushButton {{
    min-height: {button_2nd}px;
    max-height: {button_2nd}px;
    padding: 0 {m.button_padding_x_secondary}px;
    color: {c.text};
    background: {c.surface};
    border: {m.border}px solid {c.border_strong};
    border-radius: {r.control}px;
    outline: none;
}}
QPushButton:hover {{ background: {c.hover}; border-color: {RAMP.neutral_500}; }}
QPushButton:pressed {{ background: {RAMP.neutral_300}; }}
QPushButton:disabled {{
    color: {c.text_subtle};
    background: {c.ground};
    border-color: {c.border};
}}
QPushButton[size="compact"] {{
    min-height: {button_compact}px;
    max-height: {button_compact}px;
}}

QPushButton[variant="primary"] {{
    min-height: {button_1st}px;
    max-height: {button_1st}px;
    padding: 0 {m.button_padding_x}px;
    color: {c.text_on_accent};
    background: {c.accent};
    border-color: {c.accent};
}}
QPushButton[variant="primary"]:hover {{
    background: {c.accent_hover};
    border-color: {c.accent_hover};
}}
QPushButton[variant="primary"]:pressed {{
    background: {c.accent_pressed};
    border-color: {c.accent_pressed};
}}
/* The status bar's "N tasks running": small regular text, which on the plain accent
   draws just under 4.5:1. The next accent step clears it with room to spare. */
QPushButton[variant="primary"][busy="true"] {{
    background: {c.accent_hover};
    border-color: {c.accent_hover};
}}
QPushButton[variant="primary"][busy="true"]:hover {{
    background: {c.accent_pressed};
    border-color: {c.accent_pressed};
}}
QPushButton[variant="primary"]:disabled {{
    color: {c.text_on_accent};
    background: {RAMP.accent_300};
    border-color: {RAMP.accent_300};
}}

QPushButton[variant="ghost"], QPushButton[variant="icon"] {{
    color: {c.accent_strong};
    background: transparent;
    border-color: transparent;
}}
QPushButton[variant="ghost"]:hover, QPushButton[variant="icon"]:hover {{
    background: {c.hover};
}}
QPushButton[variant="ghost"]:pressed, QPushButton[variant="icon"]:pressed {{
    background: {RAMP.neutral_300};
}}
QPushButton[variant="ghost"]:disabled, QPushButton[variant="icon"]:disabled {{
    color: {c.text_subtle};
    background: transparent;
    border-color: transparent;
}}
QPushButton[variant="icon"] {{
    min-width: {button_2nd}px;
    max-width: {button_2nd}px;
    padding: 0;
}}
QPushButton[variant="icon"][size="compact"] {{
    min-width: {button_compact}px;
    max-width: {button_compact}px;
}}

QPushButton[variant="link"] {{
    min-height: 0;
    padding: 0;
    color: {c.accent_strong};
    background: transparent;
    border: none;
    text-align: left;
}}
QPushButton[variant="link"]:hover {{ text-decoration: underline; }}
QPushButton[variant="link"]:pressed {{ color: {RAMP.accent_900}; }}
QPushButton[variant="link"]:disabled {{ color: {c.text_subtle}; }}

/* Toggle: a square on/off option beside a field (Find's "Aa") */

QPushButton[variant="toggle"] {{
    min-width: {field}px;
    max-width: {field}px;
    min-height: {field}px;
    max-height: {field}px;
    padding: 0;
    color: {c.text_muted};
    background: {c.surface};
    border-color: {c.border_strong};
}}
QPushButton[variant="toggle"]:hover {{ color: {c.text}; background: {c.hover}; }}
QPushButton[variant="toggle"]:checked {{
    color: {RAMP.accent_900};
    background: {RAMP.accent_100};
    border-color: {c.accent};
}}
QPushButton[variant="toggle"]:disabled {{
    color: {c.text_subtle};
    background: {c.ground};
    border-color: {c.border};
}}

/* Filter chip: a secondary button with a chevron, tinted while it filters */

QPushButton[chip="true"] {{
    padding-left: {m.button_padding_x_secondary}px;
    padding-right: {chip_right}px;
    text-align: left;
}}
QPushButton[chip="true"]:hover {{ background: {c.surface}; border-color: {c.text}; }}
QPushButton[chip="true"]:pressed {{ background: {c.hover}; }}
QPushButton[chip="true"][active="true"] {{
    color: {RAMP.accent_900};
    background: {RAMP.accent_100};
    border-color: {RAMP.accent_300};
}}
QPushButton[chip="true"][active="true"]:hover {{ border-color: {RAMP.accent_900}; }}
QPushButton[chip="true"][active="true"]:pressed {{ background: {RAMP.accent_200}; }}
QPushButton[chip="true"]:disabled {{
    color: {c.text_subtle};
    background: {c.ground};
    border-color: {c.border};
}}

/* Segmented control: one bordered frame, the checked segment filled with accent */

QFrame[segmented="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border_strong};
    border-radius: {r.control}px;
}}
QFrame[segmented="true"]:disabled {{ background: {c.ground}; border-color: {c.border}; }}
QPushButton[segment="true"] {{
    min-height: {field}px;
    max-height: {field}px;
    padding: 0 {m.segment_padding_x}px;
    color: {c.text};
    background: transparent;
    border: none;
    border-radius: 0;
}}
QPushButton[segment="true"][edge="first"] {{
    border-top-left-radius: {r.control - m.border}px;
    border-bottom-left-radius: {r.control - m.border}px;
}}
QPushButton[segment="true"][edge="last"] {{
    border-top-right-radius: {r.control - m.border}px;
    border-bottom-right-radius: {r.control - m.border}px;
}}
QPushButton[segment="true"]:hover {{ background: {c.hover}; }}
QPushButton[segment="true"]:pressed {{ background: {RAMP.neutral_300}; }}
QPushButton[segment="true"]:checked {{ color: {c.text_on_accent}; background: {c.accent}; }}
QPushButton[segment="true"]:checked:hover {{ background: {c.accent_hover}; }}
QPushButton[segment="true"]:disabled {{ color: {c.text_subtle}; background: transparent; }}
QPushButton[segment="true"]:checked:disabled {{
    color: {c.text_on_accent};
    background: {RAMP.accent_300};
}}

/* Fields */

{fields} {{
    min-height: {field}px;
    max-height: {field}px;
    padding: 0 {m.input_padding_x}px;
    color: {c.text};
    background: {c.surface};
    border: {m.border}px solid {c.border_strong};
    border-radius: {r.control}px;
}}
{each(":hover")} {{
    border-color: {RAMP.neutral_500};
}}
{each(":focus")} {{
    border-color: {c.accent};
}}
{each(":disabled")} {{
    color: {c.text_subtle};
    background: {c.ground};
    border-color: {c.border};
}}
QLineEdit[invalid="true"] {{ border-color: {c.danger}; }}
QLineEdit[search="true"] {{ padding-left: {SPACE.xxs}px; }}

QTextEdit, QPlainTextEdit, QTextBrowser {{
    color: {c.text};
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.control}px;
}}

/* Popovers */

QMenu, QComboBox QAbstractItemView {{
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.popover}px;
    padding: {SPACE.xxs}px;
}}
QMenu::item {{
    padding: {SPACE.xs}px {SPACE.sm}px;
    border-radius: {r.control}px;
}}
QMenu::item:selected {{ background: {c.hover}; }}
/* What cannot be done now reads as off, as a disabled button does, and does not
   light up under the pointer as if it could be clicked. */
QMenu::item:disabled {{ color: {c.text_subtle}; }}
QMenu::item:disabled:selected {{ background: transparent; }}
QMenu::separator {{ height: {m.border}px; background: {c.border}; margin: {SPACE.xxs}px 0; }}

/* Banners: tinted panel, hairline border, a thick bar down the left edge */

QFrame[banner="info"], QFrame[banner="warning"], QFrame[banner="error"] {{
    border-radius: {r.control}px;
    border-width: {m.border}px;
    border-style: solid;
    border-left-width: {m.selection_bar}px;
}}
QFrame[banner="info"] {{
    background: {c.info_bg};
    border-color: {c.info_border};
    border-left-color: {c.accent};
}}
QFrame[banner="warning"] {{
    background: {c.warning_bg};
    border-color: {c.warning_border};
    border-left-color: {c.warning_fg};
}}
QFrame[banner="error"] {{
    background: {c.danger_bg};
    border-color: {c.danger_border};
    border-left-color: {c.danger};
}}

/* Toast: the one dark surface */

QFrame[toast="true"] {{
    background: {c.toast};
    border: none;
    border-radius: {r.popover}px;
}}
QFrame[toast="true"] QLabel {{ color: {c.text_on_accent}; }}
QFrame[toast="true"] QPushButton[variant="ghost"],
QFrame[toast="true"] QPushButton[variant="icon"] {{
    color: {RAMP.accent_300};
}}
QFrame[toast="true"] QPushButton[variant="ghost"]:hover,
QFrame[toast="true"] QPushButton[variant="icon"]:hover {{
    background: {RAMP.neutral_800};
}}
QFrame[toast="true"] QPushButton[variant="ghost"]:pressed,
QFrame[toast="true"] QPushButton[variant="icon"]:pressed {{
    background: {RAMP.neutral_700};
}}

/* Progress */

QProgressBar {{
    min-height: {m.progress_bar}px;
    max-height: {m.progress_bar}px;
    background: {c.border};
    border: none;
    border-radius: {m.progress_bar // 2}px;
}}
QProgressBar::chunk {{
    background: {c.accent};
    border-radius: {m.progress_bar // 2}px;
}}
QProgressBar::chunk:disabled {{ background: {RAMP.neutral_500}; }}

/* Tables and lists. DataTable paints its own hover, selection and row rules. */

QTableView, QListView, QTreeView {{
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.control}px;
    gridline-color: {c.border};
    outline: none;
}}
QTableView::item {{
    padding: 0 {m.cell_padding_x}px;
}}
QListView::item, QTreeView::item {{
    padding: 0 {m.cell_padding_x}px;
    border-bottom: {m.border}px solid {c.border};
}}
QListView::item:hover, QTreeView::item:hover {{
    background: {c.hover};
}}
QListView::item:selected, QTreeView::item:selected {{
    color: {c.text};
    background: {c.selection};
}}
QHeaderView {{
    background: {c.header};
    border: none;
}}
QHeaderView::section {{
    padding: 0 {m.cell_padding_x}px;
    color: {c.text_muted};
    background: {c.header};
    border: none;
    border-bottom: {m.border}px solid {c.border};
}}

/* App shell: rail, status bar, popovers */

QFrame[rail="true"] {{
    background: {c.ground};
    border: none;
    border-right: {m.border}px solid {c.border};
}}
QFrame[rule="top"] {{
    border: none;
    border-top: {m.border}px solid {c.border};
}}
QPushButton[railItem="true"] {{
    min-height: {m.rail_item}px;
    max-height: {m.rail_item}px;
    padding: 0;
    color: {c.text};
    background: transparent;
    border: none;
    border-left: {m.selection_bar}px solid transparent;
    border-radius: 0;
}}
QPushButton[railItem="true"]:hover {{ background: {c.hover}; }}
QPushButton[railItem="true"]:pressed {{ background: {RAMP.neutral_300}; }}
QPushButton[railItem="true"]:checked {{
    background: {c.selection};
    border-left-color: {c.accent};
}}
QPushButton[railItem="true"][quiet="true"] {{ color: {c.text_muted}; }}

QFrame[topBar="true"] {{
    background: {c.surface};
    border: none;
    border-bottom: {m.border}px solid {c.border};
}}
QFrame[appMark="true"] {{ background: {c.accent}; border-radius: {r.control}px; }}
QPushButton[topMenu="true"] {{
    min-height: {button_2nd}px;
    padding: 0 {SPACE.sm}px;
    color: {c.text_muted};
    background: transparent;
    border: none;
    border-bottom: {m.selection_bar - 1}px solid transparent;
    border-radius: {r.control}px;
    font-weight: 500;
}}
QPushButton[topMenu="true"]:hover, QPushButton[topMenu="true"][open="true"] {{
    color: {c.text};
    background: {c.hover};
}}
QPushButton[topMenu="true"][current="true"] {{
    color: {c.text};
    border-bottom-color: {c.accent};
    border-bottom-left-radius: 0;
    border-bottom-right-radius: 0;
}}
QFrame[menuDrop="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border_strong};
    border-radius: {r.popover}px;
}}
QPushButton[menuEntry="true"] {{
    min-height: {m.menu_item + SPACE.sm}px;
    max-height: {m.menu_item + SPACE.sm}px;
    padding: 0;
    background: transparent;
    border: none;
    border-radius: {r.control}px;
    text-align: left;
}}
QPushButton[menuEntry="true"]:hover, QPushButton[menuEntry="true"]:focus {{
    background: {c.hover};
}}
QFrame[menuIcon="true"] {{ background: {c.hover}; border-radius: {r.control}px; }}
QPushButton[menuEntry="true"]:hover QFrame[menuIcon="true"],
QPushButton[menuEntry="true"]:focus QFrame[menuIcon="true"] {{ background: {c.selection}; }}
QFrame[menuSeparator="true"] {{ background: {c.border}; margin: {SPACE.xxs}px {SPACE.sm}px; }}
QLabel[kbd="true"] {{
    color: {c.text_muted};
    border: {m.border}px solid {c.border};
    border-radius: {r.tag}px;
    padding: 0 {SPACE.xxs + SPACE.xxs // 2}px;
}}
QLabel[menuBadge="true"] {{
    color: {c.warning_fg};
    background: {c.warning_bg};
    border-radius: {r.tag}px;
    padding: 0 {SPACE.xs}px;
}}
QPushButton[topSearch="true"] {{
    min-height: {button_2nd}px;
    background: {c.ground};
    border: {m.border}px solid {c.border};
    border-radius: {r.control}px;
    text-align: left;
}}
QPushButton[topSearch="true"]:hover {{ border-color: {c.border_strong}; }}
QPushButton[topIcon="true"] {{
    min-height: {button_2nd}px;
    min-width: {button_2nd}px;
    background: transparent;
    border: none;
    border-radius: {r.control}px;
}}
QPushButton[topIcon="true"]:hover {{ background: {c.hover}; }}
QPushButton[topIcon="true"][warn="true"] {{ background: {c.warning_bg}; }}
QLabel[healthCount="true"] {{ color: {c.warning_fg}; }}
QPushButton[startCard="true"] {{
    min-height: {m.menu_item + SPACE.lg}px;
    max-height: {m.menu_item + SPACE.xl}px;
    min-width: {m.menu_width - SPACE.xl}px;
    padding: 0;
    text-align: left;
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.popover}px;
}}
QPushButton[startCard="true"]:hover {{ border-color: {c.border_strong}; background: {c.ground}; }}
QPushButton[startCard="true"]:hover QFrame[menuIcon="true"] {{ background: {c.selection}; }}
QFrame[chatSide="true"] {{
    background: {c.ground};
    border: none;
    border-right: {m.border}px solid {c.border};
}}
/* The chat in Claude's design (2026-11-05): a flat sidebar of small words, the person's
   words in a soft bubble, the assistant's on the page, one rounded box to write in. */
QFrame[chatSidebar="true"] {{
    background: {c.ground};
    border: none;
    border-right: {m.border}px solid {c.border};
}}
QPushButton[sideNav="true"] {{
    text-align: left;
    background: transparent;
    border: none;
    border-radius: {r.control}px;
    padding: {SPACE.xxs}px {SPACE.xs}px;
    min-height: {button_compact}px;
    color: {c.text_secondary};
}}
QPushButton[sideNav="true"]:hover {{ background: {c.hover}; }}
QPushButton[sideNav="true"]:checked {{ background: {c.selection}; color: {c.text}; }}
QListWidget[results="true"][recents="true"] {{ background: transparent; border: none; }}
QFrame[recentRow="true"] {{ background: transparent; border: none; border-radius: {r.control}px; }}
QFrame[recentRow="true"]:hover {{ background: {c.hover}; }}
QFrame[recentRow="true"][current="true"] {{ background: {c.selection}; }}
QFrame[turn="assistant"], QFrame[card="true"][turn="assistant"] {{
    background: transparent;
    border: none;
}}
QFrame[turn="user"], QFrame[card="true"][turn="user"] {{
    background: {c.hover};
    border: none;
    border-radius: {r.popover}px;
}}
QFrame[composer="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border_strong};
    border-radius: {r.popover}px;
}}
QPlainTextEdit[plainField="true"] {{ border: none; background: transparent; }}
QScrollArea[conversation="true"], QScrollArea[conversation="true"] > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QFrame[actionCard="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.popover}px;
}}
QFrame[actionIcon="true"] {{ background: {c.selection}; border-radius: {r.control}px; }}
QFrame[fileChip="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.popover}px;
}}
QFrame[fileChip="true"]:hover {{ background: {c.hover}; border-color: {c.border_strong}; }}
QFrame[artifactCard="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.popover}px;
}}
QFrame[artifactCard="true"]:hover {{ border-color: {c.border_strong}; }}
QLabel[artifactPicture="true"] {{
    background: {c.ground};
    border-top-left-radius: {r.popover}px;
    border-top-right-radius: {r.popover}px;
    padding: {SPACE.sm}px {SPACE.md}px 0 {SPACE.md}px;
}}
QLabel[artifactWords="true"] {{ color: {c.text_secondary}; }}
QPushButton[makeTile="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.popover}px;
    padding: {SPACE.sm}px {SPACE.lg}px;
}}
QPushButton[makeTile="true"]:hover {{ background: {c.hover}; border-color: {c.border_strong}; }}
QLabel[pagePicture="true"] {{ border: {m.border}px solid {c.border_strong}; }}
QLabel[actionState="done"] {{ color: {c.accent_strong}; }}
QLabel[actionState="off"] {{ color: {c.text_muted}; }}
QPushButton[choice="true"] {{
    min-height: {button_compact}px;
    max-height: {button_compact}px;
    padding: 0 {m.button_padding_x_secondary}px;
    color: {c.text_muted};
    background: {c.ground};
    border: {m.border}px solid {c.border};
    border-radius: {r.control}px;
}}
QPushButton[choice="true"]:hover {{ color: {c.text}; }}
QFrame[questionSheet="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border_strong};
    border-top: 3px solid {c.accent};
    border-radius: {r.popover}px;
}}
QLabel[sheetChip="true"] {{
    color: {c.accent_strong};
    background: {c.selection};
    border-radius: {r.control}px;
    padding: 2px {SPACE.xs}px;
}}
QFrame[sheetStep="done"] {{ background: {c.accent}; border-radius: 2px; }}
QFrame[sheetStep="todo"] {{ background: {c.border_strong}; border-radius: 2px; }}
QPushButton[sheetOption="true"] {{
    text-align: left;
    padding: {SPACE.sm}px {SPACE.md}px;
    color: {c.text};
    background: {c.ground};
    border: {m.border}px solid {c.border};
    border-radius: {r.control}px;
}}
QPushButton[sheetOption="true"]:hover {{ border-color: {c.accent}; background: {c.hover}; }}
QPushButton[sheetOption="true"]:checked {{
    border: 2px solid {c.accent};
    background: {c.selection};
    color: {c.accent_strong};
}}
QPlainTextEdit[sheetAnswer="true"] {{
    background: {c.ground};
    border: {m.border}px solid {c.border_strong};
    border-radius: {r.control}px;
    padding: {SPACE.xs}px {SPACE.sm}px;
}}
QPlainTextEdit[sheetAnswer="true"]:focus {{ border-color: {c.accent}; }}
QPushButton[choice="true"]:checked {{
    color: {c.text};
    background: {c.surface};
    border-color: {c.accent};
}}

QLabel[badge="true"] {{
    color: {c.text_on_accent};
    background: {c.danger_fg};
    border-radius: {m.badge // 2}px;
    min-width: {m.badge}px;
    max-width: {m.badge}px;
    min-height: {m.badge}px;
    max-height: {m.badge}px;
}}

QFrame[statusBar="true"] {{
    background: {c.header};
    border: none;
    border-top: {m.border}px solid {c.border};
}}
QFrame[statusBar="true"] QPushButton {{
    min-height: {m.status_bar - 4 * m.border}px;
    max-height: {m.status_bar - 4 * m.border}px;
}}
QFrame[statusBar="true"] QPushButton[variant="primary"] {{
    padding: 0 {m.button_padding_x_secondary}px;
}}

QFrame[popover="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.popover}px;
}}
QLineEdit[bare="true"] {{
    min-height: {m.palette_header - m.border}px;
    max-height: {m.palette_header - m.border}px;
    padding: 0;
    background: transparent;
    border: none;
}}
QListWidget[commands="true"] {{
    background: transparent;
    border: none;
}}

/* Search results and the reading pane */

QFrame[resultRow="true"] {{
    background: {c.surface};
    border: none;
    border-bottom: {m.border}px solid {c.border};
    border-left: {m.selection_bar}px solid transparent;
    border-radius: 0;
}}
QFrame[resultRow="true"]:hover {{ background: {c.hover}; }}
QFrame[resultRow="true"][current="true"] {{
    background: {c.selection};
    border-left-color: {c.accent};
}}
QListWidget[results="true"] {{
    background: {c.surface};
    border: none;
    border-radius: 0;
}}
QListWidget[results="true"]::item {{ padding: 0; border: none; }}
QListWidget[results="true"]::item:selected {{ background: transparent; }}
QFrame[toolbar="true"] {{
    background: {c.header};
    border: none;
    border-bottom: {m.border}px solid {c.border};
    border-radius: 0;
}}
QFrame[toolbar="review"] {{
    background: {c.info_bg};
    border: none;
    border-bottom: {m.border}px solid {c.info_border};
    border-radius: 0;
}}
QFrame[formatCard="true"] {{
    background: {c.surface};
    border: {m.border}px solid {c.border};
    border-radius: {r.control}px;
}}
QFrame[formatCard="true"]:hover {{ border-color: {c.border_strong}; }}
QFrame[formatCard="true"]:focus {{ border-color: {c.accent}; }}
QFrame[formatCard="true"][selected="true"] {{
    background: {c.info_bg};
    border-color: {c.accent};
}}
QFrame[wordPanel="true"], QFrame[askPanel="true"] {{
    background: {c.surface};
    border: none;
    border-top: {m.border}px solid {c.border_strong};
    border-radius: 0;
}}
QFrame[wordPanel="true"][doubtful="true"], QFrame[askPanel="true"] {{
    background: {c.warning_bg};
    border-top-color: {c.warning_border};
}}
QTextBrowser[reader="true"] {{
    background: {c.surface};
    border: none;
}}

/* Scrolling */

QScrollBar:vertical {{ width: {SPACE.sm}px; background: transparent; margin: 0; }}
QScrollBar:horizontal {{ height: {SPACE.sm}px; background: transparent; margin: 0; }}
QScrollBar::handle {{
    background: {c.border_strong};
    border-radius: {SPACE.xxs}px;
    margin: {SPACE.xxs // 2}px;
}}
QScrollBar::handle:hover {{ background: {RAMP.neutral_500}; }}
QScrollBar::handle:vertical {{ min-height: {SPACE.xl}px; }}
QScrollBar::handle:horizontal {{ min-width: {SPACE.xl}px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
""")


# Pseudo-states a gallery can force with a property, since Qt offers no way to put a
# widget into :hover or :focus without a real mouse or real focus.
_FORCEABLE = {":hover": '[showHover="true"]', ":focus": '[showFocus="true"]'}


def _forced(selector: str, pseudo: str, attribute: str) -> str:
    """`QPushButton[chip="true"]:checked:hover` -> `...[chip="true"][showHover="true"]:checked`.
    The attribute goes before the pseudo-states, where Qt's parser expects it."""
    head, _, last = selector.rpartition(" ")
    base, colon, states = last.partition(":")
    remaining = (colon + states).replace(pseudo, "")
    return f"{head} {base}{attribute}{remaining}".strip()


def _with_forced_states(sheet: str) -> str:
    """Give every :hover and :focus selector a property twin, so the forced look is
    the real rule and cannot drift from it."""
    sheet = re.sub(r"/\*.*?\*/", "", sheet, flags=re.S)

    def expand(match: re.Match[str]) -> str:
        group = match.group(1)
        lead = group[: len(group) - len(group.lstrip())]
        selectors = [s.strip() for s in group.split(",")]
        twins = [
            _forced(selector, pseudo, attribute)
            for selector in selectors
            if "::" not in selector
            for pseudo, attribute in _FORCEABLE.items()
            if pseudo in selector
        ]
        return lead + ", ".join(selectors + twins) + " {"

    return re.sub(r"([^{}]+)\{", expand, sheet)
