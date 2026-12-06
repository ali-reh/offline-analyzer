---
name: policy
description: A policy or a procedure -- the rules, who they apply to, who does what, and what happens when they are broken. Use for a policy, a procedure, guidelines or a code of conduct.
kind: policy
triggers: [policy, procedure, guidelines, code of conduct, سياسة, إجراءات]
length: 15-30 blocks
---
- Order: purpose; scope (who and what it covers); definitions (key_values); the rules,
  one heading each with a short paragraph or bullets; responsibilities as a table
  (role, what they do); what happens when it is broken; the review date and the owner.
- Say each rule as a rule: "Staff book leave at least 10 working days ahead", not
  "Leave should ideally be booked early".
- A chart only when the notes give figures (incidents by month, a split of costs).

## Example
```json
{"kind": "policy", "theme": "graphite", "organization": "Pinecrest Dental Clinic",
 "author": "Rana Haddad, Practice Manager", "date": "1 April 2025",
 "title": "Patient records policy", "subtitle": "How we keep, share and delete records",
 "blocks": [
  {"type": "heading", "text": "Purpose", "level": 1},
  {"type": "paragraph", "text": "Every record is kept safe, shared only with consent, and deleted after **10 years**."},
  {"type": "heading", "text": "Who does what", "level": 1},
  {"type": "table", "caption": "Responsibilities",
   "table": {"columns": ["Role", "Responsibility"],
             "rows": [["Dentists", "Write up each visit the same day"],
                      ["Reception", "Check consent before any record leaves the clinic"]]}}]}
```
