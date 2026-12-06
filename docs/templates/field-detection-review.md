# Field detection review (TF7 checkpoint)

TF7 reads a DOCX template and returns every place a value goes, with no model involved. This page is the checkpoint the task list sets before anything is filled: what the reader finds in each of TF2's nine DOCX templates, to be checked against the templates themselves.

The tables below are the reader's real output on 2026-10-26. To see them for any template:

```
offline-analyzer templates add tests/fixtures/templates/cv_modern.docx
offline-analyzer templates fields cv_modern
```

## Summary

- **Every field in the manifest is found** in the part it is in: body, table, header or footer. **Nothing else is found.** `tests/unit/test_docx_fields.py` checks both, template by template.
- **92 fields found, against 91 in the manifest.** The one extra is in `business_proposal.docx`: the "Client" cell and the header's `{{client_name}}` hold the same fact but come out as two fields. Two different marks can only be joined by knowing what they mean, which is the template profile's job (TF18).
- **Each hard case has a test of its own:**
  - Placeholders split across runs are found once, not as fragments: `{{phone}}`, `{{date}}`, `[Phone Number]`.
  - Content controls, including one in the header, a date picker and a drop-down.
  - MERGEFIELDs written both ways, as `w:fldSimple` and as a complex field.
  - Every kind of blank line: underscores with and without a space, two on one line, dots, and underlined spaces.
  - Empty cells beside a label, through a label merged down two rows and a value merged across two columns.
  - A placeholder row and a header over empty rows, each as one repeating field.
  - Bullets that repeat.
  - A table nested inside a cell.
  - Headers, footers, and Arabic right to left.
- **A label used twice for different things is told apart** by its column or by the heading above its table:
  - The contract's "Name:" becomes `for_the_provider_name` and `for_the_client_name`.
  - The form's applicant "Phone:" and the "Phone" under Emergency contact become `phone` and `emergency_contact_phone`.
- **Signature lines, and the date beside them, are marked "left blank".**
- **Every paragraph location's path points back at its marker**, which is what TF12 relies on to write the value in the right place. This is tested on all nine templates.

## What it does not do (yet)

- **Meaning.** Keys come from what the template shows, such as `phone_number` from `[Phone Number]` and `skill` from `[Skill 1]`. Kinds come from rules only: `table_row`, `list`, `date` (a date picker, "Date", a `[DD/MM/YYYY]` hint), and `paragraph` (a bracketed instruction such as "[Summarise what you learned.]"). `{{profile_summary}}` is therefore `text`, not `paragraph`. Readable labels, required or optional, and joining duplicates such as Client / `client_name` all come from TF18's profile.
- **Not read:** checkboxes drawn as ☐, legacy Word form fields (`FORMTEXT`), and fields in footnotes, endnotes or comments. Only the body, headers and footers are read.
- **Not tested on real templates:** text inside text boxes. Their paragraphs are read on their own, but no TF2 template has one.
- **A table whose first row holds placeholders** is not taken as having a header, so it repeats nothing.
- **PDF forms** are TF33. A `.pdf` returns no fields.

## What it found

### `arabic_cv.docx` (8 found, 8 in the manifest)

| Field | Kind | Where it is |
|---|---|---|
| `الاسم_الكامل` | text | body: `[الاسم الكامل]`<br>footer: `[الاسم الكامل]` |
| `email` | text | body: `{{email}}` |
| `رقم_الهاتف` | text | body: `رقم الهاتف:` |
| `المدينة` | text | body: `[المدينة]` |
| `الخبرات` | table_row (المسمى, الشركة, السنوات) | table: `[المسمى]`<br>table: `[الشركة]`<br>table: `[السنوات]` |
| `الشهادة` | text | body: `[الشهادة]` |
| `الجامعة` | text | body: `[الجامعة]` |
| `سنة_التخرج` | text | body: `[سنة التخرج]` |

### `business_proposal.docx` (11 found, 10 in the manifest)

| Field | Kind | Where it is |
|---|---|---|
| `client` | text | table: `Client` |
| `project_title` | text | table: `Project title` |
| `prepared_by` | text | table: `Prepared by` |
| `date` | date | table: `Date` |
| `contact_person_name` | text | table: `Name` (Contact person) |
| `contact_person_email` | text | table: `Email` (Contact person) |
| `summary` | text | table: `Summary` |
| `budget` | table_row (item, quantity, unit_price, total) | table: `Item`<br>table: `Quantity`<br>table: `Unit price`<br>table: `Total` |
| `grand_total` | text | table: `Grand total` |
| `timeline` | text | body: `Timeline:` |
| `client_name` | text | header: `{{client_name}}` |

### `cover_letter.docx` (9 found, 9 in the manifest)

| Field | Kind | Where it is |
|---|---|---|
| `sender_name` | text | body: `{{sender_name}}`<br>body: `{{sender_name}}` |
| `sender_email` | text | body: `{{sender_email}}` |
| `letter_date` | date | body: `{{letter_date}}` |
| `recipient_name` | text | body: `{{recipient_name}}`<br>body: `{{recipient_name}}` |
| `company_name` | text | body: `{{company_name}}` |
| `company_address` | text | body: `{{company_address}}` |
| `position` | text | body: `{{position}}` |
| `job_source` | text | body: `{{job_source}}` |
| `letter_body` | text | body: `{{letter_body}}` |

### `cv_classic.docx` (9 found, 9 in the manifest)

| Field | Kind | Where it is |
|---|---|---|
| `full_name` | text | body: `[Full Name]` |
| `street_address` | text | body: `[Street Address]` |
| `city` | text | body: `[City]` |
| `phone_number` | text | body: `[Phone Number]` |
| `email_address` | text | body: `[Email Address]` |
| `date_of_birth` | date | body: `[DD/MM/YYYY]` |
| `objective` | paragraph | body: `[Write one or two sentences about the role you want.]` |
| `skill` | list | body: `[Skill 1]`<br>body: `[Skill 2]`<br>body: `[Skill 3]` |
| `languages` | text | body: `[Languages]` |

### `cv_modern.docx` (9 found, 9 in the manifest)

| Field | Kind | Where it is |
|---|---|---|
| `full_name` | text | body: `{{full_name}}`<br>header: `{{full_name}}` |
| `email` | text | body: `{{email}}` |
| `phone` | text | body: `{{phone}}` |
| `city` | text | body: `{{city}}` |
| `profile_summary` | text | body: `{{profile_summary}}` |
| `experience` | table_row (job_title, company, job_years) | table: `{{job_title}}`<br>table: `{{company}}`<br>table: `{{job_years}}` |
| `education` | table_row (degree, institution, year) | table: `Degree`<br>table: `Institution`<br>table: `Year` |
| `skills` | text | body: `{{skills}}` |
| `date` | date | footer: `{{date}}` |

### `general_form.docx` (12 found, 12 in the manifest)

| Field | Kind | Where it is |
|---|---|---|
| `full_name` | text | body: `Full name:` |
| `date_of_birth` | date | body: `Date of birth:` |
| `nationality` | text | body: `Nationality:` |
| `gender` | text | body: `Gender:` |
| `address` | text | body: `Address:` |
| `phone` | text | body: `Phone:` |
| `email` | text | body: `Email:` |
| `name` | text | table: `Name` |
| `relationship` | text | table: `Relationship` |
| `emergency_contact_phone` | text | table: `Phone` (Emergency contact) |
| `signature` | text, left blank | body: `Signature:` |
| `date` | date, left blank | body: `Date:` |

### `internship_report.docx` (11 found, 11 in the manifest)

| Field | Kind | Where it is |
|---|---|---|
| `student_name` | text | body: `student_name`<br>footer: `[Student Name]` |
| `student_id` | text | body: `student_id` |
| `company_name` | text | body: `company_name`<br>header: `company_name` |
| `supervisor_name` | text | body: `supervisor_name` |
| `supervisor_email` | text | body: `supervisor_email` |
| `start_date` | date | body: `start_date` |
| `end_date` | date | body: `end_date` |
| `department` | text | body: `department` |
| `introduction` | paragraph | body: `[Introduce the company and your role.]` |
| `tasks_carried_out` | table_row (week, main_task) | table: `Week`<br>table: `Main task` |
| `conclusion` | paragraph | body: `[Summarise what you learned.]` |

### `meeting_minutes.docx` (9 found, 9 in the manifest)

| Field | Kind | Where it is |
|---|---|---|
| `meeting_date` | date | body: `{{ meeting_date }}` |
| `chair` | text | body: `{{Chair}}` |
| `location` | text | body: `{{location}}` |
| `attendee` | list | body: `{{attendee}}` |
| `decision` | text | table: `{{decision}}` |
| `decision_owner` | text | table: `{{decision_owner}}` |
| `action_items` | table_row (action, action_owner, action_due) | table: `{{action}}`<br>table: `{{action_owner}}`<br>table: `{{action_due}}` |
| `next_meeting` | text | body: `{{next_meeting}}` |
| `team_name` | text | header: `{{ team_name }}` |

### `service_contract.docx` (14 found, 14 in the manifest)

| Field | Kind | Where it is |
|---|---|---|
| `agreement_date` | date | body: `«Agreement_Date»` |
| `client_name` | text | body: `«Client_Name»`<br>body: `«Client_Name»`<br>body: `«Client_Name»` |
| `provider_name` | text | body: `«Provider_Name»`<br>body: `«Provider_Name»`<br>body: `«Provider_Name»` |
| `service_description` | text | body: `«Service_Description»` |
| `fee_amount` | text | body: `«Fee_Amount»` |
| `payment_days` | text | body: `«Payment_Days»` |
| `start_date` | date | body: `«Start_Date»` |
| `end_date` | date | body: `«End_Date»` |
| `for_the_provider_name` | text | table: `Name:` (For the Provider) |
| `for_the_client_name` | text | table: `Name:` (For the Client) |
| `for_the_provider_signature` | text, left blank | table: `Signature:` (For the Provider) |
| `for_the_provider_date` | date, left blank | table: `Date:` (For the Provider) |
| `for_the_client_signature` | text, left blank | table: `Signature:` (For the Client) |
| `for_the_client_date` | date, left blank | table: `Date:` (For the Client) |
