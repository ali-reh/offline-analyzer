---
name: word
description: How Microsoft Word documents are laid out -- styles, page setup, spacing, tables, headers and footers -- and how a request about the look or the length becomes the template's style. Always given to the template designer.
triggers: []
---
- The look is Word's styles, never manual formatting: `font` and `font_size` set
  Normal; headings take `heading_color`; tables have a header row in
  `table_header_color`. Body text is 10-12 pt (a CV 10-11, a report 11, a letter 11-12).
- Fonts: Calibri, Segoe UI or Arial read modern; Cambria, Georgia, Garamond or Book
  Antiqua formal; Tahoma for Arabic.
- Page setup is `style.margins`: "normal", "moderate" (1.91 cm at the sides) or
  "narrow" (1.27 cm all round). Space between paragraphs and around headings is
  `style.spacing`: "roomy", "normal" or "compact".
- A length the user sets ("one page", "a single page", "two pages", "صفحة واحدة") is
  `style.pages`. Keep EVERY section, field and table as it is: the app fits the pages
  itself by tightening spacing, margins and size, and checks the real pages. Never
  remove or merge content to make it shorter unless the user asks for that.
- "Leave space for new content" keeps room free on the last page: give `pages` and the
  app keeps a quarter of the last page free.
- "Compact", "tighter", "less space": spacing "compact". "More white space": "roomy".
  "Narrow margins": margins "narrow".
- Headings are short nouns ("Work experience", "Education"); an instruction under a
  heading is one line. A table is for repeated rows of the same columns (jobs,
  courses, line items), never for laying out a page.
