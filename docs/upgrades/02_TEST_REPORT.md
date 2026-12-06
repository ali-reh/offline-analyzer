# 02 — Test report

Two kinds of tests, both run (nothing was skipped for lack of time or hardware):

1. **Deterministic pytest suites.** No model; LibreOffice where pages are measured.
   They're fast, repeatable, and part of the normal test suite.
2. **Model-in-the-loop evaluation.** `scripts/eval_builder.py`, with the real
   qwen3:14b through Ollama and real LibreOffice page counts. 888 cases in 8 suites,
   each checked automatically.

All of it ran on this machine: Ollama 0.40.14, qwen3:14b Q4_K_M on the GPU, and
LibreOffice. Nothing was weakened or deleted to pass. Where a test was wrong, the
change and its reason are listed below.

## 1. Deterministic suites (pytest)

| Suite | File | Tests now | First run | Now |
|---|---|---|---|---|
| Create | `tests/unit/test_builder_create.py` | 187 | 2 failed | all pass |
| Fill | `tests/unit/test_builder_fill.py` | 112 | 0 failed | all pass |
| Edit, styling | `tests/unit/test_builder_edit_styling.py` | 155 | 15 failed | all pass |
| Edit, structure | `tests/unit/test_builder_edit_structure.py` | 143 | 7 failed | all pass |
| Fit to pages | `tests/unit/test_builder_fit.py` | 118 | 1 failed | all pass |
| Change awareness, chains | `tests/unit/test_builder_chains.py` | 123 | 1 failed | all pass |
| In-place replacement | `tests/unit/test_builder_in_place.py` | 121 | 0 failed | all pass |
| Output export | `tests/unit/test_builder_export.py` | 158 | 0 failed | all pass |
| Chat routing | `tests/unit/test_builder_routing.py` | 39 | 0 failed | all pass |
| End to end, in the chat | `tests/e2e/test_builder_in_chat.py` | 4 | 0 failed | all pass |
| **Total** | | **1,160** | | **1,160 pass** |

"Tests now" includes the regression tests added for what the model evaluation found.
Each suite had 100 or more tests on its first run, except fit (56, raised to 118).

### Failures on the first runs, and what was done

| Suite | Failure | Cause | Fix |
|---|---|---|---|
| Create | "cv with a sidebar" got the one-column CV | The picker only knew "sidebar … cv", in that word order | Picker (`library.py`) |
| Styling | "sans serif" → Georgia | "serif" was matched before "sans serif" | Rule: longest kind first |
| Styling | "12pt", "28pt" not read | No word boundary between a number and "pt" | Rule |
| Styling | "unbold the name" not read | The "off" forms of bold and italic didn't count | Rule |
| Styling | Section spacing doubled | Section deltas were doubled outside "all" | `ops.set_spacing` |
| Styling | "center the header" centred the headings | Singular "header" means the top of the page | Rule |
| Styling | "arrow bullets" not read | The typo fixer turned "arrow" into "narrow" | Vocabulary |
| Styling | "font Arial and the margins 1.5 cm" lost the font | Clauses weren't split at "and the margins" | Clause splitter |
| Styling | 5 Word-file tests | **Test bug:** the helper scripted a model reply the code no longer asks for, so the CV was empty | Test helper fixed |
| Structure | "call the skills section Tools" | No rule for "call X section Y" | Rule |
| Structure | "change Beirut to Dubai" set the *font* to Dubai | Dubai is also a font name | Ambiguous font names need a font word |
| Structure | "change the job title to BI Analyst" renamed Experience | "job" matched the Experience section | Rule guard |
| Structure | Rename and Dubai checks on the two-column CV | **Test bug:** the checks assumed the one-column layout | Checks fixed |
| Fit | Condensing test | **Test data:** no bullet was long enough to condense | Test CV given longer bullets |
| Chains | "what changed" answered as a question | The typo fixer turned "changed" into "changes" | Inflected words are never "fixed" |

### The full test suite

Run once at the end, in parts, all green: **3,885 passed, 1 skipped, 0 failed**.

| Part | Result |
|---|---|
| unit-a | 2,303 passed, 1 skipped |
| unit-b | 924 passed |
| gui-a | 237 passed |
| gui-b | 278 passed |
| e2e | 143 passed |

That includes the old tests updated for the new rule (one document, one file):

- `test_document_style.py` (three tests)
- `tests/e2e/test_files_every_kind.py`, `test_restyle_in_chat.py`, `test_settings.py`
- `test_library.py`'s "Write a document" starting card (from Task 27)

They used to expect "v2" files. They now check the same document, changed in place,
and the change still undoable. A few small fixes came after this run (black means no
colour, removing an entry by its place, shorter rewording). They touch only the
builder, whose 1,160 tests were run again afterwards: all pass. ruff and mypy
(strict) are clean on all new and changed code.

## 2. Model-in-the-loop evaluation (qwen3:14b + LibreOffice)

`python scripts/eval_builder.py [--suites …] [--out …] [--only ids]`. Each case runs in
its own folder, through `DocumentBuilder` exactly as the chat calls it.

### The corpus

- **Personas.** 25 seeded personas: 10 professions, Lebanese and Gulf cities, real
  local company names. Each is asked for a CV four ways:
  - formal
  - casual, lower case
  - misspelt ("creat a resumee … experiance … skils")
  - Arabic and English mixed ("اعمل لي سيرة ذاتية … الاسم: …")
- **Other fills.** 17 more: cover letters, invoices (one in Arabic), minutes, memos,
  certificates, letters, an internship report, a proposal, a report.
- **Create.** 100 template requests: library kinds said many ways (Arabic and
  misspellings included), each kind as PDF and Markdown, 24 kinds the library lacks,
  10 requests with wishes.
- **Styling.**
  - The 104 deterministic styling cases, run through the real pipeline.
  - 20 vague ones only the model can read: "the text is too small, I can't read it",
    "les marges sont trop grandes", "خلي الخط أكبر شوي", "no colours, keep it black".
- **Structure.**
  - The deterministic cases, on the CV they were written for.
  - 22 model requests on four CVs: "I also speak German", "remove my first job",
    "add a line to the summary saying I mentor juniors", "my phone number changed to …".
- **Fit.** 104 cases: 30 one-page phrasings and 6 two-page ones, on four people's
  CVs made 3, 6 or 10 jobs long. Measured with LibreOffice.
- **Chains.** 5 chains of 25–30 edits each (146 steps), rule and model edits mixed,
  "what did you change?" and "undo" included. Each step is checked against the
  document just before it.
- **In-place.** All 11 templates × 4 formats × 5 edits:
  - .docx → .pdf → .docx and .md round trips;
  - restyle, fit and rename in place;
  - a CV through ten mixed edits, then made a PDF.
- **Export.** 9 people's CVs and 11 templates, each in 5 formats.

### What each case checks, automatically

- the facts asked for are in the document;
- **no number appears that wasn't given** (invoice sums excepted);
- no placeholder is left in a filled document;
- the change asked for is in the state;
- no words were lost that weren't asked to go;
- the page count (LibreOffice) is the one asked, or the reply says it can't be done
  without removing content;
- the body font stays at 9 pt or more;
- **exactly one file per document**;
- the same id after every change.

### Pass rates

| Suite | Cases | Run 1 (start) | Run 2 (after fixes) | Run 3 (final code) |
|---|---|---|---|---|
| Create | 100 | 90.0% (90) | **100%** (100) | **100%** (100) |
| Fill | 117 | 98.3% (115) | **100%** (117) | **100%** (117) |
| Edit, styling | 121 | 97.5% (118) | 99.2% (120) | **100%** (121) |
| Edit, structure | 100 | 84.0% (84) | 97.0% (97) | **100%** (100) |
| Fit to pages | 104 | **100%** (104) | **100%** (104) | **100%** (104) |
| Chains | 121 → 146 | 90.1% (109/121) | 96.6% (141/146) | **100%** (146) |
| In-place | 100 | **100%** (100) | **100%** (100) | **100%** (100) |
| Export | 100 | **100%** (100) | **100%** (100) | **100%** (100) |
| **All** | 863 → 888 | **95.0%** (820/863) | **99.0%** (879/888) | **100%** (888/888) |

Run 1 is the start, the first run of the new builder. (The **old** builder fails the
headline case outright; see `00`.) Its summary is in `eval/run1-summary.md`, run 2's in
`eval/run2-summary.md`.

**Fairness notes.** Between runs 1 and 2 the evaluation itself was corrected in two
places, and these are not builder improvements:

- **Chains:** run 1's checks were absolute values written for one order of steps (for
  example, "a bit smaller" expected 10.5 pt whatever came before). In rotated orders
  they failed on correct results. Run 2 checks each step against the document just
  before it, on the CV the steps were written for. The chain count changed to 146
  steps.
- **Structure:** 4 run-1 cases ("change Beirut to Dubai" and others) ran on a
  persona whose CV doesn't contain those words. They now run on Lina's CV, as written.

**After run 2**, its 9 remaining failures were fixed and re-run alone (9/9 pass,
`eval/run2-recheck-summary.md`). **Run 3** is the whole evaluation again on the final
code, so the end figure is not just the re-checked cases.
It passed all 888 cases (`eval/run3-summary.md`), in about two hours.

**Caveat.** 100% on this corpus is not 100% on everything people will type. The corpus
is wide (four ways of asking, Arabic, typos, 25 people, 11 kinds), but it was written
by me, and a few fixes came from failures in it. Phrasings no rule knows depend on the
model, and the model varies run to run (run 2 had 9 such misses).

### What the model runs found, and what was done

| Run | Found | Fix |
|---|---|---|
| 1 | Ollama answered HTTP 500 to 3 template designs (generation cancelled halfway) | Retry once, then once more without the schema (`model._answer`) |
| 1 | Designed templates with 1 section after 100 s: the model repeated table rows until it ran out of tokens | `maxItems` and `maxLength` in every schema (`bounded`); designs trimmed to one pattern row; a thin design asked for again. Designs now take 15–30 s. |
| 1 | "2 colum resume", "covr letter" picked the wrong template | Picker typos |
| 1 | "with a volunteering section and a references section", "in Times New Roman", "on letter size paper" not applied | Wishes split per clause; "new" and "letter" no longer eaten as filler |
| 1 | A cover letter's opening and closing dropped as "invented" | "Labs." at a sentence's end, and "Labs'", now count as "Labs" |
| 1 | The cover letter had no place for the position | Template: "Re: Application for the {{position}} position" |
| 1 | "everything looks cramped" made it tighter | "Cramped" asks for more room |
| 1 | **"remove my first job" deleted the whole Experience section** | Section names matched strictly when removing; then a rule for "my first / latest job" |
| 1 | "add a line to the summary saying …" added the item "a line" | Strict section names; "a line", "a sentence" aren't items |
| 1 | "my linkedin is …" filled the field with nothing; "my phone number changed to …" failed | Contact words (linkedin, mobile, mail); a filled value is replaced; empty fills refused |
| 1 | "change my job title at the top to …" | Rule, and the model's other key names accepted |
| 1 | "shorten the summary" made it longer | Only shorter wording kept |
| 1 | "I finished a PMP certification" tried to add a second Certifications section | Items go to the section that's there; an unfilled list's gap is closed |
| 1 | Jobs given the person's home city as their location | Hint and skill rule: a job's location only when the sources say so |
| 2 | "keep it black" set a black accent | Black is the plain look: no accent |
| 2 | "rewrite the summary to sound more confident" refused (the model added facts) | Asked once more, told which facts were added |
| 2 | "make the summary shorter" (5×) reported as "added facts" | The right reason given; a length target and a compression example; asked once more |

## 3. What was not run

- **The llama.cpp backend.** The builder only calls the `LanguageModel` port, so it
  works with either backend, but every model run here used Ollama.
- **The assistant's request set** (`scripts/eval_requests.py`, 462 cases) was not
  re-run. The only change to the assistant is a hook that is unset unless a built
  document is open, and that's covered by `test_builder_routing.py`. Its last result
  is still the reference: 409 of 462, FP 0.2%.
- **Word itself** wasn't used to count pages; LibreOffice was (see `05`).
