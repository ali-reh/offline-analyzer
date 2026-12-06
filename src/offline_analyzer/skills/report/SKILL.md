---
name: report
description: A report -- annual, quarterly, progress or findings -- that sets out results with charts and tables and ends on recommendations. Use for a report or a review of results.
kind: report
triggers: [report, annual report, quarterly report, progress report, status report, تقرير]
length: 15-30 blocks
---
- Order: an executive summary first (a paragraph, KPI cards for the 3-4 headline
  figures, a callout with the decision or the main finding), then a section a topic
  with headings, charts and tables where there is data, and recommendations or next
  steps last.
- With numbers in the notes, at least two charts, each with a caption that says what
  it shows.
- It gets a cover page from the top-level fields: say who it is for in "recipient".

## Example
```json
{"kind": "report", "theme": "sand", "organization": "Maple Street Library",
 "author": "Joe Karam, Head Librarian", "date": "10 January 2025",
 "recipient": "Library trustees",
 "title": "Annual Report 2024", "subtitle": "Visits, loans and the reading programme",
 "blocks": [
  {"type": "heading", "text": "Executive summary", "level": 1},
  {"type": "paragraph",
   "text": "Visits rose to **48,200**, up 12%, driven by the children's programme."},
  {"type": "kpis", "kpis": [{"value": "48,200", "label": "Visits", "change": "+12%"},
                            {"value": "61,000", "label": "Loans", "change": "+8%"}]},
  {"type": "callout", "title": "Decision for the trustees", "tone": "info",
   "text": "Extend Saturday opening to 6 pm."},
  {"type": "heading", "text": "Children's books are half of all loans", "level": 1},
  {"type": "chart", "caption": "Loans by section, 2024",
   "chart": {"type": "doughnut", "categories": ["Children", "Fiction", "Other"],
             "series": [{"name": "Loans", "values": [30500, 18300, 12200]}]}}]}
```
