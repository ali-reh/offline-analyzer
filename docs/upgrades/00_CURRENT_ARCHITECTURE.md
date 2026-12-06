# 00 — The document builder as it was (before this upgrade)

Written 2026-11-05, before any change, from reading the code on `feat/new-ui` and
running it against the real model (qwen3:14b through Ollama).

> **Branch note.** The brief says `ali-work`. `feat/new-ui` is `ali-work` plus two
> commits (the new chat UI) plus the uncommitted chat work of Tasks 15–27. The builder
> this upgrade is about — making documents in the chat, changing them by talking — only
> exists on `feat/new-ui`. Checking out `ali-work` would remove it, so the work was done
> on `feat/new-ui`, uncommitted, as always. Merging into `ali-work` is yours.

## What exists

Two engines live side by side.

### 1. The chat document maker (what the chat uses today)

| Piece | File | What it does |
|---|---|---|
| Spec | `authoring/spec.py` | `DocumentSpec`: title, kind (`report`, `proposal`, `memo`, `letter`, `minutes`, `contract`, `invoice`, `one_pager`, `brochure`, `deck`…), theme, top fields (author, date, recipient), and a flat list of `blocks` (heading, paragraph, bullets, callout, kpis, chart, table, key_values, timeline, signatures…) or `slides`. |
| Maker | `services/document_maker.py` | `make(brief)`: one prompt (`llm/prompts/document_make.md`) + the skill for the kind (`skills/<kind>/SKILL.md`) → the model returns the **whole spec** as JSON under a schema → code repairs it (charts, tables, invented numbers). `revise(spec, request)`: the model gets the spec and returns **the whole spec again** with the change made (`document_revise.md`). |
| Renderer | `authoring/report.py`, `authoring/deck.py`, `authoring/render.py` | Draws the spec as a themed Word file (cover band, numbered headings, KPI cards, native charts) or a deck; PDF through LibreOffice. Page size A4, margins 0.9", body 10.5 pt — **all hard-coded constants**. |
| Delivery | `services/file_delivery.py` | `make` → draws and keeps the spec beside the file (`.specs/<file>.json`, `.style`, `.look.json`). `revise` → the next **version** (`Name v2.docx`, `v3`…). A "look" (font, heading colour, size) is put on after drawing with python-docx (`templates/house_styler.apply_look`). |
| Chat | `interfaces/gui/screens/chat_actions.py` | `_make_document` (asks Styled / Plain / House first), `_change_artifact` (calls `delivery.revise`, then `store.supersede(old)` so Artifacts shows the newest version). |
| Routing | `services/assistant.py` | Rules first, model when unsure. With a document open, a change request → `CHANGE_ARTIFACT`. |

### 2. The template filler engine (TF1–TF33, kept but no longer in the UI)

`templates/` and `services/project_service.py`: Word templates uploaded by the person,
fields detected, values extracted from sources with quotes, filled with python-docx.
Task 24 removed its screens; the engine stays unused by the chat.

## Weaknesses

1. **No layout or typography in the state.** The spec has no fields for margins,
   spacing, line height, page size, orientation, columns, per-section sizes, bullet
   style, dividers. The renderer hard-codes them. "Tighter spacing", "A4", "2 columns",
   "margins 2 cm" cannot be expressed, so they cannot be done.
2. **No page measurement.** Nothing ever counts the pages of what was drawn, so
   "make it one page" has nothing to check against.
3. **Every edit is a full regeneration.** `revise` asks an 8–14B model to return the
   whole document again. The model drifts: it drops sections, renames things, changes
   the kind. Over 10–20 edits content is lost silently.
4. **Versions, not one document.** Every change writes `Name v2`, `v3`… and the chat
   hides the old one in Artifacts. Several files per document, several IDs.
5. **No change log, no undo.** Nothing records what each edit did; "what did you
   change?" and "undo the last change" are unanswerable.
6. **No confirmation that a change landed.** The new file is drawn and shown; nobody
   checks that the font is now 11 pt.
7. **No CV, cover letter, certificate or internship report kinds.** A CV is drawn as a
   *report*: cover page, numbered headings — 3 pages for a one-page CV.
8. **Templates are not first-class in the chat.** There is no "template" with
   `{{placeholders}}` the chat can create, show, and fill; the old engine's templates
   are Word files with their own field model, outside the chat.
9. **The look is bolted on after drawing** (`apply_look` rewrites fonts/colours in the
   Word XML), so it is easy to lose and cannot affect layout.

## The known failure: "make it a one page cv" — reproduced

Script: `scratchpad/repro_one_page.py` (qwen3:14b, the app's own maker and delivery).

```
made Curriculum Vitae.docx 47 s
kind report blocks 22
pages before 3
plan change_artifact make it a one page cv          <- routed correctly
revised -> Curriculum Vitae v2.docx 32 s             <- a second file
pages after 1
blocks before/after 22 3                             <- 19 blocks gone
words before/after 157 81
```

What v2 still had: Contact Details, Professional Experience, Education (three
key/value boxes). **Gone without a word:** the summary, the two jobs' achievements as
written, Skills, Languages, Certifications, Projects.

### Root cause

1. The CV was drawn as a **report** (no CV kind): a cover page and numbered headings
   made 3 pages out of ~150 words.
2. The request went to `revise`, which asks the model to **regenerate the whole spec**.
   The model cannot see pages and has no layout fields, so the only lever it has is
   content: it changed the kind to `one_pager` and deleted most sections.
3. **No measurement**: nothing checked the page count, and nothing checked that the
   content survived.
4. The result was written as **`v2`**, a second file.

So "nothing useful happens" is really "something harmful happens": it either does
nothing visible (when the model keeps the content) or fits by deleting the CV.

The fix needs all four: a CV kind with a clean one-column layout, layout settings in
the state, real page measurement with a shrink ladder (spacing → margins → font size →
condense wording), and edits applied as small operations on the state, in place.
