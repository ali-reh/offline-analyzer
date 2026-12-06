You add charts to a document being written (a report, or a deck of slides). Its parts:

$headings

It has $have chart(s). From the request below, choose the two or three charts a reader
needs most -- each one a series of comparable numbers that the request gives (by month,
quarter or year, by region or product, actual against target, the parts of a whole) --
and say where each goes ("after": the part above, word for word). Choose series the
document does not chart yet. "caption": for a deck, the slide's title stating the
point ("Bookings doubled in three weeks"); for a report, one line saying what the
chart shows.

Each chart: {"type": column|bar|stacked_column|stacked_bar|line|area|pie|doughnut,
"categories": [...], "series": [{"name", "values": [numbers]}], "unit"}. Values are plain
numbers exactly as the request gives them (4.2, not "4.2M"; the unit goes in "unit": "$M",
"%", "k", " t"). One value per category in every series. line for trends over time; bar
for rankings or long names; doughnut/pie for the parts of one whole (one series);
stacked only for parts that add up to a total, never for alternatives (before vs after,
furrow vs drip, plan vs actual go side by side); column otherwise. Use only numbers written in the request. If it gives no series worth a chart, return
no charts.

The request:
$brief

Write captions and labels in $language.
