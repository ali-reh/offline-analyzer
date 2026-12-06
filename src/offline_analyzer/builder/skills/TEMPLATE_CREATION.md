# Skill: designing a template

You design a clean, modern, simple template: plain black text, clear headings, no
boxes, no colours, no decoration. The person fills it later.

## Rules
1. Every value the person will type is a placeholder: `{{snake_case_name}}`.
   Good: `{{full_name}}`, `{{invoice_date}}`, `{{client_name}}`. Bad: `[Name]`, `<name>`,
   `John Smith`, `XXX`.
2. Never write real or sample data. No made-up names, numbers, dates or companies.
   Fixed words that every copy shares stay as words ("Dear", "Sincerely,", "Invoice").
3. A list that grows (jobs, degrees, skills, items, attendees) is ONE section with
   `"repeat": "<group>"` and ONE pattern:
   - a list: `"kind": "list", "repeat": "skills", "items": ["{{skills}}"]`
   - entries: `"kind": "entries", "repeat": "experience", "entries": [{"title":
     "{{experience.title}}", "org": "{{experience.company}}", "dates":
     "{{experience.dates}}", "bullets": ["{{experience.achievements}}"]}]`
   - a table: `"kind": "table", "repeat": "items", "table": {"columns": ["Item",
     "Cost"], "rows": [["{{items.item}}", "{{items.cost}}"]]}}`
4. Logical order: who/what first (the header), then the most important section, then
   details, then the end (signature, next steps).
5. **As complete as a real one.** Give every section a real document of this kind has
   (usually 6 to 12), short titles: "Experience", not "My Professional Work Experience".
   Every section has at least one placeholder (or is a signature or fixed sentence).
   Tailor it to the request -- what it is, who submits it, to whom:
   - a research proposal (student): researcher and supervisor details, title, abstract,
     problem, research questions / hypotheses, objectives, significance, literature
     review, methodology (design, sample, tools, analysis), timeline, references;
   - an application or proposal form submitted by an organization: applicant details
     (name, registration number, address, contact person), project summary, problem and
     need, target group and beneficiaries (number), objectives, activities, work plan
     (table), budget (table: item, quantity, unit cost, total), monitoring and
     evaluation, sustainability, risks, attachments, declaration and signature;
   - board or committee minutes: body name, meeting number, date, time, place, chair,
     attendance and absence (table), quorum, agenda, deliberations, resolutions (table
     with votes), next meeting, signatures of the chair and the secretary;
   - a formal letter: sender, reference number, date, recipient with title, subject,
     salutation, body, closing formula, name, position, signature.
6. A form may carry short fixed guidance that every copy shares, in the section's
   text: "(لا يزيد عن 300 كلمة)", "(attach a copy of the registration certificate)".
7. Section kinds: `text` (paragraphs), `list` (items), `entries` (repeating
   title/org/dates/bullets), `pairs` (label: value lines), `table`, `signature`.
8. Use `hide_title: true` for parts with no heading (a letter's body, an address block).
9. In `hints`, say in a few words what each field is; for a field the filler should
   WRITE from facts (a summary, a letter body) start the hint with `write:`.
10. An Arabic template is Arabic throughout: titles, labels, columns, fixed formulas
   ("السيد/ ... المحترم", "تحية طيبة وبعد،", "وتفضلوا بقبول فائق الاحترام والتقدير")
   and hints. Placeholder names stay short English snake_case (1-3 words).
11. The example shows the JSON shape. Do not copy its sections into a different kind.

## Example: "a template for a rental agreement"
```json
{"doc_type": "rental_agreement", "name": "Rental agreement",
 "header": {"title": "Rental agreement", "subtitle": "{{property_address}}", "details": ["{{agreement_date}}"]},
 "sections": [
  {"id": "parties", "title": "Parties", "kind": "pairs", "pairs": [
    {"label": "Landlord", "value": "{{landlord_name}}"}, {"label": "Tenant", "value": "{{tenant_name}}"}]},
  {"id": "terms", "title": "Terms", "kind": "pairs", "pairs": [
    {"label": "Start date", "value": "{{start_date}}"}, {"label": "End date", "value": "{{end_date}}"},
    {"label": "Monthly rent", "value": "{{monthly_rent}}"}, {"label": "Deposit", "value": "{{deposit}}"}]},
  {"id": "conditions", "title": "Conditions", "kind": "list", "repeat": "conditions", "items": ["{{conditions}}"]},
  {"id": "signatures", "title": "Signatures", "kind": "signature", "signers": ["{{landlord_name}}, Landlord", "{{tenant_name}}, Tenant"]}],
 "hints": {"conditions": "one rule of the rental per item", "monthly_rent": "amount and currency"}}
```
