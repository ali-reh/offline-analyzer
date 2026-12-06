"""The live page beside the fill chat (live_page.py), on TF2's templates.

Every Word fixture is drawn twice. Empty, each place shows its label in brackets.
Filled, each value is marked where it goes. Qt reads the HTML back each time, with
the values and with the anchors the GUI scrolls to. The template file is never
changed. A PDF form, and a template the filler cannot handle, become a list of
label and value.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from collections.abc import Sequence
from html import escape
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.core.models import (
    FieldKind,
    FieldLocation,
    FieldPart,
    MarkerStyle,
    TemplateField,
)
from offline_analyzer.templates.docx_fields import BRACKET, PLACEHOLDER, DocxFieldReader
from offline_analyzer.templates.live_page import (
    EMPTY_STYLE,
    FILLED_STYLE,
    anchor_name,
    field_link,
    linked_field,
    page_html,
)
from offline_analyzer.templates.pdf_form import PdfFormReader

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
DOCX = sorted(TEMPLATES.glob("*.docx"))
reader = DocxFieldReader()


def _values(fields: Sequence[TemplateField]) -> dict[str, Any]:
    """A value of the right shape for every field, each one different. None for a line
    signed by hand, which is never filled."""
    values: dict[str, Any] = {}
    for n, item in enumerate(fields):
        if item.leave_blank:
            continue
        if item.kind is FieldKind.LIST:
            values[item.key] = [f"Nadia Karam item {n}.{i}" for i in (1, 2)]
        elif item.kind is FieldKind.TABLE_ROW:
            values[item.key] = [
                {c: f"Nadia Karam {n}.{r} {c}" for c in item.columns} for r in (1, 2)
            ]
        else:
            values[item.key] = f"Nadia Karam {n}"
    return values


def _texts(values: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for value in values.values():
        for item in value if isinstance(value, list) else [value]:
            texts += list(item.values()) if isinstance(item, dict) else [item]
    return texts


def _filled(text: str) -> str:
    return f'<span style="{FILLED_STYLE}">{escape(text, quote=False)}</span>'


def _empty(label: str) -> str:
    return f'<span style="{EMPTY_STYLE}">{escape(f"[{label}]", quote=False)}</span>'


def _column(marker: str) -> str:
    """What an empty column of a repeated row shows: "{{job_title}}" as "Job title"."""
    if found := PLACEHOLDER.fullmatch(marker):
        return found.group(1).replace("_", " ").capitalize()
    if found := BRACKET.fullmatch(marker):
        return found.group(1)
    return marker


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _qt(html: str) -> Any:
    from PySide6.QtGui import QTextDocument

    document = QTextDocument()
    document.setHtml(html)
    return document


def _anchors(document: Any) -> set[str]:
    names: set[str] = set()
    block = document.begin()
    while block.isValid():
        fragments = block.begin()
        while not fragments.atEnd():
            names.update(fragments.fragment().charFormat().anchorNames())
            fragments += 1
        block = block.next()
    return names


@pytest.mark.parametrize("path", DOCX, ids=lambda p: p.stem)
def test_an_empty_template_shows_each_place_as_its_label(path: Path, qapp: Any) -> None:
    fields = reader.read(path)
    before = _sha(path)
    html = page_html(path, fields, {})
    assert _sha(path) == before
    assert FILLED_STYLE not in html
    for item in fields:
        anchor = f'<a name="{anchor_name(item.key)}"></a>'
        if item.leave_blank:  # a line signed by hand: underscores, no field to go to
            assert anchor not in html
            assert "_____" in html
            continue
        assert html.count(anchor) == 1
        if item.kind is FieldKind.TABLE_ROW:  # one row, each column's name in brackets
            for location in item.locations:
                assert _empty(_column(location.marker)) in html, location.marker
        else:
            assert _empty(item.label) in html, item.key
    wanted = {anchor_name(item.key) for item in fields if not item.leave_blank}
    assert wanted <= _anchors(_qt(html))  # what QTextBrowser.scrollToAnchor finds


@pytest.mark.parametrize("path", DOCX, ids=lambda p: p.stem)
def test_given_values_are_marked_where_they_go(path: Path, qapp: Any) -> None:
    fields = reader.read(path)
    values = _values(fields)
    before = _sha(path)
    html = page_html(path, fields, values)
    assert _sha(path) == before
    assert EMPTY_STYLE not in html
    plain = _qt(html).toPlainText()
    for text in _texts(values):
        assert _filled(text) in html, text
        assert text in plain, text


def _looks(html: str) -> list[tuple[str, str, bool]]:
    """Each character Qt draws: itself, its colour and whether it is underlined."""
    looks = []
    document = _qt(html)  # kept: its blocks die with it
    block = document.begin()
    while block.isValid():
        fragments = block.begin()
        while not fragments.atEnd():
            fragment = fragments.fragment()
            look = fragment.charFormat()
            colour, underlined = look.foreground().color().name(), look.fontUnderline()
            looks += [(c, colour, underlined) for c in fragment.text()]
            fragments += 1
        block = block.next()
    return looks


@pytest.mark.parametrize("path", DOCX, ids=lambda p: p.stem)
def test_each_value_is_a_link_to_its_field_drawn_as_without_it(path: Path, qapp: Any) -> None:
    fields = reader.read(path)
    for values in ({}, _values(fields)):
        html = page_html(path, fields, values)
        linked = {linked_field(href) for href in re.findall(r'<a href="([^"]+)"', html)}
        assert linked == {item.key for item in fields if not item.leave_blank}
        # Without any anchor (a name anchor draws nothing), every character looks the
        # same: a value is not blue, nor underlined, for being a link.
        bare = re.sub(r"<a [^>]*>|</a>", "", html)
        assert _looks(html) == _looks(bare)
    assert linked_field(field_link("رقم الهاتف")) == "رقم الهاتف"
    assert linked_field("https://example.com") is None


def test_rows_and_bullets_follow_the_values() -> None:
    cv = TEMPLATES / "cv_modern.docx"
    fields = reader.read(cv)
    jobs = [
        {"job_title": f"Role {n}", "company": "Northwind", "job_years": "2024"} for n in (1, 2, 3)
    ]
    html = page_html(cv, fields, {"experience": jobs})
    assert all(_filled(f"Role {n}") in html for n in (1, 2, 3))
    assert html.count(_empty("Degree")) == 1  # no education given: one row of labels

    classic = TEMPLATES / "cv_classic.docx"
    fields = reader.read(classic)
    skills = ["Excel", "QuickBooks", "Payroll", "Reporting"]  # one more than its bullets
    assert page_html(classic, fields, {"skill": skills}).count("<li") == 4
    assert page_html(classic, fields, {}).count("<li") == 1  # one bullet: [Skill]


def test_a_field_in_the_header_and_the_body_is_found_in_the_body() -> None:
    cv = TEMPLATES / "cv_modern.docx"
    html = page_html(cv, reader.read(cv), {"full_name": "Nadia Karam"})
    anchor = f'<a name="{anchor_name("full_name")}"></a>'
    assert html.count(anchor) == 1
    assert html.index("Curriculum Vitae") < html.index(anchor)  # after the page header
    assert html.count(_filled("Nadia Karam")) == 2  # marked in both places


def test_labels_given_replace_the_templates_and_unplaced_fields_are_listed() -> None:
    cv = TEMPLATES / "cv_modern.docx"
    fields = [*reader.read(cv), TemplateField(key="linkedin", label="LinkedIn")]
    html = page_html(cv, fields, {}, labels={"full_name": "Your name"})
    assert _empty("Your name") in html and "[Full name]" not in html
    # A field with no place in the file still has its anchor, under the page.
    assert _empty("LinkedIn") in html and anchor_name("linkedin") in html


def test_a_right_to_left_cv_keeps_its_direction_and_its_arabic(qapp: Any) -> None:
    from PySide6.QtCore import Qt

    path = TEMPLATES / "arabic_cv.docx"
    html = page_html(path, reader.read(path), {"الاسم_الكامل": "ريم عيسى"})
    assert '<div dir="rtl">' in html and 'align="right"' in html
    assert _filled("ريم عيسى") in html and _empty("رقم الهاتف") in html
    # Qt draws a table's columns left to right, so the cells are written mirrored.
    assert html.index("السنوات") < html.index("المسمى الوظيفي")
    document = _qt(html)
    assert "السيرة الذاتية" in document.toPlainText()
    assert "ريم عيسى" in document.toPlainText()
    title = document.find("السيرة الذاتية").block()
    assert title.textDirection() == Qt.LayoutDirection.RightToLeft

    english = TEMPLATES / "cv_modern.docx"
    assert 'dir="rtl"' not in page_html(english, reader.read(english), {})


def test_a_pdf_form_is_listed_label_beside_value(qapp: Any) -> None:
    path = TEMPLATES / "registration_form.pdf"
    fields = PdfFormReader().read(path)
    html = page_html(path, fields, {"full_name": "Nadia Karam"})
    assert "PDF form" in html and "<table" in html
    assert _filled("Nadia Karam") in html
    for item in fields:
        assert f"<b>{escape(item.label)}</b>" in html
        assert anchor_name(item.key) in html
    assert _empty("Email") in html
    plain = _qt(html).toPlainText()
    assert "Full name" in plain and "Nadia Karam" in plain

    flat = TEMPLATES / "flat_application.pdf"
    assert "no fields" in page_html(flat, [], {})


def test_a_template_the_filler_cannot_handle_is_listed_not_raised(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fields = reader.read(TEMPLATES / "cv_modern.docx")
    broken = tmp_path / "broken.docx"
    broken.write_bytes(b"not a zip at all")
    with caplog.at_level(logging.WARNING):
        html = page_html(broken, fields, {"full_name": "Nadia Karam"})
    assert "could not be drawn" in html and _filled("Nadia Karam") in html
    assert _empty("Email") in html and anchor_name("email") in html
    assert "broken.docx" in caplog.text

    nowhere = FieldLocation(
        part=FieldPart.BODY, style=MarkerStyle.PLACEHOLDER, marker="{{x}}", path="p[999]@0:5"
    )
    lost = [TemplateField(key="x", label="X", locations=[nowhere])]
    assert "could not be drawn" in page_html(TEMPLATES / "cv_modern.docx", lost, {})


@pytest.mark.parametrize(
    "path", sorted(TEMPLATES.glob("*.docx")) + sorted(TEMPLATES.glob("*.pdf")), ids=lambda p: p.name
)
def test_it_is_fast_enough_to_redraw_after_every_answer(
    path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fields = (reader if path.suffix == ".docx" else PdfFormReader()).read(path)
    values = _values(fields)
    page_html(path, fields, values)  # imports and caches warmed, as after the first answer
    start = time.perf_counter()
    page_html(path, fields, values)
    took = time.perf_counter() - start
    with capsys.disabled():
        print(f"\n  live page {path.name}: {took * 1000:.1f} ms", end="")
    assert took < 1.5
