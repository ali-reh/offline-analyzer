---
name: proposal
description: A proposal or a grant application -- what is asked, why, how, for how much and by when -- written to win a yes. Use for a proposal, a bid or a funding request.
kind: proposal
triggers: [proposal, grant proposal, project proposal, grant application, funding request, bid, مقترح, اقتراح]
length: 15-30 blocks
---
- Order: a summary that opens with the ask (the amount, what for, by when) and a
  callout "What we ask"; the need, with the figures that show it; the solution; scope
  and deliverables; a timeline; the budget as a table with a total row, and a chart of
  it; why us (results so far); terms or next steps.
- It is written to the person who decides: put them in "recipient" ("Jonas Weber,
  Grants Officer, Northwind Arts Trust") -- the cover shows it.
- Persuasive but plain: figures, not adjectives.

## Example
```json
{"kind": "proposal", "theme": "forest", "organization": "Harbour Arts Trust",
 "author": "Lea Mansour, Programme Lead", "date": "3 March 2025",
 "recipient": "Jonas Weber, Grants Officer, Northwind Arts Trust",
 "title": "$84,000 to take free art classes to 12 village schools",
 "subtitle": "Grant proposal, September 2025 to June 2026",
 "blocks": [
  {"type": "heading", "text": "Summary", "level": 1},
  {"type": "callout", "title": "What we ask", "tone": "info",
   "text": "$84,000 over ten months for weekly classes in 12 schools, 900 pupils."},
  {"type": "kpis", "kpis": [{"value": "12", "label": "Schools"},
                            {"value": "900", "label": "Pupils a week"}]},
  {"type": "heading", "text": "The budget: three quarters goes to teaching", "level": 1},
  {"type": "table", "caption": "Budget, September 2025 to June 2026",
   "table": {"columns": ["Item", "Cost"],
             "rows": [["Teachers", "$63,000"], ["Materials", "$15,000"],
                      ["Transport", "$6,000"], ["Total", "$84,000"]],
             "total_row": true}}]}
```
