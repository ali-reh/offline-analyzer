# 01 — Upgrade report: the document builder

What changed, what it does, and why. The "before" is in `00_CURRENT_ARCHITECTURE.md`; the
test numbers are in `02_TEST_REPORT.md`.

## In one paragraph

Templates and template-shaped documents (CVs, cover letters, letters, invoices, meeting
notes, memos, certificates, internship reports, reports and proposals made as
templates) are now made by a new **document builder** (`src/offline_analyzer/builder/`).

A document is **one structured state**: header, sections, typography and page layout,
kept beside its one file. Every edit is a short list of **operations**, read by rules
or written by the model, which code checks and applies to that state. The file is
redrawn **in place** and read back to confirm the change landed. Each edit is logged,
and the state before it is kept for **undo**.

"Make it a one page cv" now **measures** the pages with LibreOffice and tightens the
layout one step at a time; it never deletes content.

Templates are plain and modern, with `{{placeholders}}`, from a built-in library of 11.
Filling copies values from what you gave, checks each against your sources, and leaves
out what's missing instead of making it up.

## The new package: `src/offline_analyzer/builder/`

| File | What it does |
|---|---|
| `state.py` | `DocState`: the single source of truth. Role (template or document), kind, name, language, format, header (title, subtitle, details), sections (text, list, entries, label/value pairs, table, signature; each with id, title, column, style overrides, a repeating group for templates, inline lists), `Typography` (fonts, sizes, line height, spacing, alignment, bold/italic/capitals, bullet style, dividers, accent colour), `Layout` (A4/Letter, orientation, four margins, one or two columns), the page target, fill info and field hints. Also finds a section by id, title or usual names ("work experience" → Experience; Arabic names). |
| `ops.py` | 32 operations, one flat JSON shape so a small model can be held to it. Typography: `set_font`, `set_size` (absolute or relative), `set_emphasis`, `set_spacing`, `set_margins`, `set_page`, `set_columns`, `set_align`, `set_bullets`, `set_dividers`, `set_accent`, `set_inline`. Structure: `add/remove/rename/move_section`, `set_section_column`. Words: `set_text`, `replace_text`, `add_item`, `remove_item`, `add/update/remove_entry`, `set_header`, `set_field`, `set_name`. Done by the builder: `fit_pages`, `condense`, `rewrite_section`, `undo`, `rewrite`. `apply_ops` returns one plain line per change and says why anything it couldn't do failed; values are clamped (sizes 6–72 pt, margins 0.5–5 cm). `parse_ops` accepts the names models use instead ("font_size", "delete_section"…). |
| `rules.py` | Requests read into operations **without the model**: fit ("one page" said ~30 ways, Arabic included), fonts (37 names, "serif", "tnr"), absolute and relative sizes ("a bit", "much"), spacing, margins (cm, mm, inches, "narrow"), page, columns and sidebar, alignment, bullets, dividers, colour, inline lists, sections (add, remove, rename, move), items, replacements, header, filling a placeholder ("my phone is …"), rewording ("make the summary more punchy"), undo/redo, and "what did you change?". It splits a request into clauses where a new action starts, and fixes misspelt keywords ("fnt", "biger", "paeg", "spacng") without "fixing" real words. |
| `render.py` | Draws the state as Word (python-docx), PDF (Word through LibreOffice), Markdown, HTML (with `@page` CSS) and plain text. Plain, modern look: one font, black, clear headings. Every typography and layout setting is drawn, including two columns and right-to-left Arabic. A template shows its placeholders; a document leaves out lines whose field nobody filled. Writes beside the file, then replaces it, so a failed drawing never leaves half a file, and a file open in Word gives a clear message. |
| `measure.py` | Counts pages: `LibreOfficePages` (the real count, one LibreOffice profile kept per run, cached by state) and `EstimatedPages` (from font widths and line heights; used when LibreOffice is missing, and by the fast tests). |
| `fit.py` | Fit-to-pages: measure; then, measuring after each step and stopping as soon as it fits: tighter spacing → short lists on one line → margins 1.8, 1.5, 1.27, 1.0 cm → font 0.5 pt at a time, never under 9 pt → shorter wording (the model, every fact kept). Reports what it did, or that it can't fit without removing content, with the page count reached. |
| `store.py` | The record beside each file (`.builder/<file>.json`): the current state, up to 60 earlier states (undo), undone states (redo), and the change log. Written atomically. |
| `library.py`, `library/*.json` | The 11 built-in templates, and which one a request names (English, Arabic, common misspellings). |
| `skills/*.md` | `TEMPLATE_CREATION`, `TEMPLATE_FILLING`, `DOCUMENT_EDITING`, `LAYOUT_AND_FIT`: see `03_SKILLS_GUIDE.md`. |
| `fill.py` | A template's fields (single values and repeating groups), the JSON schema the model fills, **the check against your sources** (a value must be written there; written fields such as a summary may not add a number, an amount or a name), emails, phones and links found by pattern, groups expanded, invoice amounts and totals worked out, missing fields listed. |
| `model.py` | The model's five jobs (edit operations, choosing or designing a template, extracting values, condensing, rewording a section), each with its skill and a JSON schema, plus repair of broken JSON and one retry. |
| `service.py` | `DocumentBuilder`: `create_template`, `make_document`, `fill`, `edit` (in place), `undo`, `redo`, `changes`, `convert` (another format, still one file), `export` (a copy elsewhere), `restyle`, `reads_as_change` (for the chat's routing), and `verify` (the saved state and the Word file agree with what was meant). |

## The rules every edit follows (Phase 1)

1. **No versions or copies.** `edit`, `undo`, `redo`, `restyle` and `convert` all
   write the same document: one file, one id. Undo history is internal (in the record
   beside the file), never a file you see.
   - This applies to documents the **old maker** made too (styled reports and decks):
     `FileDelivery.revise` and `restyle_artifact` now draw over the same file, keep
     the spec before for "undo", and log the change. "v2", "v3" are gone everywhere.
   - The only copies left are ones you ask for: **Download**, and a Word file from
     your computer put in the house style. Your own file is never changed; the copy
     is named "Name (house style).docx".
2. **Change awareness.** The model is always shown the document **as it is now**
   (`outline(state)`: settings with their current values, then every section with its
   id and numbered content) and the last six changes.
   - After each edit, `verify` reads the record back and checks the Word file's font,
     size and margins against the state.
   - The log answers "what did you change?" and drives "undo".
3. **Unlimited edits.** Each edit is applied to the state, not regenerated, so nothing
   drifts. Tested with a 25-step chain and 110 random 20-step chains (`02`).
4. **Structured operations, not regeneration.**
   - The model writes a few operations, never the document. Only "rewrite the whole
     document" regenerates it, from the same template and facts.
   - Broken JSON is repaired, then asked for once more.
   - An edit that would remove a section, or about a third of the text, that you didn't
     ask to remove is **refused** and said.
   - The old maker's documents get the same guard: a model change that drops blocks
     not asked to go is refused.

## The chat (what changed outside the builder)

- `services/file_delivery.py`:
  - **Routing:** templates, and the template-shaped kinds (`BUILT_KINDS`), go to the
    builder. Decks and data reports (with charts) stay with the maker.
  - **In place for every document:** `revise` changes a built document through the
    builder, and a maker document in place. Maker documents now also support "undo",
    "what did you change?" and a measured one-page fit by font size.
  - **Other formats and filling:** `convert_file` keeps one file for built documents;
    filling an open template makes a new document.
  - **New fields:** `MadeFile.replaces` (the same document in a new format) and the
    `builder` constructor argument.
- `bootstrap.py`: the container builds `DocumentBuilder` with the template model
  (qwen3:14b), LibreOffice page counting, the PDF converter and your house style
  (`house_typography`).
- `services/assistant.py`: `set_editor(...)`. With a built document open, whatever
  its rules read as a change goes to it. Before this, "undo", "tighter spacing",
  "what did you change?", "I also worked at Zain…" and "my phone is…" were answered as
  questions. Real questions ("how long should a CV be?") still are.
- `interfaces/gui/screens/chat.py`, `chat_actions.py`:
  - **One Artifacts entry per document.** A change in place adds an `edit` row (the
    chip under that answer), which the gallery doesn't show. A format change moves
    the entry to the new file (`repath`).
  - **Replies said as they are.** The builder's reply ("Done: Font Calibri → Georgia.
    It is 1 page.") shows on the card, and "nothing to undo" and similar answers are
    said as they are.
  - **Attachments** are sent with "make my cv from this" and "fill it from this".
- `storage/sqlite/chat_project_repository.py`: `repath(old, new)`.
- `screens/artifacts_gallery.py`: doesn't list `edit` rows.

## Templates and filling (Phase 3)

- 11 library templates, all plain (no colour), with `{{snake_case}}` placeholders,
  hints for each field, and repeating groups for jobs, degrees, skills, invoice lines,
  attendees and actions.
  - The one-column CV puts skills and languages on one line. The certificate is
    landscape and centred, with airy spacing.
  - Wishes said with the request are applied by rule: "with a publications section",
    "in Georgia font", "landscape".
- Kinds the library lacks are designed by the model, with the closest library template
  as the example.
- Filling, from your message, attached files or library documents (long sources read
  in parts):
  - The model returns values only.
  - **Code drops any value your sources don't contain.** That's a name, number, date,
    email, phone or company that was never given. Written fields (a summary, a letter
    body) may not add a number, an amount ("$2M", "10 years") or a name.
  - An entry whose title, company and dates were all invented is dropped whole.
  - Anything missing is listed in the reply, kept as a hidden placeholder, and filled
    later when you say it ("my phone is …").

## Decisions made without you

See `05_KNOWN_ISSUES_AND_NEXT_STEPS.md`, "Decided without you". The main ones:

- I worked on `feat/new-ui`, not `ali-work`.
- Filling a template makes a new document, and the template stays.
- "now as a pdf" changes the document's format in place.
- Charted reports and decks stay with the old maker, edited in place.

## How to check it yourself

```
pytest tests/unit/test_builder_*.py tests/e2e/test_builder_in_chat.py      # ~1,100 tests, ~4 min
python scripts/eval_builder.py --suites fit --limit 10 --out data/eval/try  # real model + LibreOffice
```

Then in the app: "create a cv for <your details>", then "make it a one page cv",
"tighter spacing", "undo", "what did you change?".
