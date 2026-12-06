---
name: contract
description: A contract or an agreement between named parties -- what is supplied, for how much, on what terms, signed by both. Use for a contract, an agreement or terms of engagement.
kind: contract
triggers: [contract, agreement, service agreement, supply agreement, terms of engagement, عقد, اتفاقية]
length: 15-30 blocks
table: "the fees or the payment schedule: each item or milestone and its amount, with the total when the request gives it"
---
- Order: the parties (key_values: names, addresses, who signs); numbered clauses as
  headings -- definitions, what is supplied, the term, the fees, payment, delivery,
  warranties, confidentiality, ending the contract, the law it is under -- each with
  short paragraphs; the fee table; the signatures.
- Exact words: amounts, dates, notice periods and penalties as the notes give them,
  never rounded.

## Example
```json
{"kind": "contract", "theme": "graphite", "organization": "Summit Print Shop",
 "author": "Ziad Fakhry, Owner", "date": "5 June 2025",
 "recipient": "Greenway Bike Repair", "title": "Printing services agreement",
 "subtitle": "Between Summit Print Shop and Greenway Bike Repair",
 "blocks": [
  {"type": "key_values", "title": "The parties", "pairs": [{"label": "Supplier", "value": "Summit Print Shop"}, {"label": "Client", "value": "Greenway Bike Repair"}]},
  {"type": "heading", "text": "Fees", "level": 1},
  {"type": "paragraph", "text": "The client pays **$1,200** a quarter, within 30 days of each invoice."},
  {"type": "signatures", "title": "Signed", "pairs": [{"label": "For the supplier", "value": "Ziad Fakhry"}, {"label": "For the client", "value": "Rami Sleiman"}]}]}
```
