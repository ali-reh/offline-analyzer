"""Finding the fields in a DOCX template (TF7), on TF2's templates.

The manifest is the answer key: every field it lists must be found, in every part it
names, and nothing else may be. Then one test per hard case, so a regression says
which case broke.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml
from lxml import etree

from offline_analyzer.core.models import FieldKind, FieldPart, MarkerStyle, TemplateField
from offline_analyzer.templates.docx_fields import DocxFieldReader, W, paragraph_text, slug

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
MANIFEST: list[dict[str, Any]] = yaml.safe_load(
    (TEMPLATES / "manifest.yaml").read_text(encoding="utf-8")
)["templates"]
DOCX = [entry for entry in MANIFEST if entry["file"].endswith(".docx")]

reader = DocxFieldReader()


def _read(name: str) -> dict[str, TemplateField]:
    return {f.key: f for f in reader.read(TEMPLATES / name)}


def _markers(field: TemplateField) -> set[str]:
    return {location.marker for location in field.locations}


def _parts_of(field: TemplateField) -> set[FieldPart]:
    return {location.part for location in field.locations}


def _in_order(field: TemplateField) -> list[str]:
    return [location.marker for location in field.locations]


def _group(fields: list[TemplateField], expected: dict[str, Any]) -> list[TemplateField]:
    """The fields that are this manifest field: they show one of its markers, and
    nothing that tells them apart from it is missing from its markers."""
    wanted = set(expected["markers"])
    return [
        f
        for f in fields
        if _markers(f) & wanted and {loc.context for loc in f.locations if loc.context} <= wanted
    ]


@pytest.mark.parametrize("entry", DOCX, ids=lambda e: e["file"])
def test_every_field_the_manifest_lists_is_found_and_nothing_else(entry: dict[str, Any]) -> None:
    fields = reader.read(TEMPLATES / entry["file"])
    claimed: set[str] = set()

    for expected in entry["fields"]:
        group = _group(fields, expected)
        key = expected["key"]
        assert group, f"{key}: not found"
        shown = set().union(*(_markers(f) | {loc.context for loc in f.locations} for f in group))
        assert set(expected["markers"]) <= shown, key
        parts = {location.part.value for f in group for location in f.locations}
        assert set(expected["where"]) <= parts, key
        if expected["kind"] in ("list", "table_row"):
            assert [f.kind.value for f in group] == [expected["kind"]], key
            assert len(group[0].columns) == len(expected.get("columns", [])), key
        if expected["style"] == "empty_rows":
            assert group[0].columns == expected["columns"], key
        assert any(f.leave_blank for f in group) is bool(expected.get("leave_blank")), key
        claimed |= {f.key for f in group}

    assert [f.key for f in fields if f.key not in claimed] == []


# --- one test per hard case ------------------------------------------------------


def test_a_placeholder_split_across_runs_is_found_once_not_as_fragments() -> None:
    modern, classic = _read("cv_modern.docx"), _read("cv_classic.docx")

    assert _markers(modern["phone"]) == {"{{phone}}"} and len(modern["phone"].locations) == 1
    assert modern["date"].locations[0].part is FieldPart.FOOTER
    assert _markers(classic["phone_number"]) == {"[Phone Number]"}
    every = [m for f in [*modern.values(), *classic.values()] for m in _markers(f)]
    assert not [m for m in every if m.count("{") != m.count("}") or m.count("[") != m.count("]")]


def test_content_controls_are_fields_by_their_tag_and_their_prompts_are_not() -> None:
    report = _read("internship_report.docx")

    assert report["start_date"].kind is FieldKind.DATE
    assert _parts_of(report["company_name"]) == {FieldPart.BODY, FieldPart.HEADER}
    assert all(loc.style is MarkerStyle.CONTENT_CONTROL for loc in report["department"].locations)
    # The footer's [Student Name] and the control tagged student_name are one field.
    assert _markers(report["student_name"]) == {"student_name", "[Student Name]"}
    assert not [k for k in report if "click" in k or "choose" in k]


def test_merge_fields_are_found_as_simple_and_as_complex_fields() -> None:
    contract = _read("service_contract.docx")

    assert len(contract["provider_name"].locations) == 3  # complex fields
    assert len(contract["client_name"].locations) == 3  # w:fldSimple
    assert contract["agreement_date"].kind is FieldKind.DATE
    assert _markers(contract["fee_amount"]) == {"«Fee_Amount»"}


def test_every_way_of_drawing_a_blank_line_is_a_field() -> None:
    form = _read("general_form.docx")

    for key in ("full_name", "date_of_birth", "nationality", "gender", "address", "phone", "email"):
        assert form[key].locations[0].style is MarkerStyle.BLANK_LINE, key
    assert form["date_of_birth"].kind is FieldKind.DATE  # "Date of birth:____", no space
    assert _markers(form["address"]) == {"Address:"}  # underlined spaces, not underscores
    assert _markers(form["email"]) == {"Email:"}  # dots


def test_an_empty_cell_beside_a_label_is_a_field_through_merged_cells() -> None:
    proposal = _read("business_proposal.docx")

    name = proposal["contact_person_name"].locations[0]
    assert (name.marker, name.context) == ("Name", "Contact person")  # merged down two rows
    assert proposal["contact_person_email"].locations[0].context == "Contact person"
    assert proposal["summary"].locations[0].style is MarkerStyle.EMPTY_CELL  # merged across
    assert "grand_total" in proposal and "client" in proposal


def test_a_repeating_row_is_one_field_and_its_cells_are_not_fields_of_their_own() -> None:
    modern, minutes = _read("cv_modern.docx"), _read("meeting_minutes.docx")

    assert modern["experience"].kind is FieldKind.TABLE_ROW
    assert modern["experience"].columns == ["job_title", "company", "job_years"]
    assert "job_title" not in modern and "action" not in minutes
    assert modern["education"].columns == ["degree", "institution", "year"]  # empty rows
    assert {loc.style for loc in modern["education"].locations} == {MarkerStyle.EMPTY_ROWS}


def test_bullets_that_are_each_one_placeholder_are_one_list() -> None:
    classic, minutes = _read("cv_classic.docx"), _read("meeting_minutes.docx")

    assert classic["skill"].kind is FieldKind.LIST
    assert _in_order(classic["skill"]) == ["[Skill 1]", "[Skill 2]", "[Skill 3]"]
    assert minutes["attendee"].kind is FieldKind.LIST


def test_instructions_in_brackets_are_prose_named_after_their_section() -> None:
    report, classic = _read("internship_report.docx"), _read("cv_classic.docx")

    assert report["introduction"].kind is FieldKind.PARAGRAPH
    assert report["conclusion"].label == "3. Conclusion"
    assert classic["objective"].kind is FieldKind.PARAGRAPH
    assert classic["date_of_birth"].kind is FieldKind.DATE  # [DD/MM/YYYY] after its label


def test_a_label_used_twice_is_told_apart_by_its_column_or_heading() -> None:
    contract, form = _read("service_contract.docx"), _read("general_form.docx")

    assert {"for_the_provider_name", "for_the_client_name"} <= set(contract)
    assert contract["for_the_client_signature"].leave_blank
    assert (
        contract["for_the_client_date"].leave_blank
        and contract["for_the_client_date"].kind is FieldKind.DATE
    )
    assert not contract["for_the_client_name"].leave_blank
    assert form["phone"].locations[0].context == ""  # the applicant's
    assert form["emergency_contact_phone"].locations[0].context == "Emergency contact"


def test_headers_footers_nested_tables_and_right_to_left_text() -> None:
    modern, minutes, arabic = (
        _read("cv_modern.docx"),
        _read("meeting_minutes.docx"),
        _read("arabic_cv.docx"),
    )

    assert _parts_of(modern["full_name"]) == {FieldPart.BODY, FieldPart.HEADER}
    assert minutes["team_name"].locations[0].part is FieldPart.HEADER
    assert minutes["decision"].locations[0].part is FieldPart.TABLE  # in a nested table
    assert _parts_of(arabic["الاسم_الكامل"]) == {FieldPart.BODY, FieldPart.FOOTER}
    assert _in_order(arabic["الخبرات"]) == ["[المسمى]", "[الشركة]", "[السنوات]"]
    assert {"الشهادة", "الجامعة", "سنة_التخرج"} <= set(arabic)  # three in one paragraph


def test_fields_come_in_the_order_the_template_shows_them() -> None:
    assert list(_read("arabic_cv.docx"))[:3] == ["الاسم_الكامل", "email", "رقم_الهاتف"]
    assert list(_read("cv_modern.docx"))[:2] == ["full_name", "email"]


@pytest.mark.parametrize("entry", DOCX, ids=lambda e: e["file"])
def test_each_paragraph_path_points_back_at_its_marker(entry: dict[str, Any]) -> None:
    """What the filler (TF12) relies on: the path finds the marker again."""
    path = TEMPLATES / entry["file"]
    with zipfile.ZipFile(path) as archive:
        texts = {
            name: [
                paragraph_text(p) for p in etree.fromstring(archive.read(name)).iter(f"{{{W}}}p")
            ]
            for name in archive.namelist()
            if re.fullmatch(r"word/(document|header\d+|footer\d+)\.xml", name)
        }
    for item in reader.read(path):
        for location in item.locations:
            found = re.fullmatch(r"p\[(\d+)\]@(\d+):(\d+)", location.path)
            if found is None:
                continue
            index, start, end = (int(g) for g in found.groups())
            shown = texts[location.xml_part][index][start:end]
            if location.style is MarkerStyle.BLANK_LINE:
                assert shown.startswith(location.marker.rstrip(":")), (item.key, shown)
            else:
                assert shown == location.marker, (item.key, shown)


def test_a_file_that_is_not_docx_has_no_fields_to_read() -> None:
    assert reader.read(TEMPLATES / "registration_form.pdf") == []


def test_a_key_keeps_any_script_and_drops_numbering() -> None:
    assert slug("Full Name") == "full_name"
    assert slug("1. Introduction") == "introduction"
    assert slug("سنة التخرج") == "سنة_التخرج"
    assert slug("Provider_Name") == "provider_name"
