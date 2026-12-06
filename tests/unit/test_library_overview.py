"""A document about the library's own documents is made from them (Ali, 2026-11-09: "a
Word document in Arabic explaining all my documents" came back as a template of
[brackets] -- nothing of his documents reached it)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.builder.service import DocumentBuilder
from offline_analyzer.services.library_notes import gather
from tests.builder_support import ScriptedModel


@dataclass
class _Doc:
    id: str
    title: str
    category: str
    language: str = "en"


@dataclass
class _Summary:
    short: str
    key_points: list[str] = field(default_factory=list)


@dataclass
class _Page:
    text: str


class _Library:
    def __init__(self) -> None:
        self.documents = [
            _Doc("1", "lease_en", "Contract"),
            _Doc("2", "lease_en_2", "Contract"),
            _Doc("3", "lease_ar", "Contract", "ar"),
            _Doc("4", "invoices_q3", "Invoice"),
            _Doc("5", "handbook", "Policy"),
            _Doc("6", "trainplan", "Other"),
        ]

    def list_all(self) -> list[_Doc]:
        return self.documents

    def get_summary(self, document_id: str) -> _Summary | None:
        if document_id == "6":
            return None
        if document_id == "3":
            return _Summary(
                "عقد إيجار بين شركة أكمي وسارة خليل بقيمة 3200 دولار.", ["المدة ستة أشهر."]
            )
        return _Summary(f"Summary of document {document_id}.", [f"Point {document_id}."])

    def get_pages(self, document_id: str) -> list[_Page]:
        return [_Page(f"The full text of document {document_id}.")]


@pytest.mark.parametrize(
    ("request_", "titles", "kind"),
    [
        ("اكتب لي مستند وورد بالعربي يشرح كل مستنداتي بالتفصيل", 6, "overview"),
        ("عملّي ملف بيشرحلي كل الملفات تبعي بالعربي", 6, "overview"),
        ("write a document explaining all my documents", 6, "overview"),
        (
            "اكتبلي تقرير عن العقود كلن وقارنلي بيناتن",
            3,
            "notes",
        ),  # a comparison: written from them
        # A report is written from them, not an overview of each (Ali, 2026-11-10).
        ("write a report about my contracts", 3, "notes"),
        ("explain all my contracts", 3, "overview"),
        ("compare lease_en and lease_en_2 in a table", 2, "notes"),
        ("اشرح لي invoices_q3 بالعربي بملف PDF", 1, "notes"),
    ],
)
def test_the_documents_a_request_is_about(request_: str, titles: int, kind: str) -> None:
    found = gather(request_, _Library())  # type: ignore[arg-type]
    assert found is not None and len(found.titles) == titles
    assert bool(found.overview) == (kind == "overview")
    assert bool(found.notes) == (kind == "notes")


def test_a_title_inside_a_longer_one_is_not_named() -> None:
    found = gather("summarise lease_en_2", _Library())  # type: ignore[arg-type]
    assert found is not None and found.titles == ("lease_en_2",)
    assert "document 2" in found.notes and "document 1" not in found.notes


@pytest.mark.parametrize(
    "request_",
    ["اعمل لي سيرة ذاتية بالعربي", "write a cover letter for the contract role", "a CV"],
)
def test_a_request_about_no_document_of_theirs_is_left_alone(request_: str) -> None:
    assert gather(request_, _Library()) is None  # type: ignore[arg-type]


def _translator(prompt: str) -> Any:
    """Each numbered piece in Arabic, its numbers kept."""
    import re

    pieces = re.findall(r"^\d+\. (.*)$", prompt.split("\n\nReturn")[0], re.MULTILINE)
    return {"texts": [f"ترجمة {' '.join(re.findall(r'[0-9]+', p))}" for p in pieces]}


def test_all_my_documents_in_arabic_is_built_from_their_summaries(tmp_path: Path) -> None:
    found = gather("اكتب لي مستند بالعربي يشرح كل مستنداتي", _Library())  # type: ignore[arg-type]
    assert found is not None
    model = ScriptedModel(_translator)
    builder = DocumentBuilder(model)
    made = builder.overview(found.overview, "اكتب لي مستند بالعربي يشرح كل مستنداتي", tmp_path)
    state = builder.state(made.path)
    assert state.language == "ar" and state.header.title == "شرح المستندات"
    titles = [s.title for s in state.sections]
    assert titles[:3] == ["عن هذا المستند", "المستندات حسب التصنيف", "قائمة المستندات"]
    names = ["lease_en", "lease_en_2", "lease_ar", "invoices_q3", "handbook", "trainplan"]
    assert titles[3:] == [f"{n}. {d}" for n, d in enumerate(names, 1)]
    counts = state.section("by_category").table.rows  # type: ignore[union-attr]
    assert counts[0] == ["عقد", "3"]
    texts = " ".join(" ".join(s.paragraphs) for s in state.sections)
    assert "[" not in texts and "{{" not in texts  # nothing left to fill
    assert "عقد إيجار بين شركة أكمي" in texts  # an Arabic summary kept as it is
    assert "Summary of document 1" not in texts  # the English ones put in Arabic
    assert "• " in texts  # key points as bullets
    assert "trainplan" in made.reply  # said: no summary yet
    asked = " ".join(model.prompts)
    assert "أكمي" not in asked  # the Arabic summary was never sent to be translated


def test_all_my_documents_in_english_needs_no_model(tmp_path: Path) -> None:
    found = gather("write a document explaining all my documents", _Library())  # type: ignore[arg-type]
    assert found is not None
    rows = json.loads(found.overview)
    english = json.dumps([r for r in rows if r["language"] != "ar"])
    builder = DocumentBuilder(None)
    made = builder.overview(english, "write a document explaining all my documents", tmp_path)
    state = builder.state(made.path)
    assert state.header.title == "Documents overview" and state.language != "ar"
    assert "Summary of document 4." in " ".join(state.texts())


def test_a_comparison_of_a_kind_is_written_from_the_documents() -> None:
    """Night run D1 (2026-11-09): «تقرير عن كل العقود وقارن بيناتن بجدول» came back as a
    document-by-document overview."""
    found = gather("اكتب لي تقرير بالعربي عن كل العقود بمكتبتي وقارن بيناتن بجدول", _Library())  # type: ignore[arg-type]
    assert found is not None and not found.overview
    assert "[lease_ar]" in found.notes and "[lease_en_2]" in found.notes


@pytest.mark.parametrize(
    "request_",
    [
        "اكتب تقرير من 10 صفحات عن عقود الإيجار بمكتبتي",
        "اعمل لي تقرير عن كل عقود الايجار",
        "make a report on my leases",
    ],
)
def test_the_leases_are_the_documents_titled_so(request_: str) -> None:
    """Ali, 2026-11-10: «عقود الإيجار» picked nothing -- the leases are Contracts with the
    NDA, and no title says «عقود الإيجار»."""
    library = _Library()
    library.documents += [
        _Doc("7", "Commercial_Lease_Contract", "Contract"),
        _Doc("8", "Non_Disclosure_Agreement", "Contract"),
        _Doc("9", "Current_Rent_Roll", "Report"),
        _Doc("10", "Parental_Leave_Policy", "Policy"),
    ]
    found = gather(request_, library)  # type: ignore[arg-type]
    assert found is not None and not found.overview
    assert set(found.titles) == {
        "lease_en",
        "lease_en_2",
        "lease_ar",
        "Commercial_Lease_Contract",
        "Current_Rent_Roll",
    }


def test_a_report_from_the_library_goes_to_the_long_writer() -> None:
    from offline_analyzer.services.file_delivery import _REPORTED

    brief = (
        "اكتب لي تقرير بالعربي عن كل العقود وقارن بيناتن بجدول\n\nNotes:\n"
        "(from the documents named, in the library)\n[lease_ar]\n..."
    )
    assert _REPORTED.search(brief.split("\n\n")[0])
    assert "(from the documents named, in the library)" in brief


def test_a_table_of_the_documents_is_named_and_said_as_a_table(tmp_path: Path) -> None:
    """Night run D3 (2026-11-09): the table was called «شرح المستندات» and said it gave each
    document's summary, names, dates and figures."""
    found = gather("اعمل لي PDF بالعربي فيه جدول بكل مستنداتي: الاسم، النوع، اللغة", _Library())  # type: ignore[arg-type]
    assert found is not None
    builder = DocumentBuilder(None)
    result = builder.overview(
        found.overview,
        "اعمل لي PDF بالعربي فيه جدول بكل مستنداتي: الاسم، النوع، اللغة",
        tmp_path,
        "docx",
    )
    assert result.state.name == "جدول المستندات"
    assert "ملخص" not in result.reply and "اسمه وتصنيفه ولغته" in result.reply


def test_the_leases_named_come_with_the_other_leases() -> None:
    """«عن عقود الإيجار بمكتبتي lease_ar و lease_en ...» left out the commercial lease
    (Ali's leases report, 2026-11-10)."""
    library = _Library()
    library.documents.append(_Doc("7", "Commercial_Lease_Contract", "Contract"))
    found = gather("اعمل لي تقرير عن عقود الإيجار بمكتبتي lease_ar و lease_en", library)  # type: ignore[arg-type]
    assert found is not None and "Commercial_Lease_Contract" in found.titles
    assert "[Commercial_Lease_Contract]" in found.notes
