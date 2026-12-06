# UI implementation tasks (from the Offline Analyzer UI design)

Source design: `docs/design/design-brief-and-system/Offline Analyzer UI.dc.html` (blue variant, matches the Bosch UI kit reference) and its built-in spec sheet.
Variant on file: `Offline Analyzer UI (Modernist red).dc.html` — same layout in the red Modernist system.

**Not in Jira yet.** Each task below is written so it can be pasted into a Jira issue: summary, description, acceptance criteria, size, dependencies.

Target: `src/offline_analyzer/interfaces/gui/` (PySide6), following `docs/ui-build-prompt.md` and the layering rules in `docs/architecture.md`.

---

## Decisions needed before the intern starts

| # | Decision | Options | Recommendation |
|---|---|---|---|
| D1 | Which visual system is final | Blue (Bosch-like, matches the brief) / Modernist red | **Blue.** The red system's zero-radius, 2px-rule, Archivo styling is a marketing look, not a long-session document tool. |
| D2 | What happens to the Modernist design system files | Delete / keep as reference | Keep them out of the app. The blue canvas overrides those tokens inline, so shipping both invites drift. |
| D3 | Fonts | Segoe UI Variable (Windows built-in) / bundle an open font | Segoe UI Variable on Windows, Source Sans 3 bundled as fallback. Bosch Sans is licensed and can't ship. |
| D4 | Show relevance scores (0.94) to users | Show / hide behind a setting | Hide by default. Business users read them as percentages. |
| D5 | Features in the design with no backend yet | Build now / defer | See "Gaps" below; decide per item. |

## Gaps between the design and the current code

The design shows behaviour no service provides yet. Each needs a backend task before or alongside its UI task:

- ~~**Saved searches** ("Save this search") — no storage for them.~~ Closed by OA-27:
  `SearchService.save_search / saved_searches / run_saved / delete_saved`. A saved
  search stores the query, mode and filters, so running it later searches the
  library as it stands then rather than replaying a stale result list.
- **Hit navigation inside a page** ("Hit 1 of 4 on this page", Previous/Next hit) — search returns chunks, not per-page hit offsets.
- ~~**OCR word correction** — no write path back to stored page text.~~ Closed by
  OA-28: `IngestService.correct_page / restore_page`. The reader's text is kept in
  `pages.original_text`, and the document is re-chunked and re-indexed so search
  finds the corrected word. T7's control is no longer blocked.
- **Duplicate entity merge** — `GraphStore` has no merge operation. Now a SQLite operation (re-point `mentions`, `entity_states`, `entity_relations`, fold `entity_aliases`), and it has to be designed against `UNIQUE (entity_type, canonical_name)`.
- **Command palette (Ctrl+K)** — needs a single action registry.
- **Export of "current search results"** — export works on documents, not result sets.

---

## Foundation

### T1 — Design tokens and stylesheet
**Size:** M · **Depends on:** — · **Labels:** ui, foundation

Turn the design's spec sheet into code: `theme/tokens.py` plus a generated Qt stylesheet.

- Colors: ground `#EFF1F2`, surface `#FFFFFF`, accent `#007BC0` (hover `#00629A`), neutral ramp `#FFFFFF`→`#1A1D21`, danger `#F93232` on `#FDEDED` with `#A31414` for text, warning `#FDF5E4`/`#7A5100`, borders `#E4E5E8` and `#D0D4D8`, row hover `#F5F6F7`, selection `#E8F1FA`.
- Type: Display 22/600, Title 18/600, Subtitle 15/600, Body 14/400 (1.6), Strong body 14/600, Small 12.5/400, tabular numerals for scores and counts.
- Radius 4px controls, 6px popovers, 3px tags. Focus ring 2px accent, 2px offset.
- Metrics: title bar 36, rail 248 (collapsed 56), rail item 40, screen padding 24, card padding 16, section gap 24, column header 36, primary button 36, secondary 32, input 36, status bar 28, reading column 78ch.

**Acceptance:** no hex, font name or raw pixel value appears outside `theme/`. A `--demo tokens` window shows every token. Checked at 100%, 125% and 150% Windows scaling.

### T2 — Component library
**Size:** L · **Depends on:** T1 · **Labels:** ui, foundation

Build the widgets every screen uses: buttons (primary, secondary, ghost, icon), SearchField (Ctrl+F focus), FilterChip with dropdown, SegmentedControl, StatusPill, Tag, Card, SectionHeader, EmptyState, InlineBanner (info/warning/error with a fix action), DataTable (sticky 36px header, 1px row rules, hover, accent selection with a 3px bar), Toast with Undo, Timeline, HealthRow, ProgressCard.

StatusPill colors are fixed by the design: Analyzed and Analyzing accent-100/900, Queued and Skipped neutral-200/800, Needs review and Needs password warning, Failed danger.

**Acceptance:** a gallery window shows every component in default, hover, pressed, focused and disabled states. No screen defines its own one-off styling.

### T3 — App shell
**Size:** L · **Depends on:** T2 · **Labels:** ui, foundation

Title bar (36px, "Offline Analyzer — Demo workspace"), left rail grouped LIBRARY (Overview, Documents, Search) / ACTIONS (Import, Organize, Export) / KNOWLEDGE (Entities) with Settings & health pinned at the bottom carrying a warning count, collapse to icons, status bar (model, Neo4j, "No network used", document and category counts, running-task button), Activity popover listing background tasks with progress and Cancel, command palette (Ctrl+K).

**Acceptance:** every screen opens from the rail; collapsed rail keeps tooltips and keyboard access; the status bar reflects real state; Ctrl+K and Escape behave as in the design.

### T4 — Background work and screen states
**Size:** M · **Depends on:** T3 · **Labels:** ui, foundation

A `Worker` helper (QRunnable plus progress/result/error signals) and a base screen class with four states: ready, loading, empty, error. Loading shows what is happening, not a bare spinner. Error shows the cause and the fix.

**Acceptance:** a 10-second fake task keeps the window responsive and appears in the Activity popover; it can be cancelled; each state is reachable in tests.

### T5 — Demo data provider
**Size:** M · **Depends on:** `core/ports.py` · **Labels:** ui, foundation

In-memory fakes implementing the ports, carrying the design's sample content: the eight documents (English and Arabic, one scan at 84% OCR, one needing review), import rows including the password-protected PDF, the organize plan, the entity records with timelines and a duplicate, and the health checks including the missing Arabic OCR pack.

**Acceptance:** `offline-analyzer gui --demo` shows every screen with this data, with no models, no OCR and no database. Screens cannot tell demo from real services.

---

## Screens

### T6 — Search screen
**Size:** L · **Depends on:** T4, T5 · **Labels:** ui, screen

Query field, Words / Meaning / Hybrid switch with the one-line explanation, filter row (type, category, language, status, date, Clear filters), result count and sort, result list (title, path, page of total, modified date, match-type tag, score, OCR badge, snippet with highlighted match), and a preview pane with the page text, Previous/Next hit, "Hit n of m on this page", Open in Documents, Save this search, Export results.

**Acceptance:** typing never blocks the window; Arabic results render right to left with correct numerals; opening a result lands on the right page with the match still highlighted; empty and error states match the design.

### T7 — Documents screen
**Size:** L · **Depends on:** T4, T5 · **Labels:** ui, screen

Filterable table (type, status, date, category) beside a detail panel with Summary / Text / People tabs: summary, key points, keywords, category with confidence, page text with OCR confidence and wavy underlines on uncertain words, and the people and organizations found with mention counts.

**Acceptance:** selection is keyboard-navigable; the reading column holds 78ch; correcting an uncertain word is possible (or the control is disabled with a reason if the backend gap D5 is deferred).

### T8 — Import screen
**Size:** M · **Depends on:** T4, T5 · **Labels:** ui, screen

Folder choice, options, overall progress, and a per-file table (name, pages, OCR language and confidence, status pill, result). Password prompt for protected PDFs, retry, skip, cancel, and clear reasons for skipped files.

**Acceptance:** one failure never stops the run; cancel stops after the current file; the table updates live without flicker; Arabic file names display correctly.

### T9 — Overview screen
**Size:** M · **Depends on:** T4, T5 · **Labels:** ui, screen

Landing screen: counts by category, items needing review, last import, health warnings with a link to the fix, recent documents, and quick actions.

**Acceptance:** a new user can tell what to do next without help; every card leads somewhere; the empty state (nothing imported yet) points at Import.

### T10 — Organize screen
**Size:** L · **Depends on:** T4, T5 · **Labels:** ui, screen

Plan table (from path → destination folder, category, confidence) with per-row include checkboxes and category editing, Copy or Move, Apply, and Undo of the last run.

**Acceptance:** nothing touches disk before Apply, and the screen says so; Undo restores every file; low-confidence rows stand out.

### T11 — Export screen
**Size:** M · **Depends on:** T4, T5 · **Labels:** ui, screen

Scope (all, category, current search results), format (TXT, JSONL, CSV, SQLite), include options, destination, and a live preview of the exact file content, including Arabic.

**Acceptance:** the preview matches what is written; CSV opens in Excel with Arabic intact; scope "current search results" is disabled with a reason if that backend gap is deferred.

### T12 — Entities screen
**Size:** L · **Depends on:** T4, T5 · **Labels:** ui, screen

Entity list with kind filter, profile (initials, aliases, first seen, mention and document counts), the change timeline with a source document and page per entry, related entities, and the possible-duplicate prompt with Merge / Keep separate.

**Acceptance:** each timeline entry opens its source page; the screen works with Neo4j off, because entities live in SQLite (ADR 0002) — a missing Neo4j affects only traversal-heavy views, and the status bar says so rather than the screen erroring.

### T13 — Settings & health screen
**Size:** M · **Depends on:** T4, T5 · **Labels:** ui, screen

Health rows (summary model, meaning-search model, OCR languages, Neo4j, data folder, network) each with state, detail and a fix instruction, plus Check again; preferences for summary language, GPU use, OCR languages and data folder.

**Acceptance:** the missing Arabic OCR pack appears as a warning with the exact copy-the-file instruction; the warning count matches the rail badge.

---

## Cross-cutting

### T14 — Arabic and right-to-left pass
**Size:** M · **Depends on:** T6–T13 · **Labels:** ui, i18n

Arabic text, file names, numerals and mixed English/Arabic lines render correctly in tables, snippets, reading panes, timelines and file paths.

**Acceptance:** every screen reviewed with the Arabic demo documents; no clipped, mirrored or left-aligned Arabic; screenshots attached.

### T15 — Accessibility and scaling pass
**Size:** M · **Depends on:** T6–T13 · **Labels:** ui, a11y

Keyboard path through every screen, visible focus ring, accessible names, no meaning carried by color alone, text contrast at least 4.5:1 (check `#007BC0` for small text and links; use `--color-accent-700` where it fails), and layouts intact at 125% and 150% scaling and at 1180px width.

**Acceptance:** a keyboard-only run of import → search → open → organize → export; a contrast report for every text/background pair.

### T16 — Screen tests and screenshots
**Size:** M · **Depends on:** T6–T13 · **Labels:** ui, test

pytest-qt smoke tests building every screen in all four states, tests for the table model and the worker, and a screenshot of each screen in `docs/ui/`.

**Acceptance:** `make lint`, `make typecheck` and `make test` pass; screenshots match the design layout.

---

## Suggested order

T1 → T2 → T3 → T4 → T5 → **T6 (Search, review checkpoint)** → T9 → T7 → T8 → T10 → T11 → T13 → T12 → T14 → T15 → T16.

Roughly 6–8 weeks of intern time. Search first because it exercises the table, the detail pane, filters, Arabic and the worker in one screen, so problems surface early.
