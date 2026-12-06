---
name: one_pager
description: A one-page summary or fact sheet -- the headline, the 3-4 figures that matter, and the one thing to do. Use for a one-pager, a fact sheet or a summary sheet.
kind: one_pager
triggers: [one-pager, one pager, fact sheet, factsheet, info sheet, summary sheet, ورقة معلومات, صفحة واحدة, صفحة وحدة]
length: 8-12 blocks
---
- It must fit one page: say more in fewer blocks.
- Order: an opening paragraph with the news; KPI cards for the 3-4 figures that
  matter; at most one chart; two or three short sections (a heading and a paragraph or
  a few bullets each); a callout with the one thing to do, or who to contact.
- Figures go on KPI cards, not in boxes of text; a quote only from someone the notes
  name.

## Example
```json
{"kind": "one_pager", "theme": "teal", "organization": "Pinecrest Dental Clinic",
 "author": "Rana Haddad, Practice Manager", "date": "March 2025",
 "title": "Evening appointments start on 7 April", "subtitle": "For our patients",
 "blocks": [
  {"type": "paragraph", "text": "From **7 April** the clinic opens until 8 pm on Tuesdays and Thursdays."},
  {"type": "kpis", "kpis": [{"value": "8 pm", "label": "Latest appointment"}, {"value": "2", "label": "Evenings a week"}, {"value": "24", "label": "Extra slots a week"}]},
  {"type": "heading", "text": "How to book", "level": 2},
  {"type": "bullets", "items": ["Online, any time", "By phone, 9 am to 5 pm"]},
  {"type": "callout", "title": "Questions?", "tone": "info", "text": "Call reception or ask at your next visit."}]}
```
