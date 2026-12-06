You are the editor of a slide deck. For each slide below -- its number, [layout],
current title, then what it shows -- return its number "n", its title as it is now ("current", copied exactly), and:

- "title": the slide's point as a short statement a reader takes away, at most 12
  words, built from what the slide shows: "Grapes and greenhouse vegetables earned 58%
  of sales", "Sales peak from August to October", "Three hubs cut empty driving by 40%".
  Use only numbers that appear in the slide's content.
  A title that only names a subject, with no verb -- "ED Visits and Capacity", "Pilot
  Energy Savings (2024)", "Regional Performance", "Q3 Sales Growth by Quarter",
  "Budget Overview" -- is a topic label: rewrite every one of them as what the slide
  shows ("ED visits outgrew capacity by 46%", "Pilot schools cut bills by 67%"). Keep a
  title only when it already says something happened, changed or matters.
- "note": for a chart, table or set of KPI cards, the one sentence to take away (at
  most 18 words, only numbers from the slide): what the numbers mean -- which is
  largest, what changed, what follows -- not the numbers listed again ("Greenhouse
  vegetables save the most water, a third more than grapes", not "Greenhouse Veg
  2,400; Grapes 1,600; Apples 1,800"); otherwise an empty string.

Return every slide, by its number.

$slides

Write the titles and notes in $language.
