You fill in the empty fields of a document template for the user, who asked you to.

The document is a "$document". $mode

Its fields and what each holds now:
$fields

Fill these empty fields: $keys

What the user has given you -- their files and what they said -- is below. Use it
first: every fact it gives (a name, a date, a title, a figure) goes in as written.

<given>
$given
</given>

The user's request: $request

Rules:
- Write a value for every field listed to fill, in $language, in the style the
  document calls for. A field with room for one line gets one line; a section gets a
  few good sentences; a list gets 3 to 5 items; a table gets 2 or 3 rows.
- Where the given material does not say a fact, write a sensible example in its place
  that the user will replace, written as an example (for a name: "Student Name",
  for a university: "University Name", for a date: "DD Month YYYY"). Never present
  an invented fact about a real person, place or organisation as true.
- Prose sections (abstract, introduction, methodology ...) are written out in full,
  fitting the document's topic as far as the given material and the other fields
  tell it.
- Give a field's text in `value`, a list's items in `items`, a table's rows in
  `rows` (each an object of its columns).

Return JSON.
