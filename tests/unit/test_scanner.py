from pathlib import Path

from offline_analyzer.core.models import FileType
from offline_analyzer.ingestion.scanner import detect_file_type, scan


def test_detect_file_type() -> None:
    assert detect_file_type(Path("a.PDF")) is FileType.PDF
    assert detect_file_type(Path("scan.tiff")) is FileType.IMAGE
    assert detect_file_type(Path("x.xyz")) is FileType.UNKNOWN


def test_scan_filters_and_hashes(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_text("hello")
    (tmp_path / "skip.bin").write_bytes(b"\x00")
    docs = list(scan(tmp_path, {".txt"}, max_size_bytes=1_000))
    assert [d.path.name for d in docs] == ["keep.txt"]
    assert len(docs[0].sha256) == 64
