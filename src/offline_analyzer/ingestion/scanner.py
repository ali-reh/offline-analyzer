"""Walk input folders, fingerprint files and detect their type.

Files are identified by SHA-256, so re-running on the same folder skips
unchanged files and a moved or renamed file is recognised, not re-processed.

`survey` accounts for every file a person would see in the folder: the ones to
import, and the ones passed over with the reason -- an unsupported type, too large,
unreadable. An import that silently leaves a file out is the thing users file bugs
about. Hidden and system files (`.git`, `Thumbs.db`) are not documents anyone put
there, and are left out without a word.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from offline_analyzer.core.models import Document, FileType

_EXTENSION_TYPES: dict[str, FileType] = {
    ".pdf": FileType.PDF,
    ".docx": FileType.DOCX,
    ".pptx": FileType.PPTX,
    ".txt": FileType.TEXT,
    ".md": FileType.TEXT,
    **{ext: FileType.IMAGE for ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")},
}

#: Files the system puts in folders, not people.
_SYSTEM_FILES = {"thumbs.db", "desktop.ini", "ehthumbs.db"}


@dataclass(frozen=True)
class PassedOver:
    """A file the scan found and did not take, and why."""

    path: Path
    reason: str
    #: It could not be opened at all -- a failure, not a choice.
    unreadable: bool = False


def detect_file_type(path: Path) -> FileType:
    return _EXTENSION_TYPES.get(path.suffix.lower(), FileType.UNKNOWN)


def sha256_of(path: Path, block_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(block_size):
            digest.update(block)
    return digest.hexdigest()


def survey(
    root: Path,
    include_extensions: set[str],
    max_size_bytes: int,
    *,
    subfolders: bool = True,
) -> Iterator[Document | PassedOver]:
    """Every file under `root` (or only in it, without `subfolders`), in name order:
    a Document for each one to import, a PassedOver for each one that will not be."""
    paths = root.rglob("*") if subfolders else root.glob("*")
    for path in sorted(paths):
        if _hidden(path, root):
            continue
        try:
            if not path.is_file():
                continue
            yield _examine(path, include_extensions, max_size_bytes)
        except OSError as error:
            # Locked by another program, or no permission: this file fails, the
            # folder does not.
            yield PassedOver(
                path.resolve(),
                f"could not be read: {error.strerror or error}",
                unreadable=True,
            )


def scan(root: Path, include_extensions: set[str], max_size_bytes: int) -> Iterator[Document]:
    """The files to import, and only those."""
    for item in survey(root, include_extensions, max_size_bytes):
        if isinstance(item, Document):
            yield item


def _examine(
    path: Path, include_extensions: set[str], max_size_bytes: int
) -> Document | PassedOver:
    suffix = path.suffix.lower()
    if path.name.startswith("~$"):
        # Word and PowerPoint leave these beside a file while it is open.
        return PassedOver(path.resolve(), "a temporary Office file, not a document")
    if suffix not in include_extensions:
        if detect_file_type(path) is FileType.UNKNOWN:
            kind = f"({suffix})" if suffix else "(no extension)"
            return PassedOver(path.resolve(), f"unsupported file type {kind}")
        return PassedOver(path.resolve(), f"{suffix} files are turned off in settings")
    stat = path.stat()
    if stat.st_size > max_size_bytes:
        limit = max_size_bytes // (1024 * 1024)
        return PassedOver(path.resolve(), f"larger than the {limit} MB limit")
    return Document(
        path=path.resolve(),
        sha256=sha256_of(path),
        file_type=detect_file_type(path),
        size_bytes=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
        title=path.stem,
    )


def _hidden(path: Path, root: Path) -> bool:
    """A dot-file, a system file, or anything inside a dot-folder like `.git`."""
    relative = path.relative_to(root)
    return path.name.lower() in _SYSTEM_FILES or any(
        part.startswith(".") for part in relative.parts
    )
