# TF14 checkpoint: template to exported document, in the terminal

The checkpoint `template-filler-tasks.md` sets after TF14: **a CV and an internship report go from template to exported DOCX entirely from the terminal.** Both runs below are real: `offline-analyzer templates fill` on qwen3:14b (Ollama, RTX 3060), on TF2's templates and sources, in a scratch library. The typed lines came from a file; every model reply is as the model wrote it. Run on 2026-11-03.

What to check in each:

1. **Values found.** Each comes with the file and page it came from, and none is invented.
2. **Disagreements.** A disagreement in the files is marked uncertain, not picked.
3. **The chat.** It asks only about what is missing or uncertain, and a fact said in the chat ("My phone number is ...") changes the field, marked *yours*.
4. **Approval.** It succeeds only when nothing required is open. Then it generates *Draft 1* and exports it.

Afterwards, both DOCX files opened in Word (with repair turned off) with no placeholder left, and the internship PDF was checked page by page: content controls filled, the header filled, and four task rows cloned from one.

Prose such as the CV's profile or the report's introduction is set with `/set`. Whether the model should draft it is still open question 1 in [flow.md](flow.md).

## The CV

```
offline-analyzer templates fill CV --name "Maya CV"     --source tests/fixtures/templates/sources/cv_modern/old_cv.pdf     --source tests/fixtures/templates/sources/cv_modern/notes.txt --out <out>
```

Typed, in order: `/fields`; "My phone number is +961 71 555 300."; `/set education=[...2026...]` (settling 2025 or 2026); `/set profile_summary=...`; `/set date=3 November 2026`; `/fields`; `/approve`.

```
Started Maya CV (3c686821).
Read old_cv.pdf (2 pages).
Read notes.txt (1 pages).
Found 5 values, 1 the files disagree on.
                                                            Maya CV: draft                                                             
┌─────────────────┬───────────┬──────────────────────────────────────────────────────────────────────────────────────┬────────────────┐
│ Field           │ Status    │ Value                                                                                │ From           │
├─────────────────┼───────────┼──────────────────────────────────────────────────────────────────────────────────────┼────────────────┤
│ full_name       │ found     │ Maya Rahal                                                                           │ old_cv.pdf p.1 │
│ email           │ found     │ maya.rahal@example.com                                                               │ old_cv.pdf p.1 │
│ phone           │ missing   │                                                                                      │                │
│ city            │ found     │ Beirut                                                                               │ old_cv.pdf p.1 │
│ profile_summary │ missing   │                                                                                      │                │
│ experience      │ found     │ Junior Developer | Northwind Labs | 2023-2024                                        │ old_cv.pdf p.1 │
│                 │           │ Software Intern | Bluefin Systems | 2022                                             │                │
│ education       │ uncertain │ BSc in Computer Science | Cedar Valley University | expected graduation 2025 or 2026 │ old_cv.pdf p.2 │
│ skills          │ found     │ Python, SQL, Git, Docker                                                             │ old_cv.pdf p.2 │
│ date            │ missing   │                                                                                      │                │
└─────────────────┴───────────┴──────────────────────────────────────────────────────────────────────────────────────┴────────────────┘
Still needed: phone, profile_summary, education, date
Assistant: I see that your full name is "Maya Rahal," your email is "maya.rahal@example.com," and your city is "Beirut." However, we still need to fill in your phone number, profile summary, graduation date (expected in 2025 or 2026), and the current date. Could you provide your phone number and profile summary first?
Type to talk about the document. /fields shows the fields, /set key=value sets one, /style formal sets the style, /approve approves and 
generates, /quit leaves.

You:                                                             Maya CV: draft                                                             
┌─────────────────┬───────────┬──────────────────────────────────────────────────────────────────────────────────────┬────────────────┐
│ Field           │ Status    │ Value                                                                                │ From           │
├─────────────────┼───────────┼──────────────────────────────────────────────────────────────────────────────────────┼────────────────┤
│ full_name       │ found     │ Maya Rahal                                                                           │ old_cv.pdf p.1 │
│ email           │ found     │ maya.rahal@example.com                                                               │ old_cv.pdf p.1 │
│ phone           │ missing   │                                                                                      │                │
│ city            │ found     │ Beirut                                                                               │ old_cv.pdf p.1 │
│ profile_summary │ missing   │                                                                                      │                │
│ experience      │ found     │ Junior Developer | Northwind Labs | 2023-2024                                        │ old_cv.pdf p.1 │
│                 │           │ Software Intern | Bluefin Systems | 2022                                             │                │
│ education       │ uncertain │ BSc in Computer Science | Cedar Valley University | expected graduation 2025 or 2026 │ old_cv.pdf p.2 │
│ skills          │ found     │ Python, SQL, Git, Docker                                                             │ old_cv.pdf p.2 │
│ date            │ missing   │                                                                                      │                │
└─────────────────┴───────────┴──────────────────────────────────────────────────────────────────────────────────────┴────────────────┘
Still needed: phone, profile_summary, education, date

You: Assistant: I've updated your phone number to "+961 71 555 300." Now, could you share your profile summary and let me know whether you expect to graduate in 2025 or 2026?
Changed: phone

You: Set education.

You: Set profile_summary.

You: Set date.

You:                                                               Maya CV: ready                                                               
┌─────────────────┬────────┬─────────────────────────────────────────────────────────────────────────────────────────────┬────────────────┐
│ Field           │ Status │ Value                                                                                       │ From           │
├─────────────────┼────────┼─────────────────────────────────────────────────────────────────────────────────────────────┼────────────────┤
│ full_name       │ found  │ Maya Rahal                                                                                  │ old_cv.pdf p.1 │
│ email           │ found  │ maya.rahal@example.com                                                                      │ old_cv.pdf p.1 │
│ phone           │ yours  │ +961 71 555 300                                                                             │                │
│ city            │ found  │ Beirut                                                                                      │ old_cv.pdf p.1 │
│ profile_summary │ yours  │ Software developer with two years of Python and SQL experience, building internal reporting │                │
│                 │        │ tools and testing mobile apps.                                                              │                │
│ experience      │ found  │ Junior Developer | Northwind Labs | 2023-2024                                               │ old_cv.pdf p.1 │
│                 │        │ Software Intern | Bluefin Systems | 2022                                                    │                │
│ education       │ yours  │ BSc in Computer Science | Cedar Valley University | 2026                                    │                │
│ skills          │ found  │ Python, SQL, Git, Docker                                                                    │ old_cv.pdf p.2 │
│ date            │ yours  │ 3 November 2026                                                                             │                │
└─────────────────┴────────┴─────────────────────────────────────────────────────────────────────────────────────────────┴────────────────┘

You: Approved Maya CV.
Generated Draft 1.
Saved 
<out>\out\Maya CV - Draft 1.docx
```

The old CV says graduation 2025 and the notes say 2026. The model listed both, and code merged them into one row with the year "expected graduation 2025 or 2026", marked uncertain. It was settled by `/set`, not picked. The phone was given in the chat, applied, and marked *yours*.

## The internship report

```
offline-analyzer templates fill "Internship report" --name "Maya internship"     --source tests/fixtures/templates/sources/internship_report/weekly_log.docx     --source tests/fixtures/templates/sources/internship_report/supervisor_note.txt --out <out> --pdf
```

Typed, in order: "My supervisor's email is karim.nassar@example.com"; `/set introduction=...`; `/set conclusion=...`; `/fields`; `/approve`.

```
Started Maya internship (9e3cae1f).
Read weekly_log.docx (1 pages).
Read supervisor_note.txt (1 pages).
Found 8 values, 0 the files disagree on.
                                                   Maya internship: draft                                                    
┌───────────────────┬─────────┬───────────────────────────────────────────────────────────────────┬─────────────────────────┐
│ Field             │ Status  │ Value                                                             │ From                    │
├───────────────────┼─────────┼───────────────────────────────────────────────────────────────────┼─────────────────────────┤
│ student_name      │ found   │ Maya Rahal                                                        │ weekly_log.docx p.1     │
│ student_id        │ found   │ 20231187                                                          │ weekly_log.docx p.1     │
│ company_name      │ found   │ Northwind Labs                                                    │ weekly_log.docx p.1     │
│ supervisor_name   │ found   │ Eng. Karim Nassar                                                 │ supervisor_note.txt p.1 │
│ supervisor_email  │ missing │                                                                   │                         │
│ start_date        │ found   │ 1 July 2026                                                       │ supervisor_note.txt p.1 │
│ end_date          │ found   │ 31 August 2026                                                    │ supervisor_note.txt p.1 │
│ department        │ found   │ Engineering                                                       │ supervisor_note.txt p.1 │
│ introduction      │ missing │                                                                   │                         │
│ tasks_carried_out │ found   │ Week 1 | Set up the development environment and read the codebase │ weekly_log.docx p.1     │
│                   │         │ Week 2 | Wrote unit tests for the invoice module                  │                         │
│                   │         │ Week 3 | Built a CSV export for the reporting tool                │                         │
│                   │         │ Week 4 | Presented the export feature to the team                 │                         │
│ conclusion        │ missing │                                                                   │                         │
└───────────────────┴─────────┴───────────────────────────────────────────────────────────────────┴─────────────────────────┘
Still needed: supervisor_email, introduction, conclusion
Assistant: I see that the supervisor's email, introduction, and conclusion are missing from the internship report template. Let's start with the supervisor's email. Do you have that information?
Type to talk about the document. /fields shows the fields, /set key=value sets one, /style formal sets the style, /approve approves and 
generates, /quit leaves.

You: Assistant: I see that the supervisor's email has been updated to karim.nassar@example.com. Now, could you provide the introduction and conclusion for the internship report?
Changed: supervisor_email

You: Set introduction.

You: Set conclusion.

You:                                                           Maya internship: ready                                                           
┌───────────────────┬────────┬──────────────────────────────────────────────────────────────────────────────────┬─────────────────────────┐
│ Field             │ Status │ Value                                                                            │ From                    │
├───────────────────┼────────┼──────────────────────────────────────────────────────────────────────────────────┼─────────────────────────┤
│ student_name      │ found  │ Maya Rahal                                                                       │ weekly_log.docx p.1     │
│ student_id        │ found  │ 20231187                                                                         │ weekly_log.docx p.1     │
│ company_name      │ found  │ Northwind Labs                                                                   │ weekly_log.docx p.1     │
│ supervisor_name   │ found  │ Eng. Karim Nassar                                                                │ supervisor_note.txt p.1 │
│ supervisor_email  │ yours  │ karim.nassar@example.com                                                         │                         │
│ start_date        │ found  │ 1 July 2026                                                                      │ supervisor_note.txt p.1 │
│ end_date          │ found  │ 31 August 2026                                                                   │ supervisor_note.txt p.1 │
│ department        │ found  │ Engineering                                                                      │ supervisor_note.txt p.1 │
│ introduction      │ yours  │ I spent my summer internship at Northwind Labs in the Engineering department,    │                         │
│                   │        │ writing tests and building a CSV export for the reporting tool.                  │                         │
│ tasks_carried_out │ found  │ Week 1 | Set up the development environment and read the codebase                │ weekly_log.docx p.1     │
│                   │        │ Week 2 | Wrote unit tests for the invoice module                                 │                         │
│                   │        │ Week 3 | Built a CSV export for the reporting tool                               │                         │
│                   │        │ Week 4 | Presented the export feature to the team                                │                         │
│ conclusion        │ yours  │ The internship taught me how a real codebase is tested and shipped, and how to   │                         │
│                   │        │ present my work to a team.                                                       │                         │
└───────────────────┴────────┴──────────────────────────────────────────────────────────────────────────────────┴─────────────────────────┘

You: Approved Maya internship.
Generated Draft 1.
Saved 
<out>\out\Maya internship - Draft 1.docx
Saved 
<out>\out\Maya internship - Draft 1.pdf
```

All eight values the sources hold were found, each with its source, including the four weekly rows from the DOCX log. The three left were the supervisor's email, which no source gives and the chat supplied, and two prose sections.
