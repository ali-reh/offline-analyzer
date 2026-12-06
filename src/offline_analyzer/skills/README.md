# Document skills

Each folder is one kind of document the app can make: a `SKILL.md` with YAML front
matter and the instructions the local model gets when that kind is asked for (the
Agent Skills format, https://agentskills.io).

~~~
------
name: quotation                # the folder's name; shown on the chat card
description: What it is. Use when ...
kind: invoice                  # how the design engine draws it: deck, report, proposal,
                               # policy, memo, letter, minutes, contract, invoice,
                               # one_pager or brochure
triggers: [quotation, price quote]   # words in the request that pick it
length: 4-8 blocks             # optional
table: the items quoted -- ...  # optional: a table it must have, when the notes give one
---
The rules for this kind of document, then one short example:

## Example
```json
{ ...a document spec of this kind, about an organisation in no real request... }
```
~~~

To add
To add your own, make a folder like these in the `skills` folder of your library
(next to `db`): a new name adds a kind of document, the name of one of these replaces
it. The app reads them when it starts.
