# Template filler tasks (from `template-filler-plan.md`)

Source plan: [`template-filler-plan.md`](../template-filler-plan.md).

**Not in Jira yet.** Each task below is written so it can be pasted into a Jira issue: summary, description, acceptance criteria, size, dependencies. IDs are `TF1`…`TF34` until Jira gives them `OA-` keys. Sizes follow the backlog: S = 1 point, M = 3, L = 5.

Target: a new `templates` feature across `core/`, `services/`, `storage/sqlite/`, `llm/prompts/`, `interfaces/cli/` and `interfaces/gui/`, following the layering rules in `docs/architecture.md`. Order of work is the same as the rest of the app: **service first, CLI second, screen last.** Nothing on a screen is built before the service behind it works from the command line.

---

## Decisions needed before starting

| # | Decision | Options | Recommendation |
|---|---|---|---|
| D1 | Which template formats are *filled* (not just stored) | DOCX only / DOCX + PDF forms / any format | **DOCX only for the MVP.** PDF and other formats can be stored, previewed and used as a reference, but filling a flat PDF while keeping its layout is not realistic. PDF forms (AcroForm) are TF33, Phase 3. |
| D2 | What the screen is called | "Library" / "Templates" | **Templates.** "Library" is already the rail group for Overview, Documents and Search (`screens/ids.py`), and `screens/library.py` is the shared document rows. |
| D3 | How PDF export and preview are produced offline | LibreOffice (`soffice --headless`) / Microsoft Word through `docx2pdf` / DOCX only | **LibreOffice, detected by the health service, with DOCX-only fallback.** Word is not guaranteed on the target machine, and both preview (TF21) and export validation (TF22) need the same converter. Packaging stays with the team (backlog decision 4). |
| D4 | Do project source files go through the full import (summary, NER, index) | Full import into the library / extract only | **Extract only**, through the existing `ExtractorRegistry`. A CV source should not appear in Documents and Search unless the user imports it there. |
| D5 | Which model fills templates | Shared `llm.ollama_model` / its own `templates.model` | **Its own setting**, like `chat.model`, so TF3's result can be applied without changing chat or summaries. |

## What already exists and is reused

- **Extractors** (`ingestion/extractors/`): DOCX, PDF, PPTX, text, images with OCR. Source files in a project are read with these.
- **Structured output**: `LanguageModel.chat(..., json_schema=...)` in `core/ports.py`. Every model step here returns JSON against a schema, not free text.
- **Streaming and routing pattern**: `ChatService.ask(question, history, filters, on_token)` and `chat_router.py`. The guided conversation follows the same shape, and uses routing rather than tool calling so it also works on `llama_cpp`.
- **Model comparison**: `evaluation/compare.py` and `scripts/compare_models.py` already run `qwen3:8b` against `qwen3:14b` on the chat set. TF3 adds a template set, not a new tool.
- **GUI building blocks**: `Worker`, the four screen states, `DataTable`, `page_view.py`, source chips that open a page.

---

## Phase 0 — Understand and measure (3)

### TF1 — Write the template filler flow in your own words
**Size:** S · **Depends on:** — · **Labels:** templates, phase-0

Read `template-filler-plan.md` and write one page: who uses it, the eight pipeline steps as the user experiences them, and which existing parts of the app each step reuses. List what is unclear.

**Acceptance:** the page is in `docs/templates/flow.md`; every open question is either answered by the mentor or turned into a decision in the table above.

### TF2 — Prepare template test material
**Size:** S · **Depends on:** — · **Labels:** templates, phase-0, test

Collect at least 10 real templates under `tests/fixtures/templates/`: CV, cover letter, internship report, business proposal, contract, and a general form. Cover the hard cases: `{{placeholders}}`, `[Bracket fields]`, Word content controls, `Name: ______` lines, tables with empty cells, a repeating table (experience, education), headers and footers, merged cells, an Arabic right-to-left template. For each, add the source material that fills it (a text file, an old CV as PDF, notes).

**Acceptance:** each template has a short `README` row saying what it tests; no personal data from real people.

### TF3 — Compare Qwen3-8B and Qwen3-14B for template work
**Size:** M · **Depends on:** TF2 · **Labels:** templates, phase-0, model

Add a template set to `evaluation/` (field extraction from sources, and filling one field in a given style) and run it through `scripts/compare_models.py qwen3:8b qwen3:14b`. Qwen3-8B is the baseline.

- Measure per model: valid JSON rate, fields extracted correctly, invented values (a value with no source), seconds per template, and how much of the model fit on the RTX 3060 12 GB.
- 14B at 4-bit leaves little VRAM for context. Record the largest `n_ctx` that stays fully on the GPU and whether a full CV plus template fits in it.
- Run with `think` off and on; the chat work showed reasoning can change correctness, not just speed.

**Acceptance:** a short report in `docs/templates/model-choice.md` with the numbers and a recommendation; the chosen model goes into `templates.model` (D5). No guessing: every claim in the report comes from a run.

---

## Phase 1 — MVP (13)

### TF4 — Template and project models and ports
**Size:** S · **Depends on:** TF1 · **Labels:** templates, mvp, core

Add the domain to `core/models.py`: `Template`, `TemplateVersion`, `TemplateField` (key, label, kind: text / paragraph / date / list / table row, location in the file, required), `FillProject`, `ProjectSource`, `FieldValue` (value, status: found / missing / uncertain / user-entered, source document, page, quote, approved, locked), `ProjectVersion`. Add `TemplateRepository` and `ProjectRepository` protocols to `core/ports.py`.

**Acceptance:** `core/` still imports nothing from other layers; `make typecheck` passes.

### TF5 — Store templates and projects in SQLite
**Size:** M · **Depends on:** TF4 · **Labels:** templates, mvp, storage

Migration `0023_templates.sql`: `templates`, `template_versions`, `template_fields`, `fill_projects`, `project_sources`, `project_fields`, `project_messages`, `project_versions`, with `ON DELETE CASCADE` from a project to everything it owns. Files are copied into `data/templates/<id>/` and `data/projects/<id>/` and identified by sha256; the database stores paths and hashes, not file bytes. Implement `storage/sqlite/template_repository.py` and `project_repository.py`, holding the `Database` like the other repositories so they work from a worker thread. Add the tables to `docs/schema.md`.

**Acceptance:** `test_sqlite_migrations.py` covers the new migration; deleting a project removes its rows and leaves its template untouched; archiving a template never deletes it.

### TF6 — Template library service and CLI
**Size:** M · **Depends on:** TF5 · **Labels:** templates, mvp, service

`services/template_service.py`: add (copy, hash, skip exact duplicates), list (by category, include archived), rename, duplicate, set category, archive and unarchive, add a new version of an existing template. CLI `offline-analyzer templates add | list | rename | duplicate | archive`. Wire as `Container.templates` in `bootstrap.py`.

**Acceptance:** every operation works from the terminal against TF2's templates; the original uploaded file is never modified; unit tests use the fakes in `tests/fakes.py`.

### TF7 — Find the fields in a DOCX template
**Size:** L · **Depends on:** TF4, TF2 · **Labels:** templates, mvp, docx

`templates/docx_fields.py`: read a DOCX and return its `TemplateField` list with the exact location of each one (body paragraph, table cell, header, footer).

- Detect `{{name}}`, `[Name]`, `«MergeField»`, content controls (`w:sdt`), `Label: ____` lines, and empty table cells beside a label cell.
- Handle a placeholder split across several runs (Word does this after any edit); this is the most common reason fillers break.
- Detect repeating table rows (one row per experience or course) as a `list` field.
- No model in this task. Rule-based detection is TF7; the model's understanding of the template is TF18.

**Acceptance:** finds every field in TF2's DOCX templates, with a test per hard case; a split placeholder is found once, not as fragments.

### TF8 — Project workspace service
**Size:** M · **Depends on:** TF5, TF7 · **Labels:** templates, mvp, service

`services/project_service.py`: start a project from a template (pins that template version), add source files (read with `ExtractorRegistry`, extract only, D4), add pasted text as a source, set a value by hand, list and reopen projects. When the user picks a template that already has projects, offer: continue an existing project, or start a new version from it.

**Acceptance:** a project survives closing the app; a source that fails to read gives a clear reason (password, unsupported type) and does not stop the others.

### TF9 — Extract field values from the sources
**Size:** L · **Depends on:** TF8 · **Labels:** templates, mvp, llm

New prompt `llm/prompts/template_extract.md` with a `json_schema`: given the field list and the source text, return each field's value, its status, and the source document, page and quote it came from. Sources longer than the context budget are split and the results merged; a field found in two places with different values becomes `uncertain`, not a silent pick.

**Acceptance:** on TF2's material a value with no quote is never marked `found`; a field the sources do not cover is `missing`, not invented; works on both `ollama` and `llama_cpp` backends.

### TF10 — Guided conversation for the workspace
**Size:** L · **Depends on:** TF9 · **Labels:** templates, mvp, llm

`services/fill_chat_service.py`, prompt `template_chat.md`. The model knows the fields and their current values, explains what the template needs on the first turn, and then asks only for what is missing or uncertain. Each reply returns the chat text plus a JSON list of field updates, so a correction like "my graduation year is 2026" changes that field, not just the conversation. The writing style (formal, neutral, concise) is stored on the project. Answers stream through `on_token` like `ChatService.ask`, and turns are saved in `project_messages`.

**Acceptance:** a correction in chat shows up in the field values; questions about fields that are already filled and approved are not asked again; the model replies in the user's language.

### TF11 — Approval before generation
**Size:** S · **Depends on:** TF10 · **Labels:** templates, mvp, service

Project status `draft → ready → approved`. Generation refuses to run unless the project is approved. Changing a value after approval sets the project back to `ready` and says which field changed.

**Acceptance:** there is no path, CLI or GUI, that generates an unapproved project; tested.

### TF12 — Fill the DOCX into a new file
**Size:** L · **Depends on:** TF7, TF11 · **Labels:** templates, mvp, docx

`templates/docx_filler.py`: write approved values into a copy of the template and save it as `data/projects/<id>/versions/v<n>.docx`.

- Keep the formatting of the placeholder's first run (font, size, bold, colour); rebuild split placeholders as one run.
- A multi-paragraph value becomes several paragraphs in the same style; a `list` field repeats its table row once per item.
- Headings, tables, page setup, headers and footers are left as they were. Right-to-left paragraphs stay right to left.
- The template file is opened read-only and never written.

**Acceptance:** every TF2 DOCX fills with no placeholder left; the template's sha256 is unchanged after a run; the output opens in Word and LibreOffice without a repair prompt.

### TF13 — Export the finished document
**Size:** M · **Depends on:** TF12 · **Labels:** templates, mvp, export

Export a version to a chosen folder as DOCX, and as PDF when the converter from D3 is available. Add a "Template export" row to `health_service.py` that reports whether PDF export works and how to fix it. The project records what was exported, where and when.

**Acceptance:** PDF export with no converter is disabled with a reason, not a traceback; exporting never moves or changes the version inside the project.

### TF14 — CLI for the whole flow
**Size:** M · **Depends on:** TF6–TF13 · **Labels:** templates, mvp, cli

Before any screen, run the flow from the terminal like the `chat` command: `offline-analyzer templates fill <template> --source cv.pdf --source notes.txt` starts a project, shows the extracted fields as a table, opens a REPL for the conversation, asks for approval, generates and exports. `templates projects` lists projects and `--project <id>` reopens one.

**Acceptance:** a CV and an internship report from TF2 go from template to exported DOCX entirely from the terminal.

### TF15 — Templates screen
**Size:** L · **Depends on:** TF6, TF14 · **Labels:** templates, mvp, ui, screen

New `ScreenId.TEMPLATES` ("Templates", D2) in the Actions group, with its icon. Table of templates (name, category, type, versions, last used) with category filter and a "Show archived" toggle; actions Add, Rename, Duplicate, Archive, New version, Start a document. Detail panel lists the fields TF7 found. Built from the existing component library, four screen states, work in a `Worker`.

**Acceptance:** keyboard reachable; Arabic names render right to left; empty state points at "Add a template"; screen test in all four states.

### TF16 — Workspace screen
**Size:** L · **Depends on:** TF8–TF13, TF15 · **Labels:** templates, mvp, ui, screen

Three areas: sources (add file, paste text), the conversation (streamed, stop button), and a fields table (field, value, status pill, source). Each value is editable in place. "Approve" and "Generate" buttons follow the status from TF11; "Export" opens TF13.

**Acceptance:** the window never freezes during extraction or generation; editing a value in the table and correcting it in chat give the same result; reopening a project restores sources, chat and fields.

---

## Phase 2 — Reliability (6)

### TF17 — Validation checklist
**Size:** M · **Depends on:** TF9, TF16 · **Labels:** templates, phase-2

`services/template_validation.py` returns a checklist: required fields missing, contradictions (two sources disagree, end date before start date), values with no source, and values the user typed that were never confirmed. Each item is blocking or a warning and links to the field. Approval (TF11) is blocked while a blocking item is open.

**Acceptance:** each check has a test; the screen shows the checklist before Approve, and "Back to chat" puts the question for that field into the conversation.

### TF18 — Template analysis and template profile
**Size:** L · **Depends on:** TF7, TF3 · **Labels:** templates, phase-2, llm

On upload, a model pass over TF7's structure produces a reusable profile: the template's sections and their purpose, a readable label for each field, required or optional, expected type and length, and formatting limits (a one-line cell, a 3-bullet list). The profile is saved with the template version and editable by the user; it is computed once, not per project.

**Acceptance:** TF2 templates each get a profile without the user explaining them; editing the profile changes what the conversation asks for.

### TF19 — Autosave and reopen
**Size:** M · **Depends on:** TF16 · **Labels:** templates, phase-2

Every change (value, approval, message, source) is written when it happens. Reopening the app returns to the same project, screen and field.

**Acceptance:** killing the process mid-conversation loses at most the answer being streamed; tested by closing the window during a run.

### TF20 — Version history and restore
**Size:** M · **Depends on:** TF12 · **Labels:** templates, phase-2

Each generation is a version with a name the user can edit ("Draft 1", "Final"). Restoring an old version creates a new version from it; nothing is deleted.

**Acceptance:** the version list shows date, name and what changed in field count; restore is undoable.

### TF21 — Document preview
**Size:** M · **Depends on:** TF12, D3 · **Labels:** templates, phase-2, ui

Render a version to page images (DOCX → PDF with the D3 converter, then PyMuPDF) and show it in `widgets/page_view.py`. Empty placeholders are highlighted on the page.

**Acceptance:** preview matches the exported PDF page for page; with no converter the screen says why there is no preview.

### TF22 — Formatting and export checks
**Size:** M · **Depends on:** TF12, TF13 · **Labels:** templates, phase-2, qa

After generating, reopen the output and check it: no placeholder left, required fields not empty, fonts the same as the template, repeated table rows present, page count against the template. After exporting PDF, open it with PyMuPDF and check page count, embedded fonts and that every approved value appears in the text.

**Acceptance:** each check has a fixture that fails it; failures appear in the checklist from TF17.

---

## Phase 3 — Advanced (8)

### TF23 — Source traceability
**Size:** M · **Depends on:** TF9, TF16 · **Labels:** templates, phase-3

Every value shows where it came from. Clicking the source opens the file at the page with the quote highlighted, like the source chips on the Ask screen.

**Acceptance:** values without a source are clearly marked "No source" and never look like verified facts.

### TF24 — Lock approved fields
**Size:** S · **Depends on:** TF10 · **Labels:** templates, phase-3

A locked field is sent to the model as read-only and any update the model returns for it is rejected and logged.

**Acceptance:** a test where the model is asked to change a locked field leaves it byte-identical.

### TF25 — Targeted revisions
**Size:** M · **Depends on:** TF10, TF20, TF24 · **Labels:** templates, phase-3, llm

"Make the introduction more formal", "add the new internship", "keep everything else unchanged": the model edits only the fields the request names and creates a new version.

**Acceptance:** fields not named in the request are identical between the two versions; tested on a CV and a proposal.

### TF26 — Compare versions
**Size:** M · **Depends on:** TF20 · **Labels:** templates, phase-3, ui

Side-by-side comparison of two versions by field and by paragraph, with added, removed and changed text highlighted.

**Acceptance:** works for right-to-left text; restore from the comparison view creates a new version (TF20).

### TF27 — Document modes
**Size:** L · **Depends on:** TF17, TF18 · **Labels:** templates, phase-3

Presets for CV, cover letter, business proposal, internship report, contract and general, kept as files in `config/template_modes/`. Each sets required sections, tone, validation rules and prompt additions (for example: a CV checks date order and gaps; a contract checks party names match everywhere).

**Acceptance:** adding a mode is a new file, not code; each mode has at least one validation rule with a test.

### TF28 — Batch generation
**Size:** M · **Depends on:** TF12 · **Labels:** templates, phase-3

One template, many records from a CSV or spreadsheet, one document per row, run as a background job with progress and cancel.

**Acceptance:** one bad row is reported and skipped; the rest still generate.

### TF33 — Fill PDF form templates
**Size:** M · **Depends on:** TF7, TF12, D1 · **Labels:** templates, phase-3, pdf

Detect AcroForm fields in a PDF template with PyMuPDF and fill them into a new file. Flat PDFs stay reference-only, and the Templates screen says so.

**Acceptance:** TF2's PDF form fills with every field set; the original PDF is unchanged.

### TF34 — Generate a template from what the user describes
**Size:** L · **Depends on:** TF6, TF7, TF12, TF18 · **Labels:** templates, phase-3, llm, docx

The user describes the template they need instead of uploading one: "generate me a proposal template for an FYP project", "a one-page CV with a profile, experience as a table, education and three skills", "an Arabic leave request letter". The model drafts it, the user refines it in chat, and the result is saved to the library as a template like any uploaded one.

Worked example, "generate me a proposal template for an FYP project":

- **A short request gets a few questions first, not a guess.** The model asks only what changes the structure: how many students are in the group, whether the university wants a budget section, and the language. Each question has a sensible default the user can accept with "just make it".
- **The draft it should produce:**
  - **Title page:** `{{project_title}}`, `{{university}}`, `{{faculty}}`, `{{department}}`, `{{academic_year}}`, `{{supervisor_name}}`, `{{submission_date}}`, and a repeating **students** row (name, ID, email).
  - **Sections,** each with a short instruction line under its heading: Abstract, Introduction and background, Problem statement, Objectives (a repeating bullet), Scope and limitations, Literature review, Proposed methodology, Tools and technologies, Timeline (a repeating table row: task, start, end), Budget and resources (a repeating row: item, cost, plus a total, only if asked for), Expected outcomes, References (a repeating paragraph).
  - **Header and footer:** the project title in the header, page numbers in the footer.
- **Refining:** "we are three students", "remove the budget", "add a risk analysis table" or "make it in Arabic" change the structure and rebuild the preview.
- **After saving:** it is a normal template in the library (category: Proposal). A new FYP project can be started from it straight away (TF8), with the guided conversation asking for the title, the students and each section.

- New prompt `llm/prompts/template_generate.md` with a `json_schema`. The model returns a **structure**, not a file: title, sections (heading, instruction text, the fields in each), field key / label / kind / required, tables (columns, and whether a row repeats), headers and footers, language and direction.
- `templates/docx_builder.py` turns that structure into a DOCX with python-docx: real Word heading styles, `{{key}}` placeholders, a placeholder row for each repeating table, right to left when the language is. The model never writes DOCX XML. A fixed builder keeps every generated file valid.
- The draft shows as a preview with the fields it found, before anything is saved. Requests like "add a references section", "make experience a table" or "remove the photo line" change the structure and rebuild it (same routing and JSON shape as TF10). Saving goes through `TemplateService.add`, so the template gets a category, a version, a hash and a profile (TF18) exactly as an upload does.
- If a project already has sources, they can be offered as a hint ("make a template that fits this CV"). The template itself never contains the user's facts, only fields.
- CLI first: `offline-analyzer templates generate "<description>"` with a REPL to refine, then `--save`. Then a "Create with the model" action on the Templates screen (TF15).

**Acceptance:** TF7 finds every field the structure declares in the generated DOCX, no more and no fewer; a generated template fills (TF12) and exports (TF13) like an uploaded one; it opens in Word and LibreOffice without a repair prompt; an Arabic request gives a right-to-left template; nothing is saved to the library until the user accepts the draft; "generate me a proposal template for an FYP project" gives the sections and fields of the worked example above, and "we are three students" and "remove the budget" each change only that part; tested on at least one description per document mode in TF27.

---

## Phase 4 — Automation (4)

### TF29 — Reusable user profile
**Size:** M · **Depends on:** TF19 · **Labels:** templates, phase-4

Facts the user approved (name, contact details, education) can be saved to a profile and offered when a new project starts. Nothing from the profile is filled without the user accepting it.

**Acceptance:** the profile is editable and deletable from Settings.

### TF30 — Recurring document updates
**Size:** M · **Depends on:** TF20, TF25 · **Labels:** templates, phase-4

Reopen a finished project, add a new source, and only the fields that source changes are re-extracted and asked about.

**Acceptance:** a CV updated with one new job changes only the experience section.

### TF31 — Multi-template workflows
**Size:** M · **Depends on:** TF29 · **Labels:** templates, phase-4

One set of approved information fills several templates (a CV and its cover letter) in one go.

**Acceptance:** a value corrected in one project can be pushed to the linked ones, with the user confirming.

### TF32 — Smart suggestions
**Size:** M · **Depends on:** TF27 · **Labels:** templates, phase-4, llm

The model suggests missing sections, unclear arguments, inconsistent dates and better wording. Suggestions are shown apart from facts with their own pill, and are never applied without the user accepting them.

**Acceptance:** a test confirms no suggestion reaches the generated document unless accepted.

---

## Sprint 1 (proposed)

**Goal:** the model choice is backed by numbers, and templates can be stored and managed from the command line.

| Task | Summary | Points |
|---|---|---|
| TF1 | Write the template filler flow in your own words | 1 |
| TF2 | Prepare template test material | 1 |
| TF3 | Compare Qwen3-8B and Qwen3-14B for template work | 3 |
| TF4 | Template and project models and ports | 1 |
| TF5 | Store templates and projects in SQLite | 3 |
| TF6 | Template library service and CLI | 3 |

Six issues, 12 points. **Stretch:** TF7 (5).

**Order within the sprint:** TF1 and TF2 first (they shape everything else), then TF4 → TF5 → TF6, with TF3 running alongside since it mostly waits on the GPU.

## Suggested order

TF1 → TF2 → TF3 → TF4 → TF5 → TF6 → **TF7 (field detection, review checkpoint)** → TF8 → TF9 → TF10 → TF11 → TF12 → TF13 → **TF14 (CLI end to end, review checkpoint)** → TF15 → TF16 → Phase 2 → Phase 3 → Phase 4.

## Suggested checkpoints

- After TF7: field detection reviewed against every TF2 template before anything is filled.
- After TF14: a CV and an internship report from template to exported DOCX in the terminal.
- After TF16: full walkthrough in the GUI with the network off.
- After TF22: the exported files opened in Word on a Windows machine.
