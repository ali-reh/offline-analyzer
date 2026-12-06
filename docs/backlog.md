# Offline Analyzer backlog

Order of work: **fix what exists → services and jobs → desktop UI.** The UI binds to services, so nothing on a screen is built before the service behind it works.

Everything is in Jira, project **OA**, as 4 epics (OA-1, OA-2, OA-3, OA-45) with 46 tasks assigned to Ali Darwish. UI detail is also in [ui-tasks.md](ui-tasks.md).

## Sprint 1 (proposed)

**Goal:** Ali understands the product and the code, and the app runs cleanly from the command line.

| Jira | Task | Points |
|---|---|---|
| OA-46 | Walk the business flow and write it in your own words | 1 |
| OA-47 | Run what exists today and write down what works | 1 |
| OA-48 | Explain the architecture back: layers, ports and adapters | 1 |
| OA-49 | Trace one document through the code and map the gaps | 3 |
| OA-50 | Prepare your local test material | 1 |
| OA-4 | Make the CLI start without optional libraries | 1 |
| OA-5 | Show clear errors instead of tracebacks | 1 |
| OA-6 | Use one model filename everywhere | 1 |

Eight issues, 10 points. Labelled `sprint-1` in Jira.

**Stretch, if he finishes early** (labelled `sprint-1-stretch`): OA-7 Word reading order (3), OA-8 model context (3), OA-9 summarize guard (1).

**Order within the sprint:** OA-46 and OA-47 first (they cost nothing and shape everything else), then OA-48 and OA-50, then the three fixes, with OA-49 running alongside as reading time allows.

## Phase 0 — Understand the code and the flow (5)

Before any code. Each task ends in something written down or shown, not just read.

| Jira | Task | Size |
|---|---|---|
| OA-46 | Walk the business flow and write it in your own words | S |
| OA-47 | Run what exists today and write down what works | S |
| OA-48 | Explain the architecture back: layers, ports and adapters | S |
| OA-49 | Trace one document through the code and map the gaps | M |
| OA-50 | Prepare your local test material (models, OCR languages, 20 test documents) | S |

Materials: the business cases page (https://claude.ai/artifact/NUUN52zQGnBjr9sQQ3o559), the clickable prototype (https://claude.ai/artifact/2Be9GKAqE2iTGgFNhFcuuY), `docs/architecture.md`, [`docs/schema.md`](schema.md), the two ADRs in `docs/adr/`, `core/ports.py`.

> **OA-49 note:** `docs/schema.md` already explains the schema. The task is to trace the
> code and *verify* it — report anything the doc gets wrong — not to read it back.

## Phase 1 — Fixes to the existing code (6)

From the review of commit `8ac00d5`. These keep the current code safe to build on.

| # | Task | Size |
|---|---|---|
| 1 | Make the CLI start without optional libraries | S |
| 2 | Show clear errors instead of tracebacks | S |
| 3 | Use one model filename everywhere | S |
| 4 | Keep Word documents in reading order | M |
| 5 | Give the models enough room for long text | M |
| 6 | Stop summarize failing on long or empty files | S |

## Phase 2 — Services and jobs (23)

The work the app does. Each one is testable from the command line before any screen exists.

| # | Task | Size | Notes |
|---|---|---|---|
| 1 | Test files and fake services | S | Fixtures plus fakes for model, OCR, embeddings, graph |
| 2 | Store documents in SQLite | M | Documents, pages, chunks, summaries |
| 3 | Clean text and split it into chunks | M | Page ranges preserved |
| 4 | OCR engine and image extractor | M | Per-word confidence, needed for the underlines in the UI |
| 5 | OCR fallback for scanned PDF pages | M | |
| 6 | Read PowerPoint files | S | Slides and speaker notes |
| 7 | **Job runner: progress, cancel, resume** | L | One job system feeding both the CLI bar and the UI activity panel |
| 8 | Ingest a folder end to end | L | Including protected PDFs and duplicate skipping |
| 9 | Keyword search with page hits | M | Hit offsets drive "hit 2 of 4" in the UI |
| 10 | Search by meaning | L | Embeddings plus sqlite-vec |
| 11 | Hybrid search and filters | M | Type, category, language, status, date |
| 12 | Summaries and categories for any length | L | Map-reduce; writes `summaries.confidence` and `needs_review`, and fills `document_keywords` |
| 13 | Organize plan, apply and undo | L | Files into folders |
| 13b | **Rewrite a document into a clean structure** (OA-52) | L | The other meaning of reorganising: the document's own writing. Storage exists (`document_rewrites`) |
| 14 | Export to TXT, JSONL, CSV and SQLite | M | With a preview call the UI reuses |
| 15 | Find every name, in every document (OA-24) | L | Runs for everything, as part of import. Writes SQLite `entities`/`entity_aliases`/`mentions` behind the `GraphStore` port |
| 16 | Build each entity's graph (OA-25) | L | History, documents, connections — `entity_states` + `supersedes_id` in SQLite |
| 16b | **Search inside one entity** (OA-51) | M | Narrow questions within one name. Now a join over `mentions` + `chunks_fts`; no Neo4j needed |
| 16c | **Project the entity graph into Neo4j** | M | Optional, derived, rebuildable. No longer blocks 15, 16 or 16b |
| 16d | **Prune orphan entities** | S | Deleting a document cascades its mentions and states away; entities can be left with no evidence |
| 17 | Health checks service | M | Feeds the status bar, Overview and Settings |
| 18 | Saved searches (OA-27) | S | **Shipped.** `saved_searches` table (0009) + save/list/run/delete on `SearchService` |
| 19 | Save OCR corrections (OA-28) | M | **Shipped.** `pages.original_text` (0010) + `correct_page` / `restore_page` / `reindex` |

## Phase 3 — Desktop UI (16)

Built on the blue design in `docs/design/design-brief-and-system/Offline Analyzer UI.dc.html`.

| # | Task | Size | Needs |
|---|---|---|---|
| 1 | Design tokens and stylesheet | M | — |
| 2 | Component library | L | UI 1 |
| 3 | App shell: rail, status bar, activity, palette | L | UI 2, services 7 and 17 |
| 4 | Background work and the four screen states | M | UI 3, service 7 |
| 5 | Demo mode | M | ports |
| 6 | **Search screen (review checkpoint)** | L | services 9–11 |
| 7 | Documents screen | L | services 2, 12, 19 |
| 8 | Import screen | M | services 7, 8 |
| 9 | Overview screen | M | services 12, 17 |
| 10 | Organize screen | L | service 13 |
| 11 | Export screen | M | service 14 |
| 12 | Entities screen | L | services 15, 16 |
| 13 | Settings & health screen | M | service 17 |
| 14 | Arabic and right-to-left pass | M | UI 6–13 |
| 15 | Keyboard, contrast and scaling pass | M | UI 6–13 |
| 16 | Screen tests and screenshots | M | UI 6–13 |

## Open decisions

1. **Blue or Modernist red** as the final design. Recommended: blue.
2. ~~**Saved searches**~~: **decided 2026-09-24 — ships in the first version** (OA-27). The
   storage is one table and the screen already has the button, so deferring saved
   little and left a dead control. ~~**OCR corrections**~~: **decided 2026-09-24 —
   ships too** (OA-28). Same reasoning: without a write path the low-confidence
   underlines are decoration pointing at a mistake nobody can fix.
3. **Relevance scores** (0.94) shown to users, or hidden behind a setting.
4. Windows packaging and releases stay with the team, not the intern.

## Suggested checkpoints

- After services 8: import a real folder from the command line and read the database.
- After services 11: search that folder three ways from the command line.
- After UI 6: review the Search screen against the design before the remaining screens.
- After UI 13: full walkthrough on a Windows machine with the network off.
