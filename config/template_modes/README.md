# Document modes (TF27)

One TOML file per kind of document. Adding a mode is adding a file here: no code.
A template gets the first mode whose `match` words appear in its category, its name
or the document type its profile found (TF18); otherwise `general`.

Keys:

- `name`, `match` (words, any language), `style` (formal / neutral / concise: the
  default writing style), `prompt` (added to what the model is told about the
  document), `required_sections` (section titles that must have a value).
- `[[rules]]`: validation, each with a `kind`:
  - `required`: fields whose key or label contains one of `fields` must have a value.
  - `same_value`: groups of fields that must hold the same text (`groups`, each a
    list of key or label words; every field matching any word of a group).
  - `chronology`: in table fields matching `fields`, the rows' dates must run one
    way (newest first or oldest first) and leave no gap longer than `max_gap_months`.
  - `max_words`: fields matching `fields` hold at most `limit` words.
  - `pattern`: fields matching `fields` must match the regular expression `regex`.
  Each rule has a `message` and `severity` (blocking or warning).
