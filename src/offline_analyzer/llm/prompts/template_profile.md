You are reading a document template before anyone fills it in. Say what it is and
what each of its fields expects, so a later conversation can ask for the right things.

The template, as an outline ("##" is a heading, "|" a table cell, [header] and
[footer] start those parts). Its fields are written as markers such as {{key}}:

<template>
$outline
</template>

Its fields, as found (key, kind, where it sits):
$fields

Answer with:
- `document_type`: what kind of document this is, in a few words ("CV",
  "service contract", "internship report").
- `summary`: one sentence on what the document is for.
- `sections`: the template's sections in order: `title` as the template writes it,
  `purpose` in a few words, and `keys`, the fields in that section.
- `fields`: one entry for every field above, with
  - `key`, as given;
  - `label`: a short readable name a person would understand ("Job title", not
    "job_title"), in the template's language;
  - `required`: false only when the template marks it optional or it plainly may be
    left empty (a second phone number, a middle name);
  - `hint`: what goes in it, in a few words, without inventing any value;
  - `one_line`: true when the space only fits one line (a table cell, a header);
  - `max_words`: the most words that fit, or 0 when there is no clear limit;
  - `max_items`: for a list or repeated row, how many the template shows room for,
    or 0 when there is no clear limit.

Use only what the template shows. Do not invent fields that are not in the list.
