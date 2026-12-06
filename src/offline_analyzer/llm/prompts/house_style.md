Someone describes how they want every document they make to look. Turn their words
into the style settings below, as JSON.

What they said: "$request"

The style as it is now:
$current

Change only what they mention; give everything else exactly as it is now.
- font, heading_font: one of $fonts ("" for heading_font means the same as font).
- font_size: the text size in points, 8 to 16 ("bigger text" is one or two more).
- heading_color, text_color, table_header_color: #RRGGBB. Use dark, readable colours
  for headings and text; a light one behind a table's headings ("navy" -> #1F3864,
  "dark red" -> #7F0000, "light grey" -> #EDEDED).
- page_size: "A4" or "Letter". margins: "normal", "narrow" or "wide".
- header_text, footer_text: words to put at the top or bottom of every page, exactly
  as they gave them ("" for none).
- page_numbers: true or false. logo_position: "left" or "right" (where the logo goes,
  when they say).
