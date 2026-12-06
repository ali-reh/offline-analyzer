# UI redesign — work log

The 2026-11 redesign of the app's interface, on branch `feat/new-ui`. The design and
the list of every use case it keeps are in `ui-review/refactor.html` (open it in a
browser); the screenshots of the app before it are in `ui-review/index.html`.

`Task 1: Menus across the top, one chat for everything, chat views for documents and templates`

    Why: Ali (2026-11-03): "the left sidebar must be top bar with options on hovering
    like pro desktop apps", "anything I need must be able to be [done] from chat:
    exporting, importing, organizing documents", "make a total chat view for
    proposals and generating templates like the ask view", "the same chat must be
    able to respond on templates and on organizing and analysis of documents — my
    aim is a local offline chatbot tuned to analyze and work on documents offline",
    then "make the new UI, save it to a branch and make e2e tests for all use cases
    tonight". The colours were to be calmer, so the eye goes to what matters.

    What changed:
    - Colours (theme/tokens.py): neutral greys and one indigo accent, light and dark,
      rounder corners. The accent is only for the main action, where you are, and
      focus. Every contrast rule still holds.
    - Menus across the top (shell/topbar.py) in place of the left rail: File · Chat ·
      Documents · Templates · Tools, each entry with an icon, one line about it and
      its shortcut. A menu opens when the pointer rests on it 0.3 s (passing over
      opens nothing), at once on a click, or from the keyboard (Alt+F, H, D, T, O; arrows
      within and across menus, Esc). With one open, moving across switches at once;
      leaving closes after 0.35 s. On the right: search / run a command (Ctrl+K),
      tasks running (opens the tasks list), the health count, settings. Every entry
      is one named command (MainWindow.run_command) that Ctrl+K and the chat run
      too. New shortcuts: Ctrl+N new chat, Ctrl+O import, Ctrl+E export, Ctrl+,
      settings, Ctrl+Shift+N write a document.
    - The chat is the start page (screens/chat_home.py): a greeting, the library at a
      glance, and four starting cards (Import files, Organize into folders, Export,
      Write a document). It works with an empty library too.
    - One chat for everything (services/assistant.py, screens/chat_actions.py): each
      message is read as a question -- answered from the documents as before -- or
      as something to do: import, organize (plan, Copy / Move, Undo), undo an
      organize, export (format, full text or not, where), write a document from a
      template, design a template, list / extract templates, fill from a list,
      restyle, switch theme or language, open a document, search, open a screen.
      Each action is a card in the conversation: what will happen, one main button,
      Cancel; then progress (under Tasks running too); then what happened, with
      Undo / Show folder / Open Documents. Plain commands are read by rule in
      English and Arabic with no model; the chat model reads indirect wording.
      Without a model, the actions still work.
    - Write a document (screens/workspace.py): the page itself on the right, filling
      in as you answer (templates/live_page.py: the real template drawn with the
      values so far, filled ones green, empty ones "[Label]" in yellow, scrolled to
      the field being asked), with an "All fields" tab beside it; the conversation
      and your information on the left; Approve → Generate → Preview → Download.
    - Design a template: full screen inside Templates, not a window: the conversation
      on the left (your description, its questions, your answers, the draft, each
      change), the page on the right, Extract and Save over it.
    - Settings in tabs (Health, Preferences, Answers, Saved details, House style).
    - Documents → Saved searches: a saved search can be run again (before, a search
      could be saved but not reused).
    - Arabic for everything new (catalog 1275); the whole bar mirrors right to left.

    End-to-end tests (tests/e2e, marker `e2e`, 170 tests): every one of the 97 use
    cases in refactor.html (and the retired sidebar), done through the windows as a
    person does it -- the menus, the chat, the screens -- on the demo library, with
    the file pickers answered by the test (tests/e2e/conftest.py: `app.menu("File",
    "export")`, `app.ask("Export my documents")`, `app.press("Export…")`). Each chat
    intent is tested by asking. Writing them found 30 things the new UI did not do
    yet; all 30 are fixed, and their tests pass:
    - Chat: right-click a saved chat → Rename / Delete; the menus' own names open
      their screens ("Open People & places", "house style", "saved details",
      "Settings & health"); "show the documents that need review" opens that list;
      "import / add a template", "turn my letter into a template" add one; "open my
      CV" opens a document started from a template; "export the selected documents"
      and "export the search results" export just those; the import card asks for a
      protected file's password in the card and offers Try again; extract / fill from
      a list work before Templates has been opened.
    - Start page: "N documents need review" link, and the last import.
    - Top bar: the Needs review count on its menu entry; Ctrl+1 … Ctrl+0 shown beside
      their entries; the search box (Ctrl+K) lists recent documents and offers
      "Ask …" to send what is typed to the chat.
    - Documents: newest first; F5 refreshes; Open in Documents turns to the page even
      when that document is already open. File → Import shows the last run. Tools →
      Your saved details shows details saved since the app opened. Templates → Fill
      from a list asks which template when none is selected.
    - Write a document: a paperclip in its chat; "read my files" typed there reads
      them; Fill another template and Push in the ⋯ menu; click a value on the page
      to change, lock or check it; Approve shows how many things to check, the list
      opening under the steps; suggestions posted in the conversation with Accept /
      Dismiss; messages name fields by their labels ("Changed: City."), not keys.
    - Design a template: Stop in its chat box.
    - Also: the chat box no longer shows a scroll bar when empty; the demo's answers
      no longer show the passage tag's attributes; a screen whose result starts a
      reload stays loading until that lands (no flash of READY).

    Tests: full suite (not integration, e2e included), one run: 2460 passed, 1
    skipped, 5 failed in 18 min 44 s. The 5: two reopen tests still expecting the
    Overview as the start page (now the chat), and three e2e tests whose keys or
    click reached another test's window (they now wait for theirs to be active,
    and click the middle of a value); then tests/e2e with those: 176 passed in
    2 min 40 s. ruff and mypy clean. tests/unit/test_assistant.py 188
    (19 new: menu names, adding a template, documents started from one). Real model
    (tests/integration/test_assistant_model.py, qwen3 on Ollama): 19/19, with a new
    case for adding a template said in other words. Existing tests changed where the
    redesign changed what they assumed (the app opens on the chat, not the Overview;
    Alt+H/O for Chat/Tools since Search keeps Alt+C; the indigo accent clears 4.5:1
    by itself; 16px above and below a screen, under the top bar).

    Try it: `offline-analyzer gui --demo`, then type in the chat
    "export the selected documents", "open People & places", "import files", or
    "turn my offer letter into a template". The e2e tests:
    `pytest -m e2e -q tests/e2e`.

    Not done: chat paths for the actions the rules and model have no intent for yet
    (filter Documents, change a category, summarize again, rename / archive a
    template, chat scope, health check again, summary language, GPU / OCR, house
    style values) -- each is in its menu, not yet sayable in the chat. The house
    style's logo and colour pickers are native dialogs, not driven by the tests.

`Task 2: The chat remembers the file it was sent ("fill it") and what to write about`

    Why: Ali (2026-11-04, two screenshots): "look how much the memory not fetching old
    things". He sent Template_InternshipReport_2026.docx to the chat ("read this
    template please", answered well), then:
    - "can you fill it with a mobile app project about a gym" -> "Which template?"
      offering C++ Project Template and Java Project Proposal: "it" was not read as
      the file, and "project" in "a mobile app project" matched those two;
    - "fill the tempalte inmternship report" -> "Shall I start a تقرير عن التنوع
      السكاني في لبنان?": the typos matched nothing, and "report" (تقرير) alone
      picked the Arabic report.
    The rules that read a request never saw the chat's attached files, and matched a
    template on the whole message, including what it was to be about.

    What changed:
    - services/assistant.py: plan() takes the chat's attached files. To write, an
      attached file is a template too, chosen when the message names it at least as
      well as any template ("fill the tempalte inmternship report": mistyped words
      of 6+ letters still count, 0.85 alike; run-together file names are split,
      InternshipReport -> internship report). "it", "this", "the template", "املأه"
      mean the file attached last, else the template named in full in a recent
      message ("Shall I start a CV (modern)?"). The words after "with" / "about" /
      "for" / "عن" are what to write about (Plan.brief), not the template's name,
      unless they only name it ("a proposal for the FYP"); "for me", "with my
      details" are not a brief. Arabic "fill it" (املأه, عبيها) is read as writing.
    - The chat's card (chat_actions.py): "Write a document from <file>" -- "About: a
      mobile app project about a gym", "It goes into your templates first; the file
      itself is not changed", with Write a draft / Ask me step by step / Cancel.
      Write a draft adds the file to the templates (the same file twice is not
      added twice; a file with nothing to fill says so), starts the document, and
      writes every empty field from the brief (fill_chat_service.BRIEF_REQUEST via
      draft_empty, workspace.write_about); then the questions go on for what is
      still empty. Every file sent counts, read or not: a Word template can be
      filled even when the chat could not read it.
    - Arabic for the 13 new strings (catalog 1288).

    Tests: tests/unit/test_assistant.py 200 (12 new: Ali's six messages with the file
    sent, a template named better than the file, "it" as the template named last,
    typos and briefs); tests/e2e/test_writing.py: the whole chat -- send the file,
    "read this template please", the mistyped name, then "fill it with ..." -> Write
    a draft -> the document opens, added to the templates, drafted, the brief in the
    model's request. Touched files: 329 passed (assistant, fill chat, i18n, chat GUI,
    e2e templates / writing / ask). Real model (qwen3 on Ollama) 19/19. ruff and
    mypy clean.

    Try it: attach a Word template to a chat, then type "fill it with a mobile app
    project about a gym" and press Write a draft.

    Not done: with no file sent, "fill the internship report" still picks a library
    template whose name shares only "report" -- the rules cannot tell a qualifier
    ("internship") from a kind of document; the card's Cancel is the way out.

`Task 3: Measured false positives, and the chat sends files back, rewrites, reads steps`

    Why: Ali (2026-11-04): "make tests and check false positives and keep enhancing the
    chatbot ... pro experience in generating templates and filling templates, reading
    documents, analysing and reorganizing them and resend the documents in chat -- pdf,
    word and powerpoints ... the same experience I have with you or OpenAI", and "each
    time you finish the test I need to assess false positives with %". Also his message
    "make a mobile app for gym and fill this tempalte and resend to me to download it"
    picked C++ Project Template and took "gym and fill this tempalte and resend ..." as
    what to write about.

    The measurement (evaluation/requests.py, scripts/eval_requests.py):
    - tests/fixtures/assistant_eval/messages.yaml: 391 messages written by a helper agent
      that never saw the rules -- 210 requests, 106 traps (questions that only look like
      commands: "what does the export clause say?", "fill me in on the meeting", "how do
      I import a template?"), 75 follow-ups with the conversation and the files sent
      before them; a quarter in Arabic (MSA, Lebanese) and Arabizi; typos.
    - Each reading is one of: right; false action (a question done as an action -- the
      worst); wrong action; missed action (a request answered with words); wrong detail
      (right action, wrong template / document / brief / folder / category).
      false_positive_rate = (false actions + wrong actions) / all cases.
    - `python scripts/eval_requests.py` reads with the rules alone (instant);
      `--model` with this machine's chat model (about 80 s); `--save-baseline` /
      `--gate`. tests/unit/test_assistant_eval.py fails when a case that passed in the
      baseline fails now (it caught two regressions during this work).

    The runs, rules alone (what the app does without the model):

        run  right   false positives  (false action / wrong action)  missed  wrong detail
         1   50.4%   7.2%             (4.5% / 7.9%)                   43.6%   11.2%
         2   56.8%   1.3%             (0.0% / 1.7%)                   40.9%   13.2%
         4   62.1%   0.8%             (0.0% / 1.0%)                   32.7%   15.2%
         7   77.7%   0.8%             (0.0% / 1.0%)                   21.8%    5.9%
         9   78.5%   0.3%             (0.0% / 0.3%)                   21.5%    5.9%
        11   86.2%   0.3%             (0.0% / 0.3%)                   11.6%    5.9%

    With the chat model (the app as it runs here):

        run  right   false positives  (false action / wrong action)  missed
         1   52.4%   9.7%             (5.7% / 10.9%)                  33.7%
         8   78.8%   2.6%             (1.1% / 3.0%)                   15.8%
         9   79.5%   0.8%             (0.0% / 1.0%)                   17.2%
        11   87.0%   0.8%             (0.0% / 1.0%)                   7.6%

    What changed in reading (services/assistant.py):
    - Steps: a message is read step by step ("make X and fill this template and resend
      it to me"): what is made is what to write about, the template is the one filled,
      sending it back is the download. Later steps count too ("..., export them",
      "open my Downloads and take everything in it").
    - Spelling first (_respelled): command words and a few nouns mistyped ("exprot",
      "orgnize", "inmport downlaods", "desing a templete", "dakr mode"), never a real
      word ("file" is not "fill"); Lebanese "for me" glued to the verb (رتبلي, صدّرلي,
      انقلّي); Arabizi ("baddi sadder kel shi csv"); السي في as CV; Arabic digits;
      آذار as March.
    - The conversation: picks from the last reply ("the modern one", "fill the second
      one, I'm a nurse now", "open the first one", "the arabic one", "ok open it");
      yes to what the chat offered ("sure go ahead", "إيه يلا"); corrections
      ("actually I wanted them moved, not copied", "no, the other one", "do the same for
      desktop"); the file sent ("put this one with the others", "save this as a
      template", "brand this doc", "keep it, I'll reuse it").
    - Traps kept as answers: "fill me in on ...", how-to and advice questions, "reorganize
      that as a table", a short message to copy (رسالة قصيرة).
    - The model is still asked only when the rules cannot tell, and what it says must
      hold up against the message and the conversation (_plausible): it had read "turn
      the Q3 report into a PowerPoint" as an export, "make this Word file a PowerPoint"
      as a restyle, "and in arabic?" as the app's language, "undo" after an export as
      undoing an organize. False positives with the model: 9.7% -> 0.8%.
    - Details: folders said in a message, categories (organize, search, design), the
      library document a restyle / add-template / rewrite is about, Arabic briefs
      ("لوظيفة ..."), a template named inside the brief ("على نفس قالب ..."), an
      English request not offered the Arabic CV beside the English ones.

    New things the chat does (services/file_delivery.py, chat_actions.py):
    - Send a file back: "send me the lease", "the lease as PDF", "convert the kickoff
      slides to PDF", "resend it to me" after writing one. Save to Downloads (or Save
      in...), then Open / Show in folder. A copy, never the library's own file. A
      document written from a template goes once approved; ready but not approved,
      "Approve and save to Downloads" is that approval; not finished, "Open it".
      PowerPoint and Word to PDF through LibreOffice.
    - Rewrite one document into a clean structure: "reorganize the lease into clear
      numbered sections", "clean up the board minutes": paragraphs and headings, or
      numbered sections and clauses; a new Word file (templates/markdown_docx.py, Arabic
      right to left, the house style applied); sentences the model made up are left out
      and the card says how many.
    - Restyle a library document or the file sent, from the chat, saved like a file sent
      back; a PDF is told it cannot take the house style.
    - Add the file sent, a file named on disk, or a library document as a template
      straight from the card (no file picker), then "Write a document from it".
    - "export ... to the desktop" saves there without asking.
    - Card replies name the options ("Which template should I use: CV (modern) or CV
      (classic)?") so the conversation can pick from them.
    - Arabic for every new string (catalog 1343).

    Tests: tests/unit/test_assistant.py (the steps, sending, rewriting, the
    conversation); test_assistant_eval.py (scoring + the baseline gate);
    test_file_delivery.py, test_markdown_docx.py; e2e: send a document back, a
    PowerPoint as PDF without LibreOffice, rewrite from the chat, restyle a library
    document, keep the file sent as a template, and the whole attach -> "fill it with
    ..." -> draft -> "resend it to me" -> approved and saved in Downloads.
    Full suite (not integration), run once after Task 4 too: 2559 passed, 1 skipped in
    18 min 22 s. ruff and mypy clean.

    Try it: in the chat, "send me the engagement letter as pdf", "clean up the board
    minutes", "apply my house style to the employment contract", or attach a Word
    template and say "make a mobile app for gym and fill this template and resend it to
    me". Measure: `python scripts/eval_requests.py` and `--model`.

    Not done yet: a PowerPoint made from a Word file (or the other way) -- the chat
    answers rather than doing something else; rewriting or converting a file that is
    only attached to the chat (not in the library); "send me the csv here too" after an
    export. The remaining misses (11.6% with the rules alone) are mostly indirect
    wording the model is there for.

`Task 4: Writing a document happens in the chat, the document live on its right`

    Why: Ali (2026-11-04, a screenshot of Templates showing "Starting a document"):
    "instead of this it must start writing the document and show me a loader with a
    button to view the document while it's being edited -- I need the whole experience
    to live in the chatbot screen", and "the button opens on the side, on the right, the
    document being edited and what is happening".

    What changed:
    - The chat writes the document itself (chat_actions.py, _go_write): Start / Write a
      draft no longer go to Templates. The card follows each step -- adding the file to
      the templates, starting the document, writing a first draft about the brief --
      with View the document beside the progress, then where it stands ("Wrote a first
      draft: 12 fields. Still needed: Student ID.") and View / Approve and save to
      Downloads / Open in the editor.
    - The document beside the chat (screens/document_panel.py): the page itself, drawn
      as the editor draws it (live_page.py), redrawn and scrolled to each field as it
      is written or answered; "What is happening", line by line with the time; Approve
      and save to Downloads (then Open, Show in folder); Open in the editor (a click on
      a value opens it there, at that field); the × closes it and leaves the chat.
    - The draft streams (fill_chat_service.draft_empty, on_field): each field is stored
      and drawn the moment the model finishes writing it, not all at the end.
    - The questions are asked in the chat (chat.py, start_questions): what is still
      empty, one question at a time, with one-click answers and Skip; the reply is read
      as the editor's guide reads it (FillGuide: answer, skip, go back, another field,
      "what should I write here?"), and goes on the page. A message that is a request
      of its own ("send me the lease") or a question about the library is answered as
      usual, the question waiting. Done: "Questions done", with Approve and save, or
      Write the rest for me.
    - Arabic for the new text (catalog 1367).

    Tests: e2e -- write a cover letter by asking, its first question in the chat and the
    answer on the page; "Write a document" -> pick CV; a template from the list; the
    file sent -> "fill it with ..." -> the page drafted beside the chat, what happened
    listed -> "resend it to me" -> saved; and the whole of it in the chat: three answers
    -> Questions done -> Approve and save to Downloads, never leaving the chat. Unit: a
    streamed draft stores each field as it is written; a field still being written is
    not read. All e2e and chat tests: 495 passed. Full suite (not integration): 2559
    passed, 1 skipped in 18 min 22 s. The request evaluation is unchanged (rules alone
    86.2% right, false positives 0.3%).

    Try it: in the chat, "write a cover letter", or attach a Word template and say "fill
    it with a mobile app project about a gym", then Write a draft.

    Not done yet: the reply to a question is read by the model before it goes on the page
    (a second or two with qwen3); the panel shows one document at a time.

`Task 5: A results page with examples`

    Why: Ali (2026-11-04): "show me the artifact with results and examples".

    The page: one self-contained HTML file in the session scratchpad (results_page/index.html,
    built by build.py there from the evaluation's cases and six screenshots). The artifacts
    server failed on every call (not found), so it was opened locally, not published.
    It has the four headline numbers, run-by-run charts, a breakdown by kind, language
    and intent, examples in tabs, screenshots of writing in the chat, what is still
    wrong, and all 391 messages with filters (with the model / rules alone).

    Both runs, again: rules alone 86.2% right, false positives 0.3% (1 of 391); with
    qwen3:8b 87.0%, 0.8% (3 of 391); no question acted on (0 of 88). The same as run 11.
    No code changed; the screenshot script was temporary and is deleted.

    Found while taking the screenshots (not fixed yet):
    - The card's progress label is cut off while writing ("Writing a first dra...") and the
      status line after it ("Wrote a first draft: 8 fields. Still needed: ...") is squeezed
      into a narrow column, one word per line (chat_actions.py, ActionCard.working).
    - After a draft the first question says "Question 2 of 9" with one field left.
    - "Questions done" in the chat repeats the editor's guide wording (Approve, Generate,
      Preview, Download "along the top"), and that reply is cut off at the right.
    - With the model, a document no template fits gets a template anyway: "write me an NDA"
      and "write a lease agreement for my apartment in Hamra" -> CV (modern), "write me a
      business plan ..." -> FYP proposal (the rules alone offer to design one).

`Task 6: 100 reference documents, the app making them too, and reading them together (paused)`

    Why: Ali (2026-11-04, leaving the desktop overnight): "make about 100 documents each
    about a topic, each a template pdf or ppt or docx, then use my system to make [them] and
    see the difference -- I want to reach a level near to your documents, especially in
    graphs, charts, designing of ppt and docx. Then get these documents, each 10 related to
    a specific topic, analyse them and show correlation between them, and test the same on
    the model. Keep optimizing and testing." Paused 2026-11-05 ~10:00 at Ali's word ("stop
    them now and keep the plan aside") to test the exe by hand.

    Everything outside the app is in C:\Users\user\Desktop\offline-analyzer\doc-lab
    (PROGRESS.md is the log, finding by finding; report/index.html the results page).
    The PC slept 01:12-09:37, so the night's queue ran about 4 hours.

    The 100 documents (doc-lab/corpus, doc-lab/reference): 10 fictional organisations x 10
    documents sharing people, places, figures and dates, 3 planted contradictions per
    topic: 40 PowerPoint, 40 Word, 20 PDF (decks, reports, proposals, policies, minutes,
    memos, contracts, invoices, one-pagers, brochures), 4 in Arabic, 145 native charts.
    Each has a brief (what a user would ask, with notes), the facts it must hold, and its
    spec; each topic a truth.json (entities, shared figures, contradictions, timeline,
    cross-document questions).

    What the app gained:
    - authoring/: a spec drawn as a designed deck (12 layouts) or Word/PDF (cover, memo
      head with To/Cc, numbered headings, callouts, KPI cards, charts and tables with
      captions, timeline in date order, signatures), 8 themes, text fitted, Arabic RTL;
      charts native and editable in PowerPoint AND Word.
    - services/document_maker.py: the local model writes the spec; code and short calls
      edit it (charts, required tables, figures and names it dropped, callout texts,
      point titles); every number checked against the brief; made-up quotes, covers,
      recipients and charts dropped; repeats dropped.
    - Chat: "make a 10-slide presentation about ..." -> card -> file in Downloads;
      "how do my Cedar Logistics documents relate?" -> correlation report.
    - The importer reads the numbers in pptx/docx charts; a cut-off summary no longer
      fails a document's import.
    - services/correlation.py: grouping by meaning, shared entities, figures compared
      across documents (values compared in code), timeline, a DOCX report.

    Measured (score per document out of 100 against mine: facts 40, visuals 25,
    variety 10, length 10, clean 15):
      run2   qwen3:14b  27 dev-set briefs  82.5  facts 85.4%  made-up 0.5/doc
      run4   qwen3:14b  27                 89.3  facts 94.0%  made-up 0.6/doc
      run5   qwen3:8b   27                 90.9  facts 93.3%  made-up 0.3/doc
      run6   qwen3:14b  38 of 100 (stopped; code of 2026-11-04 22:57)
                                           91.0  facts 93.0%  made-up 0.24/doc
                                           (pptx 94.3, docx 88.6, pdf 88.7)
      On the 12 briefs run6 shares with the dev set: run6 93.5, run4 90.8, run5 90.4.
    Fixed after run6 started, not yet measured on the model: memo tables/charts/To-Cc,
    callouts used as headings, one chart for one-page kinds, a table the request asks for,
    made-up quotes, gap sentences addressed to the writer, timeline order, KPI arrows on
    context, a second decision box, markdown links, a heading repeating the title, the
    recipient field (the model never filled it: 0 of 17), a deck's audience.

    Correlation (library of the 100, analysis/run1): nearest neighbour from the same topic
    0.879, group purity 0.99; 24 of 24 truth entities found; 60 questions over the whole
    library (chat qwen3:8b, judge qwen3:14b): 19 right, 32 partly, 9 wrong. Planted
    contradictions: run1 1/30 (4/30 rescored), rework run2 (t01+t08) 3/6; run2b 0/6 --
    the disagreement check with thinking on answered empty groups; fixed (no thinking, an
    empty answer keeps the group, a plan and its revision are one fact), not re-measured.

    Tests: tests/unit/test_authoring.py, test_document_maker.py (47), test_correlation.py
    (35), test_eval_documents.py, test_chart_text.py, test_summarizer.py, assistant tests;
    e2e test_files.py (make a presentation from the chat, from a file sent, read a set of
    documents together). Ruff and mypy clean on the touched files. The full suite was not
    run for this task yet (paused before it).

    To resume: doc-lab/PROGRESS.md, section "Paused". Request evaluation unchanged:
    337/391, false positives 0.3%.

`Task 7: Skeletons wherever the user waits`

    Why: Ali (2026-11-05): "add skeletal waits everytime the user have to wait".

    A skeleton is grey shapes where the content is about to be, with one soft shine
    crossing them (right to left in Arabic). New widgets/skeleton.py: Skeleton (lines,
    rows, cards, pages, detail; drawn, not built from widgets) and SkeletonCover (laid
    over a pane while what it shows is fetched; clicks pass through). Each stays blank
    for its first 200 ms, so a short wait shows nothing rather than a flash; one shared
    clock repaints them and stops with the last one. Tokens: COLOR.skeleton /
    skeleton_shine (light and dark), METRIC.skeleton_line / skeleton_title / page_thumb,
    MOTION.skeleton_delay_ms / cycle_ms / frame_ms.

    Where:
    - every screen's LOADING state: the progress card over the shape of its content
      (Overview: cards and rows; Documents, People, Import, Search: rows; Templates:
      cards and rows; Export: lines; Chat: lines) -- `loading_skeleton` per screen;
    - a chat answer until its first word, and the chat's reply while the model reads
      an answer to a field question;
    - a chat card while its work runs: the pages of a document being made or a
      correlation report, the rows of an organize plan, lines otherwise;
    - Documents: the detail pane while another document is read, a page of its text,
      the summary while it is written again; Search: the result's page; People: the
      profile; Export: the preview;
    - templates: the drawing while the model drafts or changes it, the real pages
      while LibreOffice draws them; the fill workspace: the reply under the
      conversation, the document while the model writes into it;
    - house style: while the model reads the description; start-up: the window's shape
      under "Opening your library".
    Left as they were: quick actions with no content to come (save, remove, mark as
    reviewed, undo: the button shows it), the import (Tasks running shows it).

    Also: apply_theme skips an object that is no longer a widget while it walks them
    (a full GUI run hit one); the page pictures on chat cards take their border from the
    theme (a hex-free rule the theme tests enforce; from Task 6).

    Tests: tests/unit/test_gui_skeleton.py (shapes, right to left, the delay and the
    clock, the cover, a card's pages, a screen's LOADING, an answer). GUI unit tests:
    519 passed + the 2 theme tests after the border fix (82 passed in tokens, widgets,
    skeleton). Full suite once (unit + e2e, with Task 8): 2742 passed, 1 failed -- the
    CLI's --help needed python-docx (bootstrap -> document_maker -> the renderer, since
    Task 6), fixed in Task 10. Ruff and mypy clean.

    To try it: open any screen (Overview first), select documents one after another,
    ask the chat something, or "make a presentation about ..." and press Make it.

`Task 8: Document skills -- one folder per kind of document, given to the model alone`

    Why: Ali (2026-11-05) pasted a design: "a skill is a folder with a SKILL.md ...
    progressive disclosure ... Qwen writes the content as JSON, Python does the layout".
    The second half the app already did (the model writes a spec under a schema, the
    design engine draws pptx/docx with native charts, totals and numbers checked in
    code); what was missing: the rules of all eleven kinds were in one prompt, the one
    example was a report (shown for memos and invoices too), the model chose the kind in
    the same call, and a new kind needed code. Not taken from the paste: docxtpl /
    weasyprint (the engine already does more) and the ollama package (the app's own
    adapter serves Ollama and llama.cpp).

    New: src/offline_analyzer/skills/<name>/SKILL.md (Agent Skills format: name,
    description, plus kind -- the engine layout --, triggers, length, format, table;
    then the rules and one short example about an organisation in no test brief).
    13: deck, report, proposal, policy, memo, letter, minutes, contract, invoice,
    one_pager, brochure, and two on existing layouts: quotation (invoice), cover-letter
    (letter). skills/README.md says how to add one. services/skills.py: the loader (a
    bad SKILL.md is skipped with a warning, never stops the app), the person's own
    skills from <library>/skills (new names add kinds, a same name replaces the app's),
    and the pick by trigger words in the request line only (notes do not count; the
    first named wins, the longer trigger on a tie).

    DocumentMaker: a request that names its kind (or the kind chosen on the card) gets
    that skill's rules and example alone, its kind fixed in the schema; one that names
    none gets the kinds a line each (description and length) and the model says which,
    as before. The required-table pass reads the skill's `table` (the tuned texts moved
    there word for word; REQUIRED_TABLES is gone). The prompt went from ~7,600 to
    ~5,600 characters for a memo or minutes.
    Chat card "Make a ...": a Type list (the skills, "Any" first), preselected from the
    request; a deck chosen there switches the format to PowerPoint and back. Its format
    now comes from the request before its notes (format_of read the whole brief: three
    of the 100 lab briefs -- minutes and memos whose notes mention "the March board deck"
    -- came out as slides).
    Picking checked on the 100 lab briefs: the right kind 100 of 100.
    Packaging: the skills folder is in the PyInstaller spec.

    Tests: tests/unit/test_skills.py (19: the app's skills load with an example of their
    own kind, bad skills skipped, the person's add and replace, picking incl. Arabic
    and notes, the card's choice fixes the kind and narrows the schema, no kind -> the
    list, a deck skill not used for Word, the skill's table asked for, a deck in the
    notes is no deck); test_document_maker.py (47; two updated: a memo now gets the memo
    example); e2e: the make card names the kind and keeps the format in step.
    Not measured on the model yet: the doc-lab dev set (27 briefs, ~45 min of GPU)
    would compare it with run6 -- left for when the GPU is free.

`Task 9: Shift+Enter starts a new line in every field that takes sentences`

    Why: Ali (2026-11-05): "make shift + enter work on EVERY text field in the app".
    One-line fields take Shift+Enter as Enter: in "Describe the template you need",
    the draft's answers and changes, the house style description, a field's value in
    the workspace and Settings' details, it sent half a sentence.

    Those are now MessageBox (the chat's box): Enter sends, Shift+Enter starts a new
    line, it grows to 5 lines. MessageBox(sends=False) for the house style's header
    and footer text: nothing to send, so Enter starts a new line too (a header of a
    name over an address; python-docx writes the break). Settings: Enter saves the
    detail, as the Save button. Left one-line, on purpose: names (a chat, a template,
    a version, a person), the password, the searches and the command palette, the OCR
    word -- a line break cannot be in them, and Shift+Enter does what Enter does.

    Tests: tests/unit/test_gui_newlines.py (Enter sends and Shift+Enter breaks; with
    nothing to send Enter breaks too; every written field of the window is a MessageBox
    that takes a new line). GUI unit tests of settings, templates, workspace,
    accessibility, tokens, house style: 141 passed; e2e designing, templates, settings,
    writing: 76 passed. Ruff and mypy clean.

`Task 10: The template designer knows Word -- Office skills, and a page limit it keeps`

    Why: Ali (2026-11-05), in the designer: "make the cv one page without losing any of
    the current content and consider the space for new content" -> "done (nothing
    visible changed)"; "the cv is now 2 pages, make it a single page" -> the same. Then:
    "can we add skills for this feature, I want the model to be a Microsoft Office
    expert". The model could only change colours, fonts, sections and fields: there was
    no margin, spacing or length to set, and it cannot see pages anyway.

    - Office skills: src/offline_analyzer/office_skills/ (word, always given: Word's
      styles, page setup, spacing, tables, and how "one page", "compact", "narrow
      margins", "leave space for new content" become the style; cv, cover-letter,
      letter, report, proposal, invoice, minutes, picked by the request's words with
      the Task 8 loader). The person's own in <library>/office_skills.
    - The template style gained margins (normal / moderate / narrow), spacing (roomy /
      normal / compact), pages (a limit) and room (the share of the last page kept
      free); the DOCX builder sets them on the page and Word's styles ("normal" leaves
      the page as before). Compact also puts short fields side by side ("Phone: {{phone}}
      · Email: {{email}}") and drops a "Profile:" line under a "Profile" heading -- every
      field still found by the reader.
    - The page limit is kept in code, by the real pages (LibreOffice + PyMuPDF): spacing
      compact, then moderate and narrow margins, then the text a point at a time down
      to 10 pt; never a word left out. The change list says what it did: "fits on 1
      page: compact spacing", or "fits on 1 page (...) and is 77% full, so the 25% kept
      free for new content does not fit: shorten something to make room", or "still 2
      pages at the tightest look ...". Without LibreOffice: the limit is kept and said
      unchecked.
    - A length in the words is read in code too ("make it a single page" after "the cv
      is now 2 pages" is 1; "صفحة واحدة"; "add one page of references" is none); a later
      change keeps the limit (the model's style is merged over the old one).
    - Found on the way: a length counted as "how many rows" ("2 pages" took the model's
      4/3/3 table rows and made the CV longer) -- _counts ignores lengths now; the CLI's
      --help needed python-docx (document_maker imports the renderer only when writing).

    Checked: the real designer on qwen3:14b drafted a graphic designer's CV on 2 pages;
    the first message made it 1 page (compact, narrow, 10 pt; 8 sections and 11 fields
    kept, 77% full: the 25% room said not to fit), the second kept it. A 9-section CV
    with 4/3/3 table rows: 1 page after the fix (it was 2).
    Tests: test_template_generation.py (+11: lengths from words, margins and spacing set,
    one page by tightening with nothing left out, room / too tight said, a later change
    keeps the limit, no LibreOffice said, the designer gets Word and the kind's skill,
    compact keeps every field, a length is no row count, the page number is no content);
    test_skills, GUI templates, CLI imports: 76 passed; e2e designing, templates,
    files: 67 passed. Ruff and mypy clean.
    Not done: the fill workspace's "Revising" (a filled document) has no page limit yet;
    the same fit could serve it.

`Task 11: Templates are kept while worked on, and every template can be changed by asking`

    Why: Ali (2026-11-05): "when I'm working on a template I need it to be saved so I can
    continue later when I want, and every template is available for modifications as I
    tell the model to remove / add fields". The designer worked in a temporary folder
    ("A draft not saved is let go"), and a template once in the library could not be
    changed by asking: the designer's structure was dropped on save, and a template that
    came as a file never had one.

    - Kept drafts: services/template_drafts.py (DraftStore, <library>/template_drafts/
      <id>/draft.json + draft.docx: what was asked, the structure, the conversation, the
      template it changes). The designer keeps the draft after every change; Templates
      shows "Continue a draft (n)", which opens one as it was left (its conversation
      too), and "Delete a draft". A draft saved to the library is done with.
    - The structure kept: a template the designer made keeps it beside each version's
      file (templates/<id>/v2.structure.json; TemplateService.structure_of /
      keep_structure), so it can be changed again from its structure later.
    - "Modify with the model" (Templates, beside Start a document, and on a right-click):
      the designer opens on the template -- its structure when it has one; else its own
      file, changed in place (templates/docx_edit.py): the model says which fields to
      add (under which heading, after which field), remove or rename
      (prompts/template_edit.md, under a schema), and code makes exactly those changes
      in the DOCX, keeping its look -- markers split over runs, {{placeholders}},
      [brackets], "Label: ____" lines, content controls; a field in a sentence goes
      alone and the list says to reword the sentence; a field in a table is left and
      said ("change its columns in Word"). Saved, it is the template's next version:
      documents started on the old one keep it ("Saved the changes as a new version").
    Checked on qwen3:14b with the fixture templates: "remove the phone and add a
    LinkedIn field after the email" (cv_modern), "take out the date of birth, and add a
    Portfolio link under the contact details" (cv_classic), "I don't need the job source;
    rename the position field to Job title" (cover_letter): each did exactly that, 2-3 s,
    saved as version 2. Found on the way: in that cover letter both fields are in one
    sentence, and cutting back to the line's start took the renamed one too -- fixed
    (a label is a few words and a colon), with a test.
    Tests: tests/unit/test_template_drafts.py (7: kept and opened again after a restart,
    a change stays the same draft, a saved template changed again from its structure as
    version 2, a file template changed in place as version 2, a split marker cut with
    the rest kept, brackets renamed / a control removed / a table left, a field in a
    sentence); e2e test_designing.py (+2: designed, changed, left and continued with its
    conversation; a library template changed by asking and saved as a version); the
    right-click menus list the new entry (it says why when greyed: no model). Unit
    60 + GUI 191 + e2e designing/templates/writing/everywhere 98 passed. Ruff, mypy clean.

`Task 12: An uploaded CV shrunk to fewer pages -- tested, failing, fixed`

    Why: Ali (2026-11-05): "test him if he can shrink a 2 page into [1] page cv".
    Tested on a copy of Ali's library (eval-library), his "CV" template (2 pages, 12
    fields), opened with Modify with the model, asked "the cv is 2 pages, make it a
    single page without losing any content" on qwen3:14b: it FAILED -- a template that
    came as a file had no page fitting (Task 10 fits the designer's structures only),
    so the request went to the field editor, and the model ADDED six sections
    (Education, Experience, Projects ...): 17 fields, still 2 pages.

    Fixed:
    - templates/docx_fit.py: the file itself tightened a step at a time, the real
      pages counted after each (LibreOffice): spacing (space before/after capped, 6 pt
      kept above headings, single lines, empty spacer paragraphs out), moderate then
      narrow margins, then the text a point smaller at a time down to 9 pt. Never a
      word left out; "still N pages at the tightest look ..." when it cannot.
    - A length in the request ("make it one page", "shrink it to 2 pages") is fitted in
      code without asking the model; the limit is kept with the draft (and its kept
      copy), so a later change is fitted again.
    - The model's field changes are taken only of the kinds the request asks for (add /
      remove / rename words, English and Arabic): "remove the phone" can no longer add
      sections. The edit prompt says a length is the app's to do.
    Results (real model, real pages): Ali's CV 2 -> 1 page, tighter spacing, 12 of 12
    fields, 80% full, 7 s. A filled 3-page CV (five jobs, projects, skills ...) -> 2
    pages (tighter spacing, 6 s), then -> 1 page (narrow margins, 9 pt, every line kept,
    25 s) -- dense but readable.
    Tests: test_template_drafts.py (+3: each fit step tightens and keeps the text; a
    file template asked for one page is fitted with no model call; only the changes
    asked for are taken). Template unit and GUI 79 passed, e2e designing/templates 33
    passed. Ruff and mypy clean.

`Task 13: The template builder in the chat, the page in a side bar`

    Why: Ali (2026-11-05): "I was thinking of changing the template builder and
    putting it with the chatbot, like Claude can work on documents with a side bar when
    needed, can we try it". Designing was a full screen of its own in Templates, with a
    conversation column of its own.

    - screens/template_panel.py (TemplatePanel): beside the chat, like the document
      panel (one or the other): the title, Close (the draft is kept), and the
      designer's page side -- Preview and Real pages, the work under way with Stop,
      Extract and Save. The designer (TemplateDraftDialog) is reused with in_chat=True:
      its own conversation column hidden, and what it says comes out through a new
      `reply` signal (its first questions, "here is a first draft ...", what each change
      did, why something failed), said by the chat and saved with the chat.
    - What is typed while it is open goes to it: its description, the answers to its
      questions, a change, "save it"; a request of its own ("export my documents") or
      a question about the documents ("what does the lease say?") goes to the chat as
      ever. A message naming a part of the template ("make the headings dark blue")
      is for the template even when the rules read it as the app's dark theme.
    - Every way in leads there: Templates > Design a template (the menu), the chat's
      "design a template for ..." card ("Design it here"), and Templates' Create with
      the model, Modify with the model and Continue a draft. Saved: the chat says so
      ("Saved X to your templates" / "... as its new version") and the page closes.
      A new chat closes it too; the draft is kept.
    Checked by eye (offscreen shot): the conversation on the left, the template on
    the right; the count line got a row of its own (squeezed one word a line beside
    the buttons at first).
    Tests: e2e test_designing.py now drives the designer through the chat (10: questions
    asked and answered in the chat, changes, preview and real pages, Stop on the page,
    extract and save, kept and continued, a library template changed and saved with
    "save it", a change vs a request, designing from a message); test_templates.py's
    three design tests moved to the chat. GUI unit 242 passed; the whole e2e suite
    187 passed. Ruff and mypy clean.
    Not done: reopening an old chat does not reopen its template beside it (Continue
    a draft does); the old full-screen designer is no longer reachable.

`Task 14: No "You" / "Answer" over the chat's turns`

    Why: Ali (2026-11-05): "no need for (you) (answer) ... the user knows his chat is on
    the right and the left is for the chatbot answers". Each turn now shows its words
    alone; the side says who spoke. The speaker stays the turn's accessible name, so a
    screen reader still says it. Chat, RTL, skeleton, accessibility and layout GUI tests:
    108 passed; checked by eye.

`Task 15: The chat in Claude's design: projects, artifacts, search, AI names`

    Why: Ali (2026-11-05): "i want the same design for the chatbot / add projects /
    change the templates into artifacts / add customization but dont work on it /
    add pinned projects make the left sidebar font smaller / add new and search /
    name chats using ai naming". Chosen with Ali: projects hold chats + files +
    instructions; Artifacts is a list that opens beside the chat (the Templates
    screen stays); only the chat screen changes, the top menus stay.
    What changed:
    - The chat screen: no screen header; a left sidebar (smaller font) with New chat,
      Search, Projects, Artifacts, Customize, then Pinned (pinned projects) and
      Recents. The conversation is a centred column (METRIC.chat_column 780): the
      question a bubble on the right, the answer plain text across the column. The
      composer is one rounded box: attach, the scope chip, the field, Ask / Stop.
      Over the conversation, the chat's name, "in <project>" and Rename.
    - Projects (new tables chat_projects, chat_project_documents; chat_sessions gains
      project_id and title_source; migration 0034): New project, a list (pinned
      first), and a project page: Pin, Rename, Delete (its chats are kept, out of
      the project), New chat in this project, its chats, its instructions, its files
      (Add documents from the library, Remove). A chat in a project searches only the
      project's files and follows its instructions (added to every system prompt for
      that answer only).
    - Artifacts (table chat_artifacts): everything the chats made, newest first --
      templates saved from the panel beside the chat, documents and reports the
      cards made, and kept template drafts. Open: a draft or template opens beside
      the chat; a file opens in its app ("... is not there any more" when gone).
      Remove from the list (the file stays).
    - Search: matches a chat's name or any of its words (%, _ taken literally).
    - AI names: after a new chat's first answer the model names it (prompt
      chat_title.md, ChatNamer: under 60 characters, 10 words at most, no quotes or
      "Chat about"), quietly in the background; a name the person gave by Rename is
      never replaced; failures keep the question as the name.
    - Customize: a page saying it is not built yet (left for later, as asked).
    Checked by eye (offscreen shots): the chat, the projects list, a project page.
    Tests: test_chat_projects.py (11: projects, pin order, chats outliving a project,
    search, AI name vs a rename, artifacts, the namer's cleaning, instructions for one
    answer only); test_gui_chat_claude.py (7: the sidebar and its pages, Search, a
    project chat's files and instructions, the AI name once, artifacts opened, a
    template saved from the panel and a kept draft listed, Customize). GUI unit + the
    chat/templates/files/everywhere e2e suites: 342 passed. Ruff and mypy clean on
    what changed (5 old line-length findings in scripts/extract_ui_strings.py,
    test_pdf_forms.py and test_project_service.py, from 2026-11-03, left as they are).
    Full suite: run with Tasks 16-17 (see Task 17).
    Not done: Customize itself; a project's own artifacts view; dragging a chat into
    a project (a project chat is started from its page).

`Task 16: Files of every kind from the chat; delete, change, rename; asking when unclear`

    Why: Ali (2026-11-05), with two screenshots: "make the model send files directly,
    all kinds of files. if i need an md file it sends me. it should recognize what i
    want create, delete, modify, add etc. if something is not clear for the model let
    it ask". The screenshots: "send me a word document that has the selected document"
    asked which document; "the politics one" and "send it as a word document" were
    answered "I can't send files directly"; six template names on one row were cut off
    at both ends; the chat's name was cut short with the row empty. Chosen with Ali:
    delete takes a document out of the library only (the file stays); a change makes a
    changed copy (the original is never touched).
    What changed:
    - Files of every kind: a library document is sent as itself, or as PDF, Word,
      Markdown, text, a web page, its tables as Excel or CSV, or slides made from it
      (services/file_formats.py: everything goes through Markdown). Sent at once into
      Downloads -- no "Save to Downloads" click -- with Open, Show in folder and Save a
      copy in…. "The selected documents" are the ones ticked in Documents or Search.
    - Answers as files: "give me 7 facts about lebanon in a word file", "summarize the
      minutes and send it as markdown" -- the answer is written, then saved in that
      format under it; "save it as markdown" / "the last response as an .md file"
      saves the last answer. Every answer's system prompt now says the app sends,
      changes, renames and removes files, so it never again says it cannot.
    - Delete (DELETE_DOCUMENT): "delete the lease", "remove the invoice from my
      library", "ok delete it", the selected ones -- a card, Remove from library or
      Cancel; the file stays where it is. "remove the last paragraph from the minutes"
      is a change, not a delete.
    - Change (EDIT_DOCUMENT, services/document_editor.py): the model gets the
      paragraphs numbered and returns edits (replace / insert after / delete), not the
      document; code applies them, so every other paragraph is the same word for word,
      and a Word file keeps its look (changed in a copy of itself). The card lists what
      changed, and figures in the new text that neither the document nor the request
      has, to check. "edit my board minutes" alone asks "What should I change in ...?";
      an unclear change ("make it better") is asked about by the model.
    - Rename (RENAME_DOCUMENT): done at once, with Undo; the file keeps its own name.
    - Asking (CLARIFY): a document named with no action ("do something with the lease",
      "the loan offer file") gets "What should I do with ...?" and buttons (Open it,
      Send it to me, Summarize it, Change something in it, Rewrite it cleanly, Remove
      it from the library); the model may ask its own question with choices when it
      cannot tell. A button sends its request as if typed.
    - Follow-ups: "the politics one" after "Which document should I send?" sends it;
      "yes this one, wrap it up and send it as a word document" sends the document the
      last reply named; "change the date to 4 April" after "What should I change in
      ...?" changes it.
    - The two screenshot glitches: choice buttons wrap onto more lines, each as wide as
      its words (a very long name ends in "…", whole in its tooltip); the chat's name
      has the rest of the row (the project's name now goes before it, "Project /").
    Measured (scripts/eval_requests.py; FP = false + wrong actions over the cases):
    the 391 cases before: rules 0.3%, model (qwen3:8b) 0.8%. With 53 new cases written
    for this (444): rules 0.2%, all 53 right, no case that passed now failing. The
    model's first run after: 1.6% -- it asked about "make it shorter" and "add more
    detail to your answer" (the last answer, reworked) and read "write the key dates of
    the lease to a text file" as an export; fixed (it asks only about a document named
    or a first message; an answer asked as a file is never the model's to read).
    Tests: test_files_every_kind.py (17: Markdown from Word and from a PDF's broken
    lines, text and web page, each format sent, tables to Excel/CSV and none said so,
    an answer in each format, a Word file changed in a copy keeping the rest, a PDF
    changed into Word, an unclear change asked about, an edit outside the document
    dropped); e2e test_files_every_kind.py (Markdown sent at once, delete after a yes,
    Cancel, rename and Undo, a change with what changed, a change with nothing said, an
    unclear request and a button, an answer as a file, the selected documents);
    test_gui_chat_claude.py (buttons wrap and keep their words; the chat name's row).
    Updated: the two send e2e tests (no Save to Downloads click), a PDF sent as Word.
    With the real model (qwen3:14b, the template model), on a small lease: "change the
    tenant name to Ali Mansour" changed both places it appears (20 s); "remove the
    deposit paragraph" removed it (2 s); "add a sentence at the end saying the tenant
    may not sublet" added it last (2 s). Put right on the way: "add a section about
    late payment before the signature" first went to the start with the title
    "heading" -- now a worked example in the prompt, a title like "heading" dropped,
    and the section is a Heading 2 and its paragraph just before the signature (4 s);
    "make it better" wrote for 7 minutes, then blanked every name, date and amount --
    now the reply is capped (2,048 tokens), a replacement that blanks the document's
    facts is dropped unless blanks were asked for, and "make it better" is asked
    about ("What should I change in ...?").
    Not done: Arabic catalog entries for the new sentences; deleting a template or a
    chat from the chat; an old .doc file is sent as it is, not as .docx.

`Task 17: Full access onto actions (Ali's task 1)`

    Why: Ali (2026-11-05), with a screenshot -- "send me the last response as an .md
    file" sent the contract the answer was about: "task 1: i want the model to have
    full access onto actions, for example: change the text of that specific document,
    change the category, organize this document's content, change into dark mode,
    change language, etc."
    What changed:
    - "The last response as an .md file" saves the last answer, also when the reply
      named a document (the path that picks from the last reply now asks too).
    - "That document" / "this document": the one the conversation named, else the one
      the chat is about -- "Only <document>", or the one document selected while the
      scope is the selected documents (Assistant.plan's `focus`). "change the text of
      that document: ..." makes a changed copy of it (Task 16's change).
    - Categories (SET_CATEGORY): "change the category of the lease to Contract",
      "move the invoice to the Report category", "the loan offer is a letter, not a
      contract", "classify it as an invoice" -- done at once with Undo; a category the
      library does not have yet is made, and said. "the lease is a good deal" and
      "this contract should be cancelled" stay questions.
    - "Organize this document's content", "organize the content of the board minutes":
      that document rewritten into a clean structure (the existing rewrite), not the
      library filed into folders.
    - Settings at once, with Undo: "change into dark mode", "switch to Arabic";
      "change language" alone asks which, with a button for each.
    - Any of the app's commands by its name (RUN_COMMAND): every menu entry and the
      Ctrl+K list ("check health again", "show me the tasks running", "new chat"),
      run as Ctrl+K runs them; the model can pick one too.
    - The model's questions: only about a document named, or a first message -- not
      "update me on the lease", "add more detail to your answer" or "make it shorter"
      (measured: it asked about all three).
    Measured (scripts/eval_requests.py, 459 cases with 15 new for this): rules 406
    right, FP 0.2%, no case that passed now failing. Model (qwen3:8b): on the 391 cases
    from before Task 16, 341 right (338 before), 3 false or wrong actions (3 before);
    on the 68 new cases, 66 right and the last 2 (the model's questions above) fixed
    since -- with them, 8 of 8 rechecked right, among them an old false action
    ("رتّبلي الجواب بجدول" read as organize).
    Tests: e2e test_files_every_kind.py (a category changed and undone, "this
    document" being the chat's own, a command run by its name); test_settings.py (dark
    theme at once and Undo; "change language" asks which; Arabic at once).


`Task 18: Answers from general knowledge, not only from the documents`

    Why: Ali (2026-11-05), with a screenshot -- "create me a word document listing 7
    facts about lebanon" offered the templates: "sometimes the response is as showed,
    and sometimes its 'not in documents' let the model answer on general knowledge not
    just trapped inside the documents".
    What changed:
    - When the documents do not answer a question, the chat says so and then answers
      from the model's own knowledge, saying that is where it comes from (prompt
      chat_general.md; ChatService(general_knowledge=True)); the answer streams after
      the sentence. A question only the person's files could answer ("when does my
      lease end?") is said to be one, without a guess.
    - A general question routed as conversation gets a full answer, not "I'm here to
      help with your documents" (chat_conversation.md).
    - "create me a word document listing 7 facts about lebanon", "make me a pdf about
      the history of beirut": no template of theirs is that -- the answer, written and
      saved as a Word file or PDF (Task 16's answer as a file). "write a word document
      about my internship" still starts the Internship report template.
    With the real model (qwen3:8b), the documents a lease: "give me 7 facts about
    lebanon" -> "not in your documents", then seven facts (5 s); "what is a security
    deposit in a lease?" -> a general answer (3 s); "when does my lease end?" -> it
    cannot know without the document (1 s; it first added how to ask for a file --
    the app's abilities are no longer told to this one call).
    Measured: request set 462 cases, rules 409 right, FP 0.2%, no case that passed now
    failing.
    Tests: test_chat_general.py (5: said then answered, streamed as kept; an answer
    from the documents kept; a files-only question stays not found; documents only
    when asked; the sentence known in each language); test_chat_service.py's
    not-found test reads the answer's call.
    Seen, not changed: an Arabic general question ("ما هي عاصمة لبنان؟") was answered
    rightly but cited an unrelated lease passage -- the citation check is older than
    this.

`Task 19: A message that means nothing is asked about; a chat is named once it has a subject`

    Why: Ali (2026-11-05, task 1): "if i type anything not understandable it gives me
    this response [not in your documents] and saves the name as the first file it
    reads. when i say hello ... it also names the chat as lease ... i want the model to
    think and reask about anything unrecognizable".
    What changed:
    - A key mash ("dhajkhdasjkdhajkhdkasd", "asdfgh", "jfjfjfjf") is answered with a
      question back -- "I didn't understand ... Could you say it another way?" -- in
      the question's language, and nothing is searched (ChatService: looks_unclear).
      Only the plain signs count, so a word is never read as a mash: longer than any
      word, no vowel at five letters or more, seven consonants in a row, or the home
      row with hardly a vowel. 33 samples checked: "strengths", "rhythm",
      "knightsbridge", "catchphrase", "brb", Arabic and sums all words.
    - The naming: "Lease rent for 2024" was the naming prompt's own example, which the
      model copied for "hello". The example is gone, the prompt says a chat with no
      subject yet has no name, and a name must hold a word of the conversation. A chat
      not named is tried again after its next answer, from that exchange.
    Tests: test_chat_general.py (a key mash asked about, nothing searched; words and
    mashes told apart); test_chat_projects.py (a name not made of the chat is refused;
    a greeting is not named); e2e: "hello" stays unnamed, then the chat is named from
    its next question.

`Task 20: A file the chat makes is named by the AI, with no title from the request`

    Why: Ali (2026-11-05, task 2): "when i tell the model to create a word document i
    dont want it to put my request as the title ... it should name the file as an ai
    generated logical name" -- the file was "The longest document in your collection is
    _trainplan_, whic.docx".
    What changed: an answer saved as a file is named by the chat's namer from the
    question and the answer ("Indemnity clause summary.docx"), else its first heading
    or first words; the Word file and the PDF have no title of their own on the page.
    Tests: e2e test_files_every_kind.py (named by the AI, the request not its title).

`Task 21: The file beside the chat, with Download at the top`

    Why: Ali (2026-11-05, task 3), with a screenshot of Claude: "when creating a
    document or anything show it on the right with a top button for download".
    What changed:
    - Every file the chat makes -- an answer as a file, a document sent in a format,
      a changed copy, a rewrite, a restyled copy, a document made, a report -- is made
      in the app's own folder (data/chat_files) and shown on the right at once
      (screens/file_panel.py): its name and kind ("Document · DOCX"), Download (into
      Downloads, never over a file there), Save in…, Open (in its own app), close. A
      PDF and an office file show their pages (through LibreOffice for all but a PDF;
      a Word file shows its words when there is no LibreOffice); Markdown, a web page
      and text show as they read.
    - The card under the answer holds the file's chip: its name, kind and Download; a
      click shows it on the right. The cards' buttons say what they do now: "Rewrite
      it", "Restyle it", "Make it", "Approve and make it", "Analyse and write the
      report" -- no "Save to Downloads".
    - The Artifacts page shows a file beside the chat too.
    - Source links under an answer are cut short with "…" in a narrow column: beside a
      file, a 60-character title pushed the conversation past its edge.
    Checked by eye (offscreen shots): the chat on the left, the file on the right.
    Tests: e2e test_files_every_kind.py (Markdown shown in the panel and Download puts
    it in Downloads); test_files.py (a document sent: made, shown, downloaded); the
    rewrite, restyle, make, report and approve tests press the new buttons;
    test_gui_chat_claude.py (an artifact opened beside the chat).

`Task 22: The file's card stays with the chat`

    Why: Ali (2026-11-05, task 4): "when restarting i dont want this rectangle to be
    gone keep it. and when its pressed it goes to the right".
    What changed: each file is kept with the answer that made it (migration 0035:
    chat_artifacts.message_seq); a reopened chat -- after a restart too -- shows the
    file's chip under that answer, and a click shows it on the right.
    Tests: e2e test_files_every_kind.py (the chip back after the chat is reopened, and
    a click shows the file).

`Task 23: Everything made in the chat, changed by asking, kept in Artifacts`

    Why: Ali (2026-11-05), with a screenshot -- "create me a word document greeting ali"
    answered "Shall I start a CV?" twice: "i want the old logic COMPLETELY GONE i working
    on a new logic where everything is in the chatbot. i can modify with the model as
    much as i want while talking in the chatbot. but the skill is still the same and
    everything is saved in the artifacts". Earlier the same day: remove the Templates
    tab, every document made in Artifacts, shown as Claude shows them; every artifact
    can be renamed (chosen with Ali). The template screens themselves are taken out by
    another session working with Ali (the fork), in step with this one.
    What changed here:
    - Making: a document asked for -- "create me a word document greeting ali", "write
      a CV", "a template for meeting minutes", "a word document listing 7 facts about
      lebanon" -- is written by the model at once with the skill for its kind (the
      skills as before), drawn, shown on the right and kept in Artifacts; no template
      is asked about, nothing to confirm. "What templates do I have?" offers what it can
      write, a button each. A list filled or a file kept as a template is answered in
      words. The request reader's own reading is unchanged (the labelled set measures
      it); the chat acts on it the new way.
    - Changing by asking (CHANGE_ARTIFACT): while a document is open in the chat -- the
      last made or changed, or one opened from Artifacts, or the newest of a reopened
      chat -- "make the title blue", "change Ali to Sara", "add my phone number at the
      end", "translate it to arabic", "now as a pdf" change it. A document the model
      made is written again from its own spec, kept beside it, changed -- words and look
      alike (DocumentMaker.revise, prompt document_revise.md); any other file has its
      words changed (Task 16's editor). Each change is the next version ("Greeting v2",
      "v3"); the one before stays under its own answer, and Artifacts shows the newest.
      A cover the change does not name stays as it was; a new document is dated today
      unless the request gives a date. The app's settings and the library keep their
      meaning: "change the theme to dark", "send me the lease as pdf", "rename the loan
      offer ...", "delete the lease".
    - Artifacts (screens/artifacts_gallery.py): every file the chat made, as cards with
      a picture of the first page (drawn once and kept; a file with no picture shows its
      first words), its name, kind and when; All / Documents / Presentations /
      Spreadsheets; search by name; Make something new (Word document, Presentation,
      PDF -- a chat begun with the request); a card's ⋯ renames it (its file too) or
      deletes it; a click shows it on the right, the document the chat changes next.
    With the real model (qwen3:14b): "create me a word document greeting ali" -> a
    letter (11-25 s); "make it blue and add a line inviting him to dinner on Friday" ->
    v2, the blue theme and the line (11 s); "change Ali to Sara" -> v3, every place
    (11 s). Put right on the way: the first version was dated "10 January 2025" and the
    change added "Your Organization".
    Measured: request set 462 cases, rules 409 right, FP 0.2% (2 of my Task 18 cases
    relabelled make_document: under the new logic the model makes those).
    Tests: e2e test_files_every_kind.py (a document made in the chat and changed by
    asking: no CV asked, v2 shown, Artifacts the newest only); test_gui_chat_claude.py
    (Artifacts as cards, filters, a click shows it and makes it the one changed next;
    Make something new begins the request); test_files.py's make tests written at once.
    Not done: the model's subtitle on a greeting can still read oddly ("A warm welcome
    from You").

`Task 24: The old template logic gone from the app`

    Why: Ali (2026-11-05): "i want the old logic COMPLETELY GONE ... everything is in the
    chatbot. i can modify with the model as much as i want while talking in the chatbot
    ... everything is saved in the artifacts". Chosen with Ali: out of the app with its
    screens' code (the template engine -- services, storage, command line -- stays,
    unused); the template designer goes too; the library's templates and the documents
    filled from them are not shown in Artifacts. Done beside Task 23 (the new logic, by
    the other session): this task is the removal only, the two split by file.
    What went:
    - The Templates tab: its menu (Write a document, Design a template, Template library,
      Fill from a list), File's Import a template, the Templates screen
      (screens/templates.py) and the document workspace (screens/workspace.py), and the
      app reopening on the last template document at start.
    - Beside the chat: the template designer (template_panel.py, template_draft.py) and
      the panel of a document filled from a template (document_panel.py) with its
      questions asked one by one.
    - The chat's template cards: write from a template, design one, list, extract, add a
      file as one, fill from a list, approve and send a document made from one.
    - Settings' Your saved details tab (the facts offered to template documents).
    - The old Artifacts list (drafts and saved templates); Task 23's gallery replaces it.
    What stays: the chat's menu has Artifacts; "templates" goes there too. The screens
    keep their keys (the chat Ctrl+9, Settings Ctrl+0; Ctrl+7, Templates', is free). The
    Overview's third card says "Make a document" and opens the chat.
    Tests: deleted test_gui_templates.py, test_gui_workspace.py and e2e test_templates.py,
    test_writing.py, test_designing.py, and 33 old-screen tests in 20 engine test files
    (their engine tests stay); test_gui_shell.py checks the Templates tab is gone and the
    keys held; test_gui_newlines.py, e2e test_everywhere.py updated. Passed: the chat,
    shell, screens, accessibility, skeleton, newline, RTL and settings tests and e2e
    everywhere, settings and ask (236); the trimmed engine files (224). Ruff and mypy
    clean on src. The full suite runs after Task 23 is finished.

`Task 25: Styled or plain, asked before a document is made`

    Why: Ali (2026-11-05): "before creating any document the model should ask the user
    about the style type ... or if the model should use the house style. keep normal
    styling, just ask if the model should style or keep it unstyled before starting".
    What changed:
    - Asked to make a document with no look said ("create a word document greeting
      Ali"), the chat asks first: "Should I style it, or keep it plain?", with Styled,
      In my house style (only when a house style is set up) and Plain, no styling. A
      button answers as typed words would, so "plain please", "keep it simple", "yes",
      "use my house style" or a look described ("blue and modern") answer it too -- the
      look described goes with the request. A request that says its look ("a plain
      Word document", "in my house style", "a styled presentation") is made at once.
    - Styled: the design engine, as before. House: the design, then the house style on
      the Word file (and on the Word file a PDF is made from). Plain: Word's own look --
      the words, headings, lists and tables written with Word's styles; a deck has no
      plain form, so it is drawn in the least coloured theme.
    - The look is kept beside the document's spec ("<file>.style"), so a change by asking
      (v2, v3) keeps it, unless the change asks for another ("make it styled").
    - Said with a document open, "plain" answers the question about the new one; it is
      not a change to the open one.
    Tests: test_document_style.py (18: the look said in a request, each answer, a look
    described, the open document left alone, a question in between read as it is;
    plain has none of the design's colours, styled has them, the house style put on the
    Word file, a change keeping the look or switching it); e2e test_files_every_kind.py
    (plain typed as the answer, kept through a change); the make tests answer "Styled".
    Request set: 409 of 462, FP 0.2%, unchanged.

`Task 26: The house style put on a document from the chat`

    Why: Ali (2026-11-05), with a screenshot: "convert it into my house styles" answered
    "Done: House style." (the menu command ran) and "convert the document styling into
    my house styles" sent him to Settings to choose Word files -- "this restyle can be
    applied to an artifact ... after pressing restyle: from artifacts or choose file
    from device".
    What changed:
    - "convert it into my house style(s)", "use my house style on it", "apply our house
      style", "make it look like my other documents": a restyle -- not the House style
      command, and with a document open not a change the model writes. "change my house
      style to Calibri", "make my house style blue" still change the style itself.
    - With a document open beside the chat, it is put in the house style at once as its
      next version (v2, v3 ...): a document the model made is drawn again from its spec
      in the house style, so it can still be changed by asking (and keeps the house
      style through those changes); any other Word file is copied and styled. Shown on
      the right, kept in Artifacts; the version before stays.
    - With nothing open: "Which document should I put in your house style?" -- From
      Artifacts (its Word documents, each a click) or Choose a file from this computer.
    - A document the request names ("apply my house style to the board minutes") is
      styled at once as before, now shown beside the chat.
    - Asked for, the house style is put on whether or not it is on for every document
      (HouseStyles.put_on); "In my house style" chosen before a document is made does
      the same.
    - "create me a plain word document greeting Ali" is a document to make: words of
      look and format between the verb and "document" no longer hide it.
    Tests: test_document_style.py (+10: a made document restyled as its next version,
    any Word file copied and styled, only Word takes it, the requests read as restyles,
    the house style itself not); e2e test_restyle_in_chat.py (the open document, one
    from Artifacts, a file from this computer); test_settings.py's restyle by asking and
    test_files.py's restyle test updated. Request set: 409 of 462, FP 0.2%, unchanged.

`Task 27: A change asked of a document actually made`

    Why: Ali (2026-11-05), with a screenshot, "nothing changed": "unstyle it" was answered
    by the chat model with "Putting ... v3 in your house style" (nothing was made);
    "make the headers black and the font times new roman" made "v4 (2)" -- from v3, not
    v4 -- with nothing changed, because the model was asked to change the look and the
    document's spec has no place for fonts or colours.
    What changed:
    - Fonts and colours asked for ("make the headers black", "the font Times New Roman",
      "make the title blue", "the text dark grey", "size 12") are read by rule and put on
      the Word file or deck in code -- the headings' and body styles and the runs that
      carry their own font or colour. No model call when only the look changes.
    - The look is kept beside the document (.specs/<file>.look.json) and put on again
      with every later version, so a later change of words does not lose it; restyling
      in the house style keeps it too. A PDF gets it on the Word file it is made from.
    - "unstyle it", "remove the styling", "strip the formatting": with a document open,
      a change to it -- the next version drawn plain, in code.
    - The next version is numbered past the last one there: v3 -> v4, or v5 when a v4
      was made meanwhile; never "v4 (2)".
    - A change typed while a version is still being made waits for it (a toast says so)
      and then goes to that new version, not the one before.
    - The chat model is told it changes nothing itself: it never writes "Putting ... in
      your house style" or "Done"; a change that reached it as a question gets "say it
      again as a change".
    Tests: test_document_style.py (black headings and Times New Roman put on without the
    model, the look kept through a change of words, unstyle drawn plain, the version
    number past the last, the open-document readings); e2e test_restyle_in_chat.py (a
    change held while a version is made, then sent to it); test_files_every_kind.py
    ("make the title blue" put on in code, no model call); test_library.py's starting
    cards: "Write a document" asks styled or plain and offers no templates (left over
    from Task 24, found by this round's e2e run). E2E 139 passed. Request set: 409 of
    462, FP 0.2%, unchanged.

`Task 28: The document builder upgrade -- templates made, filled and edited in place`

    Why: Ali (2026-11-05), the mission brief: make the model-guided builder excellent at
    creating clean templates, filling them accurately, and editing documents as often as
    asked while always knowing what the document is now; "make it a one page cv" did
    nothing useful (reproduced: the CV was drawn as a report over 3 pages, and the model
    "fitted" it by deleting 19 of its 22 blocks, into a second file "v2").
    What changed (full detail in docs/upgrades/01_UPGRADE_REPORT.md):
    - src/offline_analyzer/builder/: one structured state per document (sections,
      fields, typography, page layout), 32 edit operations applied by code, rules that
      read most requests without the model, the model for the rest (one skill per job:
      TEMPLATE_CREATION, TEMPLATE_FILLING, DOCUMENT_EDITING, LAYOUT_AND_FIT), JSON
      repair and retry, a measured fit-to-pages (LibreOffice; spacing -> one-line lists
      -> margins -> font >= 9 pt -> shorter wording, never deleting), 11 plain library
      templates, filling checked against the sources (nothing invented), undo / redo /
      change log kept beside the file.
    - Every change in place, for every document the chat makes: no v2, no copies; one
      Artifacts entry per document. The maker's documents too (undo, change log, fit).
    - The chat: templates and CV-like documents go to the builder; with a built
      document open, its own rules decide what is a change to it ("undo", "tighter
      spacing", "I also worked at Zain") before the assistant's.
    Tests: tests/unit/test_builder_*.py (create, fill, edit-styling, edit-structure,
    fit, chains, in-place, export, routing; 100+ each), tests/e2e/test_builder_in_chat.py;
    old version-expecting tests updated to in place. Model evaluation:
    scripts/eval_builder.py (888 cases, real qwen3:14b + LibreOffice): run 1 95.0%,
    run 2 99.0%, run 3 (final code) 888/888. Full suite: 3,885 passed, 1 skipped.
    Details in docs/upgrades/02_TEST_REPORT.md.

`Task 29: Arabic templates and documents, right to left for real`

    Why: Ali (2026-11-06): "i want to make a proposal template and i want to test its
    arabic results only". Checked before his test: the Arabic proposal template was drawn
    on the left (Word and LibreOffice already swap left and right in a right-to-left
    paragraph, and the drawing swapped them again), its tables ran left to right, its
    placeholders showed as "{ {project_title} }"; filled from Arabic details, 2 of 3
    timeline rows were lost (the model wrote "ديسمبر" for "كانون الأول" and the check
    took it for invented; a row with one cell missing was dropped whole) and the file
    was named "Project proposal template - ...".
    What changed:
    - Arabic drawn from the right: the alignment, tables (first column on the right,
      the two-column layout's side column too), placeholders kept left to right, in Word
      and HTML.
    - Months compared by number in Lebanese, Egyptian/Gulf and English names, and kept
      as the person wrote them; Arabic words compared without diacritics, alef / ya / ta
      marbuta variants, or "ال/و/ب/لل" in front.
    - A table row keeps the cells that were filled (the empty one blank); values copied
      at temperature 0; a filled document is named in its own language, without
      "template".
    - "proposal template in arabic" / "بالعربي" makes an Arabic template; "قالب مقترح
      مشروع", "proposal template" -- a template named without a verb -- are made, not
      answered.
    Tests: tests/unit/test_builder_arabic.py (26); all builder suites pass (1,180).
    Checked with the real model: the Arabic proposal filled in 19 s, every fact, months
    as written, "next steps" left out (not given).

`Task 30: Documents written whole, at once, like ChatGPT`

    Why: Ali (2026-11-06), screenshots: "arabic proposal for a politics conference about
    lebanese problems with israel" was answered in words ("I couldn't find the answer in
    your documents. From general knowledge: ..."); a vague proposal came back as an
    invented "$120,000 digital literacy" project (the old maker); "fill it now in arabic
    in my idea" asked "Styled or plain?" again and lost the idea. "too bad user
    experience / too bad ai model / too bad always questioning for styled or not" -- and
    a ChatGPT conference proposal: "i need such level of experience".
    What changed:
    - Never asked "Styled or plain?": the look said in the request, else the last one
      chosen, else plain; "make it styled" / "use my house style" after.
    - A document named without a verb ("arabic proposal for ...", "a cover letter for
      ...", "مقترح مشروع عن ...", "report on Q3 sales") is made; a request that points back
      ("in my idea", "it") carries what was said before in the chat.
    - Draft mode (builder, DOCUMENT_DRAFTING skill): proposals, reports, letters, memos,
      anything not CV-like are written whole -- tailored sections, real content, neutral
      tone -- with [brackets] for who / when / where / how much not given; a number
      the request does not have becomes "[...]"; Arabic in Arabic script (a Hebrew word
      fixed, English words taken out of Arabic headings); "the date is ..." fills a
      bracket. CVs, cover letters, invoices, certificates, minutes, internship reports
      are still filled from facts, copied exactly.
    - The builder makes every document but slides and what asks for charts (the maker).
    - A file finished after its card was closed (New chat while writing) is kept in
      Artifacts instead of raising an error.
    Checked with qwen3:14b: the Arabic and the English conference proposals, 9-10
    sections, 240-340 words, about 30 s each, brackets for the organizer, date, venue,
    budget. Tests: tests/unit/test_builder_draft.py (+ routing, Arabic); the style
    question's tests now check it is never asked. Request set: 409 of 462, FP 0.2%,
    unchanged (gate passes).

`Task 31: A document translated whole; each paragraph in its own direction`

    Why: Ali (2026-11-06), screenshot: "... fill in arabic" on an English proposal left it
    half translated (the model tried find-and-replace, piece by piece; most failed), left
    to right, and the card listed every raw operation -- "ltr and rtl / also its not all
    arabic".
    What changed:
    - "translate", "in arabic", "make it arabic", "بالعربي", "ترجم", "in english": one
      operation that translates every piece of the document in batches ({{fields}},
      [brackets] and numbers kept), then switches the whole document's language and
      direction. Tried with qwen3:14b: an English proposal, 44 pieces, 31 s, nothing left
      in English.
    - The list number the model put in front of each piece ("5. مقدمة") is taken off (also
      for rewording and shortening).
    - Each paragraph is drawn in its own direction: Arabic right to left, English left
      to right, whatever the document's language.
    - The reply says at most three changes and counts the rest; failures are counted,
      not listed.
    - "font Georgia, font size 11, tighter spacing, margins 1.5 cm" is four settings
      (it set the margins to 5 cm: the first number in the sentence); a translation is
      not taken for lost content because Arabic is shorter.
    Tests: tests/unit/test_builder_translate.py; all builder suites pass (1,214).

`Task 32: "make it full arabic" -- any way of asking is one whole translation`

    Why: Ali (2026-11-06), screenshot "STILL TOO BAD ?": the document's log showed "make it
    full arabic" -- the rule knew "make it arabic", so the word "full" sent it to the
    model, which again replaced the headings only (English body, left to right).
    What changed:
    - Arabic (or English) named as the document's language, in any words ("full arabic",
      "all in arabic", "arabic please", "كله بالعربي"), is a translation; "add Arabic to
      languages", "I speak Arabic", "arabic proposal for ..." are not.
    - The model knows the translate operation (DOCUMENT_EDITING), and three or more of its
      replacements into Arabic are turned into one whole translation.
    - A translated piece with Chinese, Hebrew, Cyrillic... in it (qwen3 wrote "经历了" in an
      Arabic line) is asked again; what is still foreign after that is taken out; drafts
      are cleaned the same way.
    Checked with qwen3:14b: the English conference proposal, "make it full arabic": 47
    pieces, 32 s, nothing left in English, right to left. Tests: all builder suites
    pass (1,230).

`Task 33: Real Arabic evaluation -- 16 real documents vs simple prompts, then the fixes`

    Why: Ali (2026-11-06): "make real evaluation get 10-20 real documents in arabic about
    proposals and templates and articles and make simple prompts for our model for same
    ideas compare and evaluate".
    How: 15 real Arabic references (Iraq MoP NGO form, Bahrain research proposal, CEOSS
    call, World Bank and UNDP forms, Saudi board minutes, a letter page, a CV template,
    5 Arabic Wikipedia articles) in doc-lab/arabic-real/refs; 16 simple prompts
    (cases.json); each made through the chat's path (rules, then the builder with
    qwen3:14b) by scripts/eval_arabic_real.py; three independent judge agents scored
    each against its real document (1-5, fixed rubric), before and after the fixes.
    Result: made in the chat by the rules 4/16 -> 16/16; judges' mean overall 2.19 ->
    2.75 (7 better, 9 same, 0 worse). Report: docs/upgrades/06_ARABIC_REAL_EVAL.md.
    What changed:
    - Routing: a template / form / استمارة named first is made at any length; article,
      essay, call, study are documents; "مقترح منحة صغيرة لتعزيز ..." reads as "for".
    - A template asked for a particular use is designed for it (not the library's
      general one); Arabic requests design Arabic templates; Arabic replies and names.
    - The design schema asks for "repeat" before the items (Qwen ran on in the name and
      left sections empty); content put where its section kind draws it.
    - Articles 800-1000 words (asked again under 600), facts kept, no empty byline or
      sources; per-kind drafting structures (applicant's grant proposal, call for
      proposals, article ...).
    - Clean Arabic: Thai, Greek, Indic ... taken out too; headings left whole when an
      English word is removed; Arabic commas; signature lines on the right.
    Still weak (in the report): templates thinner than real forms, letter formulas,
    board-minutes specifics, generic articles. Next: a real Arabic template library,
    section-by-section articles, Arabic labels for fields.
    Tests: tests/unit/test_builder_arabic_real.py (45); full suite 4,005 passed, 1
    skipped; builder/render/Arabic tests again after the last clean-ups: 1,366 passed;
    request benchmark unchanged (FP 0.2%).

`Task 34: Evaluation runs saved in the app, to look through in the chat`

    Why: Ali (2026-11-06), screenshot of the Chat screen: "i want the tests to be saved on
    db level and i can view them here".
    What changed:
    - offline_analyzer/evaluation/app_chats.py: a run saved as one project of chats in
      the app's database -- per case the prompt, the app's reply with the file it made
      under it, then the evaluation (judges' scores before/after, verdict, what is
      missing or wrong, measurements) with the real document under it; a summary chat
      on top. The same name saved again replaces that run's chats.
    - scripts/eval_to_app.py: reads a lab folder (cases.json, the run's metrics and
      files, the judges' JSON) and saves it into the database Settings points at (or
      --db).
    - Their files are artifacts of kind "evaluation": shown in their chats, not in the
      Artifacts gallery.
    Done: "Evaluation: Arabic real documents" (16 cases + summary) saved in
    eval-library's database, after a backup (doc-lab/backups/) and a trial on a copy.
    See it under Chat > Projects (or Recents; restart the app if it was open).
    Tests: tests/unit/test_eval_app_chats.py (3); the chat-project tests and the e2e
    files/builder/restyle tests pass.

`Task 35: Styling any template or document by asking -- English and Arabic`

    Why: Ali (2026-11-06), screenshot of "make the headers black" on his template
    answered "Say which field to add, remove or rename": "more enhancements and checks
    and testing needed also i want to be able to edit template and document styling by
    prompts".
    What changed:
    - One look grammar: the builder's rules. builder/look_words.py says Arabic look
      requests again in their English («اجعل العناوين سوداء» -> "headings black»,
      «وسط العنوان», «الخط Arial حجم 12», «هوامش ضيقة», «تباعد الأسطر 1.5» ...), so the
      builder does them itself (they were the model's to guess).
    - Any Word file's look changed in code (templates/word_look.py): fonts (every
      script), sizes and steps, heading/text/table-header colours, alignment (right to
      left written as Word reads it), line spacing, margins, page size and orientation,
      bold and italic; headings made bold by hand found too; words and {{fields}} never
      touched. house_style.look_of reads a request into it; look_said says what changed,
      in Arabic when asked in Arabic.
    - The chat: a look said with a document open changes it (any Word file now, not
      only the builder's); "make the headers of my cv template black" / "change the
      font of the lease to Arial" style a working copy of that template or document
      beside the chat (theirs untouched), a template's copy kept as its new version by
      a button; "modify the cv template" opens it to change; "modify a template" and a
      look with nothing open ask which. Undo and "what did you change?" work on them.
    - Builder fixes found on the way: body-text colour (it recoloured the headings);
      "font Traditional Arabic" translated the document; "make the second section bold"
      bolded everything; "font Times New Roman 11" lost the size; a word check in the
      page-fit rule had a control character for \b (never matched).
    Checked: scripts/eval_styling.py -- 26 cases (their Arabic template, their English
    letter, English and Arabic proposals the app made), each read back from the Word
    file: 26/26 pass every check, fields kept, their files untouched. Saved in the app
    as "Evaluation: styling by prompt" (scripts/eval_to_app.py now shows checks).
    Tests: test_look_words.py (81), test_word_look.py (21), test_styling_by_prompt.py
    (78), e2e test_look_in_chat.py (4); request benchmark unchanged (FP 0.2%).

`Task 36: One section's look, and the table header's colour, by asking`

    Why: Ali (2026-11-06): "how we can fix this limit" -- styling one section of a Word
    file of his, and a table header's colour in a document the app made. Checking it
    showed worse than a limit: on his files "make the Terms section bold" made the whole
    text bold, "make the terms section red" turned every heading red, and «اجعل قسم
    الشروط عريضا» did nothing.
    What changed:
    - A Word file's own headings are its outline (word_look.outline): "the Terms
      section", "the second section", «قسم الشروط», «القسم الثاني» are read against it,
      and only that section is changed (its text; its heading takes the colour and
      font). A section it does not have is answered with the ones it has, nothing
      changed.
    - The rules: a section named but not there is said so, not done to the whole text;
      a colour said of a section or a table is theirs ("make the Findings section red",
      "table header light grey"), not the headings'; Arabic section names match in any
      spelling (أ/ا, ة/ه).
    - The builder: a section's text colour and the tables' header colour, drawn in Word;
      light shades in its palette.
    Checked: scripts/eval_styling.py now 33 cases (7 new: sections by name and place in
    English and Arabic, a missing one, a built document's section and table header in
    both languages): 33/33 pass; saved again in the app as "Evaluation: styling by
    prompt".
    Tests: test_look_words.py (95), test_styling_by_prompt.py (90), test_word_look.py
    (21) pass; full suite 4,221 passed, 1 skipped.

`Task 37: Training the model -- first round (ft1)`

    Why: Ali (2026-11-06): "if there a way to train the model ... make it"; "start
    training and testing and evaluating and each time optimize more and retest".
    Done:
    - PC: sleep and hibernate off on mains power (it slept after 5 h idle each night).
    - Environment in train/ (separate venv, CUDA torch on the RTX 3060). The base model
      comes from Ollama's own qwen3:8b, unpacked (scripts/train/gguf_base.py): Hugging
      Face's CDN gave this network 15 KB/s, and its Xet transfer answered 403.
    - Data: 106 requests (74% Arabic: proposals, calls, articles, reports, letters,
      policies, plans, forms), the exact prompts the app sends (build_prompts.py),
      ideal replies written by 7 agents and each passed by check_example.py (schema,
      Arabic only, article length, no invented numbers, template depth).
    - Training (train_qlora.py, QLoRA r16, 3 epochs, 97 examples): 50 min; held-out
      loss 1.26 -> 0.98. Made to fit 12 GB: the loss on the answer only, scored in
      chunks; vocabulary tables kept 16-bit (from 70 s an example to 4 s).
    - App: Arabic "اكتب:" field hints are read like "write:".
    Not done yet: ft1 cannot go into Ollama without llama.cpp's converter (Ollama 0.40
    refuses LoRA adapters and needs MLX to import safetensors; the auto-mode classifier
    blocked running the converter -- needs Ali's OK). Evaluated meanwhile through
    transformers (hf_server.py): too slow for long documents (7 of 16 timed out) and no
    JSON grammar, so not a fair comparison; where it finished, ft1 wrote much fuller
    forms and calls than qwen3:14b (NGO form 213 vs 121 words, call 946 vs 334,
    coverage 0.60 vs 0.50) but 4 designs fell back to the library. Next once allowed:
    train/after_ok.ps1 -Name ft1 (into Ollama q8_0, the 16 cases, a blind judging set).

`Task 38: A progress page of everything enhanced and tested`

    Why: Ali (2026-11-08): "show me artifact for everything enhanced and tested".
    The page (an Artifact, private: https://claude.ai/artifact/AkRPNgtUGLpvt6UDCtM8fG;
    source in the session scratchpad, progress/offline-analyzer-progress.html): the six
    latest figures (tests 4,221; request false positives 0.2%; builder 888/888; styling
    33/33; Arabic real documents 2.75/5; ft1 held-out loss 0.98), charts over time
    (request reading per run, full-suite size per task, Arabic judges per dimension,
    training loss), every evaluation in one table, all 37 tasks with what changed and
    how each was tested (filter by area, status, search), what is still open and next.
    Built from this log, docs/upgrades/06_ARABIC_REAL_EVAL.md and train/runs/ft1/log.jsonl.
    No code changed; no tests run.

`Task 39: Any Word formatting by asking; a new document or a change, and which one; the question box`

    Why: Ali (2026-11-09), screenshot: "add a page break after budget" -> "It is already like
    that: Page: page A4, portrait"; "make me a cv under my name Ali Darwish ask me about some
    questions ..." -> "Changing C++ Project Proposal ... Nothing changed". "i want to edit
    documents the way i want (page break, spacing, restyle header 1, font, colors, aligning,
    basically every possible edit in word)"; "the model should recognize whether i wanna edit
    the old one or create a new one, and which one"; "when the model has anything unclear it
    should give a pop up from down (like the one claude offers)".
    What changed:
    - templates/word_format.py: Word formatting as rules {target, name, prop, value} -- page
      breaks before/after a section, every section on a new page, Heading 1/2/3's own look,
      underline, strikethrough, caps, small caps, highlight, shading, a line under, indents,
      first-line indent, space before/after, a section's line spacing, keep together / with
      next, letter spacing, page numbers, header and footer text. Read by rule (English, main
      Arabic), "it" in the next clause meaning the part just named; else the model (the
      builder's new "format" op, in DOCUMENT_EDITING.md); put on any Word file, kept with a
      built document (DocState.formats, drawn every time) and with the maker's look. A section
      it does not have is answered with the ones it has.
    - services/assistant.py: a new document asked for ("make me a cv ...", "write a cover
      letter for ...", "now make a letter to ...") is made whatever is open; a change naming
      another document the chats made ("make the minutes shorter") goes to that one (beside
      the chat); two of that kind, or none and the rules cannot tell: the model asked (open /
      new / which), and when it cannot tell either, the person ("In <document>: ..." choices).
    - services/interview.py + widgets/question_sheet.py: questions in a box that rises over
      the field (header, "1 of 4", answers to click 1-9, own words, Back / Skip / Next /
      Submit, Esc). "ask me some questions ... then create it": the model's questions for
      that document (the facts only the person knows first), the answers sent as one message
      ("My answers: ..."), then made with them. Unclear requests (CLARIFY) ask there too.
    Checked with the real models: qwen3:14b formatting 6/6 after fixes (it had read "header
    1 ... with a line under it" as header text, missed white-on-dark-blue, CONFIDENTIAL in the
    header, double-spacing); qwen3:8b which-document 5/5 after fixes; questions for a CV, an
    Arabic recommendation letter and a library proposal relevant after giving the kind.
    Tests: test_word_format.py (33), test_which_document.py (26), e2e
    test_ask_and_format_in_chat.py (4); request benchmark 409/462, FP 0.2% (unchanged). Full
    suite: 4,286 passed, 1 skipped, 1 failed (test_gui_layout export: passes alone -- the app
    window was opened during the run).

`Task 40: Ali's two cover-letter chats -- every error fixed`

    Why: Ali (2026-11-09): "fix all of them" -- the 20 errors listed from his chat "Cover letter
    forCogdevelopers", then "check the last chat and extract the errors again" ("Cog
    Developers", 10:23-10:30, run on the code before these fixes).
    What changed:
    - What is said in the chat reaches the document: a document made takes the person's
      own messages since they asked for it (their name, address, degree; later ones over
      earlier ones), the chat's draft only when they gave nothing (it had made up "Computer
      Science"), the files attached; a request sent with a file is read as one (it went to
      the chat, which wrote a letter of [Your Name] blanks); "put it into a word doc" makes
      the letter just written; "there" points back ("apply there" -> the company named).
    - With a document open: "X not Y", "X becomes Y", "change cs to cce" (abbreviations by
      their initials, typos like "sciebnce"), details ("my address: ..."), a pasted letter,
      "update the cover letter" / "make it now" (what was said in words since, made),
      "it still says ..." (the corrections again) change it; "make the cover letter now" or
      "a new one" with a form open make one; a change "as shown in the cv" takes the CV.
    - The builder: a pasted letter put in part by part (sender, date, recipient, body,
      sign-off, signer; [blanks] left out); "remove the "Beirut" line" removes that line
      (or says which line holds it -- it had read the dividers); "fill the page" grows the
      text and spacing while it stays on its pages (it had said "already fits"); "My
      details:" fills the empty fields; "Dear Hiring Manager," when no name; "It already
      says ..." for a correction already made.
    - The question box: the fields still empty after a document is made are asked; the
      builder's own questions ("What should I change?") are answered there; "ask me some
      questions and make me ..." asks first.
    - Never the wrong document: the model may change only a document someone named ("add
      jnah to beirut" had changed lease_ar); "undo what you did" to a changed copy takes
      the copy away.
    - The chat model: answers to its own questions are not searched in the library;
      general knowledge says "I don't know COG Developers" instead of describing it
      (qwen3:8b checked: Cog Developers and Anzima Group not known, Microsoft described);
      reworking an answer changes only what was asked; chat names part glued words.
    Checked: both chats replayed message by message (rules, and qwen3:8b); the cover letter
    made from the first chat with qwen3:14b: name, email, phone, Achrafieh, CCE, signed;
    from the second with the real CV: name, email, phone, Bourj El Brajneh, the degree.
    Tests: tests/unit/test_cover_letter_chat.py (38), e2e test_ask_and_format_in_chat.py (5);
    request benchmark 409/462, FP 0.2% (unchanged).

`Task 41: Charts by asking -- and no more ruined layouts`

    Why: Ali (2026-11-09), chat "Empty message assistance": "i asked the model ... to add
    barcharts and pi graphs and it didnt add, ruined the word doc". The builder had no
    charts: asked for them, the model moved five sections into a side column, then put the
    page in two columns; "revert" undid only the last of the two. The document itself was
    asked for in Arabic («أنشئ مستندًا ... بعنوان ...» with its requirements) and was
    written in the chat instead; the cover-letter screenshot chat (10:51) also: a request
    after other words ("this is my cv ... make me a cover letter") written in the chat,
    "put it into a (new) word document" ran a menu command / asked which document to send.
    What changed:
    - Charts: a table section keeps charts (state.TableChart: bar, column, pie, doughnut,
      line), drawn under it as native, editable Word charts from its own numbers
      (authoring/charts.py, the report engine's): the labels from its first column, the
      numbers from one column -- a pie from the shares in % when there are some, a bar from
      the counts. Read by rule ("add bar charts and pi graphs", "add charts", «رسم بياني
      دائري», "remove the charts"); the model knows add_chart / remove_chart. A document
      with no table of numbers is told so. A pie of shares given in % is labelled as given
      (17.6%, as the table says; it had shown 26%, the share of the slices drawn).
    - The model can no longer change the layout (columns, side column) unless the request
      says so -- what it does instead is said as not done.
    - "revert" asks in the box: the last change, the last two, or back to how it was made.
    - A document asked for in words the rules called a question («أنشئ مستندًا ...» with
      its list of requirements) is made; one asked for after other words ("this is my cv
      ... make me a cover letter ...") is made, and a message sent with a file that asks for
      one reaches the assistant; "put it into a (new) word document" makes the last long
      answer a document, past "Done: ..." replies after it; a letter written from attached
      files is not warned about as citing no page. A short message to copy stays in the
      chat.
    - A stray backspace character in a pattern written through the shell (_TO_COPY) found
      and put right; no other in src or tests.
    Checked: on a copy of the Arabic report -- "add bar charts and pi graphs": 4 native
    charts (a bar and a pie per table), one column kept, LibreOffice draws them; with
    qwen3:14b the COG cover letter from the message and CV: name, email, phone, address,
    degree, signed.
    Tests: test_charts_by_asking.py (13), test_cover_letter_chat.py (+4); unit suites of the
    assistant, builder, look, chat, authoring: 2,586 passed; e2e chat/document 44 passed;
    request benchmark 409/462, FP 0.2%.

`Task 42: A section added by asking, and what is added kept clean`

    Why: Ali (2026-11-09), the same chat, after the charts: "add religions" -> "What
    information about religions should be added? Please specify ..." (and not in the box: it
    ended with a full stop); his answer was searched in the library and answered in the
    chat; "add it to the doc" tried three charts ("its tables hold no column of numbers");
    "add a new section" in the box made an empty section "It to the doc -- add a new"; the
    answer pasted in by hand became an Arabic section with Chinese ("أما基督徒"), Markdown in
    one paragraph and wrong names (Greek Orthodox as السريان الأرثوذكس, Alawites as
    الألويتات); "undo" then took that section out, the empty one stayed.
    What changed:
    - In a document the model wrote, "add religions" / "add a section about ..." /
      «أضف قسماً عن ...»: the model drafts the one section (BuilderModel.draft_section), in
      the document's language, before the conclusion; Markdown made plain ("- item" as
      "• item"), foreign script taken out (_script_only), text with a table split into the
      text and its table, the same title asked again added to the one section. Arabic is
      written with the right names of Lebanon's communities (builder/arabic.TERMS).
    - "add it to the doc" (with a document open): the chat's last answer, its "not in your
      documents / From general knowledge" lead taken off, added as a section about what was
      asked.
    - The document's question back opens the box whatever its last sign; an answer typed
      in the field goes to the document with what was asked ("add religions: ...").
    - The model adds or removes charts only when charts are asked for; a section title made
      of the request ("It to the doc -- add a new") is refused.
    Checked with qwen3:14b on a copy of the report: "add religions" -> «الدين في لبنان», Arabic
    only, no Markdown; the chat's English answer added -> a section and a table of the
    communities with العلويون, الروم الأرثوذكس, الموارنة; "undo all changes" clears the old
    side-column marks and the charts.
    Tests: tests/unit/test_section_by_asking.py (8); unit suites 2,600 passed; e2e chat and
    document 44 passed; request benchmark 409/462, FP 0.2%.

`Task 43: "make graphs and table for it" -- the section just added, tabled and charted`

    Why: Ali (2026-11-09, screenshot, "why?"): after "add religion distribution to the doc"
    added «توزيع السكان حسب الديانات» (prose only), "make graphs and table for it" -> "Nothing
    changed. add_chart: its tables hold no column of numbers to draw" (twice), shown in the
    question box as if a question. The charts were tried on the two other tables, which had
    a bar and a pie already: the message was wrong, "it" was not read, and a section's
    figures could not become a table.
    What changed:
    - "a table / graphs for it" (or "... of the X section", «جدول له»): "it" is the section
      the last changes added; the model makes a table of the figures it gives
      (BuilderModel.tabulate), each row's figures checked against the section's words (one
      not there is left out), drawn under it; the charts asked for (bar and pie when no kind
      is said) drawn of that table. Asked again: "It is already like that".
    - A pie is not drawn of shares in % that are no whole ("Muslims 60%, Christians 40%,
      Sunni 50%, Shia 25%": 175%) -- said, a bar chart drawn instead.
    - Charts already there: "Every table already has a bar chart", not "no column of numbers".
    - A failure ("I could not make that change ...") is said in the chat, not asked in the box.
    Checked with qwen3:14b on a copy of the report: a 4-row table of the religion figures as
    written, a bar chart of it, no pie (175%); asked again -> already like that.
    Tests: test_section_by_asking.py (+3), test_charts_by_asking.py; builder-related unit
    suites 1,785 passed.

`Task 44: After a refusal -- "undo" undoes, "okay no need" is left alone`

    Why: Ali (2026-11-09, "check the responses again"): after "make graphs and table for it"
    failed, "undo" was read as the answer to the failure ("Can you say it another way?") and
    became "make graphs and table for it: undo" -- it added the table and a bar chart; after
    the pie was refused (175%), "okay no need tyhen" and "okay no need" were read as answers
    too and tried the pie again twice; the refusal read as an error ("add_chart: ... Can you
    say it another way?").
    What changed (services/assistant.py, builder/service.py):
    - A failure or a notice ("I could not ...", "I did not ...", "It is already ...") is no
      question waiting for an answer; "undo", "redo", "revert", "what changed" are never an
      answer to one.
    - "okay no need then", "never mind", "forget it", "leave it" (and «خلص», «ما في داعي»),
      and a bare "okay" / "no thanks" after a failure or a notice: nothing done, answered in
      words.
    - A refusal with its reason is said as a choice ("I did not do that: the shares add up to
      175% -- ..."); no operation names ("add_chart:") in what the person reads.
    Note: Ali's report now holds the religion table and bar chart that "undo" added by
    mistake ("undo" removes them).
    Tests: test_section_by_asking.py (+8); assistant/builder/chat unit suites pass; request
    benchmark 409/462, FP 0.2%.

`Task 45: A one-page CV with a lot in it`

    Why: Ali (2026-11-09): "i want the model to create me a cv one page with a lot of content
    and the model should still be able to fit it into 1 page". Measured: made from his CV,
    202 of 319 words came out (the template had no projects; skills flattened into 28 items);
    the page count asked at making was never kept; "create me a one page cv with ..." was
    not even read as one page.
    What changed:
    - The CV templates gain Projects (name, dates, description, points); skills kept in the
      groups the sources give ("Programming languages: ..."); every link; an education's
      option or track. (A projects field is "projects.project": "change my name to ..." had
      set an empty "projects.name".) "add a Projects section" fills the template's empty one.
    - "a one page cv", "a two-page report" anywhere in a request: the page count kept from
      the making on (page_target), fitted by real pages (LibreOffice).
    - The fit gains a step after spacing: entries tightened -- an entry's place on its title
      line, short points ("React Native", "10k downloads") on one line after its description.
    - A document's language is the request's, not its notes' ("Languages: Arabic (native)"
      in a CV made it Arabic).
    Checked with qwen3:14b + LibreOffice: Ali's CV -> 341 words, 3 projects, 4 skill groups,
    1 page (spacing only); an overloaded sample (5 jobs, 16 bullets, 5 projects, 2 degrees)
    -> 1 page at 10.5 pt, every fact kept (it was 2 pages at 9 pt before the entries step).

`Task 46: A new look asked in general words`

    Why: Ali (2026-11-09): after "give this a new style", "i dont like this one give me a new
    one", "different colors and new styling" and "on the doc" were answered by the chat model
    with greetings in words ("the model is not thinking ... whyy").
    What changed: a new look said in general ("new style", "different colors", "another
    look", «ستايل جديد») goes to the open document: a designed document gets its design's
    next theme (no model asked), a built one the next accent and heading font; "give me a
    new one" / "i don't like this one" after a new style is another; "on the doc" sends what
    was just asked to the document. Said in passing ("... so I can change the design in
    Word") is no request; "restyle ..." keeps its meaning (the house style). Two stray
    backspaces from shell-written patterns found and put right (file_delivery).
    Tests: test_new_look_by_asking.py (8).

`Task 47: A sample CV with made-up content; the question box redesigned`

    Why: Ali (2026-11-09, screenshot): "make me a cv filled with fake content so i can make a
    one that looks like it alone" -> an empty CV, then the box asking for every field; "make
    the questions pop up prettier" (its header showed "Fu" in a red notification badge).
    What changed:
    - "fake / sample / example / random / dummy content" (and «بيانات وهمية»): the model
      writes notes about a made-up person first (BuilderModel.sample_notes), and the document
      is made from them as from real ones -- its own layout, every field filled, no
      [brackets]; said to be a sample, and no fields asked for after.
    - The box: a soft accent tag with the question's name, "Question 1 of 3" and progress
      dashes, the question large with its hint under it, numbered answer cards, a framed
      field ("Or type your own answer"), "Enter to continue - Esc to close"; an accent line
      on top; as tall as its content; the keyboard on the first answer (no double border).
    Checked: qwen3:14b -> "Emily Carter" (CV, 7 sections, no brackets) and, asked for one
    page, "Elena Martinez" on 1 page; the box rendered in the light and dark themes.

`Task 48: Details written as a document writes them; the person's name and email changed with sense`

    Why: Ali (2026-11-09), chat "Create a cv inpo": "Ali darwish is a proper name, job title
    should also be capitalized, did not fix the address so it looks prettier"; "fill random
    content" was answered with a question. Then chat "Cv with random content but my own
    info": "change the name and put ali darwish" renamed the Summary heading, "change the
    email into ..." failed ("no value given for {{email}}"), "email ..." was answered "I
    cannot assist with sending emails" -- "NO LOGIC AT ALL".
    What changed:
    - builder/tidy.py: values tidied as they go in (details box and extraction): names
      "Ali Darwish", titles "Software Engineer" / "VP of Sales" / "Senior UI/UX Designer",
      places "Beirut, Lebanon", emails in small letters with a mistyped domain written right
      (gmai.com -> gmail.com), "no links" / "none" / "n/a" leave the line out.
    - "fix proper names and errors on top", "capitalize the job title", "make the address
      look prettier": the header and entries tidied (not a correction with its value).
    - "fill random content" on a document with empty parts: made-up notes around the
      person's details, the empty parts filled from them; no question first. The sample
      notes prompt now asks for the facts themselves (it had described a CV: "three jobs
      are listed") and refuses "Company A".
    - builder/header_words.py: on a CV or letter, "the name", "the email", "the phone", "the
      address", "the job title" are the person's -- read from the whole message before it is
      cut at "and" or dots, and changed where written (the old value replaced everywhere,
      or its empty field filled); the job title changes the line under the name only. Said
      with the CV open, these go to it (not the Q&A). "the name of the summary section",
      "make the name bold", "the name is wrong", "address the letter to ..." are not.
    - "a cv with random content but my own info": the content made up, the person's name
      and details left empty and asked for in the box.
    - "change the content to a software engineer's content": a sample is written again for
      that job around the person's own name and details; a real CV keeps its facts and gets
      a headline and summary for the job.
    - Replies cut at a word, never mid-word ("(1...").
    Checked with qwen3:14b on copies of CV (5) and CV - Elena Martinez: header tidied; "fill
    random content" -> three named jobs, projects, degrees, skills; own info left out and
    asked; the email changed (gmai -> gmail); software engineer rewrite keeps Ali's details.
    Tests: test_tidy_values.py, test_person_details.py. Benchmark 409/462, FP 0.2%, gate ok.

`Task 49: Tools, months and dates by their proper names; the certificate written, not copied`

    Why: Ali (2026-11-09), chat "Certificate for John Doe Intern": "wrote the technology
    names the way i wrote them and not their proper names" -- "an e commerce website using
    typescript node next and react", "Certificate of completion", "Awarded on from january
    2026 to march 2026 by cog developers", "ali darwish, software lead"; and "thank him" left
    out.
    What changed:
    - tidy.proper_words: tools and technologies by their proper names ("TypeScript, Node.js,
      Next.js and React", "Power BI", "PostgreSQL", "e-commerce"), with the list's commas;
      words that are also ordinary ("next", "react", "excel", "express") only beside another
      tool or after "using / with"; months and days with a capital.
    - Fields: organisations Title Case when typed in small letters ("Cog Developers"),
      "_title" / "_type" fields Title Case, a date range "January - March 2026" (en dash), and
      "Awarded on <a period>" reads "Awarded <period>". "fix the technology names" tidies a
      whole document the same way.
    - The fact check accepts a tool's proper name for what was typed ("Node.js" for "node");
      the certificate's line is written from the facts (hint "write: ..."); "thank him /
      her / them" adds a sentence of thanks.
    - My own-info sample: the made-up name is taken out only where a line is the name (the
      model had put "Data Analyst" there, and "{{full_name}} with 8 years" came out).
    Checked with qwen3:14b: "For successfully completing ... an e-commerce website using
    TypeScript, Node.js, Next.js, and React ... Thank you for your dedication and hard work.
    Awarded January - March 2026 by Cog Developers. Ali Darwish, Software Lead".

`Task 50: The phone replaced, not added; the email read however it is said`

    Why: Ali (2026-11-09), chat "Cv writing help": "phone number added not replaced",
    "email is not even getting into its head" -- "alidarwish1221@gmail.com is the new email"
    was answered "I couldn't find the answer", "replace the current email with
    alidarwish1221" failed ("no value given for {{email}}"); "software engineer" alone was
    answered with a made-up biography of him; "change the role into a software engineer"
    swapped words in five places, the jobs' titles too.
    What changed (builder/header_words.py, service, assistant):
    - A phone written "(555) 123-4567" is found and replaced; a number already added beside
      the old one is kept once.
    - "X is the new email", "ali darwish is my name", "use X instead of the old email", "the
      current / old / new email", an address said anywhere with "email" (not "send an email
      to ..."); a value never taken from "put ... as the name".
    - An email without its @ ("alidarwish1221"): the whole address he gave earlier in the
      chat is used; with none, he is asked for it whole.
    - A job title alone ("software engineer", "i am a senior ui/ux designer") with a CV open
      is its job title; "make it the lead" is not.
    - "change the role / career / job into a software engineer": the CV made for that role
      (a made-up one written again -- "fill random content" counts as made up -- a real one
      keeps its facts).
    - The chat's general answers never describe the user or a person from the chat.
    Checked on a copy of CV (6): the email replaced, "alidarwish1221" completed from the
    chat, the phone replaced and the duplicate gone, "software engineer" read as the title.
    Tests: test_person_details.py (more cases). Benchmark 409/462, FP 0.2%, gate ok.

`Task 51: A document about the library's own documents is made from them`

    Why: Ali (2026-11-09), first Arabic test: "a Word document in Arabic explaining all my
    documents" came back as a template of [brackets] -- nothing of his documents reached it.
    What changed: services/library_notes.py reads what a request is about -- "all my
    documents" / «كل مستنداتي» / «كل الملفات تبعي», a kind («العقود كلن», "my invoices"),
    or documents named by title ("invoices_q3", "contrat_fr"). A few named: their text goes
    with the request as notes. Many: DocumentBuilder.overview builds the document in code
    from the summaries the app wrote -- a table by category, a list, then each document
    (category, language, summary, key points) -- and the model only translates what is not
    in the request's language yet (Arabic summaries are never sent). The translation asks
    again, naming the numbers, for a piece that lost one ("Q3"). "The same thing as a PDF"
    takes the documents from the request it repeats.
    Checked: real run on a copy of the library -- 44 documents, 17 pages, in Arabic, 7 min.

`Task 52: The person's details said in Arabic`

    «غيّر الاسم لعلي رحوي», «الإيميل الجديد ...», «رقم الهاتف ...», «المسمى الوظيفي ...»,
    «عنواني بيروت»: read like their English forms (header_words); «غيّر اسم القسم ...» and
    «ابعث ايميل ...» are not.

`Task 53: What the Arabic test run found (42 messages through the real window)`

    The prompts typed into the app (offscreen, on a copy of eval-library), every answer, card,
    question box and file written down. Fixed: Arabic words with a letter before them
    («بكل مستنداتي», «بمحتوى عشوائي», «بمعلوماتي»); the kind and "template?" read from
    what was asked, not from a document's text sent with it (a politics overview saying
    "form" made a meeting notes template); «ترجمها للإنجليزي» into English (it went into
    Arabic), «أضف الإنجليزية إلى اللغات» no translation; «شهادة شهادة تقدير» said once;
    Arabic counts («تصنيف واحد», «9 تصنيفات», «44 مستندًا»).
    Still open (listed to Ali): "make minutes_en a formal Arabic minutes" took the last answer
    into a file; the delivery-app proposal came out as a cover letter (after the chat asked
    its own questions); «اسألني أسئلة قبل ما...» answered in text, not the box; heading
    colour/font/size said together set the body; «حط الاسم بالنص» enlarged the body; «شو
    غيّرت؟», «ما عجبني الستايل» not read; «عملّي ملف ...» answered as a question; the box
    asks a job's "Title? Company?" with English names in Arabic questions.

`Task 54: ui-future-fixes 1-6`

    1. A new chat shows "New chat", never the last chat's title (the title was shown before
       the chat was let go). 2. Customize gone from the chat's sidebar. 3. A toast floats
       above the chat's field and the question box, never over them. 4. The focus square
       only for focus the keyboard moved (Tab, Shift+Tab, a shortcut) -- not on opening,
       not after a click. 5. A menu title: hovering shows the menu, a click goes -- File to
       Import or the File screen used last, Documents to All documents or the one used
       last, Tools to Settings & health, Chat to the chat open or a new one. 6. Memory in
       place of Answers (Settings tab, and Tools → Memory): what the assistant remembers
       about the person -- name and personal details only -- added, changed and deleted
       one by one; a document's empty name/email/phone filled from it before asking; the
       details answered in the box remembered; the recorded answers counted, forgotten
       with Forget all. The file deleted when done, as asked.

`Task 55: The Projects page as cards`

    Ali: "work on the ui of the projects tab its so bad" (a list of two-line strings). Now a
    grid of cards like Artifacts: the name, the start of its instructions, chats, files and
    when it changed; pinned first, said quietly; search narrows the grid; an empty state
    that says what a project is for (and "No project matches" while searching).

`Task 56: The Arabic interface, everywhere`

    Ali: "when going into arabic there are many things that are not translated ... translate
    everything except for documents". 620 entries added to resources/i18n/ar.json (Projects
    → المشاريع, Artifacts → المخرجات, Memory → الذاكرة, month names, plural endings), and the
    places text never reached t(): context and filter menus, segmented tabs (they compared
    translated labels with English values), the Ctrl+K palette, combo items read back as
    text, native dialog titles, text built from pieces, the Projects cards' dates and
    dialogs. Your own chat messages are shown as typed, never "translated". An offscreen
    sweep of every screen and menu in Arabic found only names, formats and user content
    left in Latin letters. ~790 GUI/i18n tests pass.

`Task 57: How a message travels -- the map and the simulator`

    Ali: "before these bug fixes ... i need to understand how our model works and how it
    analyzes each message". The whole path traced with file references (chat screen →
    router's 14 stages, first match wins → the question, make and change lanes → drawing →
    reply), which steps are rules and which are model guesses, and which model outputs are
    checked. Published as an animated simulator of ten real messages (Artifact "Offline
    Analyzer Message Flow"), with where each went right or wrong and the six sources of
    the gaps.

`Task 58: The night run -- Arabic, long professional documents, Qwen beside Claude`

    Ali: "start the fixes and each time you make a prompt ask yourself as claude code same
    prompt ... all must be in arabic and make sure for rtl" and "make hard tests where the
    documents extend more than 10 pages ... 80-90% pro documents ... review each simple
    detail". Everything is in night-run/ (PLAN.md has the full log; report.html the page).
    - The bench: night-run/prompts.json (28 Arabic messages, sets A–F) and
      prompts_hard.json (six 10–12 page documents: annual report, business plan, HR
      manual, research study, Lebanon–Israel since 1982, a report on the library's
      leases), run through the real window offscreen, in the Arabic interface, on a copy
      of the library (run_night.py); Claude's versions of the same prompts drawn by the
      app's own engine (render_claude.py); score.py, a 100-point professional checklist
      (pass 80) incl. figures checked against the library; every page looked at.
    - The long writer (builder/long_doc.py): a facts sheet every section and table agrees
      with; realistic figures; real events only, even with illustrative figures; the
      order by kind (report / plan / manual ending in «أحكام ختامية»); sections scaled to
      the pages; no table-only sections; an executive summary when missing; contents with
      page numbers and dotted leaders; tables grounded in the sources when written from
      the library (figures worked out from them allowed); repeated sentences, points and
      sub-headings removed; filler cut or said again directly; cut-off paragraphs ended;
      other scripts removed; charts only of one measure, every same-unit column as a
      series, totals left out; tables never split, columns sized to their content,
      thousands with commas; no charts in manuals unless asked; the cover dated.
    - Arabic everywhere: Arabic bold drawn at all (w:bCs); sub-headings styled and kept
      with their text; the chat's lines and the builder's replies in Arabic with Arabic
      counts; documents and missing fields named in Arabic; the change log in the person's
      words; Arabic edits read like the English ones (page breaks, page numbers, header,
      footer, underline, landscape, margins, title, word swaps, the name centred/bigger,
      two edits in one message, «خطه»); «ضيف قسم …» adds a section (it crashed / made a
      new document); «أحلى شكلاً» a new look; short Latin lines on the right.
    - The chat: a question naming a document answered from it alone (3,255 not 15,300.5;
      the handbook says nothing about leave); a message to write in the chat not searched
      for; totals added in code; comparisons of library documents written from them; a
      table of documents named as one; Arabic minutes from English ones kept their values;
      an invoice's tax rate worked out; the details box no longer drafts a second CV; the
      model's "make a document" reading no longer overrides precise rules (the request
      benchmark with the reader had 33 wrong actions from it).
    - Results: the six long documents averaged 87.0 on the checklist in the first run and
      96.1 in the last (all pass; Claude's versions 94.0 on the same engine). The 4-page
      chart report went from 63 to 95, the Lebanon-Israel document from 65 to 97. Request
      benchmark (462): rules alone 88.5% / 0.2% false positives; with the reader 82.9% / 8%
      at first, 88.5% / 1.1% after the policy was tightened (intent 93.7% vs 92.2%, missed
      6.8% vs 9.9%). Full report: night-run/report.html; every step: night-run/PLAN.md.

`Task 59: A document asked for after questions in the chat (Ali's leases test)`

    Ali tested a long chat: questions about his leases, then «اعمل لي تقرير بالعربي من 10
    صفحات عن عقود الإيجار ... من هذا كله». The window he tested had run since 2026-11-09
    16:32, before the night's fixes (the English «Writing it now», the 2-page [brackets]
    draft). With the new code the chat ran again in the real window, offscreen, on a copy
    of the library (night-run/runs/7-chat, prompts_chat.json; Claude's version of the
    report: night-run/claude/L1.pdf, 14 pages). Fixed:
    - The chat's findings go into the document: «من كل هالمعلومات», «من هذا كله», «من
      الشات», "from all this" carry the questions and the chat's answers (source marks
      off; what came after the last document made; the chat's totals left out -- the
      writer adds the amounts itself) as notes to write from; such a report is the long
      writer's (assistant._with_findings, FROM_THIS_CHAT; file_delivery._long).
    - «عقود الإيجار» / "my leases": the documents with lease in their titles (six); a
      report on up to 15 documents is written from their texts, not an overview of each
      ("write a report about my contracts" changed with it) -- library_notes._SUBJECTS.
    - «اعملي …» (one lam) and «هلق / الحين / الآن …» read as requests.
    - The model reader: its "make a document" holds only when the message asks for
      something to be made («التقرير رح يروح لمدير الشركة، بدي ياه رسمي» made an
      «تقرير داخلي» of [brackets]); its "change the document" never over «بالشات».
    - «سجّل عندك …», «للعلم …», «بدي ياه رسمي»: kept, not searched for («لم أجد إجابة»).
    - «هل lease_copy نفس lease_ar؟» answered in Arabic: document names are no words of
      the question when its language is read.
    - Totals: added in code only within one document -- across documents every amount of
      every passage was added (43,605 and 40,350 for rents of 27,400); there the model
      lists what it adds, and the sum.
    - The long writer names no country the request and sources do not name («عقود
      الإيجار في لبنان»); a table column writes its thousands one way (4,500 under 14,500).
    - Tests: tests/unit/test_chat_findings.py (new), test_library_overview.py,
      test_long_doc.py; 1557 unit tests of the areas touched pass; the request benchmark
      (rules) unchanged at 88.5% / 0.2% false positives. Not yet re-run: the window replay
      after rounds 2-3, and the request benchmark with the reader.
    - Found in the library: Commercial_Lease_Contract $14,500 (2026-29, Vanguard),
      Residential_Lease_Agreement $2,450 (2026, Apex / John Doe); the five distinct rents
      add to 27,400 but never fall due together (10,450 at most in 2024-25, 16,950 in
      2026). The chat once said the residential lease ends on written notice: it has no
      such clause.
    - Later the same day (a new idea, not from the library -- a coding summer camp
      proposal given detail by detail): «بدي حضّر مقترح ... رح عطيك التفاصيل شوي شوي»
      waits for the details (it began the proposal); a request matching one of the
      templates still takes the findings; a total asked keeps the person's figures but
      not the chat's sum; a total of the question's own figures is not added up from a
      library passage. Tests in test_chat_findings.py; request benchmark unchanged.
    - Ali's own runs (11:25 leases, 11:46 camp; the window from 11:20, without the later
      fixes): «رح عطيك التفاصيل» opened the reader's questions box and wrote the proposal
      from its answers -- details to come now win over "ask me first" too; the leases
      report repeated the chat's mistakes (no commercial lease; a 60-day notice the
      residential lease does not have) -- a request naming leases also takes the other
      leases' texts, and the findings say the documents' texts are right; two tables had
      «value» in every cell -- the one-at-a-time table step had no sources, and a table of
      placeholders is no table now; «في لبنان» 11 times though the prompt said not to --
      a country neither the request nor the sources name (nor one of its cities) is taken
      out in code (long_doc._unasked_places). 2441 unit tests of the areas touched pass.

`Task 60: Templates in the sidebar -- pick one, fill it in the chat`

    Ali: "give him data and ask for template and fill the template also we make on side
    bar like templates section i choose from one to fill data in it". Nothing listed the
    templates since the old screen went (2026-11-05); the builder's 11 kept theirs.
    - The chat sidebar has «القوالب» (shut until clicked, so Recents keep the room): the
      builder's 11 (CV, CV in two columns, cover letter, letter, invoice, certificate,
      memo, meeting notes, report, project proposal, internship report) and every template
      made in the chat (listed at once when made). ChatSidebar.template_chosen.
    - Picked: asked in the chat as if typed («املأ قالب «فاتورة»»), with its plan given --
      no rules, no reader (Intent.USE_TEMPLATE; ChatScreen.ask(planned=...)). The answer
      is a blank document of it beside the chat (DocumentBuilder.blank: no model, nothing
      written for the person; Arabic in an Arabic window), then the details box asks its
      fields -- what the app remembers of the person put in first.
    - A blank document shows its fields by name («[رقم الفاتورة]», «[اسم العميل]») -- a
      document drops the lines of unfilled fields, and a blank one showed its title alone
      (FillInfo.shown_empty, render._named_fields); each answer fills its field, what is
      left stays named.
    - The details box in Arabic asks «رقم الفاتورة؟» (it asked «ما هو Invoice number؟»),
      and the Arabic answers fill their fields (they filled nothing).
    - Tests: tests/e2e/test_templates_sidebar.py (4), tests/unit/test_template_blank.py
      (3); e2e suite 131 passed; 2775 unit tests of the areas touched pass (one token rule
      fixed: the list's height from METRIC).
    - Then (Ali: "remove all templates and old data and ui ... real templates generated by
      qwen and something seeded from outsource professional ones for proposals and
      articles"; his answers: remove the 11, the old template data, the chats' files and the
      chats; Claude designs the proposals and articles; on click "Qwen asks, then writes";
      a Qwen starter set made now):
      - Backed up and removed (backups/2026-11-10-before-new-templates, 234 files -- the
        only other copy of the untracked builder library): 6 DB templates, 19 fill projects,
        107 chats, 3 chat projects, 188 artifacts, chat_files, templates, template_drafts,
        projects; the 44 documents kept.
      - The library: 16 kinds, each `<kind>.json` and `<kind>.ar.json` (library.load(key,
        arabic=)). Claude's 6 (template-lab/claude): project, research and grant
        proposals; article, academic article, blog article -- cover pages, accents, pull
        quote, budget charts. Qwen's 10 (template-lab/qwen: make_set.py, mend.py,
        look.py, clamp.py): CV, CV in two columns, cover letter, letter, invoice,
        certificate, memo, meeting notes, report, internship report -- designed by
        qwen3:14b with the old field names kept, its look chosen by it in a second step
        (the design step had no look at all), sizes held to a professional range (it chose
        14-16 pt text and 1.6 lines), mended where it drifted (an unmarked repeat, a renamed
        field), the old field instructions kept, Arabic section ids as the English ones,
        letters in the classic layout (no «SALUTATION» heading) in Qwen's look.
      - A template picked: Qwen's questions for it in the box; the answers write it in
        that template -- a proposal, a report, an article by the long writer in the
        template's sections and look (its outline follows them), the rest filled; the
        answers are a source, their figures checked (FileDelivery.make(template=),
        DocumentBuilder.chosen / writes_long, LongWriter.write(structure=)). The blank-copy
        path of the morning removed.
      - Renderer, for every document: a heading of a justified Arabic page on the right
        (it was on the left); the template's heading and title fonts applied (Word's theme
        fonts overrode them). A rewrite loads the template in the document's language;
        `fill` with Arabic details uses the Arabic template.
      - Tests: 31 old tests updated to the new templates (each marked 2026-11-10); 4 real
        problems they found fixed (a rewrite ignored the request or crashed; CV skills
        dropped; the field instructions lost; a pasted letter put in twice).
      - Not done yet: removing the old template filler's code (services, CLI, texts);
        a budget's total row appears only when the answers give the total.
    - Later (Ali: "stop this sudden asking before anything is shown"; "more friendly name
      for templates in arabic, namazej"): a template picked is shown first beside the chat,
      each blank labelled («[الجهة]») -- a preview, not the document a change goes to
      (DocumentBuilder.preview, ChatActions.show_preview) -- and the chat asks for the
      details in one message; the next message that gives them (a few lines, figures)
      writes it in that template (chat._gives_details); no questions box. The section is
      «النماذج», its names friendly («سيرة ذاتية», «رسالة تقديم لوظيفة», «طلب منحة أو
      تمويل», «تدوينة» -- library.TITLES_AR, for the list only), and the click says
      «اكتب لي «سيرة ذاتية»».
    - Tests at the end: unit 4755 passed, 1 skipped; e2e 130 (one updated: undo on the new
      CV, which is in Georgia already); ruff, ruff format and mypy clean on src and tests.
    - UX from Ali's screenshot: the preview named as the template is («نموذج محضر اجتماع»,
      not "meeting_notes.ar"); «سيظهر بجانب المحادثة», not «على اليمين» (the panel is on
      the left in Arabic); a document from a template says «بتصميم النموذج», not «بسيط:
      مظهر Word نفسه», without the styles hint; the reply names the template it writes in
      (a wrong pick seen at once); a file name no longer says its kind twice («محضر اجتماع -
      محضر اجتماع تقديم …»).
    - Picking a template is a choice, not work (Ali: "once i chose a template it started
      rendering, why? i just chose one"): no card and no progress -- the card never said it
      was done -- the template shown beside the chat at once, the chat's line «اخترت نموذج
      «مقترح مشروع»»; a length said with the details («10 صفحات») is used.

`Task 61: The analysis benchmark -- Arabic first, against Claude's answers`

    Ali: "upload about 100 documents and be able to analyse, summarize ... with high
    accuracy compared to yours ... make a benchmark for our state now and start
    optimizations"; "our benchmark depends on arabic language the most". Everything is in
    ../analysis-bench/.
    - Corpus: the 100 doc-lab documents (10 fictional organisations; facts known) and 50
      new Arabic ones (memo, letter, invoice, minutes, news per organisation; 10 scans; 10
      contradictions planted with English documents).
    - Questions: 380, about 78% Arabic as a Lebanese user types -- fact, summary, cross,
      contradiction, aggregate, find, timeline, unanswerable, overview -- each with Claude's
      reference answer and the facts it must hold, checked against the documents' text.
    - Runner: scripts/eval_analysis.py, evaluation/analysis.py -- the corpus imported with
      the app's own import (timed), each question through the assistant then the chat, as
      the window; scored for facts, declining, citing, invented figures, language and the
      20-second limit; Arabic normalised on both sides (digits, separators, tashkeel).
    - Found while building it: Arabic-Indic digits come out of text PDFs reversed (٢٠٢٦ read
      as ٦٢٠٢); a shadda doubles letters in PDF text; the import takes about a minute a
      document.
    - Baseline queued (analysis-bench/queue_baseline.sh) -> runs/0-baseline.

`Task 62: The analysis benchmark's baselines, and the first fixes`

    Ali (remote): huge history books of hundreds of pages, deep-detail questions answered
    with page references, "90-95% accurate". Everything is in ../analysis-bench/.
    - Baselines: main set (150 documents, 380 questions) 37% correct (Arabic 31%, English
      57%), median 9.9 s, 92% within 20 s -- runs/0-baseline. History set (8 books, about
      4,000 pages, 320 questions with pages, history/) 24% correct (Arabic 20%, English
      46%), right page cited 40%, median 9.7 s -- runs/h0-baseline. Search alone finds the
      right page for 86% / 80% (history/retrieval_eval.py): most of the loss is the answer.
    - Embeddings on the GPU: the llama-cpp-python wheel is CPU-only (about 5 s a passage, an
      hour a 500-page book). New `embeddings.backend = "ollama"` (llm/ollama.py
      OllamaEmbedder); this machine's local.toml uses `qwen3-embedding-app`, made in Ollama
      from models/Qwen3-Embedding-0.6B-Q8_0.gguf -- the same vectors (cosine 0.996-0.9998),
      a book in 1.5-6 minutes. Libraries already imported keep working.
    - Routing (35 of 380 taken for something else): «رتّبلي بالتواريخ ...» answered in the
      chat, not files organised; a colour in a name («الوادي الأخضر», البحر الأحمر) is no
      restyle; «بدي ملخّص عن عرض ...» no new deck; "Do the documents agree ...?" a question;
      «مين ترأّس ...» a question; the router's entity_lookup only for "which documents
      mention X" (tests/unit/test_benchmark_routing.py).
    - Search: the passages that only name the question's organisation no longer take every
      other place (retrieval._about_first): the right page reaches the model for 84.1% of
      the main set's questions instead of 80.6%.
    - Arabic PDF text (ingestion/extractors/pdf_arabic.py): pages with Arabic rebuilt from
      their glyphs -- the spaces the PDF leaves out, ligatures written backwards, vowel
      marks that split words -- and a document's Arabic-Indic digits turned round when its
      years say they were read backwards. Words read right in six Arabic books: about 50%
      -> 98.8-99.5%.
    - scripts/analysis_to_app.py: a run saved into the app as a project of chats.
    - Tonight (lab/queue_lab.sh): the books imported again with the fixes, the 320 history
      questions again (runs/h1-fixes), passages of 400 tokens, and the answer lab -- the
      same 119 questions with 8 passages, with reasoning, with qwen3:14b.
    - History again with the fixes (runs/h1-fixes): 24% -> 38% correct (Arabic 20% -> 35%),
      right page cited 40% -> 49%, search 80% -> 85%. Then found in the reading: the mark
      range (U+064B-0670) took every Arabic-Indic digit out, and a shadda drawn with its
      vowel as one glyph (U+FC60-FC62) split the word -- both fixed and tested; the six
      Arabic books now read 99.3-100% of their words right, every number kept. The books
      go in again tonight (lab/queue_h2.sh -> runs/h2-digits).

`Task 63: The 80% night, the pipeline fixes, the long-form test, the hand test`

    Ali (2026-11-10 night): "it must minimum pass 80%", then "run more agents", "large
    questions with large evidences and explanations", "can I test by hand", "commit
    everything", and a presentation on 2026-11-11 at 14:00. 80% is not reached.
    - Measured on the same 121 history questions (../analysis-bench/lab/hist_sample120.txt,
      lab/compare.py), fully correct: start 24.0%; first fixes 44.6%; second fixes 46.3%;
      spoken Arabic put in standard Arabic 53.7%; the leading book's passages first 60.3%
      (qwen3:8b, median 7.3 s, 97.5% within 20 s). Not adopted: qwen3:14b 61.2% (median
      11.8 s) and 57.0% with the leading-book rule; Gemma 3 12B 57.9%; reasoning on every
      answer 52.9% (median 19 s); a second look after "not found" 44.6%; Aya Expanse 43.0%;
      12 passages 56.2%, 8 passages 52.1%; "answer every part" 53.7% (no change). One run
      each: several points of noise. The full 320-question final run stopped at 40 when the
      session ended (04:29); the documents set was not measured again (37.1% at the start).
    - Where the loss is: the right page reaches the model for 92% of the answerable
      questions; with it, qwen3:8b answers 55% right and qwen3:14b 66%. 80% needs about 85%.
    - In the app, each with tests: nlp/dialect.py (قديش، مين، إيمتى، شو، اللي -> كم، من، متى،
      ما، الذي for the search and the answer: «قديش» was read as a name);
      services/difference.py («كم زاد» answered with both figures: the subtraction is added,
      marked as calculated); search/retrieval.py _leading_document_first (one document
      holds 5 of the best 8 passages: its passages first); services/chat_router.py _listing
      (over 40 documents, "show all the documents" is listed from the rows: handed to the
      model, 158 names took over a minute and came back empty); light theme by default.
    - Found in Ali's hand test, Arabic interface: a source clicked under an answer opened
      nothing -- QTableView.selectRow selects nothing when the layout is right to left
      (widgets/table.py DataTable.select_row now selects through the selection model; it
      was every programmatic selection, Search's Open in Documents too). Sources under an
      answer stayed cut at "[1] a..." (a new widget is 100 px wide before its layout runs;
      once cut it asked for the cut text's width), sat at the left of an Arabic turn and
      said "pages 12-13": screens/chat.py _SourceLink asks for its whole line, shrinks in a
      narrow column, is right to left when it has any Arabic in it (Ali: "if one word in
      arabic make it rtl"), sits at its turn's leading edge (tests/unit/test_chat_sources.py).
    - The long-form test (../analysis-bench/longform/: SPEC.md, 80 questions written by 8
      agents, each quote checked against its page; run_long.py scores key points, pages
      cited and whether the length suits the case): 22.5% pass on qwen3:8b. Long question,
      short answer 62.5%; short, short 37.5%; long, long 8.3%; short question, long answer
      0% (15% of the key points; half the answers too short). Long answers are the weak spot.
    - The hand test: ../hand-test-library (the 150 documents and the 8 books, light import),
      ../start-hand-test.bat, ../hand-test-guide.md (45 questions: right in earlier runs,
      facts in the passages the app's search picks on the combined library, expected
      answers read against the source pages by agents and every flag re-read;
      ../analysis-bench/hand-test-tools/), ../hand-test-contents.md.
    - Commits on feat/new-ui, local, at Ali's request: 8d5d982 (everything since the new
      UI), 6b62699 (light theme), 2e75a3c (listing), e446e95 (row selection, right to
      left), 00d1f9c (sources). Not pushed.
    - Found, not fixed: Arabic PDF reading (footnote numbers fused into words with pieces
      of the line swapped, «لله» stored as «لهل», verse scattered into letters, a few
      years misread); a summary of one named document cites no page and gets the "cites
      no page" note; the reply that came back empty on the library path shows nothing;
      the window flickers while opening; the tested settings (400-token passages, 24
      passages) are not the app's defaults (800, 16).
    - Pages for the presentation: results https://claude.ai/artifact/Wgp2qUGDC5EgmWtZoE4ajx ,
      samples https://claude.ai/artifact/J7a2MmqXwqd8c92sBUWZpR (121 history answers) and
      https://claude.ai/artifact/L1xDuNo1JvnNT57QV5pqGh (the long-form test).

`Task 64: After the hand test: the 14B model, grounded answers, right-to-left, the rally documents`

    Ali (2026-11-11, around the 14:00 presentation): "at max it must respond with 20
    seconds", "always if one word in arabic make it rtl", "why when I click on it nothing
    opens", "lets use the 14B for now", and "generate some documents like the one that
    can be sent to police about people that arranged rallies ... 100-200 documents ...
    let me ask him who attended between specific dates".
    - This machine answers with qwen3:14b now: config/local.toml (not in git) has
      [chat] model = "qwen3:14b", top_k = 18, context_tokens = 7000 and [llm] n_ctx =
      12288. To go back, delete the three [chat] lines and set n_ctx to 16384. First
      answer after a start about a minute (the model loads), short answers 11-14 s, long
      ones 43-55 s. On the 121 history questions 14B with the dialect step was 61.2%
      (median 11.8 s, 89% within 20 s); 8B with the one-book rule 60.3% (7.3 s).
    - 29adb10: a source whose title has "&" keeps its page in the source line.
    - 01c4e52: when three passages or more match the question closely (similarity 0.45),
      the turn says the question is about the documents and must be answered from the
      passages with their numbers ([chat] grounded, on by default; the prompt file is
      unchanged, the rule rides in the language rule). The general-knowledge answer after
      "not found" is asked in standard Arabic too («إيمتى» was read as a name). Tried on
      9 questions with 14B: the two long answers cite pages now but are still thin (2 of
      11 and 3 of 9 key points); not measured on the benchmark sets.
    - b229d64: an answer that is mostly Arabic runs right to left on every line, list
      lines too, and a mixed Arabic message sits on the right.
    - The rally test documents (outside git, ../analysis-bench/rallies/): make_rallies.py
      draws one invented world (64 members of 8 civic committees in 5 cities, 18
      witnesses, 26 gatherings from January to October 2026) and writes 207 Word files
      from it: per gathering a field report, the notice to the municipality, the list of
      participants, the minutes of the preparation meeting, for most a witness statement,
      for one in three the municipality's follow-up letter; 10 monthly summaries (with
      organisers and the participants of each gathering); 64 participation records, one
      per member. Every file's first line says the names and facts are invented.
      world.json is the truth, questions.md the 14 questions with their answers
      (../rallies-test-guide.md for Ali). import_rallies.py loads them into
      ../hand-test-library without the summary and people stages (24 s);
      remove_rallies.py takes them out; search_rallies.py checks, with no chat model,
      what the search hands the answer model: on all 14 questions every expected name
      and date is in the passages. The answers themselves were not run: Ali was using
      the app.
    - Why the monthly summaries and the records: a first version without them gave the
      search 9 of 16 organisers for "who organised between 1 June and 31 July" and 2 of
      4 dates for one person's year. A range of dates is not something the meaning
      search can follow, so the answer has to sit in a document that covers the range.
    - Not done: the people records (Entities) for these files, the measurement of the
      grounding rule and of 14B on the full sets, part-by-part answers for long
      questions, a source for the summary of a named document.

`Task 65: Lists of thousands of names, read from every row of the documents' tables`

    Ali (2026-11-11, afternoon): "i need documents from 2005 to 2026 ... each question can
    return thousands of names ... large data and large answers", then "show me the
    accuracy result and the examples i can start testing" and "an artifact with what is
    running and what test". NOT FINISHED: the full suite has not run, nothing of this
    task is committed.
    - Why it could not work before: a question gets 18 passages. "Who took part between
      2010 and 2015?" has 4,378 names in 325 lists; no model reads or writes that.
    - What was built (services/records.py, nlp/periods.py, storage/sqlite/
      record_repository.py, migration 0036_records.sql, llm/prompts/chat_records.md):
      the tables of every document are kept as rows with the day they are dated; a
      question that names a period (read by rule, Arabic, English, French) or a name
      held in a column of names is answered from all the rows. The model's part is one
      short call: which kind of table, which column, what a person did as the table
      writes it («نظّم» is «منظم»), and the names when the question is in another
      language. Everything else is read from the question's own words here: every run
      of them that a column holds, or that the documents say of themselves in their
      title and opening lines. The first versions let the model say where a limit
      applies; it put «في جبيل» on the column of where people live, the question's
      dates on the column of dates, and answered about a committee it had been shown
      instead of the one asked.
    - Guards, each from a wrong answer seen: one figure worked out of the rows (a share,
      an average, the largest) is not a list; a question that asks who, or how many
      people, is answered by a column of names; a question that names a person gets
      that person's rows; "what happened" is the table whose rows carry their own
      dates; a list of people is limited by what its document says of itself, whole
      rows by what the rows say; the words of a date are not names («الثاني», «عام»);
      two towns joined by «و» are either; a column's most common value is never read as
      a limit («من شارك» is not "only those written «مشارك»"); a town with nothing in
      the period gives nothing, not the people who live there.
    - The search reads the period too (ChatRetriever.retrieve `dated`, SearchFilters
      dated_from/dated_to): the passages of the documents dated in the period take turns
      with the rest. «لماذا اعتصم سائقو النقل العام في طرابلس سنة 2011؟» went from "not
      found" to the right cause with its source.
    - A very long earlier answer goes back to the model cut to 6,000 characters
      (_HISTORY_CHARS): one list was several times the model's context.
    - Settings: [chat] records = true. The tables are read on the first question after
      an import (RecordIndexer.sync, 200 documents a transaction: 4,087 documents in
      about 17 s), not during the import itself.
    - The test archive (outside git, ../analysis-bench/archive/): make_archive.py writes
      4,087 Word files, 2005-2026: 1,179 gatherings of 30 committees in 10 towns, 6,000
      people, 100,202 names in the participant lists; every file says in its first line
      that it is invented. world.json is the truth. Library ../archive-library,
      ../start-archive-test.bat, ../archive-test-guide.md.
    - Measured on qwen3:14b through the app's chat (ask_archive.py, ask_fresh.py), each
      list checked name by name against world.json:
        set A, the 16 questions the feature was built against: 16 of 16;
        set B, 16 fresh questions: 11 of 16 on the first try, 15 of 16 after the fixes
          they led to (no longer fresh);
        set C, 16 more fresh questions: 14 of 16, first try and with the final code.
      Median answer 4.5 s. The fair figure is 14 of 16.
      Still wrong: an English question naming Baalbek; «من شارك في مسيرات عام 2014؟»
      (737 of 751 names); «كم واحد شارك بتحركات طرابلس سنة 2025؟» (207 of 303).
    - The other library (a copy of ../hand-test-library, 55 questions,
      ../analysis-bench/records-check/hijack_check.py): 43 left untouched, 12 cost the
      one model call, 9 of those answered from the rows (the rally questions), 3 left to
      the search.
    - Tests: tests/unit/test_records.py, test_periods.py (59). The chat tests touched
      passed before the last changes (218); the full suite was started and stopped at
      2% because it made Ali's answers take 25 s. It has to run once.
    - Not done: the full suite; a list of thousands of lines seen in the real window
      (the label alone draws 3,000 lines in about 1 s); tables of PDF files; names that
      are only in running text; lists over 5,000 names are counted whole and written to
      5,000; the three wrong answers above.
    - Page for Ali: https://claude.ai/artifact/QmHgs4nnpmvctTU62ijn35 .
    - Found by Ali opening the app (15:45): ../start-archive-test.bat had a broken path
      (written with printf, its "\a" became a bell character), so it could not open the
      archive; rewritten. And under "not found" the general-knowledge reply said the
      question back: such a reply is left out now (chat_service._echoes,
      tests/unit/test_general_echo.py).
    - Ali asked the 4,378-name question in the window (15:55): "Not Responding". The
      answer turn alone takes 3.3 s to draw that list and 1.4 s more at every resize.
      Now the page shows the count and the first 200 lines (records.LISTED_IN_CHAT) and
      ChatAnswer.whole carries all of it, which the chat screen saves as a Word file
      under the answer (chat_actions.answer_file; 4,378 names: 68 KB in 2.5 s). The
      limit of 5,000 written names is gone. Chat tests: 300 pass. Not yet seen in the
      real window; an Excel file would suit a list better.
    - "whyy always not responding" and "can we make it better ui uix" (16:10). The
      window he asked in still ran the code from before the fix and held the 4,378-name
      answer as one label: every new message laid it out again. Now: one bubble draws at
      most 400 lines (chat._page_of), for answers saved before; and a list answer is a
      table of its own (screens/chat_result.py ResultTable): the figure and what it
      counts, the conditions as tags, a search field, sorting by a click on a column,
      Copy, Save as Excel (chat_actions.table_file, services/table_sheet.py), the source
      links folded behind "Show the sources". The rows travel as ChatAnswer.table
      (core AnswerTable) and are kept with the message (migration
      0037_chat_answer_table.sql), so a reopened chat shows the same table. 4,378 rows
      are shown in 0.5 s, searched in 0.02 s. The Word file of the whole list is gone:
      the table and its Excel file replace it. In the Arabic interface a table cell in
      Arabic now starts at the right, under its header (widgets/table.py). Tests:
      tests/unit/test_chat_result.py (10); chat and interface tests around it 349 pass.
      Seen only in pictures drawn offscreen (../new-list-answer.png), not in his window.

`Task 66: Ali's hand test of the archive, scored and fixed: incidents read from every report, no more circles, answers in seconds`

    Ali (2026-11-11, evening): "revise what i did in the events archive and check how
    much the error he had and continue optimizing, tomorrow i will recheck". NOT
    COMMITTED. See "State" at the end for what ran.
    - What he asked, and the score (his ten questions in the archive library, read from
      its chat tables and log, each checked against world.json): 3 right (the two name
      lists, "was there shooting"), 4 partly (why + who gave 25 of 56 names; "explain the
      incident" twice; "where is X named" showed 55 of 58 documents), 3 wrong (all
      sit-ins: the same nine paragraphs ten times, 39 minutes; "were there incidents in
      2015": "none", with ten in the reports; "which incidents 2010-2025": all 869
      events). 7 of the 10 took over 20 seconds.
    - Where the time went: the model read every message before anything else (6 s, 18 s
      the first time). Now a message that is a question and nothing more is not read
      first (assistant._plain_question; of the 462 benchmark requests it skips 46, of
      which 41 are questions and the other 5 are not the reader's to settle).
    - The 39 minutes: an answer cut at its token cap is carried on three times, and the
      model was going round in a circle. A reply whose line comes a third time is
      stopped there and one round of it kept (llm/loops.py, in both adapters).
    - Follow-ups: the rewrite turned Arabic questions into English (Arabic documents
      searched in English, Arabic tables read with English names), and took a question
      with its own dates or "all" as about the question before it. Now: a question that
      gives its own dates or says "all" is searched as asked; a rewrite in another
      language is asked for again, or dropped for a question of five words that points
      at nothing; one that comes back as asked or unusable for «الحادثة», "that", is asked
      for in full (chat_service._follow_up).
    - Incidents (the three wrong answers): what was asked about is one line of prose in
      each field report, under «خامسًا: الحوادث». A document written under headings is now
      kept as a row of its own, a heading a column (records.fields_in, migration
      0038_record_reading.sql; the documents are read again once, 4,087 in about 40 s).
      What all the reports of a period say under one heading is a handful of different
      sentences: the model judges each once (what happened in it, then whether that is
      what is asked: chat_records_select.md) and the program counts the documents. Which
      questions go there is settled in code before the model is asked for a table: a
      "whether" question straight away, any other after one short call
      (chat_records_heading.md). When none says it, the answer is that, with what they
      do say.
    - Lists with no period («كل الاعتصامات مع عدد المشاركين»): read from all the rows when
      the question asks of all, whether, how many or who, and uses a word of the tables.
    - Why + who: the reason from the search, the whole list as a table under it
      (AnswerTable.beside_text; the chat screen keeps the text shown).
    - "Where is X named": the documents that name them in their text are rows of the
      table too, with the sentence.
    - Roles, settled in code: of several roles the model lists, the one the question
      says; "who took part" is everyone; "the names of the organisers" asks who; «العام»
      inside a name is not a date; a kind of event in the plural; a committee by part of
      its name.
    - Measured on qwen3:14b, every list checked against world.json:
      his ten questions: 11 of 11 in the last run (9 to 11 over the evening's runs: the
      two "explain the incident" follow-ups vary), median 8 s, two at 22 s;
      unseen sets, first try: set D 7 of 17 (the planner sent incident questions to the
      table of events: that choice moved into code), set E 12 of 16, set F 11 of 15;
      after their fixes 17, 16 and 13. The fair figure for the new kinds of question:
      23 of 31 on E and F, about three in four;
      the three sets of the afternoon with the final code: see State.
    - Known wrong: a question about injuries counts the quarrel "without injuries"; the
      reason half of why + who comes only when the search finds the report; an English
      question that names an Arabic town; reports whose sections all differ (more than
      90 different texts under a heading) are left to the search; a question with no
      period now costs one short model call on more ordinary questions of a mixed
      library (25 of 55 hand-test questions, 12 before).
    - Files: services/records.py, services/chat_service.py, services/assistant.py,
      llm/loops.py, llm/ollama.py, llm/llama_cpp.py, core/models.py, storage/sqlite/
      record_repository.py, migrations/0038_record_reading.sql, prompts chat_records.md
      (changed), chat_records_select.md, chat_records_heading.md (new), gui/screens/
      chat.py; tests test_record_forms.py (30), test_reply_loops.py (7),
      test_plain_question.py (17), more in test_chat_service.py, test_records.py,
      test_chat_result.py. Outside git: analysis-bench/archive/ask_hand.py,
      ask_fresh3.py, ask_fresh4.py, ask_fresh5.py, final.sh, regress.sh;
      analysis-bench/records-check/select_check.py, about_check.py;
      ../archive-recheck-guide.md for Ali.
    - State (2026-11-11, 21:10): not committed; not seen in Ali's window (the answers
      were drawn off-screen with the chat's own code). The afternoon's sets with the
      final code: A 16 of 16, B 15 of 16, C 16 of 16 (the two wrong answers of C are
      right now); the hand-test check: the same 9 questions answered from the rows.
      Tests with the final code: the 155 window tests pass; of the 4,987 unit tests all
      pass but one skipped -- in the one whole run 66 failed with "no such file",
      because I ran other pytest sessions beside it and pytest clears older temporary
      folders; their 13 files pass when run alone (test_gui_search's "typing never
      blocks" only on its own: it is a test of timing); integration on the graphics
      card: 72 pass, 1 fails as it does on the last commit (test_eval_chat
      facts_present 0.66 to 0.68 against 0.70; 0.64 on HEAD), the 3 that run the model
      on the processor were not run (minutes each). Run the suite alone next time, and
      as `pytest tests/e2e`, `tests/unit`, `tests/integration -k "not llama_cpp"`.
