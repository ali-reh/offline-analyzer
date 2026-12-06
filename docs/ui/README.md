# Offline Analyzer UI

How the desktop UI is put together: the design tokens, the components every screen is
built from and when to use each, and screenshots of every screen in every state.

- The design brief: [`docs/ui-build-prompt.md`](../ui-build-prompt.md).
- See every component in every state: `offline-analyzer gui --demo components`.
- Screenshots of every screen, ready / loading / empty / error:
  [`screens/`](screens/), made by `python scripts/screen_screenshots.py`.
- Arabic and right-to-left review: [`rtl/`](rtl/README.md).
- Contrast report for every text and background pair: [`a11y/contrast-report.md`](a11y/contrast-report.md).

`tests/unit/test_gui_screens.py` builds every screen in every state and holds it to the
density rules below; `make test` runs it.

## Design tokens

All in `interfaces/gui/theme/tokens.py`. Nothing outside `theme/` writes a colour, a
font or a pixel size (a test enforces it): a look a screen needs goes into a component.

**Colour**

| Token | Use |
|---|---|
| `ground` #EFF1F2 | The window behind cards and panels. |
| `surface` #FFFFFF | Cards, panels, tables, inputs. |
| `hover` / `selection` | A hovered row; a selected row and the current rail item. |
| `text` / `text_secondary` / `text_muted` | Body; explanations under a heading; metadata. All at least 4.5:1 on every background. |
| `text_subtle` | Disabled text and placeholders only — never something a person must read. |
| `accent` #007BC0 | Primary buttons, the focus ring, the selection bar. **Not small text:** it is under 4.5:1 off pure white. |
| `accent_strong` #004E7C | Links and small accent text, on any background. |
| `info_*`, `warning_*`, `danger_*` | Banner and pill pairs: `*_fg` text on its `*_bg`. `danger` itself is for icons, never text. |
| `highlight` / `doubt` | A search match; a word the OCR was unsure of. |
| `toast` | The one dark surface. |

**Type:** Segoe UI Variable. Body 14px (1.6 line height in reading text), small 12.5px —
the floor; nothing is smaller. Titles 18px, the screen title 22px.

**Space and size** (the density rules): screen padding 24px, 24px between sections,
16px inside a card; table rows 40px under a 36px header, 12px cell padding; buttons
32px, 36px for a screen's primary action, 28px in popovers and progress rows; inputs
36px; the rail 248px (56px collapsed); the status bar 28px. Reading text sits in a
column of about 78 characters.

## Components: when to use which

All in `interfaces/gui/widgets/`, imported from `widgets`.

| Component | Use it for | Not for |
|---|---|---|
| `Button` (`Variant.PRIMARY`) | The one main action of a screen or dialog, in its header. | More than one per view. |
| `Button` (`SECONDARY`, `GHOST`) | Other actions; ghost for quiet ones beside content (Edit, Undo). | Navigation inside text. |
| `LinkButton` | Text that goes somewhere: a source page, "Open in Entities". Keyboard-reachable. | Actions that change data. |
| `IconButton` | An action whose icon is unmistakable (close, clear). Needs a label for screen readers. | Anything that needs a word to be understood. |
| `CheckBox` | A pick outside a table, such as a search result picked for export. Draws the same box as a table's checkbox column. | On/off settings — use `ToggleButton` or `SegmentedControl`. |
| `ToggleButton` | An option that is on or off in place, like Match case. | Choosing between more than two. |
| `SegmentedControl` | One of two to four options, all visible: Words / Meaning / Hybrid. | Long or dynamic lists — use a combo box. |
| `FilterChip` | A filter on a list, shown as "Type: PDF, Word", with a menu of options. | Settings that are not filters. |
| `SearchField` | The query box of a screen; Ctrl+F lands here. | General text entry. |
| `Card` | A group of content on the ground: a list, a profile, a form. | Nesting cards in cards. |
| `SectionHeader` | A screen's title, description and actions, or a card's heading. | Body text. |
| `Label` | All text. Picks its direction from its words; `elide` for one line that may not fit, `elide_mode` for paths, `max_lines` for clamped snippets. | — |
| `DataTable` + `Column` | Lists of records with sortable columns, checkboxes or pills. 40px rows. | A handful of key–value facts. |
| `StatusPill` / `Tag` | A document's state; a short label beside content (category, language, OCR %). | Sentences. |
| `EmptyState` | A screen or panel with nothing in it: icon, one line of why, the action that fills it. | Errors. |
| `InlineBanner` | A problem in the page: what failed, why, and the button that fixes it (required). | Success messages — use a toast. |
| `Toast` | "It happened", one short sentence, optionally with Undo. Dismisses itself. | Anything that needs reading or deciding. |
| `ProgressCard` | Work in progress: what is happening, how far, and Cancel. | Instant work. |
| `Timeline` | Dated changes, each with its source link. | Undated lists. |
| `HealthRow` | One health check: state, detail, fix, Check again. | Anything outside Settings & health and Overview. |
| `IconLabel` | A bare, tinted icon beside text. | A clickable icon — use `IconButton`. |

`SelectionBar` (in `interfaces/gui/selection.py`) is the line Documents and Search show while
documents are picked for export: the count, Export selected, Clear selection. The picks
live in one `DocumentSelection` the window shares with Documents, Search and Export.

Helpers: `isolate()` puts a name into a sentence so Arabic keeps its order;
`display_path()` shows a path with Arabic folders in order.

## Screens and states

Every screen has four states, and none is a dead end:

- **Ready** — the content.
- **Loading** — says what is happening, with progress where it is known, and Cancel.
- **Empty** — says why, and offers the action that fills it.
- **Error** — names what failed and what to do, with the button that does it.

| Screen | Ready | Loading | Empty | Error |
|---|---|---|---|---|
| Overview | [ready](screens/overview-ready.png) | [loading](screens/overview-loading.png) | [empty](screens/overview-empty.png) | [error](screens/overview-error.png) |
| Documents | [ready](screens/documents-ready.png) | [loading](screens/documents-loading.png) | [empty](screens/documents-empty.png) | [error](screens/documents-error.png) |
| Search | [ready](screens/search-ready.png) | [loading](screens/search-loading.png) | [empty](screens/search-empty.png) | [error](screens/search-error.png) |
| Import | [ready](screens/import-ready.png) | [loading](screens/import-loading.png) | [empty](screens/import-empty.png) | [error](screens/import-error.png) |
| Organize | [ready](screens/organize-ready.png) | [loading](screens/organize-loading.png) | [empty](screens/organize-empty.png) | [error](screens/organize-error.png) |
| Export | [ready](screens/export-ready.png) | [loading](screens/export-loading.png) | [empty](screens/export-empty.png) | [error](screens/export-error.png) |
| Entities | [ready](screens/entities-ready.png) | [loading](screens/entities-loading.png) | [empty](screens/entities-empty.png) | [error](screens/entities-error.png) |
| Settings & health | [ready](screens/settings-ready.png) | [loading](screens/settings-loading.png) | [empty](screens/settings-empty.png) | [error](screens/settings-error.png) |

The other images in this folder show particular flows: reviewing OCR words and saving
corrections in Documents (`documents-review-*`, `documents-save-*`), and an import from
start to finish (`import-*`).
