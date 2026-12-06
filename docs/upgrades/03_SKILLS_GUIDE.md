# 03 — The builder's skills: what each one does and when it is loaded

The builder's skills are four short Markdown files in
`src/offline_analyzer/builder/skills/`. Each is the instruction a small local model
(qwen3:14b) gets for **one kind of job**. Only the one that fits the job is put in the
prompt, never all four, because a small model follows a short, concrete prompt better
than a long one.

The model is only asked for what code cannot do. Most edits ("make it one page", "font
Georgia", "move skills above experience", "undo") are read by **rules**
(`builder/rules.py`) and never reach the model. A skill is used only for the request
the rules could not read.

| Skill file | Loaded when | The model returns | Code then |
|---|---|---|---|
| `TEMPLATE_CREATION.md` | A template is asked for that the library does not have ("a template for a rental agreement") | One JSON template: header, sections, `{{placeholders}}`, hints | Checks the shape, gives each section an id, keeps it plain (no colour), saves it |
| `TEMPLATE_FILLING.md` | A document is made from facts ("a CV for Lina …"), or a template is filled ("fill it with my details", "from my old CV") | One JSON object with a value (or `null`) for each field of the template; lists for repeating groups | **Checks every value against what you gave** and drops what isn't there; fills emails, phones and links the model missed; expands groups into one entry, item or row each; works out invoice amounts; leaves out anything not given |
| `DOCUMENT_EDITING.md` | An edit no rule read ("I also speak German", "the headings are too loud") | `{"ops": [...]}`: a short list of operations, or a question when the request is unclear | Validates each operation, drops broken ones and says so, applies them to the current state, refuses an edit that would lose content you didn't ask to remove |
| `LAYOUT_AND_FIT.md` | Fitting pages, at the last step only, when tighter spacing, one-line lists, narrower margins and a smaller font (down to 9 pt) are still not enough | The same pieces of text, shorter | Keeps a shorter piece only if every number and name is still in it |

A fifth, very narrow call has no skill file of its own: **rewording a section**
("make the summary more punchy"). The model gets just that section's sentences and
returns them rewritten, in the same order. A rewording that adds a number or a name you
didn't give is not used.

## How a skill is put in the prompt

`builder/model.py`:

- `skill(name)` reads the file once and caches it.
- The four calls build their prompts like this:
  - `edit_ops` → `DOCUMENT_EDITING` + the document **as it is now** (`outline(state)`:
    settings, then each section with its id and numbered content) + the last six
    entries of the change log + the request.
  - `design` → `TEMPLATE_CREATION` + one library template as an example of the shape
    (the closest kind: a letter for agreements, a proposal for plans, else a report) +
    the request.
  - `extract` → `TEMPLATE_FILLING` + the template's fields (each with its hint) + your
    sources (your message, attached files, library documents), in parts of 12,000
    characters at most.
  - `condense` → `LAYOUT_AND_FIT` + the longest pieces of text, numbered.

Every call uses a **JSON schema**, so Ollama constrains the reply.

When a reply still isn't readable JSON, `loads()` repairs it: it removes a code fence,
words around the JSON, trailing commas, smart quotes and a `<think>` block, and closes
an object cut off at the end. If even that fails, the model is asked once more, with
what was wrong.

## The template library (examples the model learns from)

`src/offline_analyzer/builder/library/*.json` holds 11 templates:

- CV (one column) and CV (two columns)
- cover letter and formal letter
- invoice
- meeting notes
- report
- project proposal
- certificate
- memo
- internship report

They do two jobs:

1. **Starting point.** When you ask for one of these kinds, the template comes from the
   library, not from the model. The layout is right every time and it costs no model
   time.
2. **Example.** When the model has to design a kind the library doesn't have, it gets
   the closest library template as an example of the shape.

To change a library template, edit `scripts/build_template_library.py` and run:

```
python scripts/build_template_library.py src/offline_analyzer/builder/library
```

## Writing or changing a skill

- Keep it under about 60 lines: rules as short numbered lines, then 1–3 examples of
  exactly the JSON wanted.
- Show the bare value: "Nadia Karam", not "Nadia Karam, Managing Director". This was the
  most common error measured in TF3.
- Say what to do when the answer is unknown: `null`, or a `question`.
- Run the deterministic suites (`pytest tests/unit/test_builder_*.py`), then the model
  evaluation for the suite the skill serves:

```
python scripts/eval_builder.py --suites fill --out data/eval/builder-new
```
