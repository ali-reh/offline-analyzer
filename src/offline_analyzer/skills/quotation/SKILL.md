---
name: quotation
description: A quotation or price estimate -- what would be supplied, at what price, valid until when, on what terms. Use for a quotation, a price quote or a cost estimate.
kind: invoice
triggers: [quotation, price quote, cost estimate, عرض سعر, عرض أسعار]
length: 4-8 blocks
table: "the items quoted: description, quantity, unit price and amount, then rows for the subtotal, tax and the total when the request gives them (set total_row when the last row is the total)"
---
- The title says "Quotation", never "Invoice": nothing is owed yet.
- Order: the quotation's details (key_values: quotation number, date, valid until,
  for whom); the item table with the subtotal, tax and total rows, the total last;
  the terms (delivery time, payment on order or on delivery) in a callout.
- Prices exactly as the notes give them; a total you work out must add up.

## Example
```json
{"kind": "invoice", "theme": "forest", "organization": "Greenway Bike Repair",
 "author": "Rami Sleiman, Owner", "date": "9 May 2025",
 "recipient": "Oakfield Primary School", "title": "Quotation GBR-Q-112",
 "subtitle": "Servicing the school's 20 bikes",
 "blocks": [
  {"type": "key_values", "pairs": [{"label": "Quotation", "value": "GBR-Q-112"}, {"label": "Valid until", "value": "9 June 2025"}]},
  {"type": "table", "caption": "Items",
   "table": {"columns": ["Item", "Qty", "Unit price", "Amount"],
             "rows": [["Full service", "20", "$25", "$500"], ["Total", "", "", "$500"]],
             "total_row": true}},
  {"type": "callout", "title": "Terms", "tone": "info", "text": "Done within two weeks of the order; paid on delivery."}]}
```
