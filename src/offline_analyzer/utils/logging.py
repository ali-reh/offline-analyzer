from __future__ import annotations

import logging
import sys
from contextlib import suppress
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rich.logging import RichHandler


def _console_takes_any_language() -> None:
    """Let the console print text it has no code page for, instead of raising.

    An app that reads Arabic logs Arabic: the question asked, the documents it
    searched. On Windows the console stream is cp1252 whenever it is redirected -- a
    piped log, an IDE's output pane -- and a single Arabic character made the handler
    raise UnicodeEncodeError and dump a traceback, three times per question. It never
    stopped the app, because logging swallows a handler's failure, but a console full
    of tracebacks hides the ones that matter.

    The file handler is already UTF-8 and was never affected.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:  # pythonw, or a stream that is not a text wrapper
            continue
        with suppress(OSError, ValueError):  # a closed or unusual stream: leave it
            reconfigure(errors="backslashreplace")


def configure_logging(level: str, log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    _console_takes_any_language()
    file_handler = RotatingFileHandler(
        log_dir / "offline-analyzer.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(
        level=level.upper(),
        handlers=[RichHandler(rich_tracebacks=True, show_path=False), file_handler],
        force=True,
    )
