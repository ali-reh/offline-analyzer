# Template filler work

Task 1: TF1, the template filler flow in my own words

    Why: before any template code, the flow in template-filler-plan.md needed writing down
    from the user's side, so a misunderstanding shows up now and not after three
    tasks of code.

    Added docs/templates/flow.md (one page): who uses it, the eight steps as a table
    (what the user sees, what happens underneath, which existing part of the app it
    reuses, which TF tasks build it), the three rules that run through every step
    (the template is never written to, no invented facts, nothing generated without
    approval), and ten open questions.

    Every "reuses" reference was checked against the code: sha256_of in
    ingestion/scanner.py, ExtractorRegistry in ingestion/registry.py,
    LanguageModel.chat(json_schema=, think=) in core/ports.py, ChatService.ask and
    chat_router.py, prompts/loader.py, DataTable / ScreenState / Worker, pills.py,
    health_service.py, and the "Export to" picker in interfaces/gui/services.py.

    Two things the check turned up are in the open questions. widgets/page_view.py
    is a text browser, so TF21's page preview needs a new image widget. The DOCX
    extractor returns a whole file as page 1, so DOCX traceability is limited to
    the quote.

    Docs only, so no tests were run. To try it, open docs/templates/flow.md and
    answer the open questions, or turn them into rows in the decisions table in
    template-filler-tasks.md.

Task 2: TF2, template test material

    Why: the template filler needed realistic templates to be built and measured
    against, with no personal data: every hard case TF2 lists, and the sources
    that fill each template.

    tests/fixtures/templates/ now holds eleven templates. Nine are DOCX (two CVs,
    a cover letter, an internship report, a business proposal, a service
    contract, a general form, an Arabic RTL CV, meeting minutes); the other two
    are a PDF form and a flat PDF. Between them they cover {{placeholders}},
    [brackets], «MergeFields» (fldSimple and complex), content controls (text,
    date, drop-down), Label: ____ in its common variants, empty cells beside
    labels, placeholder rows and empty rows to repeat, a repeating bullet,
    headers and footers, merged cells, a nested table, split runs, and right to
    left throughout.

    sources/<template>/ holds what fills each template: hand-written .txt, a
    two-page old CV as PDF and a weekly log as DOCX. They deliberately leave some
    fields missing (phone, supervisor email) and disagree on two (graduation year
    2025 vs 2026, budget total 12,400 vs 11,900 USD).

    manifest.yaml is the ground truth for TF3, TF7, TF9 and TF12: every field's
    key, kind, how it is marked, where it is, whether it is split, and the
    expected status and value. It also flags prose the model writes (written:
    true) and signature lines that stay blank (leave_blank: true). README.md has
    one row per template saying what it tests.

    The .docx and .pdf files are built by scripts/make_template_fixtures.py, next
    to the existing make_fixtures.py rather than inside the fixtures folder as the
    plan said. A rebuild is byte-for-byte identical (fixed zip dates, no PDF id),
    so a template's sha256 only changes when the template does.

    tests/unit/test_template_fixtures.py (43 tests) keeps the three in step:
    every marker is in the part the manifest names, split markers really are
    split in the XML, every expected value appears in a source, the PDF form has
    exactly the manifest's fields, the Arabic template is RTL throughout, and no
    email domain other than example.com/.org appears anywhere.

    Checked: all 43 tests pass, ruff is clean, and two builds give identical
    hashes. All ten DOCX files open in Word (through COM, with repair turned
    off) and convert in LibreOffice headless. Word sees the internship report's
    8 content controls and the contract's 12 merge fields. A rendered page of the
    Arabic CV reads right to left with a mirrored table. LibreOffice and Word are
    both installed on this machine, which matters for D3 (TF13, TF21).

    To try it: python scripts/make_template_fixtures.py, then
    .venv/Scripts/python -m pytest tests/unit/test_template_fixtures.py -q, and
    open any template in tests/fixtures/templates/ in Word.

Task 3: TF34 added, generating a template from what the user describes

    Why: Ali asked for the model to also create templates from a description, not
    only fill uploaded ones. Writing a template from scratch is often the
    harder part for a student, and the filler can then fill what it made.

    Added TF34 (L, Phase 3) to template-filler-tasks.md. The model returns a
    JSON structure (sections, fields, tables, repeating rows, language and
    direction) against a schema. A fixed builder, templates/docx_builder.py,
    turns it into a DOCX with {{placeholders}}, so the model never writes Word
    XML. The user previews and refines the draft in chat, and saving goes
    through TemplateService.add like an upload, with category, version, hash and
    profile. CLI first (templates generate), then a "Create with the model"
    action on the Templates screen. It depends on TF6, TF7, TF12 and TF18.

    Also updated the ID range to TF1…TF34 and the Phase 3 count to 8. The count
    was already stale at 6 after TF33.

    Planning only, so there was nothing to run.

Task 4: TF34 worked example, an FYP proposal template

    Why: Ali gave "generate me a proposal template for an FYP project" as the example
    request for TF34. A concrete example pins down what "generate a template"
    should produce, so the task can be tested and not just described.

    It is now the lead example in TF34. A short request gets a few questions
    first (group size, budget section, language), each with a default. The
    expected draft is spelled out: a title page with project, university and
    supervisor fields and a repeating students row; the usual FYP sections, each
    with an instruction line (objectives, timeline, budget and references
    repeat); the title in the header and page numbers in the footer. Follow-ups
    like "we are three students" or "remove the budget" change only that part.
    It is also in the acceptance criteria, so the example becomes a test.

    Planning only, so there was nothing to run.

Task 5: TF3, Qwen3-8B against Qwen3-14B for template work

    Why: the template filler needed a model chosen by measurement, along with the
    largest context window that stays on the 12 GB card. A bigger model is
    not better by default: chat measured 8B ahead of 14B (chat-bot-work.md
    Task 31), so templates needed their own numbers.

    Added evaluation/templates.py, which scores the template filler's two jobs
    against TF2's fixtures:
    - Extraction: a template's fields and its sources' text in, each field's
      status, value and quote out, as JSON against a schema built per template.
    - Writing: approved facts and a style in, one field's text out.
    Each field comes back as correct, missed, wrong (a value the sources hold, in
    the wrong place), invented (a value no source holds) or invalid. Writing is
    checked for word limit, language, numbers not in the facts, pronouns not in
    the facts, and leftover placeholders.

    New files: the prompts llm/prompts/template_extract.md and template_write.md,
    which TF9 and TF10 build on, and tests/fixtures/templates/writing.yaml (six
    cases, one Arabic). scripts/compare_models.py gained --set templates, --think
    off|on|both, --n-ctx and --no-probe. The probe loads each model at window
    sizes from 8192 to 40960 and reads Ollama's /api/ps to see how much stays on
    the GPU.

    A bug, found and fixed before the numbers were used: a plain list such as
    skill bullets got a schema of empty objects. Such a field was then scored
    correct whenever the count matched, so the first run was stopped. The fix
    split the kinds into list (strings) and table_row (column mappings) across
    the manifest, schema, prompt and scoring, and the whole run was redone.

    Results, one run of each, 90 fields across 10 templates:
    - Fields correct: 8B 82 (off) and 83 (on), 14B 81 (off) and 83 (on).
    - Invented: 0 in all four runs.
    - Writing passed: 5, 5, 6 and 5 of 6.
    - Seconds per template: 12.0, 24.2, 20.5 and 36.6.
    - 14B is fully on the GPU only up to n_ctx 16384; 8B up to 40960.
    - A two-page CV with the template is 1,337 tokens, so it fits easily.
    So extraction is a tie. 14B silently picked the disputed proposal total in
    both runs, where 8B flagged it as uncertain. 14B writes in CV style, while
    8B writes "Maya Rahal is..." and gives her a gender the facts never state.
    Most errors in every run are a value copied with the words around it, which
    is a prompt fix for TF9.

    Ali chose qwen3:14b: templates.model in config/default.toml (new
    TemplatesSection in settings.py). Chat and summaries stay on qwen3:8b. The
    numbers, the trade-off, and what TF9 should change are in
    docs/templates/model-choice.md, with the raw report beside it in
    model-choice-2026-10-26.json.

    Checked: 26 unit tests for the scoring (tests/unit/test_eval_templates.py),
    the full run, and the long-CV measurement.

    To try it: python scripts/compare_models.py qwen3:8b qwen3:14b --set
    templates --n-ctx 16384 (about 20 minutes).

Task 6: TF4, template and project models and ports

    Why: every later task stores, reads or fills these objects. Defining
    them once in core/, with the rules that must always hold (a found value
    has a source and a quote; a template is never deleted), keeps storage,
    services and screens from each inventing their own version.

    Added the domain to core/models.py:
    - Template (archived, never deleted) and TemplateVersion (a pinned copy and
      its sha256).
    - TemplateField: key, label, kind, required, every place it sits
      (FieldLocation: part, marker style, marker, XML part, path), a table row's
      columns, and leave_blank for lines signed by hand.
    - FillProject (draft, ready or approved, pinned to a template version),
      ProjectSource (extract only, keeping the reason a file could not be read),
      FieldValue, ProjectMessage and ProjectVersion.
    FieldKind has the five kinds from the task: text, paragraph, date, list and
    table_row. A list is strings; a table row maps columns to text.

    FieldValue refuses to be "found" without a source and a quote, so no later
    code can present a guess as a fact. core/ports.py gained
    TemplateRepository (no delete) and ProjectRepository.

    Checked: tests/unit/test_template_models.py (6 tests), including one that
    walks core/ and fails if it imports another layer, TF4's acceptance. make
    typecheck passes.

Task 7: TF5, templates and projects in SQLite

    Why: a project has to survive closing the app, and a template a project
    was filled from must never disappear under it. The database is where
    those two promises are kept, so the schema enforces them rather than
    trusting every caller to.

    Migration 0023_templates.sql adds eight tables: templates,
    template_versions, template_fields, fill_projects, project_sources,
    project_fields, project_messages and project_versions.
    - A project is pinned by a composite foreign key into
      template_versions(template_id, number), so a version a project uses
      cannot be deleted, and a project cannot point at a version that does not
      exist.
    - Everything a project owns cascades with it. Nothing cascades from a
      template.
    - Paths are stored relative to the data folder, so switching libraries in
      Settings does not break them.

    storage/sqlite/template_repository.py and project_repository.py hold the
    Database like the other repositories. Removing a source sends what was found
    in it back to missing in the same transaction. The tables are described in
    docs/schema.md.

    Checked: 3 migration tests in test_sqlite_migrations.py (delete cascades and
    leaves the template; a used version cannot be deleted; removing a source
    unlinks its values) and 10 repository tests in test_template_repository.py.
    mypy confirms both classes satisfy their ports.

Task 8: TF6, template library service and CLI

    Why: the app's rule is service first, then CLI, then screen. The
    template library had to work from the terminal before the Templates
    screen (TF15) is built on it, and an uploaded file must never be
    changed.

    services/template_service.py covers add (copy into data/templates/<id>/,
    sha256, an exact duplicate is recognised and nothing copied), new version
    (same type only, numbered after the last), duplicate (its own copy of the
    file and the fields), rename, category, archive/unarchive, and list.
    Templates are found by id, id prefix or name; two matches is an error, not a
    pick. The upload is only read. The data folder is asked for on every call,
    because Settings can switch libraries while the app runs. It is wired as
    Container.templates.

    The CLI is offline-analyzer templates add | list | rename | category |
    duplicate | archive | unarchive | version. category, unarchive and version
    go beyond the task's list, because the acceptance says every operation works
    from the terminal. Mistakes print one line and exit 1.

    Checked: tests/unit/test_template_service.py (8 tests on the new
    FakeTemplateRepository in tests/fakes.py, including the upload's hash and
    modified time before and after) and test_cli_templates.py (3 tests running
    every command on TF2's templates). It was also run from a real terminal
    against a scratch library. The full suite passes: 1609 passed, 1 skipped.

    To try it: offline-analyzer templates add tests/fixtures/templates/cv_modern.docx
    --category CV, then templates list.

Task 9: TF7, finding the fields in a DOCX template

    Why: the filler needs to know every place a value goes before anything can be
    filled, and Word hides those places in many forms. Some are split across
    runs, some sit in content controls or merge fields, and some are only a
    label with a blank line or an empty cell beside it.

    Added templates/docx_fields.py (DocxFieldReader, the new TemplateFieldReader
    port). It reads the document, header and footer XML directly and finds:
    - content controls (w:sdt, by tag);
    - MERGEFIELDs, both as w:fldSimple and as complex fields;
    - repeating tables, either a header over empty rows or a placeholder row
      under a header, as one table_row field each;
    - bullets that are each one placeholder, as one list field;
    - {{placeholders}} and [brackets]; a bracketed instruction becomes a
      paragraph field named after its section;
    - Label: ____ blanks: underscores, dots, underlined spaces, two on a line;
    - empty cells beside a label, including through merged cells.
    Every pattern is matched on a paragraph's whole text, never run by run, so
    a split placeholder is found once.

    A label used twice for different things ("Name:" under each party, "Phone"
    on the form and under Emergency contact) is told apart by its column or
    heading, kept as the location's new context field. Signature lines and the
    date beside them are marked leave_blank. Each location's path ("p[12]@6:19",
    "tbl[2]/tr[1]/tc[1]", "sdt[3]") points back at its marker for TF12. Fields
    come in the order the template shows them.

    TemplateService now reads and stores the fields of each DOCX it takes in,
    on add and on a new version, from the copy and not the upload. A new
    command, templates fields <template>, prints them for review. lxml is
    imported only when a template is read, not at startup.

    One manifest change: emergency_phone's markers gained "Emergency contact",
    the context that now tells it apart. TF3's run used the old marker, which
    changes one field's prompt only slightly.

    The checkpoint the tasks set before filling, field detection reviewed
    against every TF2 template, is docs/templates/field-detection-review.md:
    the reader's real output per template, plus what it does not do yet
    (meaning and duplicate-joining are TF18; checkboxes, legacy form fields,
    footnotes; text boxes untested).

    Checked: tests/unit/test_docx_fields.py (31 tests). Per template, every
    manifest field is found in its parts and nothing else is, and every
    paragraph path points back at its marker. There is one test per hard case.
    The service and CLI gained 2 tests. 92 fields are found against the
    manifest's 91; the extra is the proposal's Client cell and the header's
    {{client_name}} as two fields, which needs TF18 to join.

    To try it: offline-analyzer templates add tests/fixtures/templates/cv_classic.docx,
    then templates fields cv_classic.

Task 10: TF8, the project workspace service

    Why: a template needed somewhere to be filled: a project holding what the user
    gives it, kept between runs. Sources are only extracted, never imported,
    so a CV given to one project does not turn up in Documents or Search (D4).

    Added services/project_service.py, wired as Container.projects:
    - start: a project on the template's latest version, pinned to it.
    - existing: the projects already started from a template.
    - add_files / add_text: file sources and pasted text.
    - set_value: a value typed by hand.
    - remove_source, fields (the pinned version's), open, and list_projects.
    A PDF template is refused with the reason: it is kept and previewed, never
    filled (D1).

    Sources are copied into data/projects/<id>/sources/ and read with the
    import's own extractor registry, OCR included, but never imported (D4). A
    file that cannot be read is kept with a reason a person can act on, and the
    others are still read:
    - "is password-protected";
    - "There is no reader for .xyz files";
    - "No file at ...";
    - "No text could be read from ..."
    A value typed by hand takes the shape its field's kind needs: text, a list
    of strings, or rows keyed by the table's columns. A locked field refuses it.

    "Continue or start a new version from it", which was open questions 4 and 5
    in flow.md, now works like this. Continuing reopens the project, still
    pinned to its version. A new version is a new project on the template's
    latest version that carries over:
    - the old project's sources, copied into the new project's folder;
    - its style;
    - its values for fields the new version still has, with found values
      pointing at the copied sources.
    Values with no field left are reported as dropped, and the old project is
    left as it was.

    Checked: tests/unit/test_project_service.py, 9 tests on the real container
    and TF2's sources:
    - the pin holds after a template edit, and a PDF template is refused;
    - one bad file among four good ones (a password, an unknown type, a missing
      file) does not stop the rest;
    - the original file is unchanged, and nothing reaches the library;
    - pasted text, values typed by hand and a locked field;
    - the project is all there after the database is closed and a new
      container opens it;
    - a new version carries values over and drops one;
    - a project is found by id prefix or name, and an ambiguous name is an
      error.

    The full suite passes: 1651 passed, 1 skipped (the existing SQL-dump skip).
    Ali confirmed the "new version is a new project" reading, and flow.md's
    open questions 4 and 5 are marked decided.

    There is no command for this yet; that is TF14.

Task 11: TF9, finding field values in the sources

    Why: this is the first step where the model touches a project, and the
    one place the filler could put a made-up fact into someone's CV or
    contract. TF3 showed that both models invent nothing when asked for facts,
    but that 14B silently picks one value when two sources disagree. So the
    model is asked only for evidence, and code decides what to believe.

    Added services/field_extraction.py (FieldExtractor). The model lists every
    place in the sources a field's value appears: value, source, page and
    quote. Code then decides:
    - A value no source holds is dropped and logged, never stored. A field
      left with nothing is missing.
    - A quote the page does not hold word for word is replaced by the value
      itself, which it does hold. A wrong page citation is corrected to the
      page that has the value.
    - Two different values make the field uncertain, with both kept as
      candidates. The model is never left to choose. One value written two
      ways ("Ms. Dana Aziz" and "Dana Aziz") is one value, kept at its barest.
    - List items and table rows are grounded one by one and pooled without
      repeats. A table cell the sources disagree on ("2025 or 2026") makes the
      rows uncertain.
    - Sources longer than one call's budget are read in batches, cut between
      paragraphs if one page is too long. Evidence from every batch is pooled
      before anything is decided.
    - Lines signed by hand are never sent. A reply that is not JSON is asked
      for again once, then counted.

    The prompt (llm/prompts/template_extract.md) now asks for evidence, and for
    the bare value, with TF3's examples ("30", not "30 days from invoice").
    ProjectService.extract stores the decided values, but never replaces a
    value the user typed, approved or locked; it reports those as kept. It
    skips sources that could not be read, and says plainly when there is no
    model.

    Settings: [templates] gained think = true (extraction reasons first, the
    only setting that caught a disagreement in TF3), max_tokens = 6144 and
    context_tokens = 8000. Both fit llm.n_ctx 16384, where 14B stays on the
    GPU. The template model is built from templates.model in bootstrap.py, as
    chat.model is.

    TF3's eval now runs this same extractor, so compare_models.py --set
    templates measures exactly what the app does. A side effect: an invented
    value now scores as missed, not invented, because the extractor drops it
    before it can be stored.

    Checked:
    - tests/unit/test_field_extraction.py, 18 tests with a scripted model, one
      per rule above.
    - test_project_service.py gained 2 tests: the user's own values are kept,
      and there is a clear error without a model.
    - test_eval_templates.py was updated to the evidence format.
    - 106 tests in the touched files pass, and ruff and mypy are clean.

    Real-model results:
    - tests/integration/test_field_extraction_models.py runs all ten TF2
      templates on each backend.
      - llama.cpp (the local qwen2.5-7b GGUF) passed all 3 checks. It runs on
        the CPU here, because the installed llama-cpp-python has no GPU
        support, so that half took about 20 minutes.
      - Ollama (qwen3:14b) first failed one check: it put the kick-off
        meeting's date into the proposal's date. That value was in a source,
        so not invented, but it was the wrong fact. The prompt gained a rule
        that a date belongs to a field only when the source says so. Rerun:
        3/3 passed.
    - The first re-measure turned up two code bugs, both fixed with tests:
      - A table row disputed between sources came back as two rows. Rows that
        differ in one column only are now one row, "2025 or 2026", and the
        field is uncertain.
      - "Python, SQL, Git, Docker", quoted from one line, was read as four
        disagreeing values. Pieces of one quote that stand together as a list
        are now joined. "2025, but now 2026" in one quote still disagrees.
    - Final re-measure, qwen3:14b with thinking on:
      - 86/90 fields correct (TF3: 83);
      - 0 invented;
      - 0 found without a real quote (TF3: 2);
      - writing 6/6;
      - 44.2 s per template.
      The 4 still wrong are two values copied with extra words ("30 days from
      invoice") and two disagreements the model never reported (the proposal
      total, and in this run the graduation year). Code can only flag a
      disagreement the model lists. All of this is in
      docs/templates/model-choice.md, with the raw report beside it.
    - tests/unit/test_field_extraction.py now has 21 tests.

    To try it: pytest -m integration tests/integration/test_field_extraction_models.py
    (a few minutes per backend). There is no command yet; that is TF14.

Task 12: TF10, the guided conversation

    Why: extraction leaves gaps (a phone no source gives) and conflicts (two
    graduation years), and only the user can settle them. Talking is the
    natural way to do that, but a chat only helps if what the user says
    actually changes the fields. Otherwise they fix things twice, once in the
    chat and again in the table. The chat must also never become a way for
    the model to slip in a value nobody said.

    Added services/fill_chat_service.py (FillChatService), wired as
    Container.fill_chat on the template model (qwen3:14b). Each turn is two
    calls, routed rather than tool-called, so llama_cpp works too:
    1. The update call (JSON, no reasoning, llm/prompts/template_chat_update.md)
       says what the user's message changes: values, fields the user confirms,
       and a writing style. Code checks each update before applying it:
       - the value must be in the user's message, or be one of the values the
         sources disagreed on ("the second one" settles 2025 or 2026);
       - the field must exist, and be text, a date, prose or a list;
       - a locked field is never changed.
       An applied value is stored as typed by the user. Anything rejected is
       named in the turn, with the reason.
    2. The reply call (llm/prompts/template_chat.md) streams through on_token
       like ChatService.ask. Code, not the model, builds the list it may ask
       about: missing and uncertain fields that are not confirmed. A confirmed
       field is therefore never asked about again.

    The first turn (opening) says what the template needs and what is already
    there, then asks the first questions. The reply is in the language of the
    user's last message; the opening uses the language of the template's
    labels. The style is kept on the project. Both sides of every turn are
    saved in project_messages, the assistant's with the fields it changed.
    ProjectService gained approve_values, set_style and template_of. Settings
    gained templates.chat_max_tokens = 1024 and history_turns = 6.

    Table rows are not set from the chat: one sentence rarely holds a whole
    row. They are edited in the fields table (TF16) or by a targeted revision
    (TF25).

    Checked: tests/unit/test_fill_chat.py, 12 tests on the real container with
    a scripted model:
    - the opening is streamed and saved;
    - a correction changes the field and is recorded on the message;
    - a value the user did not say is rejected;
    - picking one of two disputed values settles the field;
    - a locked field is untouched;
    - confirmed fields are absent from what it may ask about;
    - the style is kept, and it replies in Arabic or English to match;
    - history goes with each turn;
    - a broken update reply changes nothing but still answers.
    Ruff and mypy are clean.

    Real model: tests/integration/test_fill_chat_model.py passed 2/2 on
    qwen3:14b. A correction in the chat ("I live in Tripoli now") reached the
    city field as typed by the user, and an Arabic message got an Arabic
    answer.

Task 13: TF11, approval before generation

    Why: a generated CV or contract goes out under the user's name. Nothing
    should be written into it until they have looked at the values and said
    yes. That yes must not quietly survive a later change, or the document
    would be generated from values nobody approved.

    A project's status is kept in one place, ProjectService._changed, run
    after every change:
    - draft: a required field is still missing or uncertain. Lines signed by
      hand never count.
    - ready: every required field has a value.
    - approved: the user approved it with ProjectService.approve. Approval is
      refused while the project is a draft, naming the fields still open.
    - Any change after approval sends it back to ready, or to draft if the
      change emptied a required field, and records what changed in the new
      reopened_by column (migration 0024): the field keys, "style", or the
      name of a removed source.
    The changes that count:
    - a value set by hand or from the chat;
    - re-extraction that changes a value (the same value again does not);
    - a new writing style;
    - removing a source a value came from.
    Confirming a field, or setting the same value again, keeps the approval.

    ProjectService.require_approved is the one gate generation has to pass.
    TF12 (generate), TF13 (export), the CLI (TF14) and the screens all call
    it. It refuses with the reason: still open (and which fields), or "since
    city changed". New error: NotApprovedError.

    A bug found while writing the tests: a change after approval went to ready
    even when it emptied a required field. It now goes to draft. The test that
    had hidden this, by accepting either status, now checks the exact one.

    Checked: tests/unit/test_project_approval.py, 11 tests:
    - draft until every required field has a value, then ready;
    - a draft cannot be approved, and is told which fields are open;
    - an uncertain field keeps it a draft, but signature lines never do;
    - require_approved refuses a draft and a ready project, and passes an
      approved one;
    - a value change undoes the approval and names the field, and the same
      value again does not;
    - a new style, a removed source, or re-extraction finding a different value
      each undo it;
    - the reason survives closing the app.
    The 42 existing project, chat, repository and migration tests still pass,
    and ruff and mypy are clean. The column is described in docs/schema.md.

Task 14: TF12, filling the DOCX into a new file

    Why: this is the step that produces the document the user actually sends.
    Everything before it collected and checked values; here they go into the
    template. A filled template that looks broken, needs Word to repair it, or
    damages the original is worse than no filler at all. So the original is
    only ever read, and every value keeps the look of the place it fills.

    Added templates/docx_filler.py (DocxFiller, the new TemplateFiller port).
    It resolves every place the field reader found against the template's XML
    before changing any of it, because cloning a row or a bullet shifts every
    index after it. Then it fills:
    - {{placeholders}}, [brackets], and the blank of "Label: ____": the
      characters are replaced in the runs they sit in. The value takes the
      formatting of the run the marker starts in (the cover letter's bold,
      dark-blue recipient stays so), and a marker Word split over several runs
      becomes one value.
    - «MergeFields», simple or complex: the field is unwrapped, so Word has
      nothing to update back to «Name».
    - Content controls: the value replaces the grey prompt, and the control
      stops showing as a placeholder.
    - Empty cells beside a label: the value goes in the cell.
    - Lists: one bullet per item, reusing the template's bullets, cloning the
      last for more, and removing unused ones.
    - Table rows: a placeholder row is cloned per item and the original
      removed; a header over empty rows has them filled in order, with extras
      cloned and unused ones removed.
    Prose of several lines on a paragraph of its own becomes several
    paragraphs in the same style. Paragraph properties are never touched, so
    right-to-left stays right to left. Signature lines are left alone. A field
    with no value leaves no placeholder behind. The reader's paragraph-text
    logic became text_segments, which both share, so a path's offsets mean the
    same to both.

    ProjectService.generate passes TF11's gate (require_approved), fills the
    pinned template version into data/projects/<id>/versions/v<n>.docx, and
    records it as "Draft <n>" (ProjectVersion) with the values it was filled
    from.

    Checked:
    - tests/unit/test_docx_filler.py, 20 tests:
      - per TF2 template, after filling, the field reader finds nothing left
        to fill except signature lines, every value is in the text, and the
        template's sha256 is unchanged;
      - one test each for kept formatting, split placeholders, multi-paragraph
        prose, merge fields, content controls (including the header's), blank
        lines and signatures, bullets, table rows, right to left, and fields
        with no value;
      - generate refuses an unapproved project, then makes Draft 1 and Draft 2.
    - All nine filled DOCX opened in Word through COM with repair turned off,
      and the contract's 12 merge fields came back as 0 fields. All nine also
      converted to PDF in LibreOffice headless. Rendered pages of the CV, the
      proposal and the Arabic CV look right: rows cloned, the unused budget row
      gone, right to left kept.
    - 73 template tests pass; ruff and mypy are clean.

    To try it: no command yet (TF14). In Python:
    container.projects.generate("<project>") on an approved project.

Task 15: TF13, exporting the finished document

    Why: a generated document is only useful once it leaves the app, as the
    DOCX someone edits or the PDF they send. PDF needs a converter that may
    not be on the machine. When it is missing, the user should get a reason
    and a fix, not a traceback. Exporting must also never disturb the
    project's own copy, which TF20's version history depends on.

    Added templates/pdf_converter.py (LibreOfficeConverter, the new
    DocumentConverter port). It finds soffice from templates.soffice_path,
    then PATH, then the places LibreOffice installs itself on Windows, macOS
    and Linux. It runs it headless with a profile of its own in a temporary
    folder, so a LibreOffice window the user has open does not block it. It
    writes into the temporary folder first, so a failed conversion leaves
    nothing half-written, and it times out after 180 s. Errors are
    ConversionError (now in core/errors.py), with the reason and how to fix it.

    ProjectService gained:
    - export(project, folder, version=…, formats=["docx", "pdf"]): writes a
      generated version (the latest by default) into the chosen folder as
      "<project> - <version>.docx" and/or ".pdf". The project's own copy is
      only read. A file already there is never overwritten; the new one gets
      " (2)". PDF is refused up front, with the reason, when it cannot be made,
      so nothing is half-written.
    - pdf_unavailable(): the reason, for the screen to disable PDF with.
    - exports(project): what was exported, where and when. Each export is
      recorded in project_exports (migration 0025), cascading with its project
      and version.
    A file name is made safe for any OS (no : / ? " and so on).

    Health: a new "Template export" row says "DOCX and PDF, through
    LibreOffice at <path>" when it is found. When it is not, it is a warning,
    "DOCX only", with the fix: install LibreOffice from libreoffice.org, or set
    templates.soffice_path. The existing health tests now treat LibreOffice as
    installed through a fixture, so whether the test machine has it changes
    nothing; two new tests cover found and not found.

    Checked:
    - tests/unit/test_project_export.py, 8 tests:
      - DOCX export, with the project's copy unchanged and still in place;
      - no overwriting;
      - PDF refused with the reason and nothing written or recorded;
      - DOCX and PDF together;
      - exporting an earlier version by number;
      - nothing to export before generating;
      - a safe file name;
      - a real PDF through LibreOffice that holds the filled values and no
        placeholder (skipped where LibreOffice is not installed).
    - The health and Settings-screen tests (61) pass; ruff and mypy are clean.

Task 16: TF14, the whole flow from the terminal (review checkpoint)

    Why: the app's rule is that nothing goes on a screen until the service
    behind it works from the command line. TF14 is where every piece built so
    far (library, project, extraction, chat, approval, filling, export) runs as
    one flow, so the mentor can review the whole thing before any screen
    (TF15, TF16) is built on it.

    Added interfaces/cli/commands/template_fill.py, registered on the
    templates group:
    - templates fill <template> --source FILE (repeat) --text "..." --out
      FOLDER [--pdf] [--name NAME] does the following:
      - starts a project. If the template already has projects, it offers to
        continue one or start a new one (TF8);
      - reads the sources, saying why any file could not be read;
      - finds the values;
      - shows a fields table with status (found, yours, uncertain, missing,
        and a tick when confirmed), value, and the file and page it came from;
      - opens the conversation. Plain text goes to the guided chat, streamed.
        The commands are /fields, /set key=value (a list as a, b, c; table
        rows as JSON), /style, /approve and /quit.
      - /approve approves the project, generates it, and exports it as DOCX,
        plus PDF with --pdf when LibreOffice is there; otherwise it gives the
        reason. Nothing is generated before approval succeeds.
    - --project reopens a project; --new-from starts a new version from one.
    - templates projects lists projects with their status, and why an
      approval was undone.
    Mistakes print one line and the conversation carries on. With no model,
    the chat is off but /set and /approve still work.

    Checked:
    - tests/unit/test_cli_fill.py, 8 tests through CliRunner with a stand-in
      model:
      - template to exported DOCX;
      - approval refused until the missing value is /set;
      - the chat, and quitting keeps the project;
      - continuing an existing project;
      - reopening by name;
      - mistakes that do not end the session;
      - no model;
      - an unknown template is one line and exits 1.
    - The checkpoint itself, on the real model (qwen3:14b), in a real
      terminal, in a scratch library. The transcripts are
      docs/templates/cli-walkthrough.md, for review.
      - The CV: 5 values found with their pages. The graduation year was
        flagged "2025 or 2026", uncertain, from the old CV and the notes, and
        settled with /set. The phone was given in the chat and applied.
        Approved, then Draft 1 exported.
      - The internship report: 8 values found, including the four weekly rows
        from a DOCX. The supervisor's email was given in the chat. Exported as
        DOCX and PDF.
      - Both DOCX files opened in Word with repair off and no placeholder
        left. The PDF's two pages look right: content controls and header
        filled, four task rows cloned from one empty row.
    - Ruff and mypy are clean.

    The full suite, run once for TF9 to TF14, passes: 1733 passed, 1 skipped
    (the existing SQL-dump skip).

    To try it: offline-analyzer templates add <a .docx> --name CV, then
    offline-analyzer templates fill CV --source <your file> --out .

Task 17: TF15, the Templates screen

    Why: everything so far was usable only from a terminal. Most people will
    meet the template filler in the app, so the library needs a screen: see
    the templates, what each one asks for, and start a document from one.

    Added interfaces/gui/screens/templates.py (TemplatesScreen), the "Templates"
    screen in the Actions group with a new template icon. Ctrl+7 opens it. Ask
    moved to Ctrl+9 and Settings to Ctrl+0, because there are now ten screens
    and Ctrl+N was numbered in screen order.
    - A table of templates: name, category, type, versions, and last used (the
      latest project worked on from it, or Never). There is a category filter,
      and archived templates are hidden until "Show archived" is ticked.
    - A detail panel for the selected template: what it is (type, versions,
      last used, and "kept as a reference, not filled" for a PDF), the fields
      the reader found (name, kind, and where each sits), and its actions:
      - Start a document: starts a project from the template and emits
        document_started with its id, for the workspace screen (TF16) to open;
      - New version, Duplicate, Archive or Unarchive;
      - a name and category editor (Save, or Enter), inline rather than a
        dialog, so the keyboard reaches it like everything else.
    - Add a template is in the header: a file picker for DOCX and PDF. A file
      that cannot be added says why, and the rest are still added.
    - Every read and write runs in a Worker through the screen's run(), so the
      four states come for free: LOADING says "Reading the template library";
      EMPTY says "No templates yet" with an "Add a template" button; ERROR
      offers Try again. Each action ends in a toast and the list reads again,
      keeping the selected template selected.
    AppServices gained templates, projects and choose_templates. from_container
    wires the real ones. The demo seeds four small DOCX templates in its
    sandbox (a CV, a cover letter, an Arabic-named CV, and an archived
    proposal) and starts one document from the CV, so gui --demo shows a full
    library.

    Fixed along the way:
    - Right-to-left in the fields list. A line starting with an Arabic label
      was laid out right to left, scrambling the English around it. Each name
      is now isolated, and each line starts with a left-to-right mark.
    - Column widths. The fixed columns were wider than the table, cutting off
      names and the date; Name now gets the room.
    - The screen first selected row 0 by itself. The contrast check then
      measured the selected row (accent text on the selection tint) at 4.0:1,
      under WCAG AA's 4.5:1. No other screen selects a row on its own, so this
      one no longer does either. The selected-row colour itself applies to
      every table and is left for a design decision.

    Checked:
    - tests/unit/test_gui_templates.py, 10 tests on the demo window:
      - archived hidden until asked for, and the category filter;
      - the selected template's fields and actions;
      - an Arabic name right to left;
      - rename and category, keeping the selection;
      - duplicate, then a new version, then archive;
      - adding from the picker, with the toast;
      - starting a document hands on the project;
      - an empty library offers "Add a template";
      - no template library says so.
    - The shared GUI tests now cover Templates as well, since they run over
      every screen: all four states, accessibility and contrast, layout,
      right to left, the demo, and the shell. With the chat tests that is
      235 passed. The shortcut test now checks Ctrl+7 Templates, Ctrl+9 Ask
      and Ctrl+0 Settings.
    - The demo screen was screenshotted in light and dark, with the Arabic
      template selected.
    - One layout check (the status bar's "Summary model ready" width) failed
      once in a combined GUI run, then passed on its own and in its own file.
      It is flaky, not caused by this task.
    - Ruff and mypy are clean.

    To try it: python -m offline_analyzer gui --demo, then Ctrl+7.

Task 18: TF16, the document workspace

    Why: the Templates screen could start a document but not fill it; that
    still needed the terminal. The workspace is where a person actually does
    the work: gives the sources, talks to the model, checks each value, then
    approves, generates and exports. Without it the feature is not usable
    from the app.

    What changed:
    - New screens/workspace.py (ProjectWorkspace), a second page inside the
      Templates screen rather than a new rail item, so the Ctrl+number
      shortcuts stay as they are. "Start a document" opens it on the new
      project; the template's detail panel lists its documents with "Open";
      "Templates" goes back to the library.
    - Three areas: Sources (Add files, paste text), the Conversation
      (streamed word by word, with Stop), and the Fields table (field,
      value, status pill, page it came from). A selected field is changed
      in the box under the table (lists comma-separated, table rows as
      JSON); this calls the same ProjectService.set_value the chat uses.
    - Find values, Approve, Generate and Export follow the project's status:
      Approve only when ready, Generate only when approved, Export once a
      version exists (PDF too when LibreOffice is there).
    - Every model call and file write runs in a Worker, so the window never
      freezes; Stop cancels the stream between words.
    - Reopening a project reads everything back: sources, the conversation,
      the fields and the status.
    - With no language model, Find values and the chat are off and the
      workspace says so; values can still be typed in.
    - Small additions: field status pills (Found, Yours, Check, Missing),
      AppServices.fill_chat, ProjectService.messages() and versions().

    Fixed along the way:
    - The first layout made the window's minimum height bigger than the
      window, so other screens squeezed their text (the layout test caught
      it). Sources now sit over the conversation, the buttons are compact,
      and every screen's text fits again.

    Checked:
    - tests/unit/test_gui_workspace.py, 8 tests: open and back; open from
      the detail panel; a value changed in place is saved as "Yours"; pasted
      text becomes a source; no model says why; a chat message changes a
      field and the conversation is there after reopening; approve, generate
      and export a real DOCX; the editor's list and "A or B" display.
    - With the Templates, layout, accessibility and gallery tests: 50 passed.
    - Full suite (for TF15 and the chat Tasks 47-48): 1765 passed, 1 skipped,
      1 failed: the layout check that this task then fixed.
    - Ruff and mypy are clean.

    To try it: python -m offline_analyzer gui --demo, Ctrl+7, select CV,
    Open "My CV".

Task 19: TF17, the checklist before approval

    Why: approval used to check one thing, that required fields had a value.
    A CV whose job ends before it starts, or a value the user typed and never
    looked at again, went through. The checklist reads the whole project
    before Approve and says what is wrong, field by field, so a document is
    not generated with mistakes nobody was told about.

    What changed:
    - New services/template_validation.py: TemplateValidator runs rules over
      a project and returns CheckItems (field, blocking or warning, message,
      and the question to ask about it). Built-in rules:
      - a required field with no value (blocking);
      - the sources disagree, with both values (blocking);
      - an end date before its start, as two fields (start_date / end_date,
        from / to) or within one table row (blocking);
      - a found value whose source was taken out (warning);
      - a value typed in and never confirmed (warning).
      Dates are read as documents write them (2024-03-05, 05/03/2024,
      03/2024, March 2024, 2024); "Present" is not a date, never a guess.
    - More rules plug in as plain functions (with_rules); document modes
      (TF27) and the checks on a generated file (TF22) add theirs this way.
    - ProjectService.checklist(); approve() is refused while a blocking item
      is open, naming it. ask_in_chat() puts an item's question into the
      conversation ("Back to chat").
    - Workspace: a "Before approving" list under the fields, blocking items
      first. Selecting one selects its field; "Back to chat" asks about it.
    - CLI: /check in templates fill.

    Checked:
    - tests/unit/test_template_validation.py, 19 tests: one per check, the
      order, a plugged-in rule, eight date forms, approval waiting on a
      blocking item, and Back to chat.
    - test_cli_fill.py (/check) and test_gui_workspace.py (the list and
      Back to chat); approval, project service and layout tests still pass.
    - Ruff and mypy are clean.

    To try it: in templates fill, type /check; in the app, the workspace's
    "Before approving" list.

Task 20: TF18, the template profile

    Why: TF7 finds where a template's fields are, but not what they mean.
    "job_years" or "for_the_client_date" is not something to ask a person
    about, and the conversation did not know that a table cell has room for
    one line, or that a middle name may stay empty. The profile is the
    template understood once, when it comes in, so every document filled
    from it asks the right questions in plain words.

    What changed:
    - Models: TemplateProfile (document type, summary, sections with their
      purpose and fields, and per field a hint, one line or not, the most
      words and items that fit), kept on TemplateVersion. Migration 0026
      adds template_versions.profile (JSON).
    - New services/template_profile.py, TemplateProfiler:
      - With the template model, one call per template version over its
        outline and fields (new prompt template_profile.md, fixed JSON
        shape). Code keeps only the fields the reader found, so the model
        cannot add one; a reply that is not usable, or a model that fails,
        falls back to the rules. An upload never fails for want of a profile.
      - Without a model, by rules: a section per heading the fields sit
        under (from the reader's own structure), one line for a cell, a
        header or a footer.
    - The reader gives an outline of the template (template_text) and the
      heading over each field (field_headings).
    - TemplateService: the profile is made when a template or a new version
      is added, and kept; "Duplicate" copies it without a new model call.
      profile(), analyse() (again, keeping the user's edits unless forced),
      and edit_field() (label, required, hint, room). Edits mark the
      profile as the user's.
    - The labels and required flags live on the fields, so approval and the
      checklist follow an edit. The conversation's field list now carries
      each field's hint and room, so editing the profile changes what the
      chat asks for.
    - CLI: templates profile <template> [--again [--force]] and
      templates edit-field <template> <key> --label --required/--optional
      --hint --max-words --max-items.
    - Setting templates.profile_with_model (default true). The unit tests'
      settings turn it off: the first run of this task's tests was calling
      the real qwen3:14b on every template a test added.

    Checked:
    - tests/unit/test_template_profile.py, 17 tests: a rule profile for each
      of the 9 DOCX fixtures, every field in exactly one section; headings
      found; the model's labels and hints kept and an invented field
      dropped; a failing model falls back; made once on upload and reused by
      Duplicate; an edit survives a new analysis unless forced; the profile
      is stored with the version; an edited label and hint reach the
      conversation's prompt.
    - test_cli_templates.py: profile and edit-field from the terminal.
    - Template service, repository, migrations and chat tests still pass.
    - Real model (qwen3:14b, tests/integration/test_template_profile_model.py):
      all 9 DOCX fixture templates got a profile from the model, with a
      document type, sections and a readable label for every field
      (4 min 15 s for the 9, about 28 s each). The first run found that the
      model labelled the Arabic CV's fields in English although asked for
      the template's language; code now keeps an Arabic template's Arabic
      labels (unit test added), and the rerun passed.
    - Ruff and mypy are clean.

    To try it: offline-analyzer templates profile CV, then
    offline-analyzer templates edit-field CV city --label "Home town".

Task 21: TF19, autosave and reopen

    Why: filling a document can take a while and happen over several
    sittings. If closing the app, or a crash, lost a correction or put the
    person back at the start, they would have to redo work and would stop
    trusting the tool.

    What changed:
    - Saving: every change was already written as it happens (values,
      approval, sources, messages). Checked that a chat turn saves the
      user's message and applies its field changes before the answer is
      streamed, so stopping mid-answer loses only that answer.
    - New interfaces/gui/memory.py, PlaceMemory: the document and field the
      person is on, in data/ui/last_place.json. A missing or damaged file
      means starting on the Overview as usual.
    - The workspace remembers the project when opened and the field when
      one is selected; "Templates" (leaving the document) forgets it.
    - On start, the window goes back to the Templates screen with that
      document open and that field selected. A document deleted since is
      forgotten and the window stays on the Overview.
    - AppServices.places: a file in the real app, in memory in the demo and
      tests.

    Checked:
    - tests/unit/test_autosave_reopen.py, 6 tests: a model that dies three
      words into its answer leaves the user's message and the city change
      in the database (read back by a fresh container); the place file
      round trip; a damaged file; closing and reopening the window returns
      to the same document and field; leaving the document starts on the
      Overview; a deleted document is forgotten.
    - Workspace and Templates screen tests still pass (25 with these).
    - Ruff and mypy are clean.

    To try it: open a document in the app, select a field, close the app,
    start it again.

Task 22: TF20, version history and restore

    Why: a document goes through several drafts, and sometimes the older
    one was better, or the one sent out has to be found again. Without a
    history the person cannot name the version they sent, see what changed
    between drafts, or go back, and going back must never destroy anything.

    What changed:
    - ProjectVersion.restored_from (migration 0027): which version a restore
      came from. ProjectRepository.rename_version().
    - ProjectService:
      - history(): each version, oldest first, with the fields whose value
        differs from the version before.
      - rename_version(): "Draft 2" becomes "Final".
      - restore(): a NEW version, "Restored from <name>", with the old file
        and values; the project's values go back to them, approved as they
        were. Nothing is deleted.
      - undo_restore(): restores the version that was latest before.
    - Workspace: a Versions card (name, when, how many fields changed) with
      Rename, Restore and Undo restore; the restore toast has Undo.
    - CLI: templates versions <project> [--rename N name] [--restore N]
      [--undo].

    Checked:
    - tests/unit/test_version_history.py, 6 tests: the changed-field counts
      (all for the first, city and phone for the second); renaming and its
      errors; a restore adds version 3 with the first's file (same hash)
      and values; undo adds version 4 with the second's values; undo with
      no restore says so; the CLI.
    - test_gui_workspace.py: list, rename, restore and undo in the window.
      Migration and layout tests still pass.
    - Ruff and mypy are clean.

    To try it: offline-analyzer templates versions "My CV".

Task 23: TF21, document preview

    Why: before exporting or sending a document the person wants to see it
    as it will look, not as a list of values: whether the CV still fits on
    one page, whether a table broke, and where something is still empty.
    Opening Word for that each time is slow, and Word is not on every
    machine.

    What changed:
    - New port PageRenderer and adapter templates/pdf_pages.py
      (PdfPageRenderer, PyMuPDF): one PNG per page, with every place a given
      text appears highlighted in the design's warning yellow.
    - ProjectService.preview(): converts the version to PDF with the same
      converter as PDF export (LibreOffice, D3), so the preview is the
      exported PDF page for page; draws the pages; kept per version in
      data/projects/<id>/preview/v<n>/, converted once.
    - Empty fields: the generated file has nothing where they are, so the
      preview fills each with its label in brackets ("[City]") in the same
      place and highlights that, and lists them.
    - No converter: refused with the reason ("No preview: ..."), nothing
      written. Before anything is generated: says so.
    - Workspace: a Preview button (off, with the reason in its tooltip, when
      there is no converter) opens the pages in a window of their own, with
      what is still empty above them.

    Checked:
    - tests/unit/test_document_preview.py, 5 tests: every page drawn and the
      empty field marked; converted once per version; a full version has
      nothing marked; no converter gives the reason and writes nothing;
      nothing before generating; and with the real LibreOffice on this
      machine, the preview has the exported PDF's page count.
    - test_gui_workspace.py: the button off with the reason in the demo, and
      the preview window's pages with a converter.
    - Ruff and mypy are clean.

    To try it: generate a document in the workspace, then Preview.

Task 24: TF22, formatting and export checks

    Why: the filler is trusted to write the values, but a document that goes
    out with "{{phone}}" still in it, a job missing from the table, a font
    pasted in from elsewhere or a CV that grew to two pages embarrasses the
    person who sends it. Reading the result back catches that before
    anyone else sees it.

    What changed:
    - New adapter templates/output_checks.py (OutputChecker, port of the
      same name). After generating, the DOCX is read back for:
      - a placeholder left for a field that has a value, or any {{...}} or
        merge marker left at all;
      - a required field empty in the file;
      - a font the template does not use;
      - a repeated table row missing;
      - more pages than the template (both converted with LibreOffice;
        setting templates.check_pages, on by default).
      After exporting a PDF, it is opened with PyMuPDF for:
      - a page count other than the document's (held to the preview's PDF
        when one was drawn of a fully filled version);
      - a font that is not embedded;
      - an approved value not in the PDF's text;
      - a PDF that cannot be opened at all.
    - What is found is kept with the version (ProjectVersion.issues,
      migration 0028) and shows in the checklist (TF17) as warnings, after
      the field checks, named by the version ("Draft 1: ...").

    Checked:
    - tests/unit/test_output_checks.py, 21 tests: each check with a file that
      fails it (the template itself for a placeholder left; one table row
      for two given; Comic Sans MS put into a run; a three-page PDF; a
      base-14 font; a missing value); a fully filled copy of each of the 9
      fixture templates passes every check, so no false alarms; a clean
      generation adds nothing to the checklist; found issues show in it;
      and a real generate and PDF export through LibreOffice on this
      machine, with pages counted, passes.
    - Export, filler, project, settings and migration tests still pass.
    - Unit tests turn check_pages off (two LibreOffice runs per generate).
    - Ruff and mypy are clean.

    To try it: generate a document; the workspace's "Before approving" list
    shows anything the checks found.

Task 25: TF23, source traceability

    Why: a value the model found is only as good as the words it came from.
    The person has to be able to check any value against its source in one
    click, and must never mistake their own unchecked typing, or a guess,
    for something a document confirmed.

    What changed:
    - ValueTrace model and ProjectService.trace(): for a found value, the
      source, page, quote, the page's text and where the quote is on it
      (exact, or across other line breaks and case); the project's copy of
      the file when there is one. A value the user gave is "yours", sources
      that disagree "disagree", no value "missing".
    - Workspace: the "From" column says "<file> p.<n>" for a found value,
      "No source" for one the user gave, "Sources disagree" when they do.
      "Source" (or double-clicking the row) opens the page with the quote
      marked, like the Ask screen's source chips, and "Open the file".
      Source is off for a value with no source.

    Checked:
    - tests/unit/test_traceability.py, 5 tests: the quote marked on its page;
      a quote found across a line break; yours, disagree and missing; a file
      source opens its stored copy; in the window, the From column, Source
      off for a typed value, and the page shown with its heading.
    - Ruff and mypy are clean.

    To try it: in the workspace, select a found value and press Source.

Task 26: TF24, lock approved fields

    Why: once a person has checked a value -- their name as on their
    passport, the contract's fee -- nothing should change it behind their
    back: not a later extraction, not the model rewording it in the chat.
    A lock makes that a guarantee rather than a hope.

    What changed:
    - ProjectService.lock(keys, locked=True/False) and lock_approved(). Only
      a field with a value is locked. Typing, extraction and the chat
      already refused to change a locked value; now there is a way to lock.
    - The conversation sends a locked field marked "(locked: read-only,
      never change it)", and an update the model returns for it anyway is
      refused before anything else and logged as a warning.
    - Workspace: Lock / Unlock beside the selected value; a locked value
      reads "(locked)" in the table and its box is read-only.
    - CLI: /lock key ... and /unlock key ... in templates fill.

    Checked:
    - tests/unit/test_lock_fields.py, 5 tests: a model told to change a
      locked field leaves its database row byte-identical, the turn says it
      was refused, the warning is logged and the prompt marked it read-only;
      typing refuses a locked field; lock, unlock and lock_approved; the CLI;
      the workspace's Lock and Unlock.
    - Ruff and mypy are clean.

    To try it: in templates fill, /lock city, then try /set city=...

Task 27: TF25, targeted revisions

    Why: after a document is done, most changes are small: "make the
    introduction more formal", "add the new internship". Re-filling the
    whole document for that risks the model quietly rewording things the
    person already checked. A revision must touch only what was asked and
    leave everything else exactly as it was.

    What changed:
    - New services/revision_service.py, RevisionService.revise(request):
      one call to the template model (new prompt template_revise.md, fixed
      JSON shape) returns edits for the fields the request names, each
      "replace" or "add". Code then holds it to that: only the template's
      fields, never a locked one (TF24), "add" keeps every item and row
      already there, and a field with no edit is not written at all.
    - The edited values are the model's wording of the user's request, so
      they are kept as the user's, without a source, and not yet confirmed
      (the checklist lists them).
    - When the project was approved before and nothing blocks it after, it
      is approved again and the next version generated, named "Revised:
      <request>"; otherwise the revision waits for approval and says so.
    - Container.revisions and AppServices.revisions (None with no model).
    - Workspace: a "Revise" button beside Send takes the message as a
      revision request and reports what changed. CLI: /revise <request>.
    - fill_chat_service's field list is now the public field_lines(), shared
      by the chat and revisions.

    Checked:
    - tests/unit/test_revisions.py, 6 tests: on a CV, "more formal" changes
      only the profile and makes version 2 with every other field identical;
      "add the new internship" keeps the job already there; on a proposal,
      a budget line and the total change and nothing else; a locked field,
      an unknown field and an empty edit are refused and no version made; a
      project not yet approved waits; the CLI.
    - Real model (tests/integration/test_revision_model.py, qwen3:14b): "Make
      my profile summary more formal. Keep everything else unchanged." on a
      filled CV changed only profile_summary, every other field identical in
      version 2 (4.4 s).
    - Ruff and mypy are clean.

    To try it: in templates fill, /revise make my profile more formal.

Task 28: TF26, compare versions

    Why: with several drafts and revisions, the person needs to see what
    actually changed between two of them before choosing one to send or to
    restore. Reading two documents side by side by eye misses small
    changes; a marked comparison does not.

    What changed:
    - New services/version_compare.py: by field (each value as added,
      removed, changed or the same) and by paragraph (the two files' text
      matched with difflib; a changed paragraph carries its words marked).
      Text is compared as written: Arabic is never reordered, only marked.
    - ProjectService.compare(project, older, newer=latest). The files' text
      comes from the output checker's DOCX reader (OutputChecker.text).
    - Workspace: "Compare" in the Versions card opens the selected version
      beside the latest: what differs listed above, the two sides with
      removed words struck through in the theme's danger colour and added
      ones in its accent; an Arabic paragraph is laid out right to left.
      "Restore <older>" makes it the latest again as a new version (TF20),
      with Undo.
    - CLI: templates versions <project> --compare N.

    Checked:
    - tests/unit/test_compare_versions.py, 7 tests: words gone and come;
      paragraphs added, removed and changed; Arabic compared as written;
      a CV with only the city changed shows only that field and "Tripoli"
      added in its paragraph; an Arabic CV; the window marks both sides,
      lays Arabic right to left and restores the older version; the CLI.
    - Workspace tests still pass. Ruff and mypy are clean.

    To try it: Versions card, select an older version, Compare.

Task 29: TF27, document modes

    Why: a CV, a contract and a cover letter go wrong in different ways. A
    CV's jobs must be in date order, a contract must name each party the
    same everywhere, a cover letter must say who it is for. One generic set
    of checks and one generic prompt cannot know that. Modes give each kind
    of document its own checks and instructions, and keeping them as files
    lets the team add a kind of document without touching code.

    What changed:
    - config/template_modes/, one TOML file per mode, with a README: CV,
      cover letter, business proposal, internship report, contract and
      general. Each sets a default writing style, a few lines added to what
      the model is told, required sections, and validation rules.
    - New services/template_modes.py: ModeCatalog reads the folder (a file
      that cannot be read is skipped and logged) and picks a template's mode
      by words in its category, name or profile's document type (Arabic
      words included); general otherwise. Rules are declarative, a kind and
      its words: required, same_value, chronology (rows in date order, no
      gap over N months), max_words, pattern; plus required_sections from
      the template profile (TF18).
    - The mode's rules join the checklist (TF17); a new project takes the
      mode's style; the conversation and revisions are told what kind of
      document it is.
    - Checks that dummy values in tests would trip (email format, a party
      named the same everywhere) are warnings; required values and empty
      required sections block approval.

    Checked:
    - tests/unit/test_template_modes.py, 19 tests: the six files each with a
      rule; seven templates matched to their mode (one by an Arabic name,
      one by the profile's document type); a test for each mode's rules (CV
      dates jumbled and with a gap, CV email and an empty Experience
      section, cover letter recipient and length, proposal client named two
      ways, internship report supervisor, contract provider named two ways,
      general email); a new mode from a file alone; a broken file skipped;
      a CV project starts concise and its rule reaches the checklist; the
      mode's lines reach the conversation's prompt.
    - All 148 template tests from TF8-TF26 still pass with modes on.
    - Ruff and mypy are clean.

    To try it: copy a file in config/template_modes/, change its words and
    rules; a template whose name or category has the words gets it.

Task 30: TF28, batch generation

    Why: some documents are made many times over from a list: certificates
    for every student, the same letter to fifty clients. Filling them one
    project at a time is hours of copying. A list in, a folder of
    documents out is the template filler's most direct time saver, as long
    as one bad line in the list does not stop the rest.

    What changed:
    - New services/batch_service.py, BatchService.run(template, records,
      out): records from a CSV or a spreadsheet's first sheet (.xlsx), a
      header row naming the fields by key or label in any case; a list
      field's items separated by ";", a table field's rows as JSON.
    - One document per record, named by an optional file_name column or the
      row's first text value, never over an existing file ("(2)" added).
    - A row that cannot be filled (a required field empty, rows that are
      not JSON) is reported with its row number and why, and skipped; the
      others are written. Header cells that name no field are reported.
    - A background job: progress after each row, and a check before each
      that stops it there.
    - Container.batch (needs no model), AppServices.batch and
      choose_records. Templates screen: "Fill from a list" asks for the
      records and the folder and runs with the screen's progress and
      Cancel. CLI: templates batch <template> <records> --out <folder>.

    Checked:
    - tests/unit/test_batch_generation.py, 6 tests: four rows, two bad (a
      required city empty, experience not JSON), the two good ones written
      with their values and the bad ones reported by row; progress to 4/4;
      an unused column reported; cancel stops between rows; a spreadsheet,
      with two same names kept apart; another file type refused; the CLI;
      and "Fill from a list" on the Templates screen.
    - Templates screen tests still pass. Ruff and mypy are clean.

    To try it: offline-analyzer templates batch CV people.csv --out letters

Task 31: TF33, fill PDF form templates

    Why: many official forms (registrations, applications) only come as PDF
    forms with fields to type into. Until now the app could only keep those
    as a reference. A PDF with real form fields can be filled exactly, the
    same way as a DOCX, without touching its layout.

    What changed:
    - New adapter templates/pdf_form.py:
      - PdfFormReader finds a PDF's AcroForm fields with PyMuPDF (one field
        per widget name, a date by its name; buttons and signatures left
        out).
      - PdfFormFiller writes each value into its widget in a NEW file; the
        template is only read.
      - ByFileType hands DOCX files to the DOCX reader and filler and PDFs to
        the form's; PdfPassThrough lets a filled PDF be exported and
        previewed without LibreOffice.
    - Template.fillable: a DOCX, or a PDF with form fields. A flat PDF is
      still a reference only, and the Templates screen already says so for
      a template that is not fillable.
    - Projects on a PDF form generate v<n>.pdf; export is PDF (a DOCX is
      refused with the reason); preview works; the output checks read the
      filled PDF and leave out what the form itself already has (its
      Helvetica, never embedded in the original).
    - Batch generation (TF28) fills PDF forms too.

    Also fixed: the status bar's "Summary model ready" was sometimes
    squeezed by a few pixels, failing the layout test now and then (3 of
    1853 in the last full run, on Overview, Export and Settings; seen before
    in TF15). Its labels now never shrink below their text; the layout
    test passed three runs in a row after, and the shell tests pass.

    Checked:
    - tests/unit/test_pdf_forms.py, 4 tests: the registration form's five
      fields found (date of birth as a date) and none in the flat PDF; every
      field filled into a new file and the original's hash unchanged; the
      flat PDF is not fillable and a project on it is refused; a full
      project on the form generates a PDF with every value, exports it as
      PDF, refuses DOCX, and previews.
    - Template service and screen tests still pass. Ruff and mypy are
      clean.
    - Full suite (after TF16-TF22, run while TF23-TF27 were written): 1850
      passed, 1 skipped, 3 failed, the 3 being the layout flake fixed above.

    To try it: offline-analyzer templates add registration_form.pdf, then
    templates fill on it.

Task 32: TF34, generate a template from a description

    Why: many people do not have a template to start from; they know what
    they need ("a proposal template for my FYP"). Making a well-built Word
    template by hand is slow and error-prone. Letting the model draft the
    structure, while code writes the file, gives a valid template in a
    minute that fills and exports like any uploaded one.

    What changed:
    - Models: TemplateStructure (title, category, language and direction,
      title-page fields, sections with an instruction line, fields and
      tables, the header field, page numbers). The model writes this, never
      DOCX XML.
    - New prompt template_generate.md with a fixed JSON shape: questions
      first for a short request (each with a default, so "just make it"
      works), then the structure.
    - New adapter templates/docx_builder.py (python-docx): real Word
      headings, "Label: {{key}}" fields, bullets for lists, each table under
      its own heading with a header row and one {{column}} row (or N empty
      rows when the user gives a number, "we are three students"), the
      header field in the page header, a PAGE field in the footer, and
      bidi/rtl throughout for Arabic. Instruction lines lose any brackets
      or underscores so the reader never takes them for fields.
    - New services/template_generation.py, TemplateGenerator: draft()
      (questions, then a draft), refine() ("remove the budget"), save()
      (through TemplateService.add, so it gets a version, hash, fields and
      profile like an upload). Code cleans the structure: keys made the
      field reader's way, unique; one-column tables become lists; list keys
      lose a trailing number; the header field must be declared. Each draft
      is built and read back, and the draft says if the reader found any
      field the structure did not declare, or missed one.
    - Nothing goes into the library until save().
    - CLI: templates generate "<description>" [--answers ...] [--save], with
      a prompt loop to refine, /save or /quit. Templates screen: "Create
      with the model" opens a dialog (describe, answer, see the draft and
      its fields, change it in words, save).

    Checked:
    - tests/unit/test_template_generation.py, 13 tests on a scripted model:
      the FYP request asks first, then drafts the worked example (title
      page, students table, abstract ... references, header and page
      numbers) with nothing saved; the reader finds exactly the declared
      fields with their kinds, and an instruction "[here]" is not a field;
      "we are three students" and "remove the budget" change only that;
      an Arabic request is right to left; a saved template is profiled,
      fills, generates with no output issue, and exports; LibreOffice on
      this machine opens and converts a generated file; one description per
      document mode, each saved template getting its mode; and the dialog on
      the Templates screen end to end.
    - Real model (qwen3:14b, tests/integration/test_template_generation_model.py):
      - One description per document mode plus an Arabic leave request (a
        CV, a cover letter, a website proposal, an internship report, a
        service contract, meeting minutes): all 7 built a template whose
        fields the reader found exactly as declared; the Arabic one right to
        left.
      - The FYP proposal failed on the first run: the model drafted a thin
        proposal (no abstract, no title page) and drew 5-row tables nobody
        asked for. The prompt now lists what such documents normally have,
        and code draws more than one table row only when the user gave a
        number. On the second run the model skipped the questions and
        drafted at once; code now always asks first for a short request
        (the model's questions, or a standard three).
      - Third run passed: questions first; a full proposal (abstract,
        introduction, problem statement, objectives, scope, literature
        review, methodology, tools, timeline, budget, expected outcomes,
        references, project team); "we are three students" changed only the
        team table to 3 rows; "remove the budget" removed only the budget
        section (3.5 min).
      - Not yet matched: the worked example's title-page fields
        (university, supervisor, dates) came back as sections' fields rather
        than a title page on that run.
    - Ruff and mypy are clean.

    To try it: offline-analyzer templates generate "a proposal template for
    an FYP project"

Task 33: TF29, reusable user profile

    Why: the same facts -- name, email, phone, education -- go into every CV,
    cover letter and form. Typing or extracting them again each time is
    tedious, and each retyping is a new chance for a typo. Facts the user
    already confirmed can be offered again, as long as nothing is filled
    in behind their back.

    What changed:
    - ProfileEntry model, migration 0029 (user_profile table),
      SqliteProfileRepository, port UserProfileRepository.
    - New services/user_profile.py, UserProfileService:
      - save_from_project(): keeps the values the user confirmed, or all of
        them once the project is approved; prose (a profile summary, a
        letter body) is left out, as it belongs to one document.
      - suggestions(): entries that fit a project's empty fields, matched by
        key or label in any case, "email" also matching "email address" and
        "phone" "phone number".
      - accept(): fills only the chosen ones, as the user's own values
        (no source, not yet confirmed).
      - set(), delete(), clear() for Settings.
    - Workspace (Sources card): "Use saved details (N)" when there are some
      to offer, with what they are in the tooltip; "Save to my details".
    - Settings: a "Your saved details" card listing them, with Save (edit
      the selected one), Delete and Delete all.
    - Container.user_profile, AppServices.user_profile, and the demo has one.

    Checked:
    - tests/unit/test_user_profile.py, 6 tests: only confirmed facts are
      saved; an approved project saves its facts but no prose; a second CV
      template (email_address, phone_number) is offered the details and
      nothing is filled until accepted, then filled without a source and
      unconfirmed; editing and deleting; the workspace's offer; Settings'
      list, edit, delete and delete all.
    - Migration and Settings screen tests still pass. Ruff and mypy clean.

    To try it: approve a CV, "Save to my details", start another CV.

Task 34: TF30, recurring document updates

    Why: a CV or a report is rarely finished for good: a new job, a new
    phone number, another month of work. Re-reading every source and
    re-filling the whole document risks changing what the person already
    checked. An update should read only what is new and change only what
    that changes.

    What changed:
    - ProjectService.new_sources(): sources added since the latest
      generated version.
    - ProjectService.update_from(sources): the extractor reads only those
      sources, then for each field they give:
      - an empty field takes the new value;
      - a list or table gains the new items or rows after the ones it has
        (a new job is added; the old ones stay as they were);
      - a field holding something else is not overwritten: it becomes
        uncertain with both values, so the checklist blocks approval and the
        conversation asks which is right;
      - a locked field is never touched.
      The conversation gets a message with what changed and what is asked;
      the project goes back to ready with what changed recorded.
    - SourceUpdate says what it did (filled, added, asked, locked).
    - Workspace: "Update from new sources" appears when sources were added
      after the last version. CLI: /update in templates fill.

    Checked:
    - tests/unit/test_recurring_updates.py, 4 tests: a finished CV and one
      new job: only the new source is read, the experience gains the job
      after the old one, every other field is byte-identical, the project is
      ready again "since experience changed", and the message says "Added 1
      to Experience."; a new phone is asked about (uncertain, both values,
      blocking in the checklist), not overwritten, while a city that says
      the same is left alone; a locked field is left alone; new_sources().
    - Workspace tests still pass. Ruff and mypy are clean.

    To try it: approve and generate a CV, add a file about a new job, press
    "Update from new sources".

Task 35: TF31, multi-template workflows

    Why: a job application is a CV and a cover letter; a project is a
    proposal and a report. They share the same facts. Filling each from
    scratch repeats work, and when a fact changes in one (a new phone
    number), the other silently goes out of date.

    What changed:
    - FillProject.workflow_id (migration 0030): linked projects share it.
    - New services/workflow_service.py, WorkflowService:
      - start_together(project, template): a linked project on another
        template, with the same sources, and every field that matches one
        of the first project's values filled (by key or label; "email" also
        "email address", via the same matcher as the user profile, now
        same_field()). Values the user had confirmed stay confirmed.
      - linked(): the other projects in the workflow.
      - push_preview(project, key): the linked documents whose matching
        field holds something else, and what they hold now; locked ones are
        left out.
      - push(project, key, chosen): changes only the documents chosen.
    - Workspace: "Fill another template" (asks which, then opens the new
      linked document), and "Push to linked (N)" beside a selected value
      whose linked fields differ; its tooltip names each document and what
      it holds now, and nothing changes until it is pressed.
    - CLI: /also <template> and /push <key> (lists the documents and asks
      to confirm) in templates fill.

    Checked:
    - tests/unit/test_workflows.py, 4 tests: a CV fills a second CV template
      (sources copied, confirmed facts still confirmed, "email" into "email
      address"); a corrected city is offered for the linked document, not
      changed until pushed, unchanged when the user picks none, changed when
      picked, then no longer offered; a locked linked field is not offered;
      the workspace starts a linked cover letter and pushes a value.
    - Migration tests still pass. Ruff and mypy are clean.

    To try it: in a CV's workspace, "Fill another template" -> Cover letter.

Task 36: TF32, smart suggestions

    Why: a document can have every field filled and still be weak: a vague
    profile, a missing section, dates that do not fit. The model can point
    these out, but a suggestion is an opinion, not a fact from the user's
    sources, so it must never slip into the document on its own.

    What changed:
    - ProjectSuggestion model, migration 0031 (project_suggestions),
      SqliteSuggestionRepository, port SuggestionRepository.
    - New services/suggestion_service.py and prompt template_suggest.md:
      suggest() asks the template model for at most 6 suggestions (missing
      section, unclear, dates, wording), with the document mode's
      instructions (TF27). Code drops ones about fields that do not exist,
      and proposes no text for a locked field, a list or a table. New
      suggestions replace the pending ones; accepted and dismissed ones are
      kept.
    - accept(): a wording suggestion's text goes into its field as the
      user's own (no source, not yet confirmed, so the checklist lists it);
      dismiss() changes nothing. Generation reads only the values, so a
      pending suggestion never reaches a document.
    - Workspace: a "Suggestions, not facts" section with its own
      "Suggestion" pill, "Suggest improvements", and Accept / Dismiss.
      CLI: /suggest, /accept N, /dismiss N.

    Checked:
    - tests/unit/test_suggestions.py, 4 tests: suggestions are kept apart
      (an unknown field dropped, nothing proposed for a locked one, no value
      changed); a generated document does not contain a pending
      suggestion's text, and after accepting it the next version does; a
      dismissed one changes nothing and cannot be accepted after; the
      workspace shows the pill, lists the suggestion without applying it,
      and Accept applies it.
    - Migration tests still pass. Ruff and mypy are clean.

    To try it: in the workspace, "Suggest improvements".

Task 37: The conversation never claims to fill what it did not, and a template
can be saved as it is

    Why: Ali asked the document conversation to "fill the template with
    values so I can give it to students". Nothing was given to fill it
    with, so by design no field changed -- but the model answered with a
    whole made-up proposal ("Online Library Management System", "Dr. Jane
    Smith") and "all fields are now filled", again and again. The fields
    stayed Missing. Two things were wrong: the reply was dishonest, and
    what Ali wanted -- a blank template for students -- had no way out of
    the app (Generate needs filled, approved values).

    What changed:
    - template_chat.md: never write out the document or values in the
      reply; when asked to fill without values, say so and say how (type
      them, add a source and press Find values, or Revise with the facts).
    - Code adds a fixed line to every reply whose message changed no field:
      "(No field was changed by this message. ...)". The model cannot skip
      it, and it streams like the rest of the answer.
    - TemplateService.save_copy(): the template's file as it is, empty
      fields and all, into a folder, never over an existing file. Templates
      screen: "Save a copy" (the actions now sit on two rows so the panel
      does not widen the window). CLI: templates save-copy <template> --out.

    Checked:
    - test_fill_chat.py: "fill them" with a model that says "All fields are
      now filled!" ends with the note, streamed and saved, and no value is
      set; a message that sets a field gets no note.
    - test_template_service.py: a copy is the file byte for byte, a second
      copy gets "(2)", and a ":" in the name is made safe.
    - Chat, CLI, templates screen tests: pass. Ruff and mypy are clean.

    To try it: Templates, select your FYP proposal, "Save a copy".

Task 38: The model fills the fields itself when asked

    Why: Ali asked the conversation to fill an FYP proposal template, again
    and again, and every field stayed Missing: the conversation only ever
    set a field to a value the user's message contained, and drafting prose
    or examples was open question 1 in flow.md. Ali has now decided it: when
    asked, the model fills the fields itself.

    What changed:
    - FillChatService.draft_empty(): one call to the template model (new
      prompt template_draft.md, a fixed JSON shape per field: text, list
      items or table rows) writes every empty field. It uses the project's
      sources and everything the user said first, as written; prose sections
      are written out in full; where nothing gives a fact it writes an
      example to replace ("Student Name", "DD Month YYYY"), never an invented
      fact presented as true. Locked and filled fields are left alone.
    - In the conversation, "fill them", "fill the template", "complete it"
      (or Arabic) triggers it, when the message gives no values of its own:
      the update step returns fill_empty, and a pattern catches the plain
      wording too. The reply then says the fields are filled and to check
      them; it no longer writes the values into the chat.
    - Workspace: a "Fill empty fields" button does the same in one click.
    - Drafted values are the user's, without a source and unconfirmed, so
      "Before approving" lists them to check.

    Checked:
    - test_fill_chat.py: "fill them" fills every empty field (text, table
      rows), keeps a value the user gave and a locked one, drafts are
      unconfirmed and in the checklist; a message with its own value is not
      drafted over; draft_empty() fills once, then has nothing left.
    - Real model (tests/integration/test_fill_draft_model.py, qwen3:14b):
      an internship report with a few lines of notes, asked "fill them":
      all 11 fields filled in 64 s -- the facts exactly from the notes
      (Rana Aoun, 20231187, Cedar Labs, Karim Nassar, the dates), the
      introduction and conclusion written, the weekly tasks table drafted.
    - Workspace, profile, workflow and suggestion tests: pass.

    To try it: in your FYP proposal's workspace, type "fill them", or press
    "Fill empty fields".

Task 39: Bar charts in generated documents, and Arabic templates filled in Arabic

    Why: Ali generated an Arabic population report, asked for bar charts and
    graphs, and got only a sentence describing a bar chart and a table of
    its numbers -- a template field holds text, a list or table rows, never a
    picture, so there was no way to put a chart in. The report was also
    filled in English, because the draft followed the language of "fill
    them" rather than the template's.

    What changed:
    - New adapter templates/charts.py (ChartMaker, port of the same name):
      when a document is generated, each table whose heading marks it as
      chart data ("Chart data", "graph", "بيانات الرسم البياني", "مخطط",
      "رسوم بيانية") gets a bar chart drawn from its rows and put right under
      that table (found by its heading, so an identical table elsewhere is
      not used). The first text column names the bars, the first number
      column sizes them ("2,500,000", "36.8%"). Drawn with Pillow, already a
      dependency -- no plotting library to install -- with Arabic shaped
      right to left by arabic_reshaper and python-bidi, in a Windows font.
    - template_generate.md: a chart the user asks for is drafted as a
      "Chart data:" table (in the template's language) with a name column
      and a number column, so newly generated templates get real charts.
    - Drafting ("fill them", Fill empty fields) now writes in the template's
      language -- by its headings first, then its name and labels -- not the
      language the request was typed in.

    Checked:
    - tests/unit/test_charts.py, 4 tests: numbers as reports write them; a
      chart table known by its heading (Arabic and English) and another
      table not; bars from the name and first number column, drawn as a
      PNG; a generated Arabic report with two tables of the same rows has
      exactly one chart, right under the chart-data table. The chart was
      looked at: Arabic title and caption shaped correctly, values over the
      bars.
    - test_fill_chat.py: an Arabic template asked "fill them" in English is
      drafted in Arabic. The real-model fill test still passes.
    - Ruff and mypy are clean.

    To try it: open the population report, press Generate again (approve
    first if asked); the new version has the bar chart under
    "بيانات الرسم البياني".

Task 40: Easy to use for someone who is not technical

    Why: the document workspace had grown to about fifteen buttons with
    technical names (Find values, Approve, Generate, Export, Revise, Lock,
    Push ...) and nothing said what to do first or next. Someone filling a
    CV for the first time could not tell where to start or how to get the
    finished file.

    What changed (workspace):
    - A guide under the title says where the document is and the one thing
      to do next, in plain words: "Step 1 of 3: Give your information",
      "Step 2 of 3: Fill in the details (4 still needed)" with their names,
      "Step 3 of 3: Check, then create", "Ready to create", "Done".
    - One main button, "Create my document": approves when nothing blocks,
      creates the document, asks where to save it, saves Word (and PDF when
      it can) and opens it. If something is still missing it says what, in
      plain words, and selects that field.
    - Plain names: "Read my files", "Write the rest for me", "Your
      information", "Things to check" (Needed / Check instead of Blocking /
      Warning), "Rewrite"; a message-box hint ("Tell me a detail ..., or say
      'fill them'").
    - An empty conversation greets the user and says what to type.
    - Approve, Generate and Export one at a time, saved versions, Lock and
      Suggestions are under "More options", hidden until asked for. Stop
      shows only while something can be stopped.
    - Errors in plain words (plain_error): "The assistant is not running on
      this computer ...", "The assistant did not answer. Make sure Ollama is
      running ...", "A file could not be opened or saved. Is it open in
      another program?" ...
    - The notice when no model is available says what still works.

    What changed (Templates screen):
    - "Start a document" up front with a line saying to pick a template and
      press it; New version, Duplicate, Save a copy, Fill from a list and
      Archive moved into a "More" menu.

    Arabic: all the new wording is in the catalog (711 entries), including
    the guide, the welcome, the errors and the checklist's sentences; the
    workspace screenshot in Arabic reads fully in Arabic apart from the
    template's own field names.

    Checked:
    - test_gui_workspace.py, 6 new tests: the guide moves from step 1 to 2
      to 3; the welcome; "Create my document" with a field missing says
      "Not yet: ..." and selects it; with everything filled it creates,
      saves a DOCX and opens it, and the guide says Done; the step-by-step
      buttons and versions only under More options; errors in plain words.
    - test_gui_templates.py: the More menu holds the five actions, in step
      with the buttons.
    - Workspace, templates, i18n, layout, accessibility, RTL, demo and the
      template feature tests: 145 passed. Screenshots in English and Arabic
      looked at.
    - Full suite just before this task: 1961 passed, 1 skipped, 0 failed.

Task 41: Guided for people who are not technical -- asks first, shows all work

    Why: Ali's brief: the person getting the project has no technical
    knowledge. They must always see what is happening, never lose work by one
    wrong click, be told before anything changes, and be led through what to
    do in order -- no door left open for failure.

    What changed:
    - "Are you sure?" everywhere something changes, creates or removes: new
      widgets/dialogs.ask() says what will happen in plain words, with two
      named buttons, the safe one the default (Enter and Esc keep things as
      they are). Used for: importing, removing a document, writing a summary
      again, deleting a chat, deleting saved details (one or all), archiving,
      duplicating, a new template version, filling from a list, saving a
      drafted template, and in a document: reading files, "Write the rest
      for me", "Create my document", rewriting, approving, generating, going
      back to an older version, updating from new files, pushing a value to
      linked documents, filling another template, using saved details.
    - Everything that runs in the background is listed under Tasks running:
      the document screen's work, the template draft dialog, and Ask's
      answers (an answer ends quietly -- the answer on screen is the news).
      Titles say what and for which document ("Generating the document: My
      CV"). The workspace's notice says to wait and where to follow it.
    - Closing the window while anything runs asks first, naming what runs;
      "Keep the app open" is the default.
    - A greyed-out button says why, and what to do ("Add a file or some text
      under Your information first.", "The assistant is not available on
      this computer ...", "Create the document first.").
    - Overview: a "Start here" card -- 1 Add your documents, 2 Ask about
      them or search, 3 Fill a document from a template -- each ticked when
      done, the next one's button highlighted, hidden once all three are
      done.
    - Arabic for all of it (850 catalog entries then).

    Checked:
    - tests/unit/test_guided_use.py, 6 tests: answering No changes nothing
      (no version, no file, not approved); the questions are asked before
      duplicating and archiving; generating is listed under Tasks running by
      name; closing with work running asks and No keeps the window; Start
      here ticks done steps, highlights the next and goes there; a disabled
      button says why.
    - The GUI suites (overview, workspace, templates, chat, documents, shell,
      settings, i18n, layout): 189 passed. Tests answer "yes" automatically
      (conftest), and record what was asked.

Task 42: Watch the template being made, and change its look by chatting

    Why: Ali showed the "Create a template" dialog: the draft was a raw
    outline ("## CV", "{{name}}", "| Company") that a non-technical person
    cannot read, and only its structure could be changed. They want to see
    the document as it will look while it is made, and to change it by
    chatting: "change color, change row, add graph".

    What changed:
    - TemplateStructure.style (StructureStyle): heading, text and table
      header colours, the font and its size. The DOCX builder applies it to
      Word's own styles (so it can still be changed in Word), shades table
      headers, and clears the theme fonts so headings really use the chosen
      font.
    - The model's structure carries the style; template_generate.md says how
      to change colours, fonts, table rows and columns, and charts. Colours
      are understood by name ("dark blue") or #code, fonts are kept to ones
      every Windows has, sizes to 8-16.
    - style_from_request(): the look is also read from the words by code --
      the real qwen3:14b returned "make the headings dark red and use Arial"
      with the look unchanged. A change that names no look keeps it.
    - The dialog shows the document drawn as it will look (Preview: colours,
      font, highlighted blanks, tables, where a chart will go), redrawn after
      every change, and the Real pages tab (LibreOffice, a moment later)
      exactly as Word prints it. "Your changes" lists each request with what
      it did ("look changed", "added Risks", "Students changed"). Saving asks
      first.

    Checked:
    - test_template_generation.py, 11 new tests: colour names and fonts as
      people say them, unsafe ones refused; the Word file has the colours,
      font and shading and the reader still finds every field; a change
      naming no colour keeps the look; the dialog draws the draft and lists a
      change; six requests read for their look ("dark red and Arial",
      "table header light blue and the text gray", "bigger text", "font size
      10", "#00AA55", and "add a column" changing nothing).
    - Real model (tests/integration/test_template_style_model.py): a CV
      draft, then "make the headings dark red and use Arial" (dark red,
      Arial) and "add a bar chart of my skills by years of experience" (a
      "Chart data: Years of Experience by Skill" table; the look kept; the
      reader finds exactly the declared fields). 91 s.
    - Screenshots of both tabs looked at: the real pages match the preview.

Task 43: A delete for every deletable thing

    Why: Ali asked for a delete button for everything that can be deleted.
    Documents, chats, people, saved details and recorded answers already had
    one; templates could only be archived, and a filled document, a file
    given to it and a saved version could not be deleted at all.

    What changed:
    - Templates: "Delete template" in the More menu. It deletes the template,
      its versions and their copies in the data folder, and the documents
      filled from it (the question says how many). The file it was added from
      is never touched; Archive stays, for hiding without deleting.
    - Filled documents: "Delete" beside Open on the Templates screen, and
      "Delete this document" under More options in the document screen. Its
      sources' copies, values, conversation, versions and their files go;
      files exported elsewhere and the person's own files stay.
    - A file or text given to a document: "Remove" under Your information
      (values found in it are emptied, so they can be filled again).
    - A saved version: "Delete" in the Versions card (the document and its
      other versions stay).
    - Every one asks first (danger icon, "No" is the default) and says what
      goes with it and that it cannot be undone.
    - Services: TemplateService.delete, ProjectService.delete,
      delete_version, delete_template; repository deletes; Arabic wording.

    Checked:
    - tests/unit/test_deleting.py, 6 tests: a document deleted with its
      folder, the template staying; a version deleted with its file, the
      document staying; a template deleted with its documents, another
      template's document staying, the original file untouched; in the
      window, No deletes nothing and Yes deletes the template and its
      document; a filled document deleted from the Templates screen; a
      source removed, a version deleted and the document deleted from the
      document screen, back to the library.
    - Templates, workspace, template service and repository tests: pass.

Task 44: Right-click a template instead of "More"

    Why: Ali asked to remove the "More" button from the template panel and
    offer its actions on a right-click on the template instead.

    What changed:
    - The "More" button is gone. Right-clicking a template's row selects it
      and opens a menu: Start a document, then New version, Duplicate, Save a
      copy, Fill from a list, Archive, Delete template. The panel keeps
      "Start a document" as its one button, and its hint says to right-click
      for more.
    - The menu shows tooltips, and an entry that cannot be used says why
      (e.g. "Fill from a list" in a copy of the app that cannot fill from a
      list) -- no greyed entry without a reason.
    - The live template preview (Task 42) now takes its greys, highlight and
      sizes from the theme tokens: the full suite's design-rule test caught
      literal colours there (1978 passed, 1 failed before this fix).

    Checked:
    - test_gui_templates.py: a right-click on CV selects it and offers the
      seven actions, the one the demo cannot do disabled with its reason; no
      More button.
    - Templates, deleting, guided-use, batch, layout and token tests: pass.

Task 45: The template dialog says the assistant is working, on either tab

    Why: Ali's screenshot: while the model drafted a template, the Real pages
    tab was simply empty and the only sign of work was a small line at the
    bottom. Someone looking at the drawing must see, right there, that the
    assistant is working and that the window will update by itself.

    What changed (Create a template dialog):
    - A banner right over the Preview and Real pages tabs while anything
      runs: "The assistant is drafting your template" / "is making your
      change" / "Saving your template" / "Drawing the real pages", a
      moving bar, the seconds so far, "This window updates by itself when
      it is done ...", and Cancel. It goes away when the work ends.
    - The Real pages tab is never just empty: it says "The real pages show
      here once a draft is made", "Waiting for the draft ...", "Drawing the
      real pages ... a few seconds", or that they could not be drawn (the
      Preview is still right).
    - Arabic for all of it.

    Checked:
    - test_template_generation.py: with a model that waits, the banner shows
      "The assistant is drafting your template" while the Real pages tab is
      open and says it is waiting for the draft; the banner goes when the
      draft lands. 25 passed.
    - A screenshot of the working state (dark theme, Real pages tab) looked
      at.

Task 46: "Extract as a template" -- a clean blank to send to people

    Why: Ali wants to take a template out of the app and send it to people
    who fill it in themselves. "Save a copy" handed out the file as stored,
    with code-like markers such as {{project_title}} that a person filling
    by hand should never see.

    What changed:
    - TemplateService.extract_blank(ref, folder): a copy named
      "<name> - to fill.docx" where each {{key}} marker becomes its name in
      brackets ("[Full name]"), a table with a row of markers gets three
      empty rows, a list one empty bullet. Lines to sign, dotted blanks and
      empty cells stay as they are (they already look like a place to
      write). The library's copy is only read; nothing is overwritten. A
      PDF form is copied as it is (its boxes are already fillable).
      extract_file() does the same for a DOCX not in the library.
    - Templates screen: the right-click entry "Save a copy" is now "Extract
      as a template". It asks first, saves to the folder chosen, then opens
      that folder with the file selected, ready to attach.
    - Create a template dialog: an "Extract as a template" button beside
      "Save to the library", so a new draft can be sent out without saving
      it (TemplateGenerator.extract). The working banner says "Saving a copy
      to send".
    - CLI: `templates extract TEMPLATE --out FOLDER`.
    - The demo library's reader can fill now too, so the demo extracts the
      same way the app does.
    - Arabic for all of it (catalog 919).

    Checked:
    - test_template_service.py: cv_modern extracted -> no "{{" left
      anywhere (body, header, footer), every field's [label] there, the
      stored copy unchanged, a PDF copied as is; blank_values gives tables
      rows and keeps lines to write on. 12 passed.
    - test_gui_templates.py: right-click lists "Extract as a template"; the
      action asks first, saves "CV - to fill.docx" and opens its folder.
    - test_template_generation.py: a draft is extracted from the dialog
      without being added to the library. Token, CLI and i18n tests pass.

Task 47: The assistant guides you through a template, one question at a time (2A)

    Why: Ali wants filling a template to feel like Claude or ChatGPT: the
    assistant leads, asks one thing at a time, and each answer lands in the
    document. The old conversation (TF10) left the leading to the model,
    which asked several things at once or none, and needed the model to be
    running at all.

    What changed:
    - services/fill_guide.py, FillGuide, made in code (no model needed, so
      it is instant and works on any computer):
      - next/ask: the next open field in the template's order (missing, or
        files that disagree; not confirmed, not locked; tables and lines to
        sign are left to the list of fields), asked in plain words in the
        template's language (English or Arabic), with "Question 2 of 7"
        that stays steady as you answer, and what the field expects.
      - Offers what is known: a saved detail ("From your saved details:
        ...") or the values the files disagree on, each one click.
      - answer: stores the reply as the user's own value (a list is split
        by lines or commas); "skip" (or Arabic تخطٍّ) stores nothing.
      - Every question and answer goes into the project's conversation, so
        it reads like a chat and is there when the document is reopened.
        The first question says how it works; at the end it says what is
        still needed and to press Create my document.
    - Workspace: a new document starts asking straight away. Typing in the
      message box answers the question; under the conversation, "Question
      N of M", "Use: <suggestion/choice>" buttons, Skip and Stop guiding.
      "Guide me" starts it again any time. The hello stays on top. Send
      works while guiding even without the assistant; the no-assistant
      notice says Guide me still works.
    - Wired in the container (fill_guide), AppServices and the demo.
      Arabic for all of it (catalog 929).

    Checked:
    - test_fill_guide.py (5): order and steady numbering, answers stored as
      the user's, skip, disagreeing files as choices, a saved detail
      offered, the closing message.
    - test_gui_workspace.py: a new document asks at once; typing answers
      and moves to question 2; Skip moves on; Stop guiding returns to the
      free chat; the free-chat and no-assistant tests updated. 18 passed;
      guided-use, profile, deleting, i18n, tokens: pass.
    - Screenshot of the demo: the hello, the first question, "Lina Haddad"
      set as Yours, question 2 offering the saved email.

    Next (2B, 2C): stream the reply word by word and let the user say "go
    back" / "what should I write here?" mid-guide; a closing summary that
    offers to create the document.

Task 48: The guide understands "go back" and "what should I write?", and ends with what to do next (2B, 2C)

    Why: Ali asked for 2B and 2C together. A guide that only takes answers
    is a form, not a conversation: in Claude or ChatGPT you can ask what a
    question means, change your mind, and be told where you are at the end.

    What changed:
    - FillGuide.understand: while a question waits, what is typed is read
      as an answer, "skip", "go back" ("back", "previous", Arabic رجوع),
      "what should I write here?" ("help", "?", "I don't know", Arabic
      ماذا أكتب / مثال), or "change the city" / "edit my email" (jump to
      that field). A "change ..." that names no field is just an answer.
    - Go back: the field answered last is asked again, showing what it
      says now ("It now says: Lina Haddad. What should it say instead?");
      answers record their field so this is exact.
    - What should I write?: the model explains what belongs there and why,
      with one example, written out word by word (new prompt
      template_guide_help.md, qwen3 via templates.model, chat_max_tokens).
      Without the model, or if it fails, a plain explanation from the
      template's own notes. The question stays open afterwards.
    - The end (2C): a summary in the chat -- each answered field with its
      value, what is still empty -- and buttons: Create my document, Write
      the rest for me (with the assistant and something empty), Go over it
      again (asks the empty ones again, skipped too), Close.
    - Carrying on: a document left in the middle of the questions opens
      with the same question waiting (English or Arabic), even when the
      last message was an explanation.
    - Panel: Use..., Skip, What should I write?, Go back (off until
      something is answered), Stop guiding. Arabic for all of it
      (catalog 940).

    Checked:
    - test_fill_guide.py: 21 passed -- 12 typed phrases read right, going
      back shows and replaces the old answer, the model's explanation
      streamed in pieces and prompted with the field, the no-model
      explanation, the closing summary.
    - test_gui_workspace.py: 20 passed -- go back by typing, "What should I
      write?" in the chat, reopening carries on at the same question, the
      end offers Create my document and Go over it again.
    - i18n, tokens, guided use, profile, fill chat, deleting, layout: 108
      passed.
    - Full suite (run for Task 46, before 2A): 1999 passed, 1 failed -- the
      known Export layout flake; it passes alone.
    - Screenshot: the panel's five buttons fit on one row.
    - Seen by accident with the real local model: asked "help" on Full name,
      qwen3 answered with what to write and an example ("Emma Johnson").

Task 49: The guide reads each answer with the model, and starts over when you come back

    Why: Ali's screenshots. (1) "Antonine" for University went in as typed:
    "i want the model to analyze what i am saying, i want it to be smart" --
    it should be "Antonine University". (2) After a skip and leaving the
    app, "cog" -- typed under question 2 (Organization) -- went into
    question 1 (Report Title). The question being answered and the skipped
    list lived only in memory; reopened, the app silently went back to the
    first open field while the chat still showed question 2. Ali: "when the
    user gets out of it they get back to the beginning". (3) The questions
    were asked in Arabic (the template's chart headings) while Ali wrote in
    English.

    What changed:
    - FillGuide.read: each reply is read by the template model (JSON, no
      reasoning, new prompt template_guide_answer.md) into what it means --
      answer, skip, back, help, or a change to another field -- and, for an
      answer, what to write: spelled and capitalised, a sentence turned into
      its value, an obvious short name completed, a date in full, a
      paragraph as clean sentences; a chosen title kept as given; never a
      fact not given. Plain commands ("skip", "go back", "?") skip the model.
      Without a model, or if it fails, the reply is stored as typed.
    - When what is stored differs from what was typed, the chat says so
      (Put in "University": Antonine University), so it can be corrected
      with "go back".
    - "oh and my email is ..." mid-question sets that other field and says
      so, then the question continues (FillGuide.change).
    - Reading runs in the background ("Reading your answer", under Tasks
      running); the reply shows at once.
    - Coming back: a document left in the middle of the questions starts
      over from the first open question (skipped ones too) with "Welcome
      back! Let's start again ...", so the question on screen is always the
      one answered.
    - The guide asks in the language the person writes in; before they
      write, the interface's language (settings.gui.language, read live).
    - Arabic for the new texts (catalog 942).

    Checked:
    - Real model (qwen3:14b, tests/integration/test_fill_guide_model.py),
      9/9 in 12 s: "Antonine" -> Antonine University; "i study at aub" ->
      American University of Beirut; "calculator" -> Calculator; "i did it
      at cedar labs" -> Cedar Labs; "rana aoun" -> Rana Aoun; "1st of july
      2025" -> 1 July 2025; "i'd rather leave this for later" -> skip; "what
      do they mean by department?" -> help; "oh and the supervisor's email
      is ..." during Department -> change supervisor_email. Two prompt fixes
      came from this run: the change was first put into Department, and
      "calculator" became "Calculator Project".
    - test_fill_guide.py: the model's value stored and said, commands read
      without the model, a change to another field, the model failing,
      language following the person, welcome back.
    - test_gui_workspace.py: Ali's case -- skip Q1, leave, come back: Q1 is
      asked again, shown last, and "cog" goes into Q1.
    - Related suites: 160 passed.

Task 50: Approve -> Generate -> Preview -> Download; "Write the rest for me" asks how when there is nothing to go on

    Why: Ali's screenshot of the document's buttons -- Read my files, Write the
    rest for me, Preview, Create my document, More options, and under it
    Approve, Generate, Export, Delete: "only keep approve -> generate ->
    preview (for any edits) -> download, put write rest for me in 'your
    info' and if there is no info warn the user and let him choose between
    the data will be filled randomly, fillers, placeholders or stay empty".

    What changed:
    - The top row is the four steps, in order, with arrows: Approve ->
      Generate -> Preview -> Download. Each opens the next; a grey one says
      which step comes first. "Create my document" is gone. Approve pressed
      early says what is still missing and selects it, rather than being
      grey. Download asks, saves Word (and PDF when it can), and opens the
      folder. More options keeps versions, lock, ideas and Delete.
    - Preview has "Looks right, download it" and "Change something" (closes,
      and puts the cursor in the conversation: say what to change, then
      Approve and Generate again).
    - "Read my files" and "Write the rest for me" are in "Your information".
    - Write the rest for me with no information (no files, nothing typed or
      filled), or with no assistant: a warning and a choice -- Made-up sample
      data (the assistant invents realistic values; only with it),
      Filler text (lorem ipsum, today's date, two table rows), Placeholders
      ("[Full name]", "[Job title]" in a table), or Leave them empty. Each
      says to replace it before sending. ProjectService.fill_blanks does the
      fillers and placeholders in code; locked, filled and to-sign fields are
      left alone. New dialogs.choose() for a choice of several.
    - The guide's words and its end panel point to the four steps (Approve
      instead of Create my document). Arabic for all of it (catalog 1016).

    Checked:
    - test_gui_workspace.py: the four steps visible and in order, Generate
      grey with "Press Approve first.", approve -> generate -> download saves
      the file and opens its folder; Approve pressed early says what is
      missing; More options shows versions and Delete; Write the rest for me
      with nothing given -> placeholders / fillers / empty each do as said;
      the preview's two buttons. 24 passed.
    - test_fill_blanks.py (3): placeholders by field and table column,
      fillers, only those two.
    - Guided use, deleting, i18n, layout, tokens: pass.
    - Screenshot: the four steps along the top; the two buttons under Your
      information.

Task 51: Your house style -- set once, given to every document before you get it (1A, 1B, 1C)

    Why: Ali: "before extracting any document i want it styled the way I want
    so there is always a model for styling pdfs, word, etc." and then "work
    on A 1, 2, 3 the ones for styling documents and pdfs before sending them
    to the user".

    What changed:
    - 1A, the style (core HouseStyle, services/house_style.py): font and
      size, headings font and colour, text colour, table-headings colour,
      A4 or Letter, Normal / Narrow / Wide margins, header and footer text,
      page numbers, a logo left or right. Kept in data/house_style.json with
      the documents it is turned off for. Off until saved: no document
      changes look without the person choosing it.
      Described in a sentence: the template model reads it (prompt
      house_style.md, JSON), checked in code (fonts from the safe list,
      colour names to #RRGGBB, sizes 8-16), then the words said outright
      win; without a model the same words are read by rule (fonts, sizes
      incl. Arabic "بحجم", light/dark colours for headings / text / table,
      page size, margins, page numbers, logo side).
    - Settings, "Your house style" card: Style every document I make;
      Describe it + Use these words; the controls (colour swatches, logo
      Choose / Remove); a live sample of how it will look; Save (asks).
    - 1B, given before handing over (templates/house_styler.py, in place,
      python-docx): Word's own styles (Normal, Title, Headings) and any
      run's hard-set font; the first row of a table that has a row of
      headings (a label | blank table is left alone); every section's page
      size (orientation kept) and margins; logo and header text, footer
      text, page number -- each added once, so styling twice adds nothing
      twice. Fields and text are never touched. Applied to: every generated
      document (so its Word file, its preview and its PDF), Extract as a
      template, and Fill from a list. A PDF form is left as it is. A file it
      cannot style is kept unstyled, never lost. Each document can keep its
      template's look: More options -> "Use my house style".
    - 1C, restyle a Word file: Settings -> "Restyle a Word file…": each file
      picked is copied beside it as "name (styled).docx", and as a PDF when
      LibreOffice is there; the file picked is not changed; the folder opens.
    - Arabic for all of it (catalog 1065).

    Checked:
    - Real model (qwen3:14b), ~4 s each: "professional: Georgia for the
      text, dark green headings, wide margins and our company name Cedar
      Labs at the top" -> Georgia, #1B5E20, wide, header "Cedar Labs";
      "Segoe UI 10, light grey table headers, Letter paper, footer says
      Confidential" -> all right once "light grey" was a colour of its own
      (it had matched plain grey); the Arabic sentence -> Tahoma 12, dark
      red headings once "بحجم 12" was read.
    - Real restyle + LibreOffice PDF of cv_modern: logo top right, Georgia,
      green headings, light green table headings, narrow margins, header
      and footer, page number -- looked at.
    - test_house_style.py (20): four real templates styled with their
      fields unchanged, nothing added twice, header rows shaded and label
      tables not, kept / off for one document / off for all, restyled as a
      copy with the original untouched, sentences read by rule and by the
      model, generated / extracted / batch documents get it and an opted-out
      one does not, the Settings card (words -> controls -> Save), restyle
      from Settings, the document's switch.
    - Tokens, layout, i18n, a11y: 113 passed.
    - Screenshot of the card with the colour swatches and the sample.
