"""The template fixtures (TF2) say what manifest.yaml says they say.

Every later template task is tested against manifest.yaml, so a template that lost a
field, a split placeholder that came out whole, or an expected value no source
contains would make those tests wrong without failing them.
"""

from __future__ import annotations

import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf
import pytest
import yaml
from lxml import etree

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
MANIFEST: list[dict[str, Any]] = yaml.safe_load(
    (TEMPLATES / "manifest.yaml").read_text(encoding="utf-8")
)["templates"]
DOCX = [entry for entry in MANIFEST if entry["fill"] == "docx"]

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass(frozen=True)
class Line:
    part: str  # body | table | header | footer
    text: str
    runs: tuple[str, ...]  # each w:t on its own


def _part(name: str) -> str:
    return "header" if "header" in name else "footer" if "footer" in name else "body"


def _xml_parts(path: Path) -> Iterator[tuple[str, etree._Element]]:
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if re.fullmatch(r"word/(document|header\d+|footer\d+)\.xml", name):
                yield _part(name), etree.fromstring(archive.read(name))


def _lines(path: Path) -> list[Line]:
    lines = []
    for part, root in _xml_parts(path):
        for paragraph in root.iter(f"{W}p"):
            runs = tuple(t.text or "" for t in paragraph.iter(f"{W}t"))
            in_table = any(a.tag == f"{W}tc" for a in paragraph.iterancestors())
            where = "table" if part == "body" and in_table else part
            lines.append(Line(where, "".join(runs), runs))
    return lines


def _control_tags(path: Path) -> dict[str, set[str]]:
    """Content control w:tag values, by part."""
    tags: dict[str, set[str]] = {}
    for part, root in _xml_parts(path):
        for tag in root.iter(f"{W}tag"):
            tags.setdefault(part, set()).add(tag.get(f"{W}val"))
    return tags


def _source_text(path: Path) -> str:
    if path.suffix == ".pdf":
        with pymupdf.open(path) as document:
            text = "\n".join(page.get_text() for page in document)
    elif path.suffix == ".docx":
        text = "\n".join(line.text for line in _lines(path))
    else:
        text = path.read_text(encoding="utf-8")
    return " ".join(text.split())


def _sources(entry: dict[str, Any]) -> Path:
    return TEMPLATES / "sources" / Path(entry["file"]).stem


def _values(expected: Any) -> Iterator[str]:
    """Every value an expected field holds, through lists and list items."""
    if isinstance(expected, list):
        for item in expected:
            yield from _values(item)
    elif isinstance(expected, dict) and expected.get("status") == "uncertain":
        yield from expected["candidates"]
    elif isinstance(expected, dict):
        for value in expected.values():
            yield from _values(value)
    elif expected is not None:
        yield str(expected)


def _id(entry: dict[str, Any]) -> str:
    return str(entry["file"])


def test_manifest_lists_every_template_once_and_the_readme_describes_it() -> None:
    files = [entry["file"] for entry in MANIFEST]
    on_disk = sorted(p.name for p in TEMPLATES.iterdir() if p.suffix in {".docx", ".pdf"})
    readme = (TEMPLATES / "README.md").read_text(encoding="utf-8")

    assert len(files) == len(set(files)) >= 10
    assert sorted(files) == on_disk
    assert [name for name in files if f"`{name}`" not in readme] == []


@pytest.mark.parametrize("entry", MANIFEST, ids=_id)
def test_sources_on_disk_are_the_ones_listed(entry: dict[str, Any]) -> None:
    folder = _sources(entry)
    on_disk = sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    assert on_disk == sorted(entry["sources"])


@pytest.mark.parametrize("entry", DOCX, ids=_id)
def test_every_marker_is_in_the_parts_the_manifest_names(entry: dict[str, Any]) -> None:
    path = TEMPLATES / entry["file"]
    lines = _lines(path)
    tags = _control_tags(path)

    for field in entry["fields"]:
        found_in: set[str] = set()
        for marker in field["markers"]:
            in_parts = {line.part for line in lines if marker in line.text}
            in_parts |= {part for part, names in tags.items() if marker in names}
            assert in_parts, f"{field['key']}: {marker!r} is nowhere in {entry['file']}"
            found_in |= in_parts
        assert set(field["where"]) <= found_in, field["key"]


@pytest.mark.parametrize("entry", DOCX, ids=_id)
def test_split_markers_are_split_and_the_rest_are_whole(entry: dict[str, Any]) -> None:
    lines = _lines(TEMPLATES / entry["file"])

    for field in entry["fields"]:
        if field["style"] not in {"placeholder", "bracket"}:
            continue
        for marker in field["markers"]:
            whole = any(marker in run for line in lines for run in line.runs)
            assert whole is not field.get("split", False), f"{field['key']}: {marker!r}"


@pytest.mark.parametrize("entry", [e for e in MANIFEST if e["sources"]], ids=_id)
def test_expected_values_come_from_the_sources(entry: dict[str, Any]) -> None:
    text = " ".join(_source_text(_sources(entry) / name) for name in entry["sources"])

    for field in entry["fields"]:
        status = field["status"]
        assert status in {"found", "missing", "uncertain"}, field["key"]
        if status == "found":
            values = list(_values(field["expected"]))
            assert values, field["key"]
        else:
            assert field["expected"] is None, field["key"]
            values = field.get("candidates", [])
            assert (status == "uncertain") == (len(values) > 1), field["key"]
        if field.get("written") or field.get("leave_blank"):
            assert status == "missing", field["key"]
        for value in values:
            assert " ".join(value.split()) in text, f"{field['key']}: {value!r}"


def test_the_pdf_form_has_exactly_the_manifest_fields_and_the_flat_pdf_none() -> None:
    for entry in (e for e in MANIFEST if e["file"].endswith(".pdf")):
        with pymupdf.open(TEMPLATES / entry["file"]) as document:
            widgets = sorted(w.field_name for page in document for w in page.widgets())
        markers = sorted(m for field in entry["fields"] for m in field["markers"])

        assert widgets == markers, entry["file"]
        assert bool(widgets) is (entry["fill"] == "pdf_form"), entry["file"]


def test_the_arabic_template_is_right_to_left_throughout() -> None:
    path = TEMPLATES / "arabic_cv.docx"
    for _part_name, root in _xml_parts(path):
        for paragraph in root.iter(f"{W}p"):
            if "".join(t.text or "" for t in paragraph.iter(f"{W}t")).strip():
                assert paragraph.find(f"{W}pPr/{W}bidi") is not None
        for table in root.iter(f"{W}tbl"):
            assert table.find(f"{W}tblPr/{W}bidiVisual") is not None


def test_no_real_email_addresses() -> None:
    texts = [_source_text(p) for p in (TEMPLATES / "sources").rglob("*") if p.is_file()]
    texts += [line.text for entry in DOCX for line in _lines(TEMPLATES / entry["file"])]
    domains = {match.group(1) for text in texts for match in re.finditer(r"@([\w.-]+\w)", text)}

    assert domains <= {"example.com", "example.org"}
