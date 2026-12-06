---
name: minutes
description: The minutes of a meeting -- who attended, what was discussed and decided, and the actions with an owner and a date each. Use for minutes, meeting notes or a record of a meeting.
kind: minutes
triggers: [minutes, meeting minutes, meeting notes, record of the meeting, محضر, محضر اجتماع]
length: 10-20 blocks
table: "the actions agreed: the action, who owns it and when it is due"
---
- Order: the meeting's details and attendees (key_values: date, place, chair, present,
  apologies, minutes by); one heading per agenda item, with what was said in a short
  paragraph and what was decided; the decisions together in a callout; the action
  table (action, owner, due); the next meeting.
- Record, do not argue: "The board approved the budget of $2.1M", in the past tense.
- Names and dates exactly as the notes give them.

## Example
```json
{"kind": "minutes", "theme": "graphite", "organization": "Lakeside Rowing Club",
 "author": "Bassam Tohme, Secretary", "date": "14 October 2025",
 "title": "Committee meeting, 14 October 2025", "subtitle": "Minutes",
 "blocks": [
  {"type": "key_values", "title": "Meeting", "pairs": [{"label": "Chair", "value": "Mira Azar"}, {"label": "Present", "value": "Mira Azar, Bassam Tohme, Joud Kassab"}, {"label": "Apologies", "value": "Fadi Rizkallah"}]},
  {"type": "heading", "text": "1. The new boat", "level": 1},
  {"type": "paragraph", "text": "The committee agreed to buy the second-hand eight for **$18,500**."},
  {"type": "table", "caption": "Actions",
   "table": {"columns": ["Action", "Owner", "Due"],
             "rows": [["Sign the purchase", "Mira Azar", "31 October"], ["Book the trailer", "Joud Kassab", "7 November"]]}}]}
```
