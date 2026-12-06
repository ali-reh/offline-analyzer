"""The interface in Arabic or English (Localization of the app.txt).

The screens are written in English. In Arabic, `install("ar")` -- called once when
the app starts, before any window is built -- does two things:

- mirrors the whole window right to left (QApplication's layout direction);
- puts every piece of interface text through `t()` as it is set: labels, buttons,
  tooltips, placeholders, window titles, list items, menu entries, table headings.
  `t()` looks the English up in resources/i18n/ar.json; a sentence with values in it
  ("Started {0} from this template") is matched as a pattern and its values kept as
  they are.

Text that is not in the catalog -- a document's title, an answer, a name -- is shown
as it is, so the user's own content is never "translated". New interface text is
found by scripts/extract_ui_strings.py, which lists what the catalog lacks.
"""

from __future__ import annotations

import json
import logging
import re
from functools import cache
from typing import Any

from offline_analyzer.config.paths import package_root

logger = logging.getLogger(__name__)

#: The interface languages: code -> how it names itself, for the Settings choice.
LANGUAGES = {"en": "English", "ar": "العربية"}

_language = "en"


def language() -> str:
    return _language


@cache
def _catalog(code: str) -> tuple[dict[str, str], list[tuple[re.Pattern[str], str]]]:
    path = package_root() / "interfaces" / "gui" / "resources" / "i18n" / f"{code}.json"
    try:
        entries: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("No interface catalog for %s at %s", code, path)
        return {}, []
    exact = {k: v for k, v in entries.items() if "{0}" not in k}
    patterns = []
    for english, arabic in entries.items():
        if "{0}" not in english:
            continue
        # The English with its values made groups: "Started {0} from it" ->
        # "^Started (.+?) from it$". Doubled braces are literal braces.
        body = re.escape(english.replace("{{", "\0").replace("}}", "\1"))
        body = re.sub(r"\\\{(\d+)\\\}", lambda m: f"(?P<v{m.group(1)}>.*?)", body)
        body = body.replace("\0", r"\{").replace("\1", r"\}")
        try:
            patterns.append((re.compile(f"^{body}$", re.DOTALL), arabic))
        except re.error:
            logger.debug("Catalog pattern not usable: %r", english)
    # Longer patterns first: "Saved {0} details" before "Saved {0}".
    patterns.sort(key=lambda p: -len(p[0].pattern))
    return exact, patterns


def t(text: str) -> str:
    """`text` in the interface language: itself in English, or when the catalog does
    not have it."""
    if _language == "en" or not text:
        return text
    exact, patterns = _catalog(_language)
    found = exact.get(text)
    if found is not None:
        return found
    if "&&" in text:  # a button's text, its "&" doubled so Qt shows it
        plain = t(text.replace("&&", "&"))
        return plain.replace("&", "&&") if plain != text.replace("&&", "&") else text
    if text.isupper() and len(text) > 1:  # a heading shown in capitals: "LIBRARY"
        titled = text.capitalize()
        found = exact.get(titled)
        if found is not None:
            return found
    stripped = text.strip()
    if stripped != text and (found := exact.get(stripped)) is not None:
        return text.replace(stripped, found)
    for pattern, arabic in patterns:
        match = pattern.match(text)
        if match:
            values = {k[1:]: t(v) for k, v in match.groupdict().items()}
            try:
                return arabic.format(*(values[str(i)] for i in range(len(values))))
            except (IndexError, KeyError, ValueError):
                return text
    return text


def exact(text: str) -> str:
    """`text` in the interface language only when the catalog has it word for word: for
    what a person sent (a start card's "Import files"), which no pattern may change."""
    if _language == "en" or not text:
        return text
    return _catalog(_language)[0].get(text, text)


def install(code: str) -> None:
    """Use `code` for the interface from now on. Call before building windows."""
    global _language
    if code not in LANGUAGES:
        code = "en"
    _language = code
    if code == "en":
        return
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        _patch_setters()
        # Text given to a widget's constructor never passes a setter: translated the
        # first time the widget is polished, before it is shown.
        global _first_show
        _first_show = _FirstShow(app)
        app.installEventFilter(_first_show)
    else:
        _patch_setters()


_first_show: Any = None


def _translate_widget(widget: Any) -> None:
    from PySide6.QtWidgets import QAbstractButton, QLabel

    if isinstance(widget, (QLabel, QAbstractButton)):
        text = widget.text()
        if text and t(text) != text:
            widget.setText(text)  # through the patched setter: translated
    tip = widget.toolTip()
    if tip and t(tip) != tip:
        widget.setToolTip(tip)


def _FirstShow(app: Any) -> Any:
    from PySide6.QtCore import QEvent, QObject

    class FirstShow(QObject):
        def eventFilter(self, watched: Any, event: Any) -> bool:
            if event.type() == QEvent.Type.Polish:
                _translate_widget(watched)
            return False

    return FirstShow(app)


_patched = False


def _patch_setters() -> None:
    """Every Qt setter that puts interface text on screen goes through t()."""
    global _patched
    if _patched:
        return
    _patched = True
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import (
        QAbstractButton,
        QComboBox,
        QDialog,
        QGroupBox,
        QLabel,
        QLineEdit,
        QListWidget,
        QMenu,
        QPlainTextEdit,
        QWidget,
    )

    def wrap(cls: Any, name: str) -> None:
        original = getattr(cls, name)

        def translated(self: Any, text: Any, *args: Any) -> Any:
            return original(self, t(text) if isinstance(text, str) else text, *args)

        setattr(cls, name, translated)

    for cls, name in (
        (QLabel, "setText"),
        (QAbstractButton, "setText"),
        (QAction, "setText"),
        (QWidget, "setToolTip"),
        (QWidget, "setAccessibleName"),
        (QWidget, "setWindowTitle"),
        (QDialog, "setWindowTitle"),
        (QLineEdit, "setPlaceholderText"),
        (QPlainTextEdit, "setPlaceholderText"),
        (QGroupBox, "setTitle"),
    ):
        wrap(cls, name)

    original_add = QListWidget.addItem

    def add_item(self: Any, item: Any, *args: Any) -> Any:
        return original_add(self, t(item) if isinstance(item, str) else item, *args)

    QListWidget.addItem = add_item  # type: ignore[method-assign]

    original_combo = QComboBox.addItem

    def combo_item(self: Any, *args: Any) -> Any:
        args = tuple(t(a) if isinstance(a, str) and i == 0 else a for i, a in enumerate(args))
        return original_combo(self, *args)

    QComboBox.addItem = combo_item  # type: ignore[method-assign, assignment]

    # A menu entry's words, given alone or after its icon: "Rename", (icon, "Open").
    original_menu = QMenu.addAction

    def menu_action(self: Any, *args: Any) -> Any:
        at = 1 if args and not isinstance(args[0], str) else 0
        if len(args) > at and isinstance(args[at], str):
            args = (*args[:at], t(args[at]), *args[at + 1 :])
        return original_menu(self, *args)

    QMenu.addAction = menu_action  # type: ignore[method-assign, assignment]
