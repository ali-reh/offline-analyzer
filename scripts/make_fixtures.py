from __future__ import annotations

from io import BytesIO
from pathlib import Path

import arabic_reshaper
import pymupdf
from bidi.algorithm import get_display
from docx import Document
from docx.enum.section import WD_SECTION
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
from pptx import Presentation
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "documents"


ENGLISH_LINES = ("INVOICE 2024-118", "ACME Holding Ltd", "Total due: 4500 USD")
ARABIC_LINES = ("عقد إيجار", "شركة أكمي القابضة", "المبلغ: 4500 دولار")

# Pillow here is built without Raqm, so it cannot shape Arabic on its own: letters
# would come out in isolated forms, left to right. arabic-reshaper picks the
# contextual forms and python-bidi puts them in visual order.
_FONT_CANDIDATES = (
    Path("C:/Windows/Fonts/arial.ttf"),
    Path("C:/Windows/Fonts/tahoma.ttf"),
    Path("/Library/Fonts/Arial.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
)


def _font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in _FONT_CANDIDATES:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size)
    raise SystemExit("No TrueType font with Arabic coverage found. Add one to _FONT_CANDIDATES.")


def _render(lines: tuple[str, ...], *, arabic: bool) -> Image.Image:
    font = _font(44)
    image = Image.new("L", (900, 300), 255)
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        text = get_display(arabic_reshaper.reshape(line)) if arabic else line
        y = 40 + index * 70
        if arabic:
            width = draw.textlength(text, font=font)
            draw.text((image.width - 60 - width, y), text, font=font, fill=20)
        else:
            draw.text((60, y), text, font=font, fill=20)
    return image


def _degrade(image: Image.Image) -> Image.Image:
    """Make a clean render look like something a person photographed or scanned.

    Real users import phone photos of paper, not crisp renders, and OCR confidence is
    only worth storing if it actually drops on input like this.
    """
    skewed = image.rotate(1.3, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    lighting = Image.linear_gradient("L").resize(skewed.size).point(lambda v: 195 + v // 5)
    lit = ImageChops.multiply(skewed, lighting)
    noisy = ImageChops.add(lit, Image.effect_noise(skewed.size, 14), scale=1, offset=-128)
    return noisy.filter(ImageFilter.GaussianBlur(0.8))


def make_image_fixtures() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name, lines, arabic in (
        ("english", ENGLISH_LINES, False),
        ("arabic", ARABIC_LINES, True),
    ):
        clean = _render(lines, arabic=arabic)
        clean.save(FIXTURES / f"{name}.png", format="PNG", optimize=True)
        # JPEG, because compression artefacts are part of what a real scan looks like.
        _degrade(clean).save(FIXTURES / f"{name}_scan.jpg", format="JPEG", quality=60)
        print(FIXTURES / f"{name}.png", "+", FIXTURES / f"{name}_scan.jpg")


def make_pdf_fixture() -> None:
    """Page 1 has a text layer, page 2 is a scan. That contrast is the whole point:
    the OCR fallback must fire on page 2 and leave page 1 alone, so page 1 needs
    comfortably more than ingestion.min_chars_per_page characters."""
    document = pymupdf.open()
    page = document.new_page()
    for index, line in enumerate(
        (
            "Text PDF fixture, page one.",
            "This page has a real text layer, so it is read directly",
            "and never sent to OCR.",
        )
    ):
        page.insert_text((72, 72 + index * 24), line)

    image = Image.new("RGB", (1240, 400), "white")
    ImageDraw.Draw(image).text((24, 56), "Image-only PDF fixture", fill="black")
    image_bytes = _png_bytes(image)
    image_page = document.new_page()
    image_page.insert_image(image_page.rect, stream=image_bytes)
    document.save(FIXTURES / "sample.pdf", garbage=4, deflate=True)
    document.close()
    print(FIXTURES / "sample.pdf")


# The English counterpart of ARABIC_LINES, which is a lease: keyword search has to be
# provable in both scripts, and the image fixtures are an invoice on the English side.
# "Lease" appears four times, in two cases, so hit-stepping ("hit 2 of 4") and
# case-insensitive matching have something real to count.
LEASE_TEXT = """LEASE AGREEMENT 2024-118

This Lease is made between ACME Holding Ltd and the tenant.
The lease runs for twelve months and the rent is 4500 USD per month.
Either party may end this lease with sixty days of written notice.
"""


def make_lease_fixture() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    output = FIXTURES / "lease.txt"
    output.write_text(LEASE_TEXT, encoding="utf-8")
    print(output)


PROTECTED_PDF_PASSWORD = "letmein"
# A second protected PDF with a password of its own: an import run with the first
# password opens protected.pdf and still has to ask about this one.
SECOND_PROTECTED_PDF_PASSWORD = "letmein1"
THIRD_PROTECTED_PDF_PASSWORD = "letmein2"


def _protected_pdf(name: str, password: str, text: str) -> None:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    document.save(
        FIXTURES / name,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw=password,
        owner_pw=password,
    )
    document.close()
    print(FIXTURES / name)


def make_protected_pdf_fixture() -> None:
    """An encrypted PDF opens without complaint and then hands back blank pages, so
    the import needs a real one to prove it reports "needs password" rather than
    storing an empty document."""
    _protected_pdf(
        "protected.pdf", PROTECTED_PDF_PASSWORD, "Protected PDF fixture, readable once unlocked."
    )


def make_second_protected_pdf_fixture() -> None:
    """Different text, so a different file by hash, not a duplicate of protected.pdf."""
    _protected_pdf(
        "protected2.pdf",
        SECOND_PROTECTED_PDF_PASSWORD,
        "Second protected PDF fixture, with a password of its own.",
    )


def make_third_protected_pdf_fixture() -> None:
    _protected_pdf(
        "protected3.pdf",
        THIRD_PROTECTED_PDF_PASSWORD,
        "Third protected PDF fixture, with yet another password.",
    )


def make_pptx_fixture() -> None:
    """Two slides, because one page per slide is the thing to prove. Slide 2 carries
    a table with a merged row and a picture, so the table walk and the OCR hand-off
    both have something real to run against."""
    presentation = Presentation()

    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "PPTX fixture"
    slide.placeholders[1].text = "Slide text"
    slide.notes_slide.notes_text_frame.text = "Speaker notes fixture"

    second = presentation.slides.add_slide(presentation.slide_layouts[5])
    second.shapes.title.text = "Quarterly table"

    table = second.shapes.add_table(3, 3, Inches(0.5), Inches(1.8), Inches(9.0), Inches(1.8)).table
    for column, heading in enumerate(("Name", "Role", "Since")):
        table.cell(0, column).text = heading
    table.cell(1, 0).text, table.cell(1, 1).text, table.cell(1, 2).text = (
        "Alice",
        "CEO",
        "2024",
    )
    table.cell(2, 0).text = "Bob"
    # Merged, so the extractor has to drop the spanned twin instead of printing
    # "CTO since 2023 | CTO since 2023".
    table.cell(2, 1).merge(table.cell(2, 2))
    table.cell(2, 1).text = "CTO since 2023"

    picture = Image.new("RGB", (640, 200), "white")
    ImageDraw.Draw(picture).text((24, 80), "Picture on a slide", fill="black")
    second.shapes.add_picture(
        BytesIO(_png_bytes(picture)), Inches(0.5), Inches(4.0), Inches(4.0), Inches(1.25)
    )

    second.notes_slide.notes_text_frame.text = "Second slide notes"

    presentation.save(FIXTURES / "sample.pptx")
    print(FIXTURES / "sample.pptx")


def make_order_fixture() -> None:
    document = Document()
    section = document.sections[0]
    section.header.paragraphs[0].text = "Fixture Header"
    section.footer.paragraphs[0].text = "Fixture Footer"

    document.add_paragraph("First paragraph")
    table = document.add_table(rows=1, cols=3)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "Merged A"
    table.cell(0, 2).text = "B"
    document.add_paragraph("Second paragraph")

    second_section = document.add_section(WD_SECTION.NEW_PAGE)
    second_section.header.is_linked_to_previous = True
    second_section.footer.is_linked_to_previous = True
    document.add_paragraph("Second section paragraph")

    output = FIXTURES / "order.docx"
    output.parent.mkdir(parents=True, exist_ok=True)
    document.save(output)
    print(output)


def make_merged_row_fixture() -> None:
    document = Document()
    document.add_paragraph("1. Intro")
    table = document.add_table(rows=2, cols=3)
    table.cell(0, 0).text, table.cell(0, 1).text, table.cell(0, 2).text = (
        "Name",
        "Role",
        "Since",
    )
    table.cell(1, 0).text = "Alice"
    table.cell(1, 1).merge(table.cell(1, 2)).text = "CEO from 2024"
    document.add_paragraph("2. Conclusion")

    output = FIXTURES / "merged_row.docx"
    output.parent.mkdir(parents=True, exist_ok=True)
    document.save(output)
    print(output)


def _png_bytes(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


CHAT_EVAL = ROOT / "tests" / "fixtures" / "chat_eval" / "documents"

#: One fact per page, so the evaluation set can measure whether a citation lands on
#: the right page and not merely in the right document. Every other chat_eval fixture
#: is a one-page .txt written by hand; this is the only one that needs generating.
HANDBOOK_PAGES = (
    (
        "STAFF HANDBOOK",
        "This handbook sets out how we work. It applies to every employee.",
    ),
    (
        "WORKING HOURS",
        "The working day runs from 09:00 to 17:00, Monday to Friday.",
    ),
    (
        "EXPENSES",
        "Claim expenses within 30 days. Receipts are required above 25 USD.",
    ),
)


#: For counting, filtering and padded lists (trainplan.md Phase 4): three in Engineering,
#: two of them software engineers and one a data engineer, so "list the software
#: engineers" has one to leave out; and a Haddad who is not Ali Haddad.
STAFF = (
    ("Rania Aoun", "Software Engineer", "Engineering"),
    ("Karim Saad", "Software Engineer", "Engineering"),
    ("Layla Haddad", "Accountant", "Finance"),
    ("Youssef Khoury", "Office Manager", "Operations"),
    ("Nour Fares", "Data Engineer", "Engineering"),
    ("Hadi Mansour", "Accountant", "Finance"),
)


def make_chat_eval_fixture() -> None:
    CHAT_EVAL.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open()
    for heading, body in HANDBOOK_PAGES:
        page = document.new_page()
        page.insert_text((72, 72), heading, fontsize=16)
        page.insert_text((72, 110), body)
    output = CHAT_EVAL / "handbook.pdf"
    document.save(output, garbage=4, deflate=True)
    document.close()
    print(output)

    # A Word file, so the set reads one through the DOCX extractor too. Paragraphs,
    # one person each, rather than a table: the question is about counting people,
    # not about how a table comes out of a .docx.
    staff = Document()
    staff.add_heading("STAFF LIST — BEIRUT OFFICE", level=1)
    for name, role, department in STAFF:
        staff.add_paragraph(f"{name} — {role}, {department} department.")
    output = CHAT_EVAL / "staff_list.docx"
    staff.save(output)
    print(output)


def main() -> None:
    make_order_fixture()
    make_merged_row_fixture()
    make_lease_fixture()
    make_image_fixtures()
    make_pdf_fixture()
    make_protected_pdf_fixture()
    make_second_protected_pdf_fixture()
    make_third_protected_pdf_fixture()
    make_pptx_fixture()
    make_chat_eval_fixture()


if __name__ == "__main__":
    main()
