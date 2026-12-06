"""Path resolution that works both from source and inside a PyInstaller bundle.

- app root: folder next to the .exe when frozen, the repo root otherwise.
  User-editable things (config/, models/, data/) live here so the app stays portable.
- resources: read-only files bundled into the executable (prompts, migrations).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


@cache
def app_root() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


@cache
def package_root() -> Path:
    """Root of the `offline_analyzer` package, including when unpacked by PyInstaller."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", app_root())) / "offline_analyzer"
    return Path(__file__).resolve().parents[1]


def resolve(path: str | Path) -> Path:
    p = Path(path).expanduser()
    return p if p.is_absolute() else app_root() / p


@dataclass(frozen=True)
class AppPaths:
    data: Path

    @property
    def db_file(self) -> Path:
        return self.data / "db" / "analyzer.sqlite3"

    @property
    def output(self) -> Path:
        return self.data / "output"

    @property
    def organized(self) -> Path:
        return self.data / "organized"

    @property
    def cache(self) -> Path:
        return self.data / "cache"

    @property
    def logs(self) -> Path:
        return self.data / "logs"

    def ensure(self) -> None:
        for d in (self.db_file.parent, self.output, self.organized, self.cache, self.logs):
            d.mkdir(parents=True, exist_ok=True)
