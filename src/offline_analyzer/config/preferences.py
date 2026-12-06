"""The handful of settings a person changes from the Settings screen, and where they go.

Written to config/local.toml, the file meant for this machine's own values, so
default.toml stays as shipped. Only the keys below are touched; everything else in
local.toml is read and written back unchanged. Comments in local.toml are not kept:
Python reads TOML but has no writer, and this one only needs the simple values here.

A saved change is also put to use in the running app (bootstrap.apply_preferences).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from offline_analyzer.config.languages import SUPPORTED_LANGUAGES
from offline_analyzer.config.paths import app_root
from offline_analyzer.config.settings import Settings, SummarySection

#: In summary.output_languages: keep the document's own language / every other one.
SAME, OTHER = "same", "other"


def _default_rules() -> dict[str, str]:
    return dict(SummarySection().output_languages)


@dataclass(frozen=True)
class Preferences:
    #: Document language -> summary language ("same" keeps it); OTHER for the rest.
    summary_languages: dict[str, str] = field(default_factory=_default_rules)
    use_gpu: bool = True
    ocr_languages: list[str] = field(default_factory=lambda: list(SUPPORTED_LANGUAGES))
    data_folder: str = "data"
    theme: str = "system"  # system | light | dark
    language: str = "en"  # the interface: en | ar

    @classmethod
    def from_settings(cls, settings: Settings) -> Preferences:
        return cls(
            summary_languages=dict(settings.summary.output_languages),
            use_gpu=settings.llm.n_gpu_layers != 0,
            ocr_languages=list(settings.ocr.languages),
            data_folder=str(settings.app.data_dir),
            theme=settings.gui.theme,
            language=settings.gui.language,
        )

    def as_sections(self) -> dict[str, dict[str, object]]:
        """The TOML keys each preference sets. GPU use is the layer count both models
        offload: -1 for all of them, 0 for none."""
        layers = -1 if self.use_gpu else 0
        return {
            "app": {"data_dir": self.data_folder},
            "summary": {"output_languages": dict(self.summary_languages)},
            "llm": {"n_gpu_layers": layers},
            "embeddings": {"n_gpu_layers": layers},
            "ocr": {"languages": list(self.ocr_languages)},
            "gui": {"theme": self.theme, "language": self.language},
        }


class PreferenceStore(Protocol):
    def read(self) -> Preferences: ...

    def save(self, preferences: Preferences) -> None: ...


#: Keys an earlier build wrote that no longer mean anything, dropped on the next save.
_RETIRED = {"summary": ("language",)}


class LocalTomlPreferences:
    """Preferences as this machine's config/local.toml holds them."""

    def __init__(self, settings: Settings, path: Path | None = None) -> None:
        self._current = Preferences.from_settings(settings)
        self._path = path or app_root() / "config" / "local.toml"

    @property
    def path(self) -> Path:
        return self._path

    def read(self) -> Preferences:
        return self._current

    def save(self, preferences: Preferences) -> None:
        existing: dict[str, object] = {}
        if self._path.exists():
            existing = tomllib.loads(self._path.read_text(encoding="utf-8"))
        for section, values in preferences.as_sections().items():
            table = existing.get(section)
            merged = dict(table) if isinstance(table, dict) else {}
            for retired in _RETIRED.get(section, ()):
                merged.pop(retired, None)
            merged.update(values)
            existing[section] = merged
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(dumps(existing), encoding="utf-8")
        self._current = preferences


class MemoryPreferences:
    """For the demo and tests: kept in memory, so they never touch a real config."""

    def __init__(self, preferences: Preferences | None = None) -> None:
        self._current = preferences or Preferences()
        self.saved: list[Preferences] = []

    def read(self) -> Preferences:
        return self._current

    def save(self, preferences: Preferences) -> None:
        self._current = preferences
        self.saved.append(preferences)


def dumps(document: dict[str, object]) -> str:
    """TOML for what config files hold: tables (nested ones too) of strings, numbers,
    booleans and lists of those. Anything else is a bug in the caller, so it raises."""
    lines: list[str] = []
    _table(lines, [], document)
    return "\n".join(lines).lstrip("\n") + "\n"


def _table(lines: list[str], name: list[str], table: dict[str, object]) -> None:
    values = {k: v for k, v in table.items() if not isinstance(v, dict)}
    if name and (values or not any(isinstance(v, dict) for v in table.values())):
        lines.extend(["", "[" + ".".join(_key(part) for part in name) + "]"])
    for key, value in values.items():
        lines.append(f"{_key(key)} = {_value(value)}")
    for key, value in table.items():
        if isinstance(value, dict):
            _table(lines, [*name, key], value)


_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def _key(key: str) -> str:
    return key if _BARE_KEY.match(key) else _value(key)


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(value, list):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    raise TypeError(f"Cannot write {type(value).__name__} to TOML.")
