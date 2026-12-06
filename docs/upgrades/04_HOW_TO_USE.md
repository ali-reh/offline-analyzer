# 04 — How to use it: what to type in the chat

Everything happens in the chat. A document you make shows on the right with
**Download**, and is kept in **Artifacts**. Every change you ask for is made **to that
same document**: no "v2", no copies. You can change it as often as you like, and
"undo" goes back.

Before a new document is made, the chat asks **"Styled or plain?"**. Plain is black
text with no colour. Styled adds one quiet accent colour and lines under the headings.
Your house style adds your own fonts, colour and margins.

## Make a template

| You type | What happens |
|---|---|
| `create a cv template` | The library's CV: name, headline, contact line, Summary, Experience, Education, Skills, Languages, Certifications. Every value is a `{{placeholder}}`. |
| `two column resume template` | The two-column CV: contact, skills and languages in a side column. |
| `cover letter template` · `invoice template` · `meeting notes template` · `memo template` · `certificate template` · `report template` · `project proposal template` · `internship report template` · `formal letter template` | The matching library template. |
| `a cv template with a publications section in Georgia font` | The CV template with a Publications section added and the font set to Georgia. |
| `a template for a rental agreement` (a kind the library lacks) | The model designs one, with placeholders and no sample data. |
| `قالب سيرة ذاتية` · `قالب فاتورة` · `محضر اجتماع` | Arabic works for the kinds, too. |

## Make a document from your details

| You type | What happens |
|---|---|
| `create a cv for Lina Haddad, data analyst in Beirut. Email … phone … Experience: Data Analyst at Cedar Retail 2021 - Present: built … Education: … Skills: …` | Lina's CV, one page, every fact from your message. Anything you didn't give (say, a LinkedIn link) is **left out, not made up**, and the reply lists it. |
| `write a cover letter for Omar Saad applying for Backend Developer at Nexa Labs …` | A cover letter. The opening, body and closing are written only from the facts you gave. |
| `make an invoice from Cedar Web to Byblos Bakery, INV-104: website design 1 x $1200, hosting 12 x $15` | An invoice, with the amounts and the total worked out ($180, $1,380). |
| (with a file attached) `make my cv from this` | Your details are read from the attached file. |

## Fill a template

With a template open on the right:

| You type | What happens |
|---|---|
| `fill it with my details: Omar Saad, omar@mail.com, …` | A **new** document made from the template. The template stays as it was, so you can fill it again for someone else. |
| `use it for Sara Nassar, nurse at Medco since 2019 …` | The same, for Sara. |

## Change the look

| You type | What happens |
|---|---|
| `make the font Times New Roman` · `use Arial` · `headings in Georgia` · `a serif font` | Font, everywhere or for the headings only. |
| `font size 11` · `make the font a bit bigger` · `much smaller` · `make the headings bigger` · `make my name bigger` | Absolute or relative sizes: "a bit" is ½ pt, "much" is 2 pt. |
| `make the name stand out` | Name 4 pt bigger, bold. |
| `line spacing 1.5` · `single spacing` · `tighter spacing` · `more breathing room` · `more space between sections` · `more compact` | Line height and spacing. "More compact" also narrows the margins a little. |
| `margins 2 cm` · `margins 1 inch` · `narrow margins` · `smaller margins` · `left margin 3 cm` | Margins. |
| `A4` · `letter size` · `landscape` · `portrait` | Page size and orientation. |
| `two columns` · `single column` · `put skills in the sidebar` | One or two columns. |
| `center the name` · `justify the text` · `align the summary to the right` | Alignment. |
| `use dashes for bullets` · `numbered list` · `square bullets` · `no bullets` · `put skills on one line` | Bullets and lists. |
| `add lines between sections` · `remove the dividers` | Lines under headings. |
| `make the headings navy` · `add some color` · `black and white please` | One accent colour, or none. |
| `make the headings italic` · `headings in capital letters` · `unbold the name` | Bold, italic, capitals. |
| `خلي الخط أكبر` · `اجعل الخط Arial` | Some Arabic works too. |

## Change the content

| You type | What happens |
|---|---|
| `move skills above experience` · `move education to the top` | Reorder sections. |
| `remove the certifications section` · `احذف قسم اللغات` | Remove a section. |
| `rename summary to Profile` · `call the skills section Tools` | Rename a section. |
| `add a section called Volunteering` · `add a hobbies section after languages` | Add a section. |
| `add Tableau and Looker to skills` · `remove Excel from skills` | Add or remove items. |
| `I also worked as a sales intern at Zain in summer 2017` | A new entry in Experience (read by the model). |
| `I also speak German` · `I finished a PMP certification in 2024` | Added to the right section. |
| `change Beirut to Dubai` · `replace Cedar Retail with Cedar Group` | Words replaced everywhere. |
| `make the summary more punchy` · `rewrite the summary to sound more confident` · `shorten the summary` | That section reworded. Every fact stays; new "facts" are refused. |
| `my phone is +961 70 123 456` | A field left empty is filled. |
| `set the headline to Senior Data Analyst` · `change my name to …` | The header. |

## Fit pages

| You type | What happens |
|---|---|
| `make it a one page cv` · `fit it on a single page` · `too long, shorten to 1 page` · `one page please` · `اجعلها صفحة واحدة` | The pages are **measured** (LibreOffice). Then, one step at a time, each step measured: tighter spacing → short lists on one line → narrower margins → a smaller font, never under 9 pt → shorter wording, every fact kept. Nothing is ever deleted. If it still doesn't fit, it says so and asks what to cut. |
| `fit on 2 pages` · `no more than two pages` | The same, for two pages. |

## Ask about it, go back

| You type | What happens |
|---|---|
| `what did you change?` · `show me the changes` | The change log, newest last. |
| `undo` · `undo the last 2 changes` · `redo` | Back and forth through the changes; still one file. |
| `now as a pdf` · `make it markdown` | The same document in another format: still one file, the same document. |
| **Download** (top of the right panel) | A copy to keep elsewhere. The document itself is not changed. |

## Try it from the command line (no window)

```
python scripts/eval_builder.py --suites fit --limit 5 --out data/eval/try
```

This runs five of the fit cases with the real model and LibreOffice, and leaves the
documents in `data/eval/try/work/`.
