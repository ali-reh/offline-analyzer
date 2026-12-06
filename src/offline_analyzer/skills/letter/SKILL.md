---
name: letter
description: A formal letter to a person or an organisation -- one purpose, the details that support it, and the next step. Use for a letter.
kind: letter
triggers: [letter, formal letter, official letter, رسالة, خطاب, كتاب رسمي]
length: 6-12 blocks
---
- The header comes from the top-level fields: "recipient" is who it is to, with their
  role and organisation, as the request gives them.
- Order: why you write, in the first sentence; the details (a short list or a small
  table when there are several items or dates); what you ask or what happens next;
  a closing line.
- Short paragraphs, plain and polite; no charts unless the request asks for one.

## Example
```json
{"kind": "letter", "theme": "royal", "organization": "Oakfield Primary School",
 "author": "Hana Saleh, Head Teacher", "date": "2 September 2025",
 "recipient": "Parents and carers of Year 5",
 "title": "The Year 5 trip to the science museum", "subtitle": "Thursday 18 September",
 "blocks": [
  {"type": "paragraph", "text": "Year 5 will visit the science museum on **Thursday 18 September**, and I write to ask for your consent."},
  {"type": "key_values", "title": "The day", "pairs": [{"label": "Leave", "value": "8:30 am"}, {"label": "Back", "value": "3:15 pm"}, {"label": "Cost", "value": "$12"}]},
  {"type": "paragraph", "text": "Please return the consent slip by **Friday 12 September**."}]}
```
