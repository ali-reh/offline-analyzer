---
name: invoice
description: An invoice -- who bills whom, the line items, the subtotal, tax and total, and how to pay. Use for an invoice or a tax invoice.
kind: invoice
triggers: [invoice, tax invoice, فاتورة]
length: 4-8 blocks
table: "the invoice's line items: description, quantity, unit price and amount, then rows for the subtotal, tax and the total due when the request gives them (set total_row when the last row is the total)"
---
- Order: the invoice's details (key_values: invoice number, date, due date, billed to,
  order or contract reference); the line-item table with the subtotal, tax and total
  rows, the total last; the payment terms and bank details in a callout.
- Every amount exactly as the notes give it; a total you work out must add up.
- No charts, no sections: an invoice is one page.

## Example
```json
{"kind": "invoice", "theme": "ocean", "organization": "Summit Print Shop",
 "author": "Ziad Fakhry, Owner", "date": "30 June 2025",
 "recipient": "Greenway Bike Repair", "title": "Invoice SPS-2025-031",
 "subtitle": "Printing, April to June 2025",
 "blocks": [
  {"type": "key_values", "pairs": [{"label": "Invoice", "value": "SPS-2025-031"}, {"label": "Due", "value": "30 July 2025"}]},
  {"type": "table", "caption": "Items",
   "table": {"columns": ["Item", "Qty", "Unit price", "Amount"],
             "rows": [["Flyers, A5", "2,000", "$0.30", "$600"], ["Posters, A2", "40", "$15", "$600"],
                      ["Subtotal", "", "", "$1,200"], ["VAT 11%", "", "", "$132"], ["Total", "", "", "$1,332"]],
             "total_row": true}},
  {"type": "callout", "title": "Payment", "tone": "info", "text": "Bank transfer within 30 days, quoting SPS-2025-031."}]}
```
