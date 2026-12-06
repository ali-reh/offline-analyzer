---
name: cover-letter
description: A cover letter for a job application -- the role, why this person fits it with two or three results, and the ask for an interview. Use for a cover letter, a motivation letter or an application letter.
kind: letter
triggers: [cover letter, motivation letter, application letter, رسالة تحفيزية, رسالة تغطية]
length: 5-9 blocks
---
- The header comes from the top-level fields: "author" is the applicant, "recipient"
  the hiring manager and company, as the request names them.
- Order: the role and where it was advertised; two or three results that fit it, with
  their figures (a short list); why this company; a closing paragraph that asks for an
  interview.
- One page; confident, not boastful; nothing the notes do not say.

## Example
```json
{"kind": "letter", "theme": "royal", "author": "Joud Kassab",
 "date": "20 August 2025", "recipient": "Hiring Manager, Cobalt Studio",
 "title": "Application for the Junior Designer role", "subtitle": "",
 "blocks": [
  {"type": "paragraph", "text": "I am applying for the Junior Designer role advertised on your website."},
  {"type": "bullets", "items": ["Redesigned a café's menu: orders of the new dishes rose **30%**", "Drew 40 posters for the city book fair"]},
  {"type": "paragraph", "text": "I would welcome an interview at a time that suits you."}]}
```
