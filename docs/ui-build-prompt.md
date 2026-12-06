# Prompt: build the Offline Analyzer desktop UI

Give this file to a Claude agent working in this repository:
`claude "Read docs/ui-build-prompt.md and follow it."`

---

## Your task

Build the desktop user interface for **Offline Analyzer**, a Python app that analyzes documents entirely offline and ships as a portable Windows executable. Use **PySide6**.

Read `docs/architecture.md`, `src/offline_analyzer/core/ports.py`, `src/offline_analyzer/bootstrap.py` and `src/offline_analyzer/config/settings.py` before writing code.

The app reads PDF, Word, PowerPoint, text files and images (OCR for scans), summarizes and categorizes them with a local Qwen model, searches them by words and by meaning, reorganizes them into folders, exports results, and tracks people and organizations with their history over time.

**The first attempt at this UI was rejected for being cramped, plain, not app-like and hard to navigate. Fixing those four things is the point of this task.** Do not produce a dense grey form-on-form layout.

## Who uses it

Office staff on Windows laptops with no internet access: legal, finance and administration. They are not technical. They work with English and Arabic documents, often scans of poor quality. Sessions are long: someone imports 400 files, then spends an hour reading and searching. Nothing can be looked up online, so the app itself must explain what is wrong and how to fix it.

## Visual direction: clean, light, enterprise

Roomy and neutral, in the spirit of Microsoft 365 or Notion. Calm surfaces, one accent color, strong typographic hierarchy, generous white space. Confident and current, not decorative.

### Design tokens (define once, use everywhere)

Put these in `theme/tokens.py` and generate the stylesheet from them. No hard-coded colors, sizes or spacing anywhere else.

```
Spacing (4px base):    4, 8, 12, 16, 24, 32, 48, 64
Radius:                4 (controls), 8 (cards), 12 (dialogs)
Window:                minimum 1180 x 740, opens at 1440 x 900

Canvas      #F4F6F8     app background
Surface     #FFFFFF     cards, panels, tables
SurfaceAlt  #FAFBFC     headers, hovered rows
Border      #E4E7EB     hairlines
BorderStrong#C9D0D8     inputs, dividers that must read
Text        #0F1419     primary text
TextMuted   #5B6673     secondary text
TextFaint   #8A94A0     hints, placeholders
Accent      #1A6DD4     primary actions, selection, focus
AccentHover #155CB5
AccentSoft  #E8F0FC     selected rows, active nav
Success     #11724F  on #E3F3EC
Warning     #8A5A00  on #FCF0D8
Danger      #B3261E  on #FCE9E7

Type (Segoe UI Variable on Windows, system fallback elsewhere;
      Arabic fallback: Segoe UI, Noto Naskh Arabic, Geeza Pro)
Display   28 / 600     screen titles
Title     20 / 600     panel titles
Subtitle  16 / 600     section headings
Body      14 / 400     default, line height 1.5
Small     12.5 / 400   captions, metadata
Mono      13           file paths, commands
```

### Density rules (this is what "too cramped" meant)

- Screen padding 24px. Space between sections 24px. Inside a card 16px.
- Table rows 40px tall, header 36px, 12px cell padding. Never below 32px.
- Buttons 32px tall (36px for the primary action on a screen), 12–16px horizontal padding.
- Inputs 32px tall. Labels above fields, 4px gap, never squeezed into the same line.
- Text never below 12.5px. Body text is 14px.
- Reading text (extracted pages, summaries) sits in a column of 70–90 characters, 1.6 line height.
- At most two side-by-side panels per screen. No third-level splitters.

## Navigation

A left rail, 248px wide, collapsible to 56px (icon only), with grouped items so nothing competes:

```
LIBRARY      Overview · Documents · Search
ACTIONS      Import · Organize · Export
KNOWLEDGE    Entities
             ─────
             Settings & health        (pinned to the bottom)
```

- The current item is marked with an AccentSoft background and a 3px accent bar, not just bold text.
- Each screen has a header: title on the left, that screen's primary action on the right, filters on a second line when needed.
- A status bar (28px) sits at the bottom: model state, Neo4j state, "No network used", document count, and background activity on the right.
- Background work opens from the status bar into an **Activity** popover listing running tasks with progress and Cancel.
- Ctrl+K opens a command palette: jump to any screen, search documents, run an action. Ctrl+F focuses search on the current screen.

## Screens

Build all of them. Each needs a real loading state, an empty state (icon, one-line explanation, the action that fixes it), and an error state (inline banner naming what failed and what to do).

1. **Overview** — the landing screen. Cards for: document count by category, anything needing review, the last import, and health warnings (missing model, OCR language, Neo4j off). Quick actions: Import documents, Search, Continue where you left off. Recent documents list.
2. **Import** — choose folders, per-file progress table (status, pages, OCR used, result), cancel, retry failures, a password prompt for protected PDFs, and clear reasons for skipped files (unsupported type, duplicate).
3. **Documents** — filterable table (type, category, status, language, date) beside a detail panel with three tabs: Summary (short summary, key points, keywords, category with confidence), Text (per-page extracted text, OCR badge and confidence, uncertain words underlined, correction possible), People & orgs.
4. **Search** — one query field, a Words / Meaning / Hybrid switch, filters, and results showing the document, page and a highlighted snippet. Opening a result jumps to that page in Documents with the terms still highlighted. Searching must never freeze the window.
5. **Organize** — a proposed folder plan (from → to, category, confidence) with per-row checkboxes and category editing, Copy or Move, Apply, and Undo of the last run. Nothing touches disk before Apply, and the UI must say so.
6. **Export** — scope (all, a category, current search results), format (TXT, JSONL, CSV, SQLite), what to include, destination, and a live preview of the file that will be written.
7. **Entities** — searchable list of people, organizations and places; a profile with aliases and mention count; a **timeline of how the entity changed** (each entry with its dates and a link to the source page); related entities as of a chosen date; and a possible-duplicates prompt with Merge or Keep separate.
8. **Settings & health** — checks for model files, OCR languages, Neo4j, data folder and network, each with a fix hint and a re-check button; plus preferences (summary language, GPU use, OCR languages, data folder).

## Components to build first

`widgets/`: PrimaryButton, SecondaryButton, GhostButton, SearchField, FilterBar, DataTable (QTableView with a model, sortable sticky header, hover and selection states), StatusPill, Badge, Card, SectionHeader, EmptyState, InlineBanner, ProgressCard, Toast (auto-dismiss, optional Undo), SplitView, DetailPanel, Timeline, HealthRow.

Every screen is assembled from these. If a screen needs a one-off style, add it to the component instead.

## Rules that are not negotiable

- **Layering.** Screens get services from `bootstrap.build_container()`. The UI must never import `pymupdf`, `docx`, `pptx`, `llama_cpp`, `neo4j` or `sqlite3`, and must never touch the filesystem directly except through file dialogs.
- **Never block the UI thread.** All work goes through a `Worker` helper (QRunnable plus signals for progress, result, error). Anything longer than a second shows progress and can be cancelled.
- **Offline.** No web requests, no CDN fonts, no remote icons. Bundle everything. Icons: vendor a small set of MIT-licensed SVGs (for example Lucide) into `resources/icons/` and tint them from tokens. No emoji as icons.
- **Arabic.** Arabic text renders right to left with proper fonts in tables, detail panes and search snippets. The app chrome stays left to right for now, but do not hard-code alignment in ways that block a future RTL interface.
- **Keyboard and accessibility.** Full keyboard navigation, a visible focus ring, accessible names on controls, 4.5:1 contrast for text, and no meaning carried by color alone. The layout must survive 125% and 150% Windows scaling.
- **Errors speak plainly.** "Neo4j isn't running. Start Neo4j Desktop, then select Check again." Never a traceback, never "Error 3".
- **PyInstaller-friendly.** Load resources through a path helper that works when frozen (see `config/paths.py`). Keep imports of heavy optional libraries lazy.

## Demo mode

The real services are not implemented yet, so build against `core/ports.py` and add `interfaces/gui/demo_data.py`: in-memory fakes implementing the ports, with about a dozen realistic English and Arabic documents, entities with history, and a folder waiting to be imported.

`offline-analyzer gui --demo` runs entirely on the fakes, so every screen and state can be seen without models, OCR or a database. Without the flag, the same screens use the real container. A screen must not know which one it got.

## How to work

1. Read the architecture and ports first. List the services and data each screen needs, and say what is missing today.
2. Build the design system and the components, then **one screen (Search) end to end**. Run it, take a screenshot, and check it against the density rules above. Show it and stop for feedback before building the rest.
3. Then build the remaining screens, plus demo data, tests and screenshots.

## Deliverables

- `src/offline_analyzer/interfaces/gui/`: `app.py`, `theme/` (tokens, stylesheet), `widgets/`, `screens/`, `workers.py`, `demo_data.py`, `resources/`.
- A `gui` extra in `pyproject.toml` and an `offline-analyzer gui [--demo]` command.
- Smoke tests (pytest-qt) that build every screen and every state without errors, plus tests for the table model and the worker.
- Screenshots of each screen in `docs/ui/`, and `docs/ui/README.md` explaining the design tokens and when to use each component.
- All checks green: `make lint`, `make typecheck`, `make test`.

## Done when

- The app opens on Overview and a new user can tell what to do next without being told.
- Every screen has loading, empty and error states, and none of them is a dead end.
- Importing 400 files keeps the window responsive, with progress and a working Cancel.
- Nothing is cramped: the density rules above hold on every screen at 1180px width and at 150% scaling.
- Arabic documents read correctly everywhere they appear.
- Turning Neo4j off degrades only the Entities screen, with a clear explanation.
- The UI imports no document, model or database library anywhere.

## Avoid

Grey-on-grey panels, 12px text, 24px table rows, four nested splitters, dialogs for routine work, spinners with no explanation, emoji icons, decorative gradients, animations longer than 150ms, and any screen that shows a problem without offering the fix.
