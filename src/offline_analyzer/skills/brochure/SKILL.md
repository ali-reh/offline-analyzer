---
name: brochure
description: A brochure, flyer or leaflet for the public -- what it is, why it matters to them, how to take part, and how to get in touch. Use for a brochure, a flyer, a leaflet or a pamphlet.
kind: brochure
triggers: [brochure, flyer, leaflet, pamphlet, كتيب, بروشور, منشور]
length: 8-12 blocks
---
- Written for the reader: "you", short sentences, no jargon.
- Order: a headline paragraph; what it is and what they get (columns or bullets); the
  figures as KPI cards; how it works (a process or a timeline); a table when the
  request asks for one (places and dates, prices); a callout with how to join or
  contact.
- A quote only from someone the notes name, in their words.

## Example
```json
{"kind": "brochure", "theme": "sunset", "organization": "Lakeside Rowing Club",
 "author": "Mira Azar, Chair", "date": "Spring 2025",
 "title": "Learn to row in six Saturdays", "subtitle": "Beginners' course, April to May",
 "blocks": [
  {"type": "paragraph", "text": "No experience needed: by the sixth Saturday you will row a full lap of the lake."},
  {"type": "columns", "columns": [{"heading": "You get", "bullets": ["A coach for every four rowers", "All the kit"]}, {"heading": "You bring", "bullets": ["Sports clothes", "A water bottle"]}]},
  {"type": "kpis", "kpis": [{"value": "6", "label": "Saturdays"}, {"value": "$90", "label": "The whole course"}]},
  {"type": "callout", "title": "Join", "tone": "success", "text": "Sign up at the boathouse any Saturday morning."}]}
```
