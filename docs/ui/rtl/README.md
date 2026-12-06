# Arabic and right-to-left pass (OA-42)

Every screen reviewed with the Arabic demo documents (`offline-analyzer gui --demo`).
The screenshots in this folder are made by `scripts/rtl_screenshots.py`; rerun it after
a change to any screen. `tests/unit/test_gui_rtl.py` holds the screens to the same
rules on every test run.

| Screenshot | What it shows |
|---|---|
| `01-overview.png` | Arabic titles in Needs review and Recent documents |
| `02-documents-text.png` | The Arabic lease, Text tab: right-to-left page, Arabic-Indic clause numbers |
| `03-documents-summary.png` | Arabic summary, key points and keyword tags |
| `04-documents-people.png` | An Arabic entity in the People tab, beside English ones |
| `05-search-arabic.png` | An Arabic query, highlighted in Arabic titles and snippets |
| `06-search-mixed.png` | An English query whose results are partly Arabic |
| `07-import.png` | Arabic file names in the import table and the progress line |
| `08-organize.png` | Paths with Arabic folder and file names |
| `09-export-csv.png` | The CSV preview |
| `10-entities-arabic.png` | An Arabic entity: initials, timeline with Arabic sources |
| `11-entities-mixed.png` | An English entity with Arabic aliases and Arabic source documents |
| `12-settings.png` | Settings (no Arabic content; for completeness) |

## What was wrong, and what changed

1. **Table cells laid Arabic out left to right.** The view is left to right, and a cell
   took its direction from it, so an Arabic file name in a table read differently from
   the same name in a label: ".pdf", brackets and numbers landed on the wrong side.
   Cells whose text starts in Arabic are now right to left (`widgets/table.py`).
2. **Arabic names inside English sentences were reordered with the sentence.**
   "Reading ‹name›.pdf and 1 more", "‹name›.pdf, page 3", "This may be the same as …":
   the extension ended up beside the first Arabic word. Names put into sentences are
   now wrapped in Unicode isolates (`isolate()` in `widgets/text.py`), and a line's own
   direction ignores what is isolated, as the bidi algorithm does.
3. **Paths with Arabic folders swapped them round.** Two Arabic folder names side by
   side became one right-to-left run across the `\`. Paths are now shown with each name
   isolated (`display_path()`), and path labels are cut in the middle, so the drive and
   the Arabic file name both stay in sight.
4. **Arabic was cut at the bottom edge.** Segoe UI's Arabic reaches below the font's
   declared descent (the tails of ر and و, the bowl of ج) and, with hamza and shadda,
   above it; at its natural height a label clipped them by a pixel. Labels holding
   Arabic now add the overflow, measured from the text, as margin.
5. **Search snippets cut through their second line.** Two lines were sized from the
   Latin line spacing, and the hidden third line's dots showed through the bottom. A
   snippet now lays out only two lines and ends in "…" (`Label(max_lines=2)`), for
   English as well, where the third line was silently dropped.
6. **Arabic initials took the article.** "وزارة التجارة" was initialled "وا". The article
   ال is now skipped ("وت"), and two Arabic initials are kept from joining.
7. **Links did not take an Arabic direction.** A `LinkButton` naming an Arabic entity
   or file is now right to left, as the same text in a label is.

## Checked and fine as it was

- Labels: direction from the first strong letter, aligned to the leading edge (Qt
  mirrors it), cut with "…" at the logical end and the whole text in the tooltip.
- The page view and summary: right to left per paragraph, Arabic-Indic numerals in
  order, bullets on the right.
- The search field: Arabic typed into it runs right to left.
- Keyword tags and status pills with Arabic text.
