# Template fixtures (TF2)

Test material for the template filler: eleven templates, the source files that fill them, and [`manifest.yaml`](manifest.yaml). The manifest lists every field in each template and what the sources say about it (found, missing or uncertain, and the value). TF3 (model comparison), TF7 (field detection), TF9 (extraction) and TF12 (filling) are measured against it.

Everyone in these files is made up. Emails are `@example.com` or `@example.org`, phone numbers use 555, and companies and universities are invented. `test_template_fixtures.py` fails on any other email domain.

## How it is built

- `.docx` and `.pdf` files, both templates and the two non-text sources, are built by `python scripts/make_template_fixtures.py`. A rebuild is byte-for-byte identical, so a template's sha256 only changes when the template does.
- `.txt` sources, `manifest.yaml` and this README are written by hand.
- `tests/unit/test_template_fixtures.py` checks the three against each other. Every marker must be in the part the manifest names, split placeholders must really be split across runs, every expected value must appear in a source, the PDF form must have exactly the manifest's fields, and the Arabic template must be right to left throughout.

All ten DOCX files (nine templates and `weekly_log.docx`) open in Word and LibreOffice without a repair prompt (checked 2026-10-26).

## What each template tests

| Template | Category | Tests | Sources (`sources/<name>/`) |
|---|---|---|---|
| `cv_modern.docx` | CV | `{{placeholders}}`, two of them split across runs (with a spell-check mark and a `_GoBack` bookmark between the pieces). The name appears in the header and the body. Experience is a placeholder row to repeat per job. Education is a header over **two** empty rows for **one** item. A date in the footer. | `old_cv.pdf` (two pages; education on page 2), `notes.txt` |
| `cv_classic.docx` | CV | `[Bracket fields]`. `[Phone Number]` is split across runs with different formatting. One bracket is an instruction, not a name. Three skill bullets for four skills in the source (`max_items: 3`). | `profile_export.txt` |
| `cover_letter.docx` | Cover letter | Formatted placeholder (bold, dark blue, Calibri 12), placeholders in the middle of a sentence, the same field twice, a multi-paragraph body the model writes. | `job_ad.txt`, `about_me.txt` |
| `internship_report.docx` | Internship report | Word content controls: text, date picker and drop-down, one of them in the header. Different first-page header. A `[bracket]` and a PAGE field in the footer. A page break. A header over **one** empty row for **four** items. | `weekly_log.docx`, `supervisor_note.txt` |
| `business_proposal.docx` | Business proposal | Empty cells beside label cells, a label merged down two rows, a value merged across two columns, a budget of empty rows above a merged "Grand total" row. The two sources disagree on the total, so it is **uncertain**. | `meeting_notes.txt`, `pricing.txt` |
| `service_contract.docx` | Contract | `«MergeFields»`, both as `w:fldSimple` and as a complex field. Party names three times each. Signature lines with two blanks on one line that must stay blank (`leave_blank`). | `deal_summary.txt` |
| `general_form.docx` | Form | Every common way of drawing a blank: `Label: ____`, `Label:____` with no space, two blanks on one line, underlined non-breaking spaces, a dotted line, empty table cells. | `applicant_details.txt` |
| `arabic_cv.docx` | CV | Right to left throughout: Arabic `[brackets]`, a Latin `{{email}}` inside an Arabic line, three fields in one paragraph, a right-to-left table, an RTL footer. | `notes_ar.txt` |
| `meeting_minutes.docx` | Form | `{{ spaced }}` and `{{Capitalised}}` placeholders, a bullet to repeat once per attendee, placeholders in a table nested inside a cell, a placeholder row of actions. | `meeting_notes.txt` |
| `registration_form.pdf` | Form | A PDF form (AcroForm) with four text fields and a combo box, for TF33. | `registration_email.txt` |
| `flat_application.pdf` | Form | A flat PDF: blank lines drawn as text, no form fields. Stored and previewed, never filled (D1). | none |

## The cases the sources set up

- **Missing:** the sources never give it (`cv_modern` phone, `internship_report` supervisor email, `general_form` gender). The correct answer is *missing*, not an invented value.
- **Uncertain:** two sources disagree (`cv_modern` graduation year 2025 vs 2026, `business_proposal` total 12,400 vs 11,900 USD). The correct answer lists both.
- **Written** (`written: true`): prose the model drafts rather than finds, such as a profile, an objective, a letter body or a report section. No source holds it, so extraction says *missing*. How it is drafted and approved is open question 1 in [`docs/templates/flow.md`](../../../docs/templates/flow.md).
- **Leave blank** (`leave_blank: true`): signatures and signing dates. They are detected as fields but filled by hand.
- **Page numbers:** `old_cv.pdf` has education on page 2, so traceability can be checked by page.
