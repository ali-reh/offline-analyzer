"""A rewritten document as a Word file (templates/markdown_docx.py)."""

from __future__ import annotations

from pathlib import Path

from docx import Document

from offline_analyzer.templates.markdown_docx import write_docx

REWRITE = """# Lease agreement

## 1. Parties

The landlord is **Sara Khalil**. The tenant is Rami Haddad.

## 2. Rent

- 1,200 USD a month
- paid on the 1st

1. Notice: two months
2. Deposit: one month

| Item | Amount |
| --- | --- |
| Rent | 1,200 USD |
| Deposit | 1,200 USD |

## البند ٣

يدفع المستأجر الإيجار في أول كل شهر.
"""


def test_headings_paragraphs_lists_tables_and_bold(tmp_path: Path) -> None:
    out = write_docx(REWRITE, tmp_path / "lease.docx", title="Lease agreement")
    document = Document(str(out))
    paragraphs = [(p.style.name, p.text) for p in document.paragraphs if p.text]

    assert paragraphs[:3] == [
        ("Heading 1", "Lease agreement"),  # the text's own title, not a second one
        ("Heading 2", "1. Parties"),
        ("Normal", "The landlord is Sara Khalil. The tenant is Rami Haddad."),
    ]
    assert ("List Bullet", "1,200 USD a month") in paragraphs
    assert ("List Number", "Deposit: one month") in paragraphs
    bold = [r.text for p in document.paragraphs for r in p.runs if r.bold]
    assert bold == ["Sara Khalil"]
    table = document.tables[0]
    assert [c.text for c in table.rows[2].cells] == ["Deposit", "1,200 USD"]


def test_arabic_is_laid_out_right_to_left(tmp_path: Path) -> None:
    document = Document(str(write_docx(REWRITE, tmp_path / "lease.docx")))
    arabic = next(p for p in document.paragraphs if p.text.startswith("يدفع"))
    english = next(p for p in document.paragraphs if p.text.startswith("The landlord"))

    assert (
        arabic._p.pPr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}bidi")
        is not None
    )
    assert (
        english._p.pPr is None
        or english._p.pPr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}bidi")
        is None
    )


def test_a_title_is_added_when_the_text_has_none(tmp_path: Path) -> None:
    document = Document(str(write_docx("Just one paragraph.", tmp_path / "a.docx", title="Notes")))

    assert [p.text for p in document.paragraphs] == ["Notes", "Just one paragraph."]
