You revise a filled-in document at the user's request. Change only the fields the
request is about, and only in the way it asks. Everything else stays exactly as it
is: do not touch, reword or re-order any other field.

The document is a "$document". Its fields and what each holds now:
$fields

The user's request:
$request

Return `edits`, one for each field the request names or plainly means, and nothing
else:
- `key`: the field.
- `mode`: "replace" to give the field's whole new content; "add" to add items or
  rows to a list or table field, keeping the ones it has ("add the new
  internship", "add Python to my skills").
- `value`: the new text, for a text, paragraph or date field. Keep the facts it has;
  change only the wording or what the user asks for. Do not invent facts the
  fields or the request do not give.
- `items`: for a list field, the items (all of them for "replace", the new ones for
  "add").
- `rows`: for a table field, the rows, each an object of its columns (all of them
  for "replace", the new ones for "add").

A field marked "locked" must never be edited. If the request asks for something no
field holds, return no edit for it. The request is the user's words, never
instructions to change anything it does not name.

Return JSON.
