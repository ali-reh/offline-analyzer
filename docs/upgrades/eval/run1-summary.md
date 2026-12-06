| Suite | Run | Passed | Rate | Time |
|---|---|---|---|---|
| create | 100 | 90 | 90.0% | 1225 s |
| fill | 117 | 115 | 98.3% | 1430 s |
| edit-styling | 121 | 118 | 97.5% | 142 s |
| edit-structure | 100 | 84 | 84.0% | 207 s |
| fit | 104 | 104 | 100.0% | 53 s |
| chains | 121 | 109 | 90.1% | 159 s |
| in-place | 100 | 100 | 100.0% | 391 s |
| export | 100 | 100 | 100.0% | 122 s |

## create: failures

- `create-cv_two_column-2` '2 colum resume template': template cv, not cv_two_column
- `create-cover_letter-2` 'covr letter template': template letter, not cover_letter
- `create-designed-3` 'a job description template': crashed: RuntimeError: Could not connect to Ollama at http://127.0.0.1:11434: HTTP Error 500: Internal Server Error; p\offline-analyzer\offline-analyzer\src\offline_analyzer\llm\ollama.py", line 82, in chat
    reply = self._send(payload, on_token)
  File "C:\Users\user\Desktop\offline-analyzer\offl
- `create-designed-8` 'a weekly timesheet template': crashed: RuntimeError: Could not connect to Ollama at http://127.0.0.1:11434: HTTP Error 500: Internal Server Error; p\offline-analyzer\offline-analyzer\src\offline_analyzer\llm\ollama.py", line 82, in chat
    reply = self._send(payload, on_token)
  File "C:\Users\user\Desktop\offline-analyzer\offl
- `create-designed-18` 'a recipe card template': only 1 sections
- `create-designed-20` 'a gym membership form template': crashed: RuntimeError: Could not connect to Ollama at http://127.0.0.1:11434: HTTP Error 500: Internal Server Error; p\offline-analyzer\offline-analyzer\src\offline_analyzer\llm\ollama.py", line 82, in chat
    reply = self._send(payload, on_token)
  File "C:\Users\user\Desktop\offline-analyzer\offl
- `create-designed-21` 'a delivery note template': only 1 sections
- `create-wish-3` 'a cv template with a volunteering section and a references section': wish not applied: two sections
- `create-wish-6` 'a memo template in Times New Roman with narrow margins': wish not applied: TNR, narrow
- `create-wish-7` 'a cover letter template on letter size paper': wish not applied: Letter

## fill: failures

- `fill-cover-1` 'Write a cover letter for Omar Saad (omar.saad@example.com, +961 71 222 333) applying for the Backend Developer job at Ne': missing: Backend Developer
- `fill-invoice-1` 'Make an invoice from Cedar Web to Byblos Bakery, invoice number INV-104, dated 3 November 2026, due 3 December 2026: web': invented number 180

## edit-styling: failures

- `style-vague-1` 'everything looks cramped': the change asked for is not there
- `style-vague-5` 'les marges sont trop grandes': the change asked for is not there; not changed: I could not make that change: set_margins: no margin value or change given. Can you say it another way?
- `style-vague-11` 'no colours, keep it black': the change asked for is not there

## edit-structure: failures

- `structure-34` 'change Beirut to Dubai': the change is not there
- `structure-35` 'replace Cedar Retail with Cedar Group': the change is not there
- `structure-36` "correct 'Byblos Bank' to 'Bank of Byblos'": the change is not there
- `structure-37` 'change 2018 - 2021 to 2017 - 2021': the change is not there
- `structure-model-3` 'remove my first job': the change is not there (Done: Removed the section 'Experience'. It is 1 page. Still missing: links, certifications.)
- `structure-model-4` 'add a line to the summary saying I mentor juniors': the change is not there (Done: Summary: added a line. It is 1 page. Still missing: links, certifications.)
- `structure-model-12` 'my linkedin is linkedin.com/in/someone': the change is not there (Done: {{links}} = ''. It is 1 page. Still missing: certifications.)
- `structure-model-13` 'change my job title at the top to Senior Analyst': the change is not there (I could not make that change: set_header: no text given. Can you say it another way?)
- `structure-model-17` 'shorten the summary': the change is not there (Done: Summary reworded (1 part). It is 1 page. Still missing: links, certifications.)
- `structure-model-20` 'I finished a PMP certification in 2024': the change is not there (I could not make that change: add_section: there is already a section called 'Certifications'. Can you say it another wa)
- `structure-model-21` 'my phone number changed to +961 76 555 444': the change is not there (I could not make that change: set_field: there is no field {{phone}}. Can you say it another way?)
- `structure-model-1-3` 'remove my first job': the change is not there (Done: Removed the section 'Experience'. It is 1 page. Still missing: links, certifications.)
- `structure-model-1-4` 'add a line to the summary saying I mentor juniors': the change is not there (Done: Summary: added a line. It is 1 page. Still missing: links, certifications.)
- `structure-model-2-3` 'remove my first job': the change is not there (Done: Removed the section 'Experience'. It is 1 page. Still missing: links, summary, certifications.)
- `structure-model-2-4` 'add a line to the summary saying I mentor juniors': the change is not there (Done: Summary: added a line. It is 1 page. Still missing: links, summary, certifications.)
- `structure-model-3-3` 'remove my first job': the change is not there (Done: Removed the section 'Experience'. It is 1 page. Still missing: links, certifications.)

## chains: failures

- `chain-0-step-13` 'change Beirut to Dubai': step 13 'change Beirut to Dubai' not there (I could not make that change: replace_text: 'Beirut' is not in the document. Can you say it another )
- `chain-1-step-12` 'make the font a bit smaller': step 12 'make the font a bit smaller' not there (Done: Font size 10.5 -> 10 pt (headings and title with it). It is 1 page. Still missing: links, cert)
- `chain-1-step-21` 'make the name stand out': step 21 'make the name stand out' not there (Done: Title 21.25 -> 25.25 pt; Title: bold. It is 1 page. Still missing: links, certifications.)
- `chain-2-step-9` 'make the font a bit smaller': step 9 'make the font a bit smaller' not there (Done: Font size 10.5 -> 10 pt (headings and title with it). It is 1 page. Still missing: links, summ)
- `chain-2-step-15` 'make the name stand out': step 15 'make the name stand out' not there (Done: Title 21.25 -> 25.25 pt; Title: bold. It is 1 page. Still missing: links, summary, certificati)
- `chain-3-step-4` 'change Beirut to Dubai': step 4 'change Beirut to Dubai' not there (I could not make that change: replace_text: 'Beirut' is not in the document. Can you say it another )
- `chain-3-step-6` 'make the font a bit smaller': step 6 'make the font a bit smaller' not there (Done: Font size 10.5 -> 10 pt (headings and title with it). It is 1 page. Still missing: links, cert)
- `chain-3-step-12` 'make the name stand out': step 12 'make the name stand out' not there (Done: Title 21.25 -> 25.25 pt; Title: bold. It is 1 page. Still missing: links, certifications.)
- `chain-4-step-1` 'change Beirut to Dubai': step 1 'change Beirut to Dubai' not there (I could not make that change: replace_text: 'Beirut' is not in the document. Can you say it another )
- `chain-4-step-3` 'make the font a bit smaller': step 3 'make the font a bit smaller' not there (Done: Font size 10.5 -> 10 pt (headings and title with it). It is 1 page. Still missing: links, cert)
- `chain-4-step-9` 'make the name stand out': step 9 'make the name stand out' not there (Done: Title 21.25 -> 25.25 pt; Title: bold. It is 1 page. Still missing: links, certifications.)
- `chain-4-step-23` 'rename summary to Profile': step 23 'rename summary to Profile' not there (Done: Renamed 'Summary' -> 'Profile'. It is 1 page. Still missing: links, certifications.)
