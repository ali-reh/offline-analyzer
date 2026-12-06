"""List the interface's English text, for the Arabic catalog (resources/i18n/ar.json).

    python scripts/extract_ui_strings.py > ui_strings.json

Finds the string literals given to the calls that put text on screen (Label, Button,
setText, setToolTip, Card, EmptySpec, Toast.show_in ...) in interfaces/gui, plus the
screen names, status pills and tips. An f-string becomes a pattern with {0}, {1} ...
where its values go. Prints the strings not in the catalog yet, as JSON.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

GUI = Path(__file__).resolve().parents[1] / "src" / "offline_analyzer" / "interfaces" / "gui"
CATALOG = GUI / "resources" / "i18n" / "ar.json"

CALLS = {
    "Label", "Button", "setText", "setToolTip", "setAccessibleName", "setPlaceholderText",
    "setWindowTitle", "Card", "SectionHeader", "EmptySpec", "Action", "show_in", "LinkButton",
    "IconButton", "CheckBox", "FilterChip", "addItem", "show_loading", "show_empty",
    "InlineBanner", "ProgressCard", "Command", "setAccessibleDescription", "setInformativeText",
    "addButton", "Tag", "Column", "HealthRow", "note", "setTitle", "getItem", "getOpenFileNames",
    "getExistingDirectory", "getOpenFileName", "ToggleButton", "SegmentedControl", "question",
    "row", "__init__", "_StateMark", "HealthCheck", "Question", "CheckItem", "Spec", "ask",
    "ActionCard", "line", "done", "working", "offer", "Entry", "_Nav", "addAction", "getText",
}  # fmt: skip
#: Arguments that are never shown: a label's tone, a button's variant, an icon's name.
NOT_SHOWN = {"tone", "variant", "icon_name", "kind", "keys", "style"}
#: Calls whose words are some of their arguments only: a menu entry's title and line,
#: not its command or its shortcut.
SOME_ARGS = {"Entry": slice(1, 3)}
#: Modules whose every sentence-like string is shown: enums of names, tips, steps,
#: the status bar and the export formats.
WHOLE = {
    "ids.py", "pills.py", "chat.py", "status_bar.py", "export.py", "settings.py", "overview.py",
    "workspace.py",
}  # fmt: skip


def _pattern(node: ast.JoinedStr) -> str | None:
    parts, n = [], 0
    for value in node.values:
        if isinstance(value, ast.Constant):
            parts.append(str(value.value).replace("{", "{{").replace("}", "}}"))
        else:
            parts.append("{" + str(n) + "}")
            n += 1
    text = "".join(parts)
    words = text.replace("{", " ").split()
    english = any(w.isascii() and w.isalpha() and len(w) > 2 for w in words)
    return text if n and english and not _arabic(text) else None


def _arabic(text: str) -> bool:
    return any("؀" <= c <= "ۿ" for c in text)


def _shown(text: str) -> bool:
    # English only: text already in Arabic (an Arabic question's own words) needs none.
    latin = any("a" <= c.lower() <= "z" for c in text) and not _arabic(text)
    return latin and not text.startswith(("#", "rgb", "qproperty"))


def strings() -> list[str]:
    found: dict[str, None] = {}
    for path in sorted(GUI.rglob("*.py")):
        if "gallery" in path.name:
            continue  # the design gallery is for developers
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # Docstrings and comments-as-strings are for readers of the code.
        notes = {
            id(n.value)
            for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
        }
        # The pieces of an f-string: the f-string is taken whole, as a pattern.
        notes |= {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
        for node in ast.walk(tree):
            if id(node) in notes:
                continue
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name in CALLS:
                    shown = [k.value for k in node.keywords if k.arg not in NOT_SHOWN]
                    for arg in [*node.args[SOME_ARGS.get(name, slice(None))], *shown]:
                        _take(arg, found)
            elif path.name in WHOLE and isinstance(node, ast.Constant):
                text = node.value
                if isinstance(text, str) and (
                    " " in text.strip() or (text[:1].isupper() and text.isalpha())
                ):
                    _take(node, found)
            elif path.name in WHOLE and isinstance(node, ast.JoinedStr):
                _take(node, found)
    return list(found)


def _take(arg: ast.AST, found: dict[str, None]) -> None:
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and _shown(arg.value):
        found[arg.value] = None
    elif isinstance(arg, ast.JoinedStr) and (pattern := _pattern(arg)):
        found[pattern] = None
    elif isinstance(arg, ast.BinOp):  # "a " "b" joined, or "x" + f"..."
        for side in (arg.left, arg.right):
            _take(side, found)
    elif isinstance(arg, (ast.List, ast.Tuple)):  # options: ["Words", "Meaning"]
        for item in arg.elts:
            _take(item, found)
    elif isinstance(arg, ast.IfExp):  # "Unarchive" if archived else "Archive"
        _take(arg.body, found)
        _take(arg.orelse, found)


if __name__ == "__main__":
    known = json.loads(CATALOG.read_text(encoding="utf-8")) if CATALOG.exists() else {}
    missing = [s for s in strings() if s not in known and "\n" not in s.strip()[:0]]
    json.dump(missing, sys.stdout, ensure_ascii=False, indent=1)
