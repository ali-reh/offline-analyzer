"""The tokens and the rule that nothing outside theme/ restates them. No Qt needed."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from offline_analyzer.interfaces.gui.theme.stylesheet import build_stylesheet
from offline_analyzer.interfaces.gui.theme.tokens import (
    COLOR,
    DARK_COLORS,
    DARK_RAMP,
    FOCUS,
    RAMP,
    Colors,
    FontFamily,
    Ramp,
    Tone,
    contrast_ratio,
    token_items,
    use_theme,
)

GUI = Path(__file__).parents[2] / "src" / "offline_analyzer" / "interfaces" / "gui"
THEME = GUI / "theme"

_HEX = re.compile(r"#[0-9A-Fa-f]{3,8}\b")
_PX = re.compile(r"\b\d+(\.\d+)?\s*px\b")
# Sizes passed straight to Qt, as in setFixedHeight(36) or setContentsMargins(24, ...).
_RAW_SIZE = re.compile(
    r"\.(setFixed(Width|Height|Size)|setMinimum(Width|Height|Size)|setMaximum(Width|Height)"
    r"|setContentsMargins|setSpacing|setHorizontalSpacing|setVerticalSpacing|resize"
    r"|setPixelSize|setPointSizeF?)\(\s*[1-9]"
)
_FONT_NAMES = {name for family in FontFamily for name in family.value}


THEMES = {"light": (Colors(), Ramp()), "dark": (DARK_COLORS, DARK_RAMP)}


@pytest.mark.parametrize("theme", THEMES)
def test_every_color_token_is_a_hex_color(theme: str) -> None:
    colors, ramp = THEMES[theme]
    for name, value in token_items(colors) + token_items(ramp):
        # Translucent colors carry alpha first, as Qt reads #AARRGGBB.
        assert re.fullmatch(r"#([0-9A-F]{2})?[0-9A-F]{6}", str(value)), name


def _text_pairs(c: Colors, r: Ramp) -> list[tuple[str, str]]:
    return [
        (c.text, c.surface),
        (c.text, c.ground),
        (c.text_muted, c.surface),
        (c.text_muted, c.ground),
        (c.text_muted, c.selection),
        (c.text_on_accent, c.accent),
        (c.text_on_accent, c.accent_hover),
        (c.accent, c.surface),
        (c.accent_strong, c.ground),
        (c.danger_fg, c.danger_bg),
        (c.warning_fg, c.warning_bg),
        (c.warning_fg, c.doubt),
        # The word panel, when it asks about a doubtful word.
        (c.text, c.warning_bg),
        (c.text_secondary, c.warning_bg),
        # The review bar.
        (c.text_secondary, c.info_bg),
        (c.info_fg, c.info_bg),
        # Search matches, and the one the reader is on.
        (r.accent_900, c.highlight),
        (r.accent_900, r.accent_300),
        # Tones: pills, tags, active chips.
        (r.neutral_800, r.neutral_200),
        (r.accent_900, r.accent_100),
        # Toasts and tooltips, and the Undo on a toast.
        (c.text_on_accent, c.toast),
        (r.accent_300, c.toast),
    ]


@pytest.mark.parametrize(
    ("theme", "foreground", "background"),
    [(theme, fg, bg) for theme, pair in THEMES.items() for fg, bg in _text_pairs(*pair)],
)
def test_text_pairs_meet_wcag_aa(theme: str, foreground: str, background: str) -> None:
    assert contrast_ratio(foreground, background) >= 4.5


def test_both_themes_name_the_same_tokens() -> None:
    for light, dark in ((Colors(), DARK_COLORS), (Ramp(), DARK_RAMP)):
        assert [n for n, _ in token_items(light)] == [n for n, _ in token_items(dark)]


def test_use_theme_refills_the_shared_tokens_and_back() -> None:
    """Every module holds COLOR from its import, so the switch has to happen in place,
    and what is looked up by name (tones) has to follow it."""
    try:
        use_theme(dark=True)
        assert COLOR.surface == DARK_COLORS.surface
        assert RAMP.accent_100 == DARK_RAMP.accent_100
        assert FOCUS.color == DARK_COLORS.accent
        assert Tone.WARNING.background == DARK_COLORS.warning_bg
        assert build_stylesheet().count(DARK_COLORS.surface) > 0
    finally:
        use_theme(dark=False)
    assert Colors() == COLOR and Ramp() == RAMP
    assert FOCUS.color == Colors().accent


def test_contrast_ratio_matches_wcag_extremes() -> None:
    assert contrast_ratio("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert contrast_ratio("#FFFFFF", "#FFFFFF") == pytest.approx(1.0)


def test_stylesheet_has_no_unfilled_placeholders() -> None:
    sheet = build_stylesheet()
    assert "{" in sheet and "}" in sheet
    assert not re.search(r"\{[a-z_.]+\}", sheet), "an f-string field was left unformatted"
    assert COLOR.accent in sheet


def test_no_hex_font_or_pixel_size_outside_theme() -> None:
    """Done-when of OA-29: every screen reads colors, type and sizes from theme/."""
    offenders = []
    for path in GUI.rglob("*.py"):
        if THEME in path.parents:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            found = (
                _HEX.search(line)
                or _PX.search(line)
                or _RAW_SIZE.search(line)
                or any(name in line for name in _FONT_NAMES)
            )
            if found:
                offenders.append(f"{path.relative_to(GUI)}:{number}: {line.strip()}")
    assert not offenders, "\n".join(offenders)
