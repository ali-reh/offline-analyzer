---
name: invoice
description: An invoice or quotation template -- who bills whom, the line items and the totals. Use for an invoice, a quotation or a bill.
triggers: [invoice, quotation, tax invoice, فاتورة, عرض سعر]
---
- Title fields: the seller (name, address, tax number), the buyer (name, address),
  invoice or quotation number, date, due date or valid-until date.
- Sections: Items (a table: description, quantity, unit price, amount -- one row
  repeated), Totals (subtotal, tax, total as text fields), Payment terms and bank
  details.
- One page: set `style.pages` to 1; narrow margins suit a long item list.
