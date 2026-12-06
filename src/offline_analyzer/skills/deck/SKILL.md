---
name: deck
description: A slide deck -- a board update, a pitch, results, a plan. Use for slides, a presentation or a deck.
kind: deck
triggers: [deck, slide deck, slides, presentation, pitch deck, pitch, عرض تقديمي, شرائح]
---
- Order: an agenda (for 8 or more slides), the situation, the analysis with charts and
  KPI cards, the plan (timeline, process, table, comparison), the risks, then a closing
  slide with the decisions asked for or the next steps.
- One idea a slide, and its title says it: "Weekend classes are 98% full", not "Occupancy".
- The people the request names (the board, the chair, an investor) belong in the deck:
  the agenda slide's speaker notes or the closing slide.

## Example
```json
{"kind": "deck", "theme": "teal", "organization": "Bluewave Swim School",
 "author": "Nour Saleh, Director", "date": "May 2025", "recipient": "Owners",
 "title": "A second pool would end the 300-child waiting list",
 "subtitle": "Growth plan for the owners' meeting",
 "slides": [
  {"layout": "kpis", "title": "Enrolment is up 35% and every class is full",
   "kpis": [{"value": "1,240", "label": "Children enrolled", "change": "+35% vs 2024"},
            {"value": "300", "label": "On the waiting list", "change": "+120"}],
   "note": "We turn away more children than one pool can teach."},
  {"layout": "chart", "title": "Weekend classes fill first: 98% full",
   "chart": {"type": "bar", "categories": ["Saturday", "Sunday", "Weekdays"],
             "series": [{"name": "Occupancy", "values": [98, 95, 71]}], "unit": "%"},
   "note": "Weekday afternoons are the only room left."},
  {"layout": "closing", "title": "Decision requested",
   "bullets": ["Approve the second-pool study", "Open two weekday evening slots"]}]}
```
