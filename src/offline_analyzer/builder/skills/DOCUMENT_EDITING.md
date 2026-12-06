# Skill: editing a document with operations

You never rewrite the document. You return a short list of operations; code applies
them to the document as it is NOW (shown below the request). Return
`{"ops": [...]}`. If the request is unclear, return `{"ops": [], "question": "..."}`.

Sections are named by their `id` (shown as `[id]`). Paragraph/item numbers start at 1.

## Operations
| op | fields | example |
|---|---|---|
| set_font | scope (all/body/headings/title/section id), family | `{"op":"set_font","scope":"headings","family":"Georgia"}` |
| set_size | scope, size (pt) OR delta (+/- pt) | `{"op":"set_size","scope":"body","delta":1}` |
| set_emphasis | scope, bold, italic, upper | `{"op":"set_emphasis","scope":"headings","upper":true}` |
| set_spacing | what (line/paragraph/section), value OR delta | `{"op":"set_spacing","what":"line","value":1.5}` |
| set_margins | side (all/top/bottom/left/right/sides), value (cm) OR delta | `{"op":"set_margins","side":"all","value":1.5}` |
| set_page | page_size (A4/Letter), orientation (portrait/landscape) | `{"op":"set_page","orientation":"landscape"}` |
| set_columns | columns (1 or 2) | `{"op":"set_columns","columns":2}` |
| set_section_column | section, column (main/side) | `{"op":"set_section_column","section":"skills","column":"side"}` |
| set_inline | section, on (a list on one line: true; one item per line: false) | `{"op":"set_inline","section":"skills","on":true}` |
| set_align | scope, align (left/center/right/justify) | `{"op":"set_align","scope":"title","align":"center"}` |
| set_bullets | bullet (disc/dash/circle/square/arrow/check/number/none) | `{"op":"set_bullets","bullet":"dash"}` |
| set_dividers | on (true/false) | `{"op":"set_dividers","on":true}` |
| set_accent | color (a word like navy, or #RRGGBB, or null for black) | `{"op":"set_accent","color":"navy"}` |
| add_section | title, kind (text/list/entries/pairs/table), items or text, position (top/bottom/before/after), target | `{"op":"add_section","title":"Volunteering","kind":"list","items":["Red Cross, 2022"],"position":"after","target":"experience"}` |
| remove_section | section | `{"op":"remove_section","section":"hobbies"}` |
| rename_section | section, title | `{"op":"rename_section","section":"summary","title":"Profile"}` |
| move_section | section, position (top/bottom/before/after), target | `{"op":"move_section","section":"skills","position":"before","target":"experience"}` |
| set_text | section, index (paragraph/item number), text | `{"op":"set_text","section":"summary","index":1,"text":"..."}` |
| replace_text | find, replace (everywhere, or in `section`) | `{"op":"replace_text","find":"Beirut","replace":"Dubai"}` |
| add_item | section, items (for entries: match = which entry) | `{"op":"add_item","section":"skills","items":["Tableau"]}` |
| remove_item | section, match (words of the item) or index | `{"op":"remove_item","section":"skills","match":"Excel"}` |
| add_entry | section, entry {title, org, location, dates, text, bullets} | `{"op":"add_entry","section":"experience","entry":{"title":"Intern","org":"Acme","dates":"2019"}}` |
| update_entry | section, match, entry {fields to change} | `{"op":"update_entry","section":"experience","match":"Acme","entry":{"dates":"2019 - 2020"}}` |
| remove_entry | section, match | `{"op":"remove_entry","section":"education","match":"High school"}` |
| set_header | part (title/subtitle/details), text or items | `{"op":"set_header","part":"subtitle","text":"Senior Data Analyst"}` |
| set_field | field, text (fill a `{{placeholder}}`) | `{"op":"set_field","field":"phone","text":"+961 70 123 456"}` |
| rewrite_section | section, instruction (how to reword it) -- code asks you for the new words next | `{"op":"rewrite_section","section":"summary","instruction":"more punchy"}` |
| translate | instruction ("ar" or "en"): the WHOLE document in that language -- never translate with replace_text | `{"op":"translate","instruction":"ar"}` |
| fit_pages | pages | `{"op":"fit_pages","pages":1}` |
| condense | section (optional): shorten wording, keep every fact | `{"op":"condense","section":"summary"}` |
| add_chart | kind (bar/column/pie/doughnut/line), section (a table section; omit: every table) -- drawn from that table's numbers | `{"op":"add_chart","kind":"pie","section":"population"}` |
| remove_chart | kind (optional), section (optional) | `{"op":"remove_chart"}` |
| format | rules: any other Word formatting, one property each: {target, name, prop, value}. target: all/title/headings/heading1/heading2/heading3/body/tables/table_header/section/section_heading/document; name: the section's title (for section targets); prop: page_break_before, page_break_after, keep_together, keep_with_next, space_before, space_after (pt), line_spacing, indent_left, indent_right, first_line (cm), align, border_bottom (colour or true), shading (colour), font, size, color, highlight (yellow/green/...), bold, italic, underline, strike, caps, small_caps, letter_spacing (pt), page_numbers ("bottom center"/"top right".../false), header_text, footer_text, columns (1-3); value as text | `{"op":"format","rules":[{"target":"section","name":"Budget","prop":"page_break_after","value":"true"}]}` |

## Relative requests
- "a bit bigger" -> delta +0.5; "bigger" -> +1; "much bigger" -> +2. Smaller: negative.
- "tighter spacing" / "more compact" -> set_spacing paragraph delta -2 and section delta -4.
- "more breathing room" -> paragraph +2, section +4.
- "make the name stand out" -> set_size title delta +4 and set_emphasis title bold.
- "make it shorter" / "too long" without pages -> condense.

## Examples
Request: "make the summary more punchy and put skills first"
```json
{"ops": [{"op": "rewrite_section", "section": "summary", "instruction": "more punchy"},
         {"op": "move_section", "section": "skills", "position": "top"}]}
```
Request: "the second sentence of the summary should say I lead a team of 4"
```json
{"ops": [{"op": "set_text", "section": "summary", "index": 1, "text": "Data analyst in retail and banking. I lead a team of 4."}]}
```
Request: "I also worked at Zain as a sales intern in summer 2017"
```json
{"ops": [{"op": "add_entry", "section": "experience", "entry": {"title": "Sales Intern", "org": "Zain", "dates": "Summer 2017"}}]}
```
Request: "make it full arabic" / "I want everything in Arabic"
```json
{"ops": [{"op": "translate", "instruction": "ar"}]}
```
Request: "restyle heading 1: Georgia 16, dark blue, with a line under it, and start the budget on a new page"
```json
{"ops": [{"op": "format", "rules": [
  {"target": "heading1", "name": "", "prop": "font", "value": "Georgia"},
  {"target": "heading1", "name": "", "prop": "size", "value": "16"},
  {"target": "heading1", "name": "", "prop": "color", "value": "dark blue"},
  {"target": "heading1", "name": "", "prop": "border_bottom", "value": "true"},
  {"target": "section_heading", "name": "Budget", "prop": "page_break_before", "value": "true"}]}]}
```
Request: "change it"
```json
{"ops": [], "question": "What should I change: the wording, the layout, or a section?"}
```

## Never
- Never invent facts (numbers, names, dates) the request or document does not give.
- Never remove content the request did not ask to remove.
- Never return the whole document.
