"""DOCX to PDF through LibreOffice, offline (D3; TF13).

LibreOffice is the converter because it is free, offline, and on every desktop OS;
Word is not guaranteed on the machine (template-filler-tasks.md, D3). Without it the
app still exports DOCX, and PDF export says why it is off and how to turn it on,
rather than failing with a traceback.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from offline_analyzer.core.errors import ConversionError

#: Where LibreOffice installs itself when it is not on PATH.
_KNOWN_PLACES = (
    Path("C:/Program Files/LibreOffice/program/soffice.exe"),
    Path("C:/Program Files (x86)/LibreOffice/program/soffice.exe"),
    Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
    Path("/usr/bin/soffice"),
    Path("/usr/local/bin/soffice"),
    Path("/snap/bin/libreoffice"),
)

#: A converted file never takes this long; past it LibreOffice has hung.
TIMEOUT_SECONDS = 180

HOW_TO_FIX = (
    "Install LibreOffice (free, from libreoffice.org) and start the app again, or set "
    "templates.soffice_path in config/local.toml to its soffice program. DOCX export "
    "works without it."
)


def find_soffice(configured: Path | None = None) -> Path | None:
    """LibreOffice's soffice program: the configured path, then PATH, then the
    places its installers use. None when there is none."""
    if configured is not None:
        return configured if configured.exists() else None
    for name in ("soffice", "soffice.exe", "libreoffice"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return next((place for place in _KNOWN_PLACES if place.exists()), None)


class LibreOfficeConverter:
    """Implements the DocumentConverter port."""

    def __init__(self, configured: Path | None = None) -> None:
        self._configured = configured

    def unavailable(self) -> str | None:
        """Why PDF export cannot run here, or None when it can."""
        if find_soffice(self._configured) is None:
            where = f" at {self._configured}" if self._configured else ""
            return f"LibreOffice was not found{where}. {HOW_TO_FIX}"
        return None

    def to_pdf(self, source: Path, target: Path) -> None:
        """Write `source` as a PDF at `target`. `source` is only read.

        LibreOffice runs with a profile of its own in a temporary folder, so a copy
        the user has open does not block it, and it writes into a temporary folder
        first, so a failed conversion leaves nothing half-written at `target`."""
        soffice = find_soffice(self._configured)
        if soffice is None:
            raise ConversionError(self.unavailable() or "LibreOffice was not found")
        with tempfile.TemporaryDirectory(prefix="oa-pdf-") as work:
            profile = Path(work, "profile").as_uri()
            command = [
                str(soffice),
                f"-env:UserInstallation={profile}",
                "--headless",
                "--norestore",
                "--convert-to",
                "pdf",
                "--outdir",
                work,
                str(source),
            ]
            try:
                # Our own fixed command and a list of arguments: no shell is involved.
                subprocess.run(
                    command,
                    capture_output=True,
                    timeout=TIMEOUT_SECONDS,
                    check=False,
                    env={**os.environ, "SAL_USE_VCLPLUGIN": "svp"},
                )
            except subprocess.TimeoutExpired as exc:
                raise ConversionError(
                    f"LibreOffice took over {TIMEOUT_SECONDS} s to convert {source.name}"
                ) from exc
            produced = Path(work) / f"{source.stem}.pdf"
            if not produced.exists():
                raise ConversionError(f"LibreOffice could not convert {source.name} to PDF")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(produced), target)
