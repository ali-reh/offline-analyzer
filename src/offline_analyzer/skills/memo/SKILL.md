---
name: memo
description: An internal memo -- one subject, to named people, with the figures set side by side and the decision or action asked for. Use for a memo or an internal note.
kind: memo
triggers: [memo, memorandum, internal note, مذكرة]
length: 6-12 blocks
table: "the figures the request sets side by side -- before and after, plan against actual, or a list of items each with its figure or date -- one row each"
---
- The header (To, Cc, From, Date, Subject) comes from the top-level fields: "recipient"
  is who it goes to, as the request says it ("Maya Rahal, COO"); people copied in go on
  a second line of it: "cc: Omar Saab, Lina Farah".
- The first paragraph says why it is written and what is asked.
- Sections are headings ("Cost of the delay", "Next steps") -- never callouts with a
  title and no text.
- One table of the figures side by side; one chart at most.
- It ends on the decision or the action asked for, in a callout.

## Example
```json
{"kind": "memo", "theme": "ocean", "organization": "Riverbend Bakery",
 "author": "Sami Khoury, Operations Manager", "date": "12 May 2025",
 "recipient": "Dana Aoun, Owner\ncc: Karim Nasr, Head Baker",
 "title": "Moving the second oven shift to 5 am",
 "subtitle": "Why, what it costs, and what I need from you",
 "blocks": [
  {"type": "paragraph", "text": "Morning orders now outrun the 7 am shift by **140 loaves** a day. I ask to start the second shift at 5 am from 1 June."},
  {"type": "heading", "text": "What changes", "level": 1},
  {"type": "table", "caption": "The shift now and from 1 June",
   "table": {"columns": ["", "Now", "From 1 June"],
             "rows": [["Start", "7 am", "5 am"], ["Loaves by 8 am", "360", "500"]]}},
  {"type": "callout", "title": "Decision needed by 20 May", "tone": "warning",
   "text": "Approve the 5 am start and the night allowance of $4 an hour."}]}
```
