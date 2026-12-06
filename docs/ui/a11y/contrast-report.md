# Contrast report

Every text and background pair the app draws, measured from the rendered
pixels of the demo (`python scripts/a11y_report.py`). WCAG 2 AA: 4.5:1 for
text, 3:1 for large text. Disabled controls are exempt and not listed.

979 texts measured in 19 states; 49 distinct pairs; 0 below the bar.

| Text | Background | Ratio | Needs | Seen | Example |
|---|---|---|---|---|---|
| text_on_accent | accent | 4.57 | 4.5 | 29 times: a toast, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, edit-entity pop-up, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences, summary-language pop-up | Import documents |
| #737373 | text_on_accent | 4.74 | 4.5 | 13 times: import: finished, with a protected file, organize | — |
| #5D636B | info_bg | 5.31 | 4.5 | 1 times: search: results, one selected | 1.00 |
| #656C73 | text_on_accent | 5.32 | 4.5 | 2 times: search: results, one selected | 0.48 |
| #5B626A | header | 5.45 | 4.5 | 4 times: entities, entities: possible-duplicate banner, overview, search: results, one selected | What is in the library, what needs attention, and what next. |
| text_muted | info_bg | 5.49 | 4.5 | 1 times: search: results, one selected | PDF · page 9 of 23 · modified 12 Jun 2026 |
| text_muted | header | 5.53 | 4.5 | 76 times: a toast, documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, edit-entity pop-up, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences, summary-language pop-up | LIBRARY |
| #61686F | text_on_accent | 5.65 | 4.5 | 1 times: overview | 1 warning |
| #5D636B | text_on_accent | 6.07 | 4.5 | 2 times: search: results, one selected | 1.00 |
| #5C636B | text_on_accent | 6.08 | 4.5 | 1 times: search: results, one selected | PDF · page 28 of 61 · modified 4 Sep 2026 |
| #5B626A | text_on_accent | 6.18 | 4.5 | 4 times: a toast, entities, overview, settings: preferences | D:\Shared\Legal\2026 intake |
| text_muted | text_on_accent | 6.27 | 4.5 | 43 times: a toast, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, organize, overview, search, search: results, one selected, settings, settings: preferences | 1 document |
| #085481 | header | 7.14 | 4.5 | 17 times: a toast, documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences | No tasks running |
| #0B5682 | text_on_accent | 7.87 | 4.5 | 1 times: overview | Review all |
| text_on_accent | danger_fg | 7.87 | 4.5 | 17 times: a toast, documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences | 1 |
| #095481 | text_on_accent | 8.09 | 4.5 | 1 times: overview | Import |
| #40474D | header | 8.32 | 4.5 | 17 times: a toast, documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences | Neo4j connected |
| #014F7D | text_on_accent | 8.69 | 4.5 | 1 times: overview | Settings & health |
| accent_strong | text_on_accent | 8.82 | 4.5 | 17 times: entities, entities: possible-duplicate banner, overview | How to fix |
| #3C4248 | header | 8.98 | 4.5 | 17 times: a toast, documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences | Summary model ready |
| #3C4147 | header | 9.09 | 4.5 | 1 times: documents: text with doubtful words | Page 41 of 96 |
| #3B4147 | header | 9.12 | 4.5 | 17 times: a toast, documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences | No network used |
| text_secondary | info_bg | 9.19 | 4.5 | 1 times: export | A table for Excel. Arabic stays intact (UTF-8 with BOM). |
| #42484E | text_on_accent | 9.26 | 4.5 | 1 times: settings | 1 warning |
| text_secondary | header | 9.26 | 4.5 | 22 times: a toast, documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences, summary-language pop-up | 16 documents · 7 categories |
| #A8CCE9 | toast | 10.05 | 4.5 | 1 times: a toast | Undo |
| text_secondary | text_on_accent | 10.49 | 4.5 | 29 times: a toast, documents, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, overview, search, settings, settings: preferences | Run `ollama pull qwen2.5vl:7b`, then select Check again. |
| #2E3032 | info_bg | 11.60 | 4.5 | 2 times: entities, entities: possible-duplicate banner | 7 |
| info_fg | info_bg | 13.48 | 4.5 | 4 times: a toast, entities, entities: possible-duplicate banner, settings: preferences | This may be the same as Al Mutawa Trading Co. W.L.L. |
| #1E1E1E | text_on_accent | 16.67 | 4.5 | 1 times: organize | 84% |
| #0F1011 | info_bg | 16.68 | 4.5 | 4 times: documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words | 96 |
| #101010 | header | 16.79 | 4.5 | 1 times: summary-language pop-up | Arabic |
| toast | text_on_accent | 16.91 | 4.5 | 4 times: entities: possible-duplicate banner, import: finished, with a protected file | Select a protected file to enter its password. |
| text_on_accent | toast | 16.91 | 4.5 | 5 times: a toast, entities: possible-duplicate banner, import: finished, with a protected file, settings: preferences | Imported 6 of 8 files. 2 could not be read; see Import for w |
| #121212 | hover | 17.31 | 4.5 | 2 times: documents: a hovered row | 1 |
| #11100F | warning_bg | 17.52 | 4.5 | 1 times: organize | 58% |
| #191919 | text_on_accent | 17.58 | 4.5 | 5 times: documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words | 6 |
| text | info_bg | 18.39 | 4.5 | 17 times: documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, export, search: results, one selected | CSV |
| text | header | 18.53 | 3 | 17 times: a toast, documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences | Overview |
| text | header | 18.53 | 4.5 | 9 times: edit-entity pop-up, export, summary-language pop-up | Export |
| #131313 | text_on_accent | 18.58 | 4.5 | 60 times: documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, entities, entities: possible-duplicate banner, import: finished, with a protected file, overview | 1 |
| #111111 | text_on_accent | 18.88 | 4.5 | 2 times: documents, import: finished, with a protected file | 96 |
| text | warning_bg | 19.36 | 4.5 | 3 times: organize | C:\Users\user\AppData\Local\Temp\offline-analyzer-demo-z_pyn |
| text | hover | 19.41 | 4.5 | 5 times: documents: a hovered row | Insurance Renewal Schedule 2026.pdf |
| #0C0C0C | text_on_accent | 19.56 | 4.5 | 1 times: organize | 88% |
| #0B0B0B | text_on_accent | 19.68 | 4.5 | 8 times: documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, organize, search, search: results, one selected | Type: any |
| #080808 | text_on_accent | 20.03 | 4.5 | 1 times: import: finished, with a protected file | Arabic · 61% |
| #050505 | text_on_accent | 20.38 | 4.5 | 14 times: documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, search, search: results, one selected | Date: any time |
| text | text_on_accent | 21.00 | 4.5 | 476 times: a toast, documents, documents: a hovered row, documents: people, documents: summary, documents: text with doubtful words, edit-entity pop-up, entities, entities: possible-duplicate banner, export, import, import: finished, with a protected file, organize, overview, search, search: results, one selected, settings, settings: preferences, summary-language pop-up | Needs review |
