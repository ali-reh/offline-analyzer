# 06 — Arabic real-document evaluation (2026-11-06)

**Question.** We take a real Arabic proposal, template, form, letter or article, and give the app a simple prompt for the same idea. How does what the app makes compare with the real document?

**Answer.**
- **Routing:** with the rules alone, all 16 prompts are now made in the chat (16/16), up from 4/16.
- **Quality:** the independent judges' mean overall score rose from **2.19 to 2.75 / 5**. 7 cases improved, 9 stayed the same and none got worse.
- **Gap to real documents:** the outputs are still clearly behind them. The biggest remaining gap is depth: real forms have fill-in guidance and many more fields, and real articles have facts and figures.

Everything is in `doc-lab/arabic-real/`:
- **Inputs:** the prompts in `cases.json` and the real documents in `refs/`.
- **Before the fixes:** our outputs in `ours/` and the judges' scores in `judge/`.
- **After the fixes:** our outputs in `ours-v2/` and the scores in `judge-v2/`.
- **Comparison:** the side-by-side table in `compare.md`.

## How it was run

1. **Real documents (16 cases, 15 references).**
   - **Proposals and forms:**
     - an Iraqi Ministry of Planning NGO proposal form (mop.gov.iq);
     - a Bahrain BIPA research proposal template;
     - a CEOSS call for proposals for Upper Egypt (ceoss-eg.org);
     - a community initiative form;
     - a World Bank Egypt project application form;
     - a UNDP small-grant annex.
   - **Minutes:** a Saudi Ministry of Commerce board-minutes template and an Expro meeting agenda template.
   - **CV:** a CV template from Al al-Bayt University.
   - **Letter:** a formal-letter page from almaal.org.
   - **Articles:** five Arabic Wikipedia articles (solar energy, climate change, AI, food security, e-learning).
   - Downloaded files were kept in their own folders and read with `python -I`.
2. **Simple prompts.** Each prompt is what a person would type for the same idea, e.g. «قالب مقترح بحثي لطالب ماجستير» and «اكتب مقالا عن الطاقة الشمسية». One proposal is asked in English: "arabic small grant proposal for strengthening wheat cooperatives".
3. **The chat's own path.** `scripts/eval_arabic_real.py` reads each prompt with the assistant's rules (no chat model) and makes the document with the builder, using qwen3:14b through Ollama. It saves the file, its text, page pictures and metrics:
   - route;
   - seconds, words and sections;
   - Arabic share;
   - foreign-script letters;
   - right-to-left;
   - gaps;
   - coverage: the share of the reference's 30 most telling words found in ours.
4. **Judging.** Three independent judge agents compared each output with its real document, using a fixed rubric of 1–5 scores:
   - structure, completeness, Arabic, relevance, layout, and usability or accuracy;
   - plus an overall score, and lists of what is missing and what is wrong.

   The after-fix judges used the same rubric and were not shown the earlier scores.

## Results

| Case | Kind | Route (rules) | Words | Sections | Arabic share | Coverage | Judge overall |
|---|---|---|---|---|---|---|---|
| p2-iraq-ngo-proposal | proposal form | ask → design_template | 60 → 118 (ref 523) | 8 → 13 | 1.0 → 1.0 | 0.03 → 0.10 | 2 → **3** |
| p3-bahrain-research-proposal | research proposal template | design_template → design_template | 60 → 77 (ref 358) | 8 → 11 | 1.0 → 1.0 | 0.17 → 0.30 | 1 → **3** |
| p4-ceoss-tor | call for proposals | ask → write_document | 290 → 361 (ref 1909) | 10 → 9 | 1.0 → 1.0 | 0.40 → 0.50 | 3 → **3** |
| p5-community-initiative | initiative form | ask → design_template | 35 → 84 (ref 77) | 8 → 11 | 0.07 → 1.0 | 0.00 → 0.07 | 1 → **2** |
| p7-worldbank-egypt-application | project application form | ask → design_template | 60 → 135 (ref 1400) | 8 → 14 | 1.0 → 1.0 | 0.07 → 0.20 | 2 → **2** |
| p8-undp-small-grant | small grant proposal | ask → make_document | 335 → 495 (ref 516) | 10 → 11 | 1.0 → 1.0 | 0.43 → 0.53 | 2 → **4** |
| m1-saudi-board-minutes | board minutes template | ask → design_template | 45 → 113 (ref 628) | 6 → 8 | 1.0 → 1.0 | 0.13 → 0.33 | 2 → **2** |
| m2-expro-meeting-agenda | minutes with agenda | design_template → design_template | 45 → 89 (ref 39) | 6 → 8 | 1.0 → 1.0 | 0.17 → 0.23 | 3 → **4** |
| c1-aabu-cv-template | CV template | ask → design_template | 36 → 36 (ref 129) | 6 → 6 | 1.0 → 1.0 | 0.03 → 0.03 | 3 → **3** |
| t2-almaal-letter | formal letter template | ask → design_template | 23 → 48 (ref 1308) | 3 → 8 | 0.81 → 1.0 | 0.00 → 0.13 | 2 → **2** |
| a1-solar-energy | article | ask → write_document | 318 → 653 (ref 992) | 7 → 6 | 1.0 → 1.0 | 0.37 → 0.63 | 2 → **3** |
| a2-climate-change | article | make_document → make_document | 343 → 755 (ref 913) | 8 → 7 | 1.0 → 1.0 | 0.33 → 0.63 | 2 → **3** |
| a3-artificial-intelligence | article | ask → write_document | 248 → 479 (ref 956) | 7 → 6 | 1.0 → 1.0 | 0.33 → 0.47 | 2 → **2** |
| a4-food-security | article | make_document → make_document | 280 → 558 (ref 942) | 7 → 6 | 1.0 → 1.0 | 0.33 → 0.53 | 2 → **2** |
| a5-e-learning | article | ask → write_document | 383 → 598 (ref 991) | 8 → 6 | 0.97 → 1.0 | 0.47 → 0.67 | 3 → **3** |
| p8b (asked in English) | small grant proposal | ask → make_document | 258 → 400 (ref 516) | 10 → 11 | 1.0 → 1.0 | 0.37 → 0.40 | 3 → **3** |

Judges' mean per dimension, before → after (n = 16 unless noted):

| Dimension | Before | After |
|---|---|---|
| structure | 2.75 | **3.38** |
| completeness | 1.81 | **2.38** |
| Arabic | 2.81 | **2.94** |
| relevance | 3.06 | **3.75** |
| layout | 3.06 | 3.00 |
| usability (11 non-article cases) | 2.00 | **2.73** |
| accuracy (5 articles) | 3.40 | 3.40 |
| **overall** | **2.19** | **2.75** |

Every output was right to left. Apart from the two below, no output contained letters from another script. Each case took 4–95 s to make; the articles were the slowest at 57–95 s.

## What the first run showed, and what was fixed

| Finding (first run) | Cause | Fix |
|---|---|---|
| 12 of 16 Arabic prompts were answered in words, not made («قالب استمارة مقترح…», «اكتب مقالا عن…», «مقترح منحة صغيرة لتعزيز…»). English "write an article about …" was answered in words too. | A line with no verb naming a template only counted when it was ≤ 6 words and named a built-in kind. "article", «مقال» and «دعوة» were not document words. The Arabic glued «لـ» ("for") was not read as "for". | A template, form or «استمارة» named first, without a question, is made at any length. Articles, essays, calls and studies are documents. «مقترح منحة صغيرة لتعزيز…» reads as "a proposal for …". Statements about a template or the model («نموذج الذكاء الاصطناعي بطيء») and "on the same template as …" are excluded. |
| p2, p3 and p7 got the **same** file, and so did m1 and m2. A master's research proposal got a business proposal's "budget" and "team". | Any request containing "proposal" or «مقترح» took the library's one generic template. | A request that says more than its kind ("for a master's student", "for a joint stock company", "with the agenda") gets a template designed for it. A plain "proposal template" still uses the library. |
| Templates designed by the model had empty sections. | The response schema listed `repeat` after the items, while the instructions write it first. Qwen skipped the items and ran on inside the name ("objectives_list_items_list_items…"). | `repeat` comes before the items in the schema and is capped at 40 characters. A runaway name makes the design be asked again. A text section written as items is drawn as paragraphs. |
| The initiative form came out in English. | The design step was never told the language. | Arabic requests design Arabic templates: every title, label, column, fixed formula and hint is in Arabic. Field names stay short English; Arabic field names made Qwen loop. |
| Every chat reply was in English, and template files were named "Project proposal template.docx". | Replies were written in English only. | Arabic documents get Arabic replies and names: «هذا قالب مقترح بحثي…», «قالب مقترح بحثي.docx». |
| Articles were 250–380 words, about a third of a real one, with "[author]" and "[sources]" lines. Every figure was replaced by "[…]". | Same length target as a memo. The "don't invent numbers" guard hit articles too. | Articles aim for 800–1,000 words, and a draft under 600 words is asked for again. General-knowledge figures are kept in articles; proposals still turn invented amounts into blanks. Empty bylines and blank source lists are removed. |
| The grant proposal (p8) was written as the donor's announcement. Event fields («التفاصيل اللوجستية») leaked into proposals. | The drafting instructions had one example, a workshop, and no per-kind structure. | Per-kind structures: a grant proposal is written by the applicant; a call for proposals by the funder; an article; and so on. The example is marked "shape only". |

**Found by the second judging, fixed after it (these four were not re-judged):**
- Cyrillic letters in a designed Arabic label («السекريتارية»): the foreign-script clean-up now runs on designed templates too.
- Thai letters in an article («والโภري»): the filter (and the evaluation's own check) now also covers Thai, Greek, Indic, Armenian, Georgian and Ethiopic scripts.
- Broken headings left behind when an English word was removed: «الأهداف وال الأولويات» and «من يمكنه التقديم (ال )».
- Latin commas in Arabic lines are now Arabic commas, and signature lines now sit on the right.

## What is still weak (from the judges, after the fixes)

- **Templates are thinner than real forms.** For example:
  - the NGO form: 118 words vs 523;
  - the World Bank form: 135 vs 1,400.

  There is no per-section fill-in guidance or word limits, and some features of the request are ignored:
  - p2: the receiving government agency;
  - p7: job creation and technical-support needs;
  - p5: target group, budget, approval.

  Field names are English (`{{organization_name}}`) inside Arabic text.
- **Letters.** The template has blank `{{greeting}}` and `{{closing}}` fields instead of the standard formulas («السيد/ … المحترم»، «تحية طيبة وبعد»، «وتفضلوا بقبول فائق الاحترام»). Its headings («التحية»، «المحتوى») would print inside the letter.
- **Board minutes.** They have no quorum statement, company legal particulars, conflict-of-interest disclosure or member signatures.
- **The CV** is a translated Western résumé. It has no «البيانات الشخصية» (personal data), awards or courses.
- **Articles** are generic: few figures or named examples, and some slips:
  - "forests are sources" of carbon;
  - AI history that stops in the 1990s, with no machine learning or generative AI;
  - no FAO pillars for food security.

  Only one article reached 700+ words.
- **Arabic grammar slips** remain («المستفيدين» as a subject, «السعر الوحدة», «2 شهر»).
- **Layout:** right to left and clean, but plain. The judges noted:
  - the title font differs from the headings;
  - the text is ragged, not justified;
  - there are no page numbers.

## What would move it further

1. **A library of real Arabic templates for the common kinds** (NGO / grant application, research proposal, board minutes, formal letter, Arabic CV, call for proposals). Build each from real forms like these 15 references, with Arabic labels, fixed formulas and guidance lines. The model then adapts a good template instead of inventing one, which is the step qwen3:14b is weakest at.
2. **Write articles section by section:** first an outline, then each section written on its own with a word target. This gets the length and depth that one 8k-token answer does not.
3. **Arabic field labels shown in place of the English keys** in Arabic templates, keeping the English keys underneath for filling.
4. **A stronger Arabic model** if hardware allows: qwen3:32b, or an Arabic-tuned model. Alternatively, fine-tune on Arabic templates. With the rules and skills above, qwen3:14b moved from 2.2 to 2.75; the remaining gap is mostly knowledge and depth.

## Checks

- **New tests:** `tests/unit/test_builder_arabic_real.py`, 45 tests:
  - routing of all 16 prompts and their English equivalents, and what must not route;
  - tailored designs;
  - Arabic replies and names;
  - article length, facts and blanks;
  - the schema order;
  - script and heading clean-up.
- **Existing suites:**
  - the full suite: 4,005 passed, 1 skipped (17 min);
  - after the last clean-up fixes, the builder, render and Arabic tests again: 1,366 passed;
  - the labelled request set is unchanged: 409/462 right, false positives 0.2%, false actions 0.0%, gate passes.
