# 05 — Known issues, risks, decisions made without you, next steps

## Decided without you

Each was the most reasonable reading of the brief; each is easy to reverse.

1. **Branch.** The work is on `feat/new-ui`, uncommitted, not on `ali-work`.
   `feat/new-ui` is `ali-work` plus the new chat UI, and the builder lives in that UI.
   Merging is yours.
2. **Filling a template makes a new document; the template stays.** "No copies"
   applies to *changing* a document. A filled CV is a different document from the
   blank CV template, so you can fill the template again for someone else.
3. **"Now as a pdf" changes the document's format in place.** One file, the same id
   and history. A copy in another format comes only from **Download** (or `export`).
4. **Decks and charted reports stay with the old maker** (themed reports with charts,
   KPI cards and covers). Everything else the brief lists goes to the builder:
   templates of any kind, and CV, cover letter, letter, memo, invoice, meeting notes,
   certificate and internship-report documents.
   - The old maker's documents now follow the same rules: changed in place, "undo",
     "what did you change?", a guard against lost blocks, and a measured one-page fit.
   - Their content edits are still a whole-spec rewrite by the model, not operations.
     See the next steps.
5. **A Word file from your computer**, put in the house style, gets a copy named
   "Name (house style).docx". Your own file is never changed.
6. **Missing data in a filled document.** A line whose field nobody gave is left out of
   the page, listed in the reply, and kept as a hidden placeholder, so "my phone is …"
   fills it later. The brief allowed "leave the placeholder or remove the section"; this
   does both, invisibly.
7. **The default look** is plain: black, Calibri 10.5 pt, no colour. The CV templates
   have thin grey lines under capitalised headings; that's still unstyled, with no
   colour.
8. **Rules first, the model second.** Most requests never reach the model. That makes
   them instant and exact, but a phrasing no rule knows depends on qwen3:14b.
9. **Written fields** (a summary, a letter's body) are written by the model from your
   facts. Code rejects any that bring in a number, an amount or a name you didn't give.
   Other values must appear in your sources word for word (case, order and hyphens
   aside).
10. **Invoice amounts and totals** are worked out by code when the prices are given.
    That's arithmetic, not invention.

## Known issues and risks

- **Page counts** come from LibreOffice. Word can lay out a line or two differently,
  so a page measured as exactly full may spill in Word. Without LibreOffice the
  estimate is used, which is right within one page on the tested documents.
- **Fit only shrinks.** "Fill two pages" when it is one page does nothing; it says it
  already fits.
- **After a fit**, later changes that make the document longer are not re-fitted
  automatically. The reply says "It is 2 pages (you asked for 1)…" so you can ask
  again.
- **Arabic.**
  - A template asked for in Arabic, or filled with Arabic details, is right to left,
    with the library's headings and fixed words in Arabic.
  - Templates the model designs in Arabic depend on the model.
  - Two-column right-to-left Word layouts were checked in code, not by eye.
  - Some Arabic phrasings of edits are read by rule ("اجعل الخط أكبر",
    "احذف قسم اللغات", "صفحة واحدة"); the rest go to the model.
- **The model** is qwen3:14b, without reasoning (for speed).
  - Designing a template the library lacks takes 15–30 s.
  - Filling takes 10–20 s.
  - An edit that needs the model takes 2–15 s; rule edits are instant.
  - **Ollama** sometimes answers HTTP 500 to a call held to a JSON schema, cancelling
    it halfway. The builder retries once, then asks once more without the schema.
- **Concurrency.** Two changes to one document at the same moment aren't locked at
  file level. The chat already holds a change typed while one is running (Task 27).
- **Fact checking is word-based.** A value is accepted when its words are in your
  sources. A model that recombines given words wrongly ("Byblos Retail" from "Byblos
  Bank" and "Cedar Retail") can slip through when most of the words match.
- **Old engine.** The TF1–TF33 template filler (`templates/`, `project_service.py`) is
  still in the repo, unused by the chat, as Task 24 left it.

## Next steps

1. **Operations for the old maker's documents too.** Map their blocks onto the
   builder's sections, or move reports to the builder with chart and KPI blocks, so
   content edits there are operations too, not a whole-spec rewrite.
2. **Fill to N pages.** Grow spacing and font up to a ceiling when asked to fill more.
3. **Re-fit after content edits** when a page target was set, with spacing and margins
   only, never the font.
4. **More library templates:** reference letter, job description, purchase order,
   lesson plan, lease. The model designs these now; a library version would be faster
   and consistent.
5. **Field-level provenance.** Keep, for each filled value, the source and the quote
   it came from (as TF9 did for the old engine), and show it on hover.
6. **Word-exact pages.** If documents are mostly opened in Word, render the page count
   check through Word (COM) when it's installed.
7. **Train or prompt-tune** on the evaluation's remaining failures
   (`02_TEST_REPORT.md`).
