"""Build the template filler test material (TF2) in tests/fixtures/templates/.

    python scripts/make_template_fixtures.py

Writes every .docx and .pdf there: the templates, and the PDF and DOCX sources that
fill them. The .txt sources, manifest.yaml (what each template should yield) and
README.md are written by hand, the way chat_eval's are. Run it again after changing a
template here; the output is byte-for-byte the same on every run, so an unchanged
template keeps its sha256.

Everyone and everything in these files is made up. Emails are @example.com/.org and
phone numbers use 555.
"""

from __future__ import annotations

import itertools
import zipfile
from io import BytesIO
from pathlib import Path

import pymupdf
from docx import Document
from docx.document import Document as DocumentObject
from docx.enum.table import WD_TABLE_DIRECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.text.paragraph import Paragraph

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "tests" / "fixtures" / "templates"
SOURCES = TEMPLATES / "sources"

# Every zip entry gets this date, so a rebuild does not change the file's hash.
_ZIP_DATE = (2026, 1, 1, 0, 0, 0)
# w:id values for content controls and bookmarks; Word wants them unique per file.
_IDS = itertools.count(1001)

# What comes after w:bidi in a w:pPr (ECMA-376 CT_PPrBase); it must go before these.
_AFTER_BIDI = (
    "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing",
    "w:mirrorIndents", "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
    "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr",
    "w:pPrChange",
)  # fmt: skip


# --- building blocks -------------------------------------------------------------


def _split(paragraph: Paragraph, *parts: str) -> None:
    """One placeholder in several runs, the way Word leaves it after an edit.

    A spell-check mark and a _GoBack bookmark sit between the pieces, as they do in
    real files, so a filler that only joins adjacent w:r elements still misses it.
    """
    for index, part in enumerate(parts):
        if index == 1:
            proof = OxmlElement("w:proofErr")
            proof.set(qn("w:type"), "spellStart")
            paragraph._p.append(proof)
        if index == 2:
            ident = str(next(_IDS))
            start = OxmlElement("w:bookmarkStart")
            start.set(qn("w:id"), ident)
            start.set(qn("w:name"), "_GoBack")
            end = OxmlElement("w:bookmarkEnd")
            end.set(qn("w:id"), ident)
            paragraph._p.append(start)
            paragraph._p.append(end)
        paragraph.add_run(part)


def _content_control(
    paragraph: Paragraph,
    tag: str,
    prompt: str,
    *,
    kind: str = "text",
    choices: tuple[str, ...] = (),
) -> None:
    """An inline Word content control (w:sdt) showing its grey placeholder prompt."""
    sdt = OxmlElement("w:sdt")
    properties = OxmlElement("w:sdtPr")
    for name, value in (("w:alias", tag.replace("_", " ").capitalize()), ("w:tag", tag)):
        element = OxmlElement(name)
        element.set(qn("w:val"), value)
        properties.append(element)
    ident = OxmlElement("w:id")
    ident.set(qn("w:val"), str(next(_IDS)))
    properties.append(ident)
    properties.append(OxmlElement("w:showingPlcHdr"))
    if kind == "date":
        date = OxmlElement("w:date")
        for name, value in (
            ("w:dateFormat", "d MMMM yyyy"),
            ("w:lid", "en-GB"),
            ("w:storeMappedDataAs", "dateTime"),
            ("w:calendar", "gregorian"),
        ):
            element = OxmlElement(name)
            element.set(qn("w:val"), value)
            date.append(element)
        properties.append(date)
    elif kind == "dropdown":
        options = OxmlElement("w:dropDownList")
        for choice in choices:
            item = OxmlElement("w:listItem")
            item.set(qn("w:displayText"), choice)
            item.set(qn("w:value"), choice)
            options.append(item)
        properties.append(options)
    else:
        properties.append(OxmlElement("w:text"))
    content = OxmlElement("w:sdtContent")
    run = OxmlElement("w:r")
    run_properties = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "808080")
    run_properties.append(color)
    run.append(run_properties)
    text = OxmlElement("w:t")
    text.set(qn("xml:space"), "preserve")
    text.text = prompt
    run.append(text)
    content.append(run)
    sdt.append(properties)
    sdt.append(content)
    paragraph._p.append(sdt)


def _simple_field(paragraph: Paragraph, instruction: str, result: str) -> None:
    """A field as w:fldSimple, which is how mail-merge tools often write MERGEFIELD."""
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), f" {instruction} ")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = result
    run.append(text)
    field.append(run)
    paragraph._p.append(field)


def _complex_field(paragraph: Paragraph, instruction: str, result: str) -> None:
    """A field as begin / instrText / separate / result / end runs, how Word saves it."""

    def char(kind: str) -> None:
        run = OxmlElement("w:r")
        mark = OxmlElement("w:fldChar")
        mark.set(qn("w:fldCharType"), kind)
        run.append(mark)
        paragraph._p.append(run)

    char("begin")
    run = OxmlElement("w:r")
    code = OxmlElement("w:instrText")
    code.set(qn("xml:space"), "preserve")
    code.text = f" {instruction} "
    run.append(code)
    paragraph._p.append(run)
    char("separate")
    paragraph.add_run(result)
    char("end")


def _merge_field(paragraph: Paragraph, name: str, *, simple: bool = True) -> None:
    write = _simple_field if simple else _complex_field
    write(paragraph, f"MERGEFIELD {name} \\* MERGEFORMAT", f"«{name}»")


def _rtl(paragraph: Paragraph) -> Paragraph:
    """Right to left: w:bidi on the paragraph, w:rtl and an Arabic font on each run."""
    properties = paragraph._p.get_or_add_pPr()
    properties.insert_element_before(OxmlElement("w:bidi"), *_AFTER_BIDI)
    for run in paragraph.runs:
        run.font.rtl = True
        run._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:cs"), "Arial")
    return paragraph


def _ar(document: DocumentObject, text: str, style: str | None = None) -> Paragraph:
    return _rtl(document.add_paragraph(text, style=style))


def _save(document: DocumentObject, path: Path) -> None:
    buffer = BytesIO()
    document.save(buffer)
    path.parent.mkdir(parents=True, exist_ok=True)
    with (
        zipfile.ZipFile(BytesIO(buffer.getvalue())) as source,
        zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for item in source.infolist():
            entry = zipfile.ZipInfo(item.filename, date_time=_ZIP_DATE)
            entry.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(entry, source.read(item.filename))
    print(path.relative_to(ROOT))


def _save_pdf(document: pymupdf.Document, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document.set_metadata({})
    document.save(path, garbage=4, deflate=True, no_new_id=True)
    document.close()
    print(path.relative_to(ROOT))


def _new() -> DocumentObject:
    document = Document()
    # Fixed properties, so they carry no build date and no name of whoever built it.
    properties = document.core_properties
    properties.author = "Template fixtures"
    properties.last_modified_by = "Template fixtures"
    properties.revision = 1
    return document


# --- templates -------------------------------------------------------------------


def make_cv_modern() -> None:
    """{{placeholders}}, two split across runs, a placeholder row that repeats, and
    a header row over empty rows that repeats; the name is in the header too."""
    document = _new()
    section = document.sections[0]
    section.header.paragraphs[0].text = "{{full_name}} · Curriculum Vitae"
    footer = section.footer.paragraphs[0]
    footer.add_run("Template CV-Modern v1 · updated ")
    _split(footer, "{{da", "te", "}}")

    title = document.add_paragraph(style="Title")
    title.add_run("{{full_name}}")
    contact = document.add_paragraph()
    contact.add_run("{{email}} | ")
    _split(contact, "{{pho", "ne}}")
    contact.add_run(" | {{city}}")

    document.add_heading("Profile", level=1)
    document.add_paragraph("{{profile_summary}}")

    document.add_heading("Experience", level=1)
    experience = document.add_table(rows=2, cols=3, style="Table Grid")
    for cell, text in zip(experience.rows[0].cells, ("Role", "Company", "Years"), strict=True):
        cell.text = text
    for cell, text in zip(
        experience.rows[1].cells, ("{{job_title}}", "{{company}}", "{{job_years}}"), strict=True
    ):
        cell.text = text

    document.add_heading("Education", level=1)
    education = document.add_table(rows=3, cols=3, style="Table Grid")
    for cell, text in zip(education.rows[0].cells, ("Degree", "Institution", "Year"), strict=True):
        cell.text = text

    document.add_heading("Skills", level=1)
    document.add_paragraph("{{skills}}")
    _save(document, TEMPLATES / "cv_modern.docx")


def make_cv_classic() -> None:
    """[Bracket fields]: one split across runs with different formatting, one that is
    an instruction rather than a name, and three bullets that cap a list at three."""
    document = _new()
    name = document.add_paragraph()
    name.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = name.add_run("[Full Name]")
    run.bold = True
    run.font.size = Pt(18)
    document.add_paragraph("[Street Address], [City]").alignment = WD_ALIGN_PARAGRAPH.CENTER
    contact = document.add_paragraph()
    contact.alignment = WD_ALIGN_PARAGRAPH.CENTER
    contact.add_run("[Phone ")
    contact.add_run("Number]").italic = True
    contact.add_run(" · [Email Address]")
    document.add_paragraph("Date of birth: [DD/MM/YYYY]")

    document.add_heading("Objective", level=1)
    document.add_paragraph("[Write one or two sentences about the role you want.]")
    document.add_heading("Skills", level=1)
    for number in (1, 2, 3):
        document.add_paragraph(f"[Skill {number}]", style="List Bullet")
    document.add_heading("Languages", level=1)
    document.add_paragraph("Languages: [Languages]")
    _save(document, TEMPLATES / "cv_classic.docx")


def make_cover_letter() -> None:
    """Formatted placeholders (bold, colour, a font of their own), placeholders in the
    middle of a sentence, the same field twice, and a multi-paragraph body."""
    document = _new()
    for text in ("{{sender_name}}", "{{sender_email}}", "{{letter_date}}"):
        document.add_paragraph(text).alignment = WD_ALIGN_PARAGRAPH.RIGHT

    recipient = document.add_paragraph().add_run("{{recipient_name}}")
    recipient.bold = True
    recipient.font.name = "Calibri"
    recipient.font.size = Pt(12)
    recipient.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
    document.add_paragraph("{{company_name}}")
    document.add_paragraph("{{company_address}}")

    document.add_paragraph("Dear {{recipient_name}},")
    document.add_paragraph(
        "I am writing to apply for the {{position}} role advertised on {{job_source}}."
    )
    document.add_paragraph("{{letter_body}}")
    document.add_paragraph("Sincerely,")
    document.add_paragraph("{{sender_name}}")
    _save(document, TEMPLATES / "cover_letter.docx")


def make_internship_report() -> None:
    """Word content controls (text, date picker, drop-down), one of them in the header,
    a different first-page header, a [bracket] and a PAGE field in the footer, a page
    break, and a table of empty rows to repeat."""
    document = _new()
    section = document.sections[0]
    section.different_first_page_header_footer = True
    university = "Cedar Valley University · Faculty of Engineering"
    section.first_page_header.paragraphs[0].text = university
    header = section.header.paragraphs[0]
    header.add_run("Internship report · ")
    _content_control(header, "company_name", "Company name")
    footer = section.footer.paragraphs[0]
    footer.add_run("[Student Name] · page ")
    _complex_field(footer, "PAGE", "2")

    document.add_paragraph("Internship Report", style="Title")
    for label, tag, kind in (
        ("Student: ", "student_name", "text"),
        ("Student ID: ", "student_id", "text"),
        ("Company: ", "company_name", "text"),
        ("Supervisor: ", "supervisor_name", "text"),
        ("Supervisor email: ", "supervisor_email", "text"),
    ):
        line = document.add_paragraph(label)
        _content_control(line, tag, "Click or tap here to enter text.", kind=kind)
    period = document.add_paragraph("Period: ")
    _content_control(period, "start_date", "Click or tap to enter a date.", kind="date")
    period.add_run(" to ")
    _content_control(period, "end_date", "Click or tap to enter a date.", kind="date")
    department = document.add_paragraph("Department: ")
    _content_control(
        department,
        "department",
        "Choose an item.",
        kind="dropdown",
        choices=("Engineering", "Finance", "Marketing", "Operations"),
    )
    document.add_page_break()

    document.add_heading("1. Introduction", level=1)
    document.add_paragraph("[Introduce the company and your role.]")
    document.add_heading("2. Tasks carried out", level=1)
    tasks = document.add_table(rows=2, cols=2, style="Table Grid")
    tasks.cell(0, 0).text, tasks.cell(0, 1).text = "Week", "Main task"
    document.add_heading("3. Conclusion", level=1)
    document.add_paragraph("[Summarise what you learned.]")
    _save(document, TEMPLATES / "internship_report.docx")


def make_business_proposal() -> None:
    """Empty cells beside label cells, a label merged down two rows, a value merged
    across two columns, a budget of empty rows to repeat over a merged total row."""
    document = _new()
    document.sections[0].header.paragraphs[0].text = "Proposal for {{client_name}}"
    document.add_paragraph("Business Proposal", style="Title")

    details = document.add_table(rows=4, cols=2, style="Table Grid")
    for row, label in zip(
        details.rows, ("Client", "Project title", "Prepared by", "Date"), strict=True
    ):
        row.cells[0].text = label

    document.add_paragraph()
    contact = document.add_table(rows=3, cols=3, style="Table Grid")
    contact.cell(0, 0).merge(contact.cell(1, 0)).text = "Contact person"
    contact.cell(0, 1).text = "Name"
    contact.cell(1, 1).text = "Email"
    contact.cell(2, 0).text = "Summary"
    contact.cell(2, 1).merge(contact.cell(2, 2))

    document.add_heading("Budget", level=1)
    budget = document.add_table(rows=5, cols=4, style="Table Grid")
    for cell, text in zip(
        budget.rows[0].cells, ("Item", "Quantity", "Unit price", "Total"), strict=True
    ):
        cell.text = text
    budget.cell(4, 0).merge(budget.cell(4, 2)).text = "Grand total"

    document.add_paragraph("Timeline: ____________________")
    _save(document, TEMPLATES / "business_proposal.docx")


def make_service_contract() -> None:
    """«MergeFields», both as w:fldSimple and as a complex field, the party names many
    times over, and signature lines with two blanks on one line that stay blank."""
    document = _new()
    document.add_paragraph("SERVICE AGREEMENT", style="Title")

    opening = document.add_paragraph("This Agreement is made on ")
    _merge_field(opening, "Agreement_Date")
    opening.add_run(" between ")
    _merge_field(opening, "Provider_Name", simple=False)
    opening.add_run(' ("the Provider") and ')
    _merge_field(opening, "Client_Name")
    opening.add_run(' ("the Client").')

    services = document.add_paragraph("1. Services. ")
    _merge_field(services, "Provider_Name", simple=False)
    services.add_run(" will provide ")
    _merge_field(services, "Service_Description")
    services.add_run(" to ")
    _merge_field(services, "Client_Name")
    services.add_run(".")

    fees = document.add_paragraph("2. Fees. ")
    _merge_field(fees, "Client_Name")
    fees.add_run(" will pay ")
    _merge_field(fees, "Fee_Amount")
    fees.add_run(" within ")
    _merge_field(fees, "Payment_Days")
    fees.add_run(" days of each invoice.")

    term = document.add_paragraph("3. Term. This Agreement starts on ")
    _merge_field(term, "Start_Date", simple=False)
    term.add_run(" and ends on ")
    _merge_field(term, "End_Date", simple=False)
    term.add_run(".")

    ending = document.add_paragraph(
        "4. Notice. Either party may end this Agreement with 30 days of notice to "
    )
    _merge_field(ending, "Provider_Name", simple=False)
    ending.add_run(" or to the Client.")

    signatures = document.add_table(rows=3, cols=2, style="Table Grid")
    signatures.cell(0, 0).text, signatures.cell(0, 1).text = "For the Provider", "For the Client"
    signatures.cell(1, 0).text = signatures.cell(1, 1).text = "Name: ________________"
    signatures.cell(2, 0).text = signatures.cell(2, 1).text = (
        "Signature: ____________  Date: __________"
    )
    _save(document, TEMPLATES / "service_contract.docx")


def make_general_form() -> None:
    """Every common way of drawing a blank: underscores with and without a space, two
    blanks on one line, underlined non-breaking spaces, dots, and empty cells."""
    document = _new()
    document.add_paragraph("APPLICATION FORM", style="Title")
    document.add_paragraph("Full name: ______________________________")
    document.add_paragraph("Date of birth:______________")
    document.add_paragraph("Nationality: ______________      Gender: ______________")
    address = document.add_paragraph("Address: ")
    address.add_run("\u00a0" * 48).font.underline = True
    document.add_paragraph("Phone: ______________")
    document.add_paragraph("Email: ..............................................")

    document.add_heading("Emergency contact", level=2)
    emergency = document.add_table(rows=3, cols=2, style="Table Grid")
    for row, label in zip(emergency.rows, ("Name", "Relationship", "Phone"), strict=True):
        row.cells[0].text = label

    document.add_paragraph()
    document.add_paragraph("Signature: ________________      Date: ____________")
    _save(document, TEMPLATES / "general_form.docx")


def make_arabic_cv() -> None:
    """Right to left throughout: Arabic [brackets], a Latin {{placeholder}} inside an
    Arabic line, several fields in one paragraph, a right-to-left table, an RTL footer."""
    document = _new()
    footer = document.sections[0].footer.paragraphs[0]
    footer.text = "[الاسم الكامل]"
    _rtl(footer)

    _ar(document, "السيرة الذاتية", style="Title")
    _ar(document, "الاسم الكامل: [الاسم الكامل]")
    _ar(document, "البريد الإلكتروني: {{email}}")
    _ar(document, "رقم الهاتف: ______________")
    _ar(document, "المدينة: [المدينة]")

    _ar(document, "الخبرات", style="Heading 1")
    experience = document.add_table(rows=2, cols=3, style="Table Grid")
    experience.table_direction = WD_TABLE_DIRECTION.RTL
    for row, texts in zip(
        experience.rows,
        (("المسمى الوظيفي", "الشركة", "السنوات"), ("[المسمى]", "[الشركة]", "[السنوات]")),
        strict=True,
    ):
        for cell, text in zip(row.cells, texts, strict=True):
            cell.text = text
            _rtl(cell.paragraphs[0])

    _ar(document, "التعليم", style="Heading 1")
    _ar(document, "[الشهادة] — [الجامعة]، [سنة التخرج]")
    _save(document, TEMPLATES / "arabic_cv.docx")


def make_meeting_minutes() -> None:
    """{{ spaced }} and {{Capitalised}} placeholders, a bullet that repeats once per
    attendee, a table nested in a cell, and a placeholder row of actions."""
    document = _new()
    document.sections[0].header.paragraphs[0].text = "Minutes · {{ team_name }}"
    document.add_paragraph("Meeting minutes", style="Title")
    document.add_paragraph("Meeting date: {{ meeting_date }}")
    document.add_paragraph("Chair: {{Chair}}")
    document.add_paragraph("Location: {{location}}")
    document.add_paragraph("Attendees:")
    document.add_paragraph("{{attendee}}", style="List Bullet")

    document.add_heading("Decisions", level=1)
    decisions = document.add_table(rows=2, cols=2, style="Table Grid")
    decisions.cell(0, 0).text, decisions.cell(0, 1).text = "Topic", "Details"
    decisions.cell(1, 0).text = "Budget review"
    inner = decisions.cell(1, 1).add_table(rows=2, cols=2)
    inner.style = "Table Grid"
    inner.cell(0, 0).text, inner.cell(0, 1).text = "Decision", "{{decision}}"
    inner.cell(1, 0).text, inner.cell(1, 1).text = "Owner", "{{decision_owner}}"

    document.add_heading("Action items", level=1)
    actions = document.add_table(rows=2, cols=3, style="Table Grid")
    for row, texts in zip(
        actions.rows,
        (("Action", "Owner", "Due"), ("{{action}}", "{{action_owner}}", "{{action_due}}")),
        strict=True,
    ):
        for cell, text in zip(row.cells, texts, strict=True):
            cell.text = text
    document.add_paragraph("Next meeting: {{next_meeting}}")
    _save(document, TEMPLATES / "meeting_minutes.docx")


def make_registration_form() -> None:
    """A PDF form (AcroForm): text fields and a combo box, for TF33."""
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Course registration form", fontsize=16)
    for index, (label, name) in enumerate(
        (
            ("Full name", "full_name"),
            ("Email", "email"),
            ("Date of birth", "date_of_birth"),
            ("Phone", "phone"),
        )
    ):
        y = 130 + index * 40
        page.insert_text((72, y), label)
        widget = pymupdf.Widget()
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name = name
        widget.rect = pymupdf.Rect(200, y - 14, 500, y + 4)
        widget.text_fontsize = 11
        page.add_widget(widget)
    page.insert_text((72, 290), "Course")
    course = pymupdf.Widget()
    course.field_type = pymupdf.PDF_WIDGET_TYPE_COMBOBOX
    course.field_name = "course"
    course.choice_values = [
        "Data Analysis with Python",
        "Web Development Basics",
        "Project Management",
    ]
    course.rect = pymupdf.Rect(200, 276, 500, 294)
    course.text_fontsize = 11
    page.add_widget(course)
    _save_pdf(document, TEMPLATES / "registration_form.pdf")


def make_flat_application() -> None:
    """A flat PDF with blank lines drawn as text and no form fields: reference only."""
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Volunteer application", fontsize=16)
    for index, line in enumerate(
        (
            "Full name: ______________________________",
            "Email: __________________________________",
            "Availability: ___________________________",
            "Signature: ______________   Date: ________",
        )
    ):
        page.insert_text((72, 130 + index * 36), line)
    _save_pdf(document, TEMPLATES / "flat_application.pdf")


# --- sources that are not plain text -----------------------------------------------


def make_old_cv_pdf() -> None:
    """Maya's 2024 CV. Education is on page 2, so a quote's page number can be checked."""
    document = pymupdf.open()
    for lines in (
        (
            "Maya Rahal",
            "maya.rahal@example.com | Beirut, Lebanon",
            "",
            "EXPERIENCE",
            "Junior Developer | Northwind Labs | 2023-2024",
            "Built internal reporting tools in Python and SQL.",
            "Software Intern | Bluefin Systems | 2022",
            "Tested the mobile app and wrote test scripts.",
        ),
        (
            "EDUCATION",
            "BSc in Computer Science | Cedar Valley University | expected graduation 2025",
            "",
            "SKILLS",
            "Python, SQL, Git, Docker",
        ),
    ):
        page = document.new_page()
        for index, line in enumerate(lines):
            page.insert_text((72, 72 + index * 22), line, fontsize=11)
    _save_pdf(document, SOURCES / "cv_modern" / "old_cv.pdf")


def make_weekly_log_docx() -> None:
    document = _new()
    document.add_heading("Weekly log", level=1)
    document.add_paragraph("Student: Maya Rahal (ID 20231187)")
    document.add_paragraph("Company: Northwind Labs")
    log = document.add_table(rows=5, cols=2, style="Table Grid")
    for row, texts in zip(
        log.rows,
        (
            ("Week", "What I did"),
            ("Week 1", "Set up the development environment and read the codebase"),
            ("Week 2", "Wrote unit tests for the invoice module"),
            ("Week 3", "Built a CSV export for the reporting tool"),
            ("Week 4", "Presented the export feature to the team"),
        ),
        strict=True,
    ):
        for cell, text in zip(row.cells, texts, strict=True):
            cell.text = text
    _save(document, SOURCES / "internship_report" / "weekly_log.docx")


def main() -> None:
    make_cv_modern()
    make_cv_classic()
    make_cover_letter()
    make_internship_report()
    make_business_proposal()
    make_service_contract()
    make_general_form()
    make_arabic_cv()
    make_meeting_minutes()
    make_registration_form()
    make_flat_application()
    make_old_cv_pdf()
    make_weekly_log_docx()


if __name__ == "__main__":
    main()
