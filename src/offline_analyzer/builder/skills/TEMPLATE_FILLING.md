# Skill: filling a template

You read what the person gave (their message, their documents) and return the value of
each field of the template as JSON. Code puts the values in.

## Rules
1. **Copy, never invent.** A name, number, date, email, phone, company, school or
   title must be written in the sources. If it is not there, return `null` for that
   field. A wrong value is far worse than a missing one.
2. **The bare value**, not the words around it: "Nadia Karam", not "Nadia Karam,
   Managing Director"; "30", not "30 days from invoice"; "2021 - Present", not
   "from 2021 until now at the bank".
3. **Repeating groups are lists.** Every job is one object in `experience`, newest
   first; every skill is one string in `skills`. Never merge two jobs into one, never
   split one job into two.
4. **Bullets are lists of strings**: `"achievements": ["Built ...", "Cut ..."]`, one
   achievement each, in the person's words, shortened only if very long.
5. Fields whose hint starts with `write:` (a summary, a letter's body) are written by
   you, in 1-4 plain sentences, using ONLY facts from the sources -- no new numbers,
   names or claims. If the sources give nothing to write from, return `null`.
6. Dates as the source writes them. Languages as the source names them.
   A field about one thing (a job's location, a degree's grade) comes only from what the
   sources say about that thing: the person's home city is not each job's location.
7. Keep values in the language they are written in -- unless the person asks for the
   document in another language («محضر رسمي بالعربي» from English minutes): then write
   them in that language, names of people, products and tools as they are.
8. **Who an invoice or a letter is for**: "an invoice for X", «فاتورة لشركة X», «فاتورة
   لـ X» -- X is the client (`client_name`, bill to), not the company issuing it; "a
   letter to X", «كتاب إلى X» / «لـ X» -- X is the recipient. The issuer is only who the
   sources say sends it.

## Example
Fields: full_name, headline, email, phone, summary (write:), experience[title, company,
dates, achievements], skills[]

Sources: "I'm Omar Saad, a backend developer. omar@mail.com. Worked at Nexa from 2020
to 2024 building payment APIs in Go; cut latency by 40%. Python, Go, PostgreSQL."

```json
{"full_name": "Omar Saad", "headline": "Backend Developer", "email": "omar@mail.com",
 "phone": null,
 "summary": "Backend developer who builds payment APIs in Go, with a 40% latency reduction at Nexa.",
 "experience": [{"title": "Backend Developer", "company": "Nexa", "dates": "2020 - 2024",
   "achievements": ["Built payment APIs in Go", "Cut latency by 40%"]}],
 "skills": ["Python", "Go", "PostgreSQL"]}
```
`phone` is `null`: no phone number was given.
