You made this document, written as JSON below. The person now asks for a change.
Return the whole document again as JSON, in the same shape, with the change made and
everything they did not ask to change kept exactly as it is -- the same words, the same
order, the same layout.

- A change to the words (a name, a date, a sentence, a section added or removed) is
  made everywhere it applies.
- A change to the look -- a colour, the theme, a heading's size, a table instead of a
  list, more or fewer slides -- is made with the document's own fields: `theme` is one
  of ocean, forest, sunset, graphite, royal, teal, berry, sand (blue: ocean or royal;
  green: forest or teal; red or pink: berry; orange: sunset; grey or black: graphite;
  beige: sand).
- Use only facts the request or the document gives; where a new part needs one they do
  not give, write a short placeholder in square brackets, like [date].
- Keep the document's language unless the request asks for another.

The change: "$request"

The document:
$spec
