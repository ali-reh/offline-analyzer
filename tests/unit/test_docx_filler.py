"""Filling a DOCX template into a new file (TF12), on TF2's templates.

The answer key is the field reader: after filling, it finds nothing left to fill
except lines signed by hand. Then one test per kind of place, and the service's
generate, which only an approved project gets through.
"""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from typing import Any

import pytest
from lxml import etree

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import NotApprovedError
from offline_analyzer.core.models import FieldKind, MarkerStyle, TemplateField
from offline_analyzer.templates.docx_fields import DocxFieldReader, W
from offline_analyzer.templates.docx_filler import DocxFiller

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
DOCX = sorted(TEMPLATES.glob("*.docx"))

reader, filler = DocxFieldReader(), DocxFiller()


def _values(fields: list[TemplateField]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for item in fields:
        if item.kind is FieldKind.LIST:
            values[item.key] = ["Alpha", "Beta", "Gamma", "Delta"]
        elif item.kind is FieldKind.TABLE_ROW:
            values[item.key] = [{c: f"{c} {n}" for c in item.columns} for n in (1, 2)]
        elif item.kind is FieldKind.PARAGRAPH:
            values[item.key] = f"First line of {item.key}.\nSecond line of {item.key}."
        else:
            values[item.key] = f"V-{item.key}"
    return values


def _filled(
    name: str, tmp_path: Path, values: dict[str, Any] | None = None
) -> tuple[list[TemplateField], Path]:
    fields = reader.read(TEMPLATES / name)
    out = tmp_path / name
    filler.fill(TEMPLATES / name, fields, _values(fields) if values is None else values, out)
    return fields, out


def _xml(path: Path, part: str = "word/document.xml") -> etree._Element:
    with zipfile.ZipFile(path) as archive:
        return etree.fromstring(archive.read(part))


def _texts(path: Path) -> list[str]:
    paragraphs = []
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if (
                name.startswith("word/")
                and name.endswith(".xml")
                and ("document" in name or "header" in name or "footer" in name)
            ):
                root = etree.fromstring(archive.read(name))
                paragraphs += [
                    "".join(t.text or "" for t in p.iter(f"{{{W}}}t"))
                    for p in root.iter(f"{{{W}}}p")
                ]
    return paragraphs


@pytest.mark.parametrize("path", DOCX, ids=lambda p: p.name)
def test_every_template_fills_with_nothing_left_but_lines_signed_by_hand(
    path: Path, tmp_path: Path
) -> None:
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    fields, out = _filled(path.name, tmp_path)

    left = [
        f.key
        for f in reader.read(out)
        if not f.leave_blank and {loc.style for loc in f.locations} != {MarkerStyle.CONTENT_CONTROL}
    ]
    assert left == []
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before  # only ever read
    text = "\n".join(_texts(out))
    for item in fields:
        if item.kind in (FieldKind.TEXT, FieldKind.DATE) and not item.leave_blank:
            assert f"V-{item.key}" in text, item.key


def test_a_value_keeps_the_formatting_of_the_marker_it_replaces(tmp_path: Path) -> None:
    _fields, out = _filled("cover_letter.docx", tmp_path, {"recipient_name": "Ms. Dana Aziz"})

    run = next(
        r
        for r in _xml(out).iter(f"{{{W}}}r")
        if "".join(t.text or "" for t in r.iter(f"{{{W}}}t")) == "Ms. Dana Aziz"
    )
    properties = run.find(f"{{{W}}}rPr")
    assert properties is not None and properties.find(f"{{{W}}}b") is not None
    assert properties.find(f"{{{W}}}color").get(f"{{{W}}}val") == "1F3A5F"  # type: ignore[union-attr]


def test_a_placeholder_split_over_runs_becomes_one_value(tmp_path: Path) -> None:
    _fields, out = _filled(
        "cv_modern.docx", tmp_path, {"phone": "+961 70 555 300", "date": "3 November 2026"}
    )

    texts = _texts(out)
    assert any("+961 70 555 300" in t and "{{" not in t for t in texts)
    assert any("updated 3 November 2026" in t for t in texts)  # the footer's split {{date}}


def test_prose_on_a_paragraph_of_its_own_becomes_several_paragraphs(tmp_path: Path) -> None:
    _fields, out = _filled(
        "cover_letter.docx", tmp_path, {"letter_body": "First paragraph.\nSecond paragraph."}
    )

    texts = _texts(out)
    first = texts.index("First paragraph.")
    assert texts[first + 1] == "Second paragraph."


def test_merge_fields_are_unwrapped_simple_and_complex(tmp_path: Path) -> None:
    values = {"provider_name": "Northwind Labs SARL", "client_name": "Bluefin Retail Co."}
    _fields, out = _filled("service_contract.docx", tmp_path, values)

    root = _xml(out)
    assert root.find(f".//{{{W}}}fldSimple") is None and root.find(f".//{{{W}}}instrText") is None
    text = "\n".join(_texts(out))
    assert text.count("Northwind Labs SARL") == 3 and text.count("Bluefin Retail Co.") == 3
    assert "«" not in text  # no «Name» left


def test_a_content_control_holds_the_value_and_no_longer_shows_its_prompt(tmp_path: Path) -> None:
    _fields, out = _filled(
        "internship_report.docx",
        tmp_path,
        {"student_name": "Maya Rahal", "company_name": "Northwind Labs"},
    )

    root = _xml(out)
    assert "Maya Rahal" in "".join(t.text or "" for t in root.iter(f"{{{W}}}t"))
    controls = {
        sdt.find(f".//{{{W}}}tag").get(f"{{{W}}}val"): sdt for sdt in root.iter(f"{{{W}}}sdt")
    }  # type: ignore[union-attr]
    assert controls["student_name"].find(f".//{{{W}}}showingPlcHdr") is None
    header = _xml(out, "word/header2.xml")
    assert "Northwind Labs" in "".join(t.text or "" for t in header.iter(f"{{{W}}}t"))


def test_blank_lines_keep_their_label_and_signature_lines_stay_blank(tmp_path: Path) -> None:
    values = {
        "full_name": "Lina Farah",
        "date_of_birth": "5 May 1999",
        "signature": "should not appear",
    }
    _fields, out = _filled("general_form.docx", tmp_path, values)

    texts = _texts(out)
    assert "Full name: Lina Farah" in texts and "Date of birth: 5 May 1999" in texts
    assert "should not appear" not in "\n".join(texts)
    assert any(t.startswith("Signature: ____") for t in texts)


def test_list_bullets_are_reused_cloned_and_removed_to_fit(tmp_path: Path) -> None:
    _fields, five = _filled("cv_classic.docx", tmp_path, {"skill": ["A", "B", "C", "D", "E"]})
    (tmp_path / "two").mkdir()
    _fields, two = _filled("cv_classic.docx", tmp_path / "two", {"skill": ["A", "B"]})

    assert [t for t in _texts(five) if len(t) == 1] == ["A", "B", "C", "D", "E"]
    assert [t for t in _texts(two) if len(t) == 1] == ["A", "B"]
    assert "[Skill 3]" not in "\n".join(_texts(two))


def test_table_rows_repeat_per_item_and_unused_empty_rows_go(tmp_path: Path) -> None:
    rows = [{"job_title": "Developer", "company": "Northwind", "job_years": "2023-2024"}]
    education = [{"degree": "BSc", "institution": "Cedar Valley", "year": "2026"}]
    _fields, out = _filled(
        "cv_modern.docx", tmp_path, {"experience": rows * 3, "education": education}
    )

    tables = _xml(out).findall(f".//{{{W}}}tbl")
    assert len(tables[0].findall(f"{{{W}}}tr")) == 1 + 3  # header + one row per job
    assert len(tables[1].findall(f"{{{W}}}tr")) == 1 + 1  # two empty rows, one used
    assert "{{job_title}}" not in "\n".join(_texts(out))


def test_right_to_left_paragraphs_stay_right_to_left(tmp_path: Path) -> None:
    _fields, out = _filled("arabic_cv.docx", tmp_path)

    for paragraph in _xml(out).iter(f"{{{W}}}p"):
        if "".join(t.text or "" for t in paragraph.iter(f"{{{W}}}t")).strip():
            assert paragraph.find(f"{{{W}}}pPr/{{{W}}}bidi") is not None


def test_a_field_with_no_value_leaves_no_placeholder_behind(tmp_path: Path) -> None:
    fields, out = _filled("cover_letter.docx", tmp_path, {})

    assert "{{" not in "\n".join(_texts(out))
    report = filler.fill(TEMPLATES / "cover_letter.docx", fields, {}, tmp_path / "again.docx")
    assert report.written == [] and "letter_date" in report.left_empty


# --- generating a project (the service) ---------------------------------------------------


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cover_letter.docx", name="Letter")
    return container


def test_only_an_approved_project_is_generated_into_a_new_version(
    app: Container, settings: Settings
) -> None:
    project = app.projects.start("Letter").project
    template = app.templates.find("Letter")
    template_file = app.templates.file(template.versions[0])
    before = hashlib.sha256(template_file.read_bytes()).hexdigest()
    with pytest.raises(NotApprovedError):
        app.projects.generate(project.id)
    for item in app.projects.fields(project):
        app.projects.set_value(project.id, item.key, f"{item.key} value")
    app.projects.approve(project.id)

    first = app.projects.generate(project.id)
    second = app.projects.generate(project.id)

    assert (first.number, first.name, second.name) == (1, "Draft 1", "Draft 2")
    assert first.path == Path("projects") / project.id / "versions" / "v1.docx"
    filled = settings.paths.data / first.path
    assert filled.exists() and "recipient_name value" in "\n".join(_texts(filled))
    assert first.values["recipient_name"].value == "recipient_name value"
    assert hashlib.sha256(template_file.read_bytes()).hexdigest() == before
    assert [v.name for v in app.projects._projects.versions(project.id)] == ["Draft 1", "Draft 2"]
