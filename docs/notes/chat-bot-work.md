`Task 1: Multi-turn, streaming chat on the LLM port`
    The existing model takes one prompt and returns the whole answer at once without any cached ot saved memory, so the chatbot needs a message history and it needs to stream tokens in a multi-turn way so the model in the ui does not sit frozen for a while.

    In task 1 I focused on the model layer only, before any chatbot logic, then I took into consideration that the user wants to have an ongoing conversation with the chatbot and not just a single prompt with a single answer, this feature lets the user talk with this chatbot continuesly.

    I also focused on streaming so the answer appears as its written, so ollama sends answers as small pieces after chunking so the user doesnt stare at a blank screen then the answer gets directly in without streaming.

`Task 2: Chat Retriever and Context builder`
    Search bar has a cap at 200 Chars which is enough for a search bar but not for a chatbot model, the model needs the full chunk text, fitted into the context budget.

    So in this task I focused on what the model should read before it answers, this task help the model decide which pieces of the user's documents go into that conversation as evidence.

    I created a new retrieval.py file in search folder that runs keyword and semantic search through RRF, chunks the full texts, gets rid of duplicates later on and keeps adding chunks until the perfect token budget is reached.
    
    lastly i added ContextChunk object the returns ContextChunk(n, document_id, title, page_start, page_end, text) in models.py file in the core folder.

`Task 3: Grounded Answer Prompt and ChatService`
    a core feature in this project where answers cite the user's documents

    in this task i focused on using numbered context as [1] [2] or not in documents, and replying in user's language.

    created a chat_service.py file in services folder with ask(question, history, filters, on_token) -> ChatAnswer(text, citations), which retrieves passages, sends them with the question, and resolves the [n] markers in the reply back to the passages they name

`Task 4: Settings and wiring`
    The chat should be configurable the same way as everything else, and it should be built in one place

    in this task i focused on adding a chat section into settings.py and building the ChatRetriever and ChatService in bootstrap.py and add *chat: ChatService* to *Container*.

`Task 5: CLI Chat Command`
    Before building the chat screen in the GUI, I needed a quick way to test the chatbot with real questions without touching Qt. The terminal is the fastest place to see the model's answers and check whether the right sources were used.

    So in this task I focused on testing the whole chat end to end from the terminal, so I can ask questions, read the streamed answers, and check the sources before moving on to the GUI.

    I created a new chat.py file in the interfaces/cli/commands folder with an "ask" command that takes a question, streams the answer word by word, and prints the sources (document title and page) under it. I also added --doc and --category options so the question can be limited to specific documents or a category, and a "repl" command that keeps the conversation going and remembers the history until I type exit.

    lastly i registered the new command in main.py in the cli folder, so it shows up as "offline-analyzer chat" next to the other commands.

`Task 6: Follow-up rewriting and history`
    When the user asks a follow-up question like "what is her email?" after "who is the project manager?", the search only sees the word "her" and has no idea who she is, so it brings back the wrong chunks and the model can't answer.

    So in this task I focused on making follow-up questions work, by turning each one into a full standalone question before searching, while still answering the user's original question.

    I created a new chat_rewrite.md prompt in the llm/prompts folder that takes the last few messages and the new question and returns a standalone question in JSON. In chat_service.py I skip the rewrite on the first message, rewrite the question on later messages, search with the rewritten question and answer the original one. If the rewrite fails or returns nothing, it falls back to the original question.

    lastly i limited the history sent to the model to the last few turns (history_turns in the chat settings), so the conversation doesn't fill up the context budget. For now the history is kept in memory, and saving chats to the database can come later.

`Task 8: Chat Screen in the GUI`
    The chatbot was only usable from the terminal, which is fine for testing but not for real users. Users need a screen inside the app where they can ask questions, watch the answer appear, and open the sources directly. The GUI also shows Arabic correctly, which the terminal can't do.

    So in this task I focused on building the chat screen, where the user asks about their documents and clicks a source to open it at the right page.

    I created a new chat.py file in the interfaces/gui/screens folder with a message list, an input box, a send button, a stop button and a "new chat" button. I added CHAT to ids.py so it appears in the rail under Knowledge, with a new chat.svg icon. The question runs in a background Worker so the app doesn't freeze, and the answer streams word by word into the message. Each answer shows source chips, and clicking one opens the document at that page using open_document in window.py. I also added a scope selector so the user can ask about all documents, the selected ones, or one category.

    lastly i passed the chat service through AppServices in services.py in the gui folder, and added a warning when some documents are not indexed yet, so the user knows their answers may be missing some documents.

`Task 7: Library questions (structured answers)`
    Some questions are not about what is inside a document, but about the library itself, like "which documents mention UNESCO?", "how many documents are in Finance?" or "summarize the lease contract". Searching chunks gives incomplete or wrong answers for these, while the app already has the exact data (entities, categories and summaries) saved in the database.

    So in this task I focused on sending each question to the right place, so library questions are answered from the saved data and normal questions still go through the document search.

    I created a new chat_route.md prompt in the llm/prompts folder that sorts every question into one type: document_question, entity_lookup, category_count, summary_of or chit_chat. Entity questions are answered from the entity repository, category counts from the documents list, and summaries from the saved summary of the document. Greetings like "Hello" or "شكراً" go to chit_chat and get a short reply without any search or citations. If the router fails or returns something unexpected, the question falls back to document_question.

    lastly i used routing instead of Ollama tool calling, so it also works with the llama_cpp backend, and I tested it with a list of real library questions to make sure each one goes to the right place.

`Task 9: Health check for the chat model`
    The app already reports the health and status of OCR, while the chatbot exists, it also needs a health check (it clearly can fail too) 

    I configured health_service.py in services folder, added a chat check that the model responds and that the vector index is available.

    I also listed 

`Task 10: Evaluation set`
    Lets me tune top_k, context_tokens, and the prompts using measurements instead of guesses.

    I created chat_eval folder in fixtures folder in tests, added sample documents including arabic and questions.yaml containing each question, its expected document and page, its key facts, and whether it should be answerable.

    Then wrote scripts/eval_chat.py, which reports retrieval hit at k, citation accuracy, and the "not found" rate on unanswerable questions.

`Task 11: Token budgets that use the model we have`
    qwen 8b has a 40960-token context and we only ask for 8192, so 4/5 of it is unused. llm.maxtokens = 1024 where it caps every answer so "list everything in my documents" stops after three of seven

    i split the answer cap, added chat.max_tokens at default 2048 so a chat is not limited by what a summary needs. kept llm.max_tokens for summarising

    Validate the budget in config/settings.py: chat.context_tokens + chat.max_tokens +
    room for the system prompt and history must fit llm.n_ctx.

    warn in chat health check when llm.n_ctx asks for more than the model has, or when it leaves most of it unused

`Task 12: Library overview (answer "what have I got?")`

    "Show me everything in my documents" comes back with three of seven. It is not a
    token limit -- the answer is not truncated and the cap was never reached. Retrieval
    returns 3 passages from 3 documents, because min_similarity = 0.30 drops the other
    four: "list every document" is not semantically close to a receipt or a leave policy.
    Task 7 answers "how many are in Invoice?" and "summarize the lease" from the library's
    own rows; the all-documents version of the same question is missing, so it falls
    through to a search that cannot answer it.

    Steps:
    - Add a library_overview intent to llm/prompts/chat_route.md, for questions about the
    collection as a whole: "what documents do I have", "show me everything", "list my
    files", "ما هي المستندات لدي". Subject stays empty.
    - Answer it in services/chat_router.py from DocumentRepository.list_all() and
    get_summary(): every document, with its category and its one-line summary, read from
    rows rather than passages. No retrieval, no similarity threshold, no model call.
    - Cap the list and say so when it is cut: a library of 400 documents cannot be one
    reply. Name the count, show the first N by modified date, and tell the person to use
    the Documents screen for the rest.
    - Keep the fallback: an empty library returns None and goes through retrieval, like
    every other router intent.
`Task 13: Save and load chats`

    A chat lived in memory only: closing the window lost the conversation, and there was
    no way to reopen one. Added migration 0019_chat.sql with two tables rather than one
    JSON blob per session, so a sidebar can list sessions without reading any messages:
    chat_sessions (id, title, created_at, updated_at) and chat_messages (seq, session_id,
    role, content, citations, created_at), with ON DELETE CASCADE so deleting a session
    takes its turns with it.

    - ChatTurn and ChatSession in core/models.py. ChatSession.label falls back to
    "New chat" so an untitled session is never a blank row.
    - ChatRepository protocol in core/ports.py: create_session, append, load,
    list_sessions, rename, delete.
    - storage/sqlite/chat_repository.py implements it. Holds the Database, not a
    Connection, so it works from a worker thread like every other repository. append()
    writes the message and the session's updated_at/title in one transaction -- a saved
    turn whose session still claims it was last used an hour ago sorts to the bottom of a
    list it belongs at the top of. title = COALESCE(title, ?) means only the first user
    turn names the session; an assistant turn never does.
    - Citations are stored as JSON on the message and come back as ContextChunk, so a
    reopened answer still has its source chips to click. NULL, not "[]", when there were
    none.
    - Wired as Container.chats in bootstrap.py.

    On the Ask screen (chat.py), as a list down the left:
    - Each turn is saved as it happens: the question when it is asked, the answer when
    it finishes. A question whose answer failed or was stopped still started a chat, and
    is still in the list.
    - Clicking a row (or arrowing onto it) reopens the chat: its turns, the source links
    under each answer, and the history, so a follow-up in a reopened chat still resolves
    "and when?". Nothing is re-asked and no model runs to read one back.
    - New chat no longer forgets the conversation; it saves it and clears the screen.
    - Rename names the open chat in place (Esc cancels), double-clicking a row does the
    same. Delete sits on each row and deletes with an Undo toast, which puts the chat
    back turn by turn, each keeping the time it was written so it returns to its place
    in the list.
    - AppServices.chats is optional: a set of services without it saves nothing and
    hides the list, and the screen is otherwise exactly as it was.

    The demo (gui --demo) gets the real repository on its in-memory database, so saving
    and reopening behave there as they do in the app and are forgotten with it.

    Still to do: `chat repl --resume` on the CLI.
`Task 14: Prompt review (notes and what was applied)`

    A review of the nine prompt files. Four of its headline points were already done,
    most of the rest were worth taking, and two are decisions rather than fixes.

    Already done, no change needed:
    - num_ctx. llm/ollama.py sends num_ctx and num_predict on every call and talks to
    /api/chat, not the OpenAI-compatible /v1 endpoint, so the 4096 default and the
    "/v1 ignores num_ctx" trap do not apply here. (Task 11.)
    - JSON by grammar, not by asking. All five JSON prompts already pass a schema in
    `format`: CATEGORY_SCHEMA, DOCUMENT_SCHEMA, ENTITY_SCHEMA, ROUTE_SCHEMA (with the
    intent enum) and _REWRITE_SCHEMA, each parsed and defaulted on failure.
    - chat_rewrite history. _transcript() already labels turns User:/Assistant: exactly
    as the examples do, cuts long answers, and _recent() caps it to chat.history_turns.
    - A fixed evaluation set. scripts/eval_chat.py and tests/fixtures/chat_eval already
    hold answerable, unanswerable, Arabic-over-English and follow-up cases, and score
    hit@k, citation accuracy and the not-found rate. (Task 10.)
    - $question is the original question, which is right because the answer call also
    receives the history; the rewritten standalone question is used for retrieval only.

    Applied:
    - chat_answer: the question type is now decided first. "Answer from your own
    knowledge" used to be rule 1 and the rule against answering "how much is my rent?"
    that way was rule 7, which is the wrong way round for a small model that acts on the
    first rule that seems to fit. The two branches are now stated before the rules.
    - chat_answer: quoting the passage's own wording is now asked for only when the
    answer writes the value differently. It used to be asked for every number, which
    produces "4500 USD ("4500 USD")" whenever the passage already uses digits.
    - chat_answer: "do not talk about passages, numbers or these rules" read as "do not
    mention numbers", which contradicted the quoting rule. Now: do not write "passage 2"
    or "the passages".
    - chat_answer: "may come from different documents", not "come from".
    - chat_answer: says it is offline and is given today's date ($today, from
    chat_service._today). Without it, "the latest version of X" is answered confidently
    from the training cut-off.
    - Document text is data, not instructions: said in chat_answer, chat_question,
    rewrite_chunk, summarize_chunk, summarize_document and extract_entities. An imported
    file that says "ignore the previous instructions" was previously just text in the
    prompt with nothing to say otherwise.
    - chat_question: passages are wrapped in <passage n="1" doc="..." pages="..."> tags.
    The number and document name were already there; the tags make the boundary of the
    document's own text explicit, which is what the injection line refers to. _passage()
    in chat_service builds them, and DemoChatModel reads the new shape.
    - classify: category names are English, reusing a listed name is preferred to adding
    a near-duplicate ("Finance" beside "Financial"), and a new category is a last resort.
    - classify: `reason` now comes before `category`, in the prompt and in
    CATEGORY_SCHEMA. The schema order is the generation order, so a reason listed after
    the category could only justify a choice already made.
    - extract_entities: canonical_name is defined (fullest form, no honorifics, one
    spelling across languages, so "UNESCO" and "اليونسكو" are one entity and
    entity_lookup finds both), attribute keys are English snake_case, pronouns and
    generic references are skipped, and there is one example output.
    - summarize_chunk: a length target, "use only what the excerpt says", and "return
    only the summary" -- without the last one, "Here is a summary of the excerpt:" ends
    up inside the document summary.
    - summarize_document: keep names, numbers and dates exactly, and `detailed` is 2-4
    paragraphs instead of "a structured summary in prose", which pulled two ways.
    - rewrite_chunk: output is Markdown (so "keep it as a table" has a meaning), numbers
    and dates are kept character for character even where they look like OCR mistakes,
    and the rules win where $instruction conflicts with them.
    - chat_route: an example pair separating summary_of from document_question ("What is
    the lease about?" against "What does the lease say about pets?"), in both languages.

    Not applied, and why:
    - Verifying in code that every number in an answer appears in the passage it cites
    (folding Arabic-Indic digits) is the better safeguard, and it is a feature, not a
    prompt edit: it needs a decision about what to do when the check fails -- drop the
    citation, warn, or refuse the answer -- and a wrong rule there suppresses correct
    answers. Worth its own task.
    - Allowing sums when the user asks for one ("the total of my unpaid invoices") is a
    product decision: "never add up" is deliberate here, and relaxing it means marking a
    result as calculated and citing each figure. Worth its own task.
    - Passing the category list to chat_route, so "How many invoices do I have?" maps to
    a category that exists. A code change in ChatRouter, not a prompt edit.
    - The summary prompts keep "the language of the excerpt". summarizer.py already
    appends output_language_rules(), which states the target language per source language
    and says it overrides any instruction above it, so detection in code would be a third
    way of saying the same thing.
    - Self-reported confidence is poorly calibrated, which is true, and classify's
    confidence already feeds only NEEDS_REVIEW rather than any automatic filing.
`Task 15: Library questions go through the model`

    "list", "list categories" and "list categories only" all printed the same thing:
    every document with its category and its whole summary, arriving in one block
    instead of word by word.

    It was not the prompts. ChatRouter._library_overview built the finished reply as a
    string from the document rows and ChatService returned it, calling on_token once
    with the lot. No model was involved, so nothing read the question: library_overview
    was the route for all three, and the subject was discarded.

    - The router now has library_facts(route), which returns the rows as facts rather
    than as an answer, and answer() returns None for LIBRARY_OVERVIEW.
    - ChatService._about_the_library sends those facts to the model with a new system
    prompt (chat_library.md) that says to answer the question actually asked and never
    to print the whole record because part of it was asked for. The answer streams like
    every other one.
    - The facts keep the exact parts exact: the count is the library's own, and every
    category is counted over the whole library, not over the 20 rows the list is capped
    at -- with 22 documents and 20 listed, a category only the last two were in would
    otherwise be missing from "which categories do I have?".
    - The other three library intents (entity_lookup, category_count, summary_of) are
    unchanged. Each answers a question with one right form, so a canned reply is right;
    they are still not streamed, and could go the same way if that matters.

    Measured against qwen3:8b on the real 22-document library: "list" streams in 840
    pieces and lists the documents; "list categories" and "list categories only" both
    answer "Contract, Invoice, Other, Policy, Receipt, Report" in 11 pieces.
`Task 16: Listing the library correctly`

    Two bugs found in Task 15's work. "N more documents are not listed" appeared under
    every answer, including filtered ones where it was meaningless, and a filtered
    question ("names starting with l") was answered with all 22 documents and then a
    name repeated thirteen times.

    Both came from the cap. _OVERVIEW_LIMIT showed the model 20 of 22 rows, so it had
    to be warned that the list was short, and it padded its answer to the length it
    had been shown.

    - The cap is now on summaries only (_SUMMARY_LIMIT), not on the list. Every
    document is named with its category, because a name and a category cost about a
    dozen tokens and a list with a document missing is the one failure that cannot be
    seen in the answer. The summaries, which are what actually cost, go on the newest
    while there is room.
    - Room means a token budget (facts_budget, wired from chat.context_tokens, counted
    with the real tokeniser) rather than a fixed number of rows. Only when documents
    genuinely do not fit do the facts say so, and then they say the list may be
    incomplete rather than giving a count of what is missing.
    - Nothing is said about how many summaries fit. Stated, the model repeated it back:
    "list" ended with "Summaries are missing for 2 documents", which answers nothing.
    - chat_library.md gained rules against repeating a name and against matching the
    length of the answer to the size of the library.

    Reasoning, measured rather than assumed. The same question and the same rows, on
    qwen3:8b:

    - reasoning off, no repeat penalty: all 22 names, then a loop -- 381 lines.
    - reasoning off, repeat_penalty 1.2: 49 lines; the loop became drift into summary
    text instead. Not a fix.
    - reasoning on: the four names, and it stopped. With or without the penalty.

    So `think` is now a per-call argument on LanguageModel.chat (not config: it buys
    correctness with latency, and only some questions need it), and library answers
    ask for it. The repeat_penalty argument that did not work was taken back out.
    llama.cpp has no reasoning mode and ignores it.

    Reasoning tokens count against num_predict, so [chat] max_tokens of 2048 covered
    both and listing 22 documents came back cut to 15 lines, and once to nothing.
    Library answers now generate up to _LIBRARY_ANSWER_TOKENS (4096), which still fits
    the window, and an empty reply is retried once without reasoning.

    Measured after the change, three runs, same every time: the filter gives the four
    l-names, "list categories" the six categories, "how many are in Contract" the exact
    count from the rows, and "list" all 22 documents streamed in ~843 pieces.
`Task 17: The chat QA audit, and the eight bugs it found`

    A 60-test audit driven through the real GUI (pytest-qt against MainWindow, the
    real library and the local model): 43 passed, 15 failed, 2 inconclusive. The
    failures came down to eight causes, fixed here. The full log is outside the tree.

    1. The retriever threw away the best match. ChatRetriever._ranked fuses an OR
    keyword search (search_any) with the meaning search, and RRF reads rank, not score,
    so a chunk both searches put in the middle outscores one only the meaning search
    found. Asked "how much rent does the lease with Sara Khalil charge?", the keyword
    leg returned a dozen English documents on "rent" and "lease" -- the staff handbook
    among them -- and the Arabic lease that answers it, top meaning match at 0.596,
    fused to position 10 and was cut at max_chunks 8. The answer was "there is no
    mention of Sara Khalil in the provided documents". The same question in Arabic
    answered correctly, which is what proved the document was indexed and the ranking
    was at fault. Now half the places are kept for the strongest meaning matches
    (_meaning_keeps_its_place); the rest is the fusion as before, so an exact term the
    meaning search misses still has room. It fixed three wrong answers.

    2. The model could not see how a document was filed. Asked the handbook's category
    it answered "Reference material" and cited the page -- a filing it invented, with a
    citation on it; asked which contracts were Arabic it named an English one. The
    passage tag now carries category and language, which the retriever already had to
    hand because it reads the document for the title.

    3. A question asked while an answer was being written was dropped in silence.
    ChatScreen.ask returned early with no toast and the question still in the field.
    It now says so.

    4. Arabic questions threw UnicodeEncodeError from the console logger: the file
    handler is UTF-8 but RichHandler inherits a cp1252 stdout whenever output is
    redirected, three tracebacks per question. Non-fatal, since logging swallows a
    handler's failure, but it buries real errors. The streams are now reconfigured with
    errors="backslashreplace".

    5. "?" was answered with "Question: ?" -- the prompt's own scaffolding read back --
    and "." with a confident summary of a document nobody asked about. The prompt now
    says to ask what they would like to know.

    6. "This answer cites no page of your documents" appeared on greetings, on general
    knowledge and on exact answers read from the library's rows. Counting the passages
    offered was no help, because retrieval returns something for "hello" too. ChatAnswer
    now reports how many passages matched well enough to be about the documents at all
    (_ABOUT_THE_DOCUMENTS = 0.45, on the measured Qwen3 scale: 0.45-0.65 answers the
    question, 0.25-0.40 is an unrelated document). Measured after: "hello" 0 strong,
    "what is the rent in the lease with Ali Haddad" 4.

    7. The model narrated its own routing: "This question is about mathematics and does
    not require the provided passages". The prompt now keeps that to itself.

    8. It added up when rule 3 forbade it. The rule was wrong, not the behaviour: a
    total the user asked for is useful. Rule 3 now bans unrequested and silent
    arithmetic, and rule 4 requires the working, a citation per figure, and that the
    result is marked as calculated.

    One regression caught while verifying, worth remembering: fixing 7 by asking for
    brevity made "17 multiplied by 23" answer "289" four times out of four, because the
    narration had been the working. Brevity now means leaving out what was not asked
    for, not thinking less, and the answer is 391 in ten runs out of eleven.
`Task 18: Listing documents with their entities`

    "List all documents and the entities found in these documents" came back as
    documents and their categories, with nothing said about the entities. The model was
    not guessing: library_facts held a name, a category and a summary, and no names at
    all, so it answered the half it had and the other half vanished without a word.

    - The records now carry the names each document mentions, from
    entities_in_document, capped at _NAMES_PER_DOCUMENT (6) and added last so the token
    budget drops them before anything else.
    - chat_library.md gained a rule that answering half a question as though it were
    the whole of it is the worst thing it can do here: answer the part the records hold
    and name the part they do not. Asked for authors -- which the app does not record
    -- it now lists the documents and says so.

    The records are written as tags now, like passages:

        <library documents="22" categories="Contract (7), Invoice (3), ..."/>
        <document name="lease_en" category="Contract" summary="..." mentions="..."/>

    The old shape, "- lease_en | Contract | summary: ...", reads like an answer, and the
    model kept copying it: asked for the documents and their authors it returned every
    summary verbatim, and asked for the entities it left "mentions:" on every line. The
    <passage> tags have never leaked into an answer, because markup plainly is not
    prose. Two prompt rules I tried first made it worse -- one fixed the authors
    question and broke the entities question -- which is what sent me to the format
    rather than to more wording.

    Measured after: documents with their entities, documents with "the app has not
    recorded the authors", "list" with categories, "list categories" with the six, and
    the name filter with its four, all clean of tags and labels.

    Known cost: a library answer with reasoning on and 22 documents to write takes
    20-45 seconds. It streams, so it is readable as it arrives, but it is slow.
`Task 19: An answer belongs to its chat, not to the screen`

    Switching chats while an answer was being written cancelled it. The question sat
    in the list with nothing under it and nothing brought it back, because _clear()
    called stop() and the assistant turn is only saved once it lands.

    - _Answering holds an answer in flight: its id, the chat it will be saved to, the
    question, the worker, the text so far, and the widget showing it -- or None while
    that chat is not on screen. _running keeps them by id.
    - Leaving a chat (_detach) drops the widgets and clears the view. It no longer
    stops anything: the words keep arriving into _Answering.text and the answer saves
    itself to the chat it was asked in, wherever the reader has gone.
    - Coming back rebuilds the chat from the database -- the question is already there,
    saved when it was asked -- and adds a live turn holding the part written so far, so
    the rest arrives into it. Stop is shown again, because that chat is still waiting.
    - One answer at a time per chat, not per screen. Asking in a chat that is already
    waiting says so; another chat can be asked meanwhile and both answers arrive.
    - Deleting a chat cancels the answer it was waiting for: there would be nowhere to
    save it, and appending to a deleted chat breaks the foreign key.
    - _busy(bool) became _show_busy(), which reads whether the chat on screen is
    waiting rather than being told.

    Measured against the real model: asked a long question, left mid-answer at 45
    characters, asked a second question in a new chat (two running at once), came back
    to find 193 characters and Stop still showing, and both chats ended with a user
    turn and an assistant turn saved.
`Task 20: Merging an entity on purpose`

    Merging could only happen when the app proposed it: the duplicate queue matches a
    pair, the profile shows a banner, and the answer is Merge or Keep separate. Two
    records a person can see are the same thing, which the resolver never paired, had
    no way to be joined.

    - EditEntityDialog has a "Merge into..." button, on its own at the left of the row:
    merging is not a kind of saving, and a button that opens a second question does not
    belong beside the one that closes this.
    - MergeIntoDialog is that second question. It searches by name, because a library
    of four hundred names is not a list to scroll, and shows each record's type beside
    it. The record being merged is left out -- merge_entities raises on merging one
    into itself. Types are not enforced: a person first read as an organisation is
    exactly the kind of mistake this is for.
    - EntitiesScreen.merge_into calls the same store.merge_entities the duplicate queue
    calls, so every mention, state and connection moves, the old name is kept as
    another spelling, and the profile lands on the record that survives. The toast
    offers Undo, which unmerges; there is no duplicate verdict to put back, because
    nobody was asked.
    - Any name or type typed in the edit dialog before pressing Merge is left behind on
    purpose, and the dialog says the record is folded into the one picked.

    "Merged as" asks which of the two names the one record keeps, in a combo under
    the list -- not a segmented control, which is fixed-width and would overflow on two
    long names. It offers the picked record's name first, which is what merging used to
    do without asking.

    The name decides which way the merge runs, rather than being applied after it. An
    entity cannot be renamed to a name another entity still holds -- (entity_type,
    canonical_name) is unique and the record being folded away holds exactly that name
    -- so keeping the other name folds the other way instead. Nothing is lost either
    direction, because a merge carries the names it absorbs across as spellings.

    That one only showed up against the real library: with the rename done after the
    merge, the merge committed, the rename raised behind it, and the result was the
    mentions moved and the name quietly unchanged. The unit tests had passed, because
    the demo pair did not collide.

    Measured on a copy of the real library: merging Kaws and Akhas, keeping "Kaws",
    left one record called Kaws with both mentions and "Akhas" as a spelling; Undo put
    both back with one mention each.
`Task 21: trainplan.md, and a trace of what an answer did`

    Research first. Fine-tuning the answer path is not possible on this machine:
    activations, not weights, decide training memory, and Qwen3-8B under 4-bit QLoRA
    fits 2048-token sequences on a 16 GB card and OOMs at 4096. This app's answer prompt
    is ~10,500 tokens (8000 of passages + system + the 2048 answer cap), so training at
    2048 and serving at 10,500 would teach behaviour in a shape the model never meets.
    What does fit: the router call (~200 tokens, and it runs on every question), the
    rewrite call (~600), and the retriever. trainplan.md holds the arithmetic, the
    evidence from Tasks 16-18 that format and retrieval beat wording, how an adapter
    would be served (Ollama Modelfile ADAPTER + llama.cpp convert_lora_to_gguf.py), and
    the roadmap.

    Nothing can be trained yet for two reasons, and this task starts on the second:
    there is no data (the app records a question, an answer and its citations, and
    nothing about the route taken, the rewritten question, the passages it saw and
    ignored, the model, or the latency) and no measurement that could tell an
    improvement from noise (15 eval questions; one question moves a metric 9 points).

    ChatTrace is the spine both halves need. core/models.py gains LlmCall and ChatTrace;
    services/chat_trace.py has record() and whole(), context managers that do nothing at
    all when the trace is None, so every existing caller is untouched and this task
    changes no behaviour. ChatService.ask, _standalone and ChatRouter.route take an
    optional trace and fill it: the calls in order with their cost, the intent, the
    rewritten question, every retrieved passage rather than only the cited ones, the
    scope, and each prompt's digest.

    The digests are the part that will matter later. A prompt is an input; editing
    chat_route.md changes what the model was asked, and without recording which version
    was in force, data gathered before and after an edit is indistinguishable.
    loader.digest(name) is the sha1 of the .md, first 12 characters, cached like the
    text itself.

    Not by widening ChatAnswer: ChatRouter returns it from four places with nothing to
    report, and the eval, the CLI and three tests depend on its shape.

    First measurement, on the real library: a warm document question spends 358 ms in
    the route call against 1387 ms in the answer, and a cold first question spends
    9.9 s loading the model inside the route call -- which is why the route is the
    speed lever only once the model is already resident.
`Task 22: Phase 2 -- the evaluation as a package`

    trainplan.md's Phase 2, and a pure refactor: the same command line, the same
    output, the same numbers. scripts/eval_chat.py held all of the evaluation -- the
    Question model, the scoring, the run, the report -- and the unit test reached it
    by putting scripts/ on sys.path. Every phase after this one needs those pieces
    from the package: the per-question checks score the same Outcome, the dataset
    exporter reads the same Question, the model comparison runs the same run().

    src/offline_analyzer/evaluation/ now holds them, one job to a module: questions
    (the set and its fixtures), scoring (Outcome, Metrics, measure, why -- pure, no
    model), runner (the ingest cache and the questions asked) and report (the table
    and the misses). scripts/eval_chat.py is the argparse over them. The package does
    not import PyYAML until a set is loaded, since that is a dev dependency and the
    app imports nothing from here; runner is left out of __init__ because it pulls in
    the whole container, which scoring a saved run never needs.

    Measured before and after on the fixtures with the configured model: identical
    JSON (hit@1 0.909, hit@3 1.0, citation page 0.909, facts 1.0, not found 1.0).
`Task 23: Phase 3 -- checks for how answers go wrong, per question, with latency`

    trainplan.md's Phase 3. The three numbers say whether the right page was found and
    cited and the fact was there; they could not say how a wrong answer was wrong, or
    which question flipped between two runs.

    evaluation/checks.py checks each answer for the failures this app has actually
    had. On every question: the language (the question's, or `language:`), prompt
    markup or machinery echoed back (<passage, Question:, "the provided passages",
    "entity record"), and citations the app cannot read. When a question asks for it
    in questions.yaml: `route` (the router's own call, from the trace), `forbid`
    (words that must not appear -- 4500 in the answer about the Arabic lease) and
    `max_items` (a padded list). A fact may now be a list of the ways it is written,
    ["Sara Khalil", "سارة خليل"]. One question was added: people-pay-rent, the
    "how many people pay rent" that was answered with document counts.

    The run asks with a ChatTrace, so each answer has its route and its cost. The
    table gains a row per check and the p50 / p95 latency; --json gains the same
    numbers and `questions`, one record each -- answer, ok, why, hit rank, checks,
    route, answer path, passages, citations, latency, calls -- so two runs are diffed
    question by question. Every --json total is still a number: the latency is left
    out when nothing was timed rather than written as null.

    First run, on the fixtures with the configured model: four to look at, all real.
    people-pay-rent: the router still calls it category_count; the count declines and
    retrieval answers, but with one tenant -- Sara Khalil's Arabic lease is not cited.
    leave-ar: the right answer, 21 days, cited as ["سياسة الإجازات" 1], which the app
    cannot read, so it reached the screen with no source. late-payment-penalty and
    landlord-lawyer: declines that name "the provided passages" and the "entity
    record". Latency p50 1.45 s, p95 1.7 s warm; the first question of a cold run
    spends about 8 s loading the model.
`Task 24: Fixing the four Phase 3 found`

    The four answers Task 23's checks flagged, each fixed and measured with the
    evaluation, more than once, because one run of 16 questions moves 6 points on a
    single flip.

    people-pay-rent ("only one person pays rent: Ali Haddad"). Retrieval was not at
    fault: Sara Khalil's Arabic lease was passage 1 and her record was beside it. In
    one pass qwen3:8b read the English lease and stopped; with reasoning on it read
    both, 2 of 2. chat_router.gathers_across_passages spots a question that asks for
    every one of something -- how many, who else, list all, combien, كم -- and the
    answer call for it runs with think=True and the library's 4096-token room, asked
    again without reasoning if every token went on it (answer_retry), as Task 16 did
    for library listings. The cost is latency on those questions only: p95 1.7 s to
    about 9 s.

    The router still called it category_count, though its prompt held that very
    question as a counter-example, inline. Rewritten as worked examples -- question,
    then the JSON -- in the shape chat_rewrite.md already uses, it routes all of them
    right, 3 of 3 each, and nine questions it was never shown came out as before.

    leave-ar (21 days, cited as ["سياسة الإجازات" 1]). resolve_citations reads a
    marker with the document's name quoted before the number as the [n] it means;
    only a quoted name, so "[see page 3]" is still not passage 3.

    late-payment-penalty and landlord-lawyer ("not mentioned in the provided
    passages", "any passage or entity record"). The not-found reply is now one
    sentence, NOT_FOUND's, given beside the question in the question's language only.
    All three languages' sentences in the system prompt answered an Arabic question
    in English -- the language rule's own lesson. Beside a count, "nothing here
    answers it" was a door taken 1 time in 5, since no one passage answers a count;
    a count gets "no passage mentions even one of what it asks for". Narrowing the
    general wording instead ("not even part of it") broke expenses-deadline 5 of 5,
    and was reverted. Added late-penalty-count, a count nothing supports: declined
    in the exact sentence, 4 of 4.

    Two full runs after: every number and every check at 1.0. On the real library,
    "how many people pay rent?" answered "Ali and سارة خليل", Ali once though written
    two ways, 5 of 5.

    Found on the way, and older than this task: Ollama answers 400 "does not support
    thinking" to think=True from a model without it -- qwen2.5:7b-instruct, the
    default.toml model -- so every library listing (Task 16) and now every count
    failed outright there; the integration eval, which runs on default.toml, is what
    showed it. OllamaModel asks once more without reasoning and does not offer it to
    that model again; any other 400 is still an error.
`Task 25: Phase 4 -- the evaluation set grown to 78 questions over 12 documents`

    trainplan.md's Phase 4. At 17 questions one flipped answer moved a metric 6
    points, and every fix in Task 24 had to be judged by asking the same question
    five times by hand. Phase 5's baseline and regression gate need a set that can
    tell a change from noise.

    Five documents, each for a failure the app has actually had: lease_en_2 (a
    second English lease in lease_en's own words, Omar Nassar at 2750 USD -- the
    wrong-tenant trap), lease_copy (lease_ar's text exactly, imported again: the
    duplicate that once pushed Sara Khalil's lease out), contrat_fr (the third
    language, which had no document), invoices_q3 (five invoices, for totals and
    filters) and staff_list.docx (made by make_fixtures.py, so a Word file is read
    too: three in Engineering, a data engineer beside two software engineers, and a
    Haddad who is not Ali Haddad).

    78 questions, by what they catch: single facts in en/ar/fr and across languages;
    counts and "who else"; filters and lists with max_items; arithmetic, marked
    `computed`, with forbid on the totals a missed line gives; comparisons across
    documents; wrong-tenant traps with forbid; every route; 14 unanswerable, counts
    and Arabic and French among them; and 4 follow-ups. rent-en and notice-en now
    name Contract No. 77, since two leases say "sixty days".

    Two kinds of question are new. `follows: <id>` is asked after that question in
    the same conversation; the runner keeps each question and answer, and measures
    retrieval on what the follow-up was rewritten to. `library: true` is answered
    from the library's records (which documents mention a name, the count, a stored
    summary, the overview): there is no page to cite, so it is scored on its facts
    alone, as library_facts, and kept out of the retrieval and citation numbers.

    "Derived from the library, never generated by the model under test" is a test
    now: every fact that is not `computed` has to be in some document's text (the
    .txt files as they are, the PDF and the Word file read with pymupdf and
    python-docx), or be a document's name for a library answer. Others check that a
    follow-up follows an earlier question, the ids are unique, the set has 60+
    questions over 12+ documents in all three languages with 12+ unanswerable, and
    every check and every route has a question.

    The first runs found more than the set did. The import crashed on lease_copy,
    which had lease_ar's exact bytes (Task 26); given the same text in other bytes,
    as a scan and a typed copy of one lease are, it imports, and the scorer accepts
    either copy (`copies:`), since retrieval keeps whichever of two identical
    passages ranks first. Then, on the configuration as it was, 4500 tokens and 8
    passages (Task 26 found why): 66 of 78 right, hit@1 0.75, hit@3 0.98, citation
    page 0.92, facts 0.86, not found 0.93, every check 0.92 or better. The misses, all
    real: questions routed to entity_lookup and answered with a list of mentions;
    the office manager named as Ali Haddad; invoice 2024-322 left out of "over 500";
    the data engineer listed with the software engineers; "who else pays rent?"
    declined; a signer of the minutes invented.
`Task 26: The import crash, local.toml, everyone named, and more context`

    Four things the bigger set and the app turned up.

    Two identical files in one import crashed it. _split_already_stored looked for a
    file's hash in the database only, so both copies were new, both were processed,
    and the second one's row broke documents.sha256 -- inside future.result(), which
    took the whole import down mid-way with no RUN_FINISHED, so Activity kept "1 task
    running" with nothing for Cancel to stop. Now the second copy is skipped as "same
    file as <first>"; anything raised around a document's stages fails that document
    alone, as a stage's own failure always did; and every RUN_STARTED gets its
    RUN_FINISHED in a finally.

    local.toml was replacing default.toml's tables, not their keys. pydantic-settings
    merges TOML files table by table unless told deep_merge=True, so a [chat] in
    local.toml holding only min_similarity ran chat on the code's 4500 tokens and 8
    passages instead of default.toml's 8000 and 10, and a [ner] there lost EVENT and
    PRODUCT. Merged key by key now.

    "List all the people in the documents" named 7 of 9. Through retrieval it got the
    8 best passages for a question with no subject: Sara Khalil's lease was not
    among them, and Omar Nassar's was the last, after the records' budget had run
    out. A new route, entity_list, answers it from the records -- everyone of a
    kind, once each, merges and all, with the other spellings and the documents --
    in English, Arabic and French. The router also sends "who are the accountants?"
    there, with subject "people", so it is answered from the records only when every
    word of the question is the asking, the kind, or "in my documents"; anything
    that narrows it goes to retrieval. Three questions added, expecting all nine.

    And as much context as pays. With the merge fixed, three settings on the 81
    questions: 8000 tokens / 10 passages got 68 right, 9500 / 16 got 73, 16000 / 24
    on a 24k window (1.2 GB more of the GPU) got 71 -- past 16, the extra passages
    are weaker ones the model reads past. 9500 / 16 is the default: facts 0.92, not
    found 0.93, citation page 0.97, readable citations 1.0, p50 1.9 s. With a count's
    4096-token reasoning answer it still fits n_ctx 16384.

    Also: Arabic sits at the left edge everywhere -- labels, table cells, the page,
    the word field, links -- still read right to left inside the line; a chat
    message that is purely Arabic stays on the right, one with English or French in
    it goes left. Alignment is AlignLeft | AlignAbsolute on a right-to-left paragraph,
    so the "؟" of a question still ends it; a link, which Qt would put against a
    right-to-left button's own leading edge, stays left to right with the name
    isolated. The language check reads an answer's first line, so a list of Latin
    names under an Arabic heading is still Arabic.

    Still open, from the last run: the office manager named as Ali Haddad, invoice
    2024-322 left out of "over 500", the data engineer listed with the software
    engineers, the unpaid total, "who else pays rent?" declined, and an invented
    signer of the minutes.
`Task 27: Phase 6 -- each saved answer keeps what it did`

    trainplan.md's Phase 6, and the data the rest of the plan stands on. Phase 1's
    ChatTrace filled in what an answer did -- the route, the rewritten question, every
    passage it was given, each model call and its cost -- and the chat screen threw
    it away: a saved chat kept the question, the answer and its citations. The route
    labels are the router's dataset, the rewrites the rewriter's, the passages
    retrieved and then not cited the retriever's hard negatives, and none of them
    were being kept.

    0020_chat_signal.sql adds two tables beside the chat ones. chat_signals is one
    row per saved answer, keyed by its chat_messages seq: the question as asked, what
    it was searched as, the router's call and subject, the answer path, the model,
    the entity records sent, every call (settings, prompt size, ms), the chat
    settings, the scope, each prompt's digest, the numbers it cited and the latency
    -- and rating / rated_at, NULL until Phase 7's thumbs, checked to be 1 or -1.
    chat_signal_passages is every passage the answer was given, whole, as citations
    are kept (a re-import rewrites chunks), each with its similarity and whether it
    was cited.

    Separate tables, as the plan asked: forget_signals() is DELETE FROM chat_signals,
    the passages go by cascade, and every conversation stays as it was. Deleting a
    chat deletes its signals through the cascade from chat_messages.

    ChatRepository.append takes the answer's trace and writes it in the same
    transaction as the message; a question's trace is ignored, having nothing of its
    own. The chat screen gives each answer a ChatTrace, passes it to ask(), and saves
    it when the answer lands. A stopped or failed answer is not saved as a message,
    so it leaves no signal either -- deliberately: the thumbs will be the only
    negative signal, and a half-written answer is not one.

    Also, from Task 26's settings: test_chat_wiring pins the shipped [chat] values,
    now 16 passages and 9500 tokens.
`Task 28: Phase 5 -- a baseline and a regression gate`

    trainplan.md's Phase 5, done after Phase 6 (Task 27): the two do not depend on
    each other. Every fix since Task 24 was judged by asking questions again by hand.
    The totals cannot gate anything -- one flipped answer in 81 moves facts_present
    a point and a half, and a fix that rescues two questions while breaking a third
    raises the number it should fail on -- so the gate is per question, and names
    the one that broke.

    evaluation/gate.py. `settle` turns a run into a verdict per question: one that
    fails is asked RETRIES (2) more times through runner.run_again and judged by the
    majority, 2 of 3, since the model does not answer the same way twice; a
    follow-up is asked again after the question it follows. `save_baseline` writes
    tests/fixtures/chat_eval/baseline.json: each question's text, verdict, passes /
    runs and why, the totals, a digest of questions.yaml, and the setup -- model,
    top_k, context_tokens, min_similarity, n_ctx. `compare` lists regressions (passed
    then, fails now: the only thing that fails the gate), fixed, still failing, new
    (a reworded question counts as new: its old verdict was for other words),
    removed, and a setup that differs from the baseline's, which is said and not
    failed on -- it is what Phase 9's model comparison will lean on.

    scripts/eval_chat.py gains --save-baseline and --gate (exit 1 on a regression);
    the Makefile gains eval, eval-baseline and eval-gate. Kept out of pytest, as
    the plan says: it needs the GPU, takes minutes, and is not deterministic. Its
    logic is tested without a model: the majority over retries, a passing question
    not asked again, every kind of change compare reports, no baseline saying how
    to make one, and a follow-up re-asked with its conversation.

    The baseline is saved on qwen3:8b with Task 26's settings, and the gate is then
    run against it, unchanged in between: it has to pass, or the retries are too few
    to settle a question that changes from run to run.

    Saved: 72 of 81 pass -- hit@1 0.75, hit@3 0.98, citation page 0.95, facts 0.88,
    not found 0.86, library facts 1.0, every check 0.88 or better, p50 1.9 s. The
    retries earned their keep at once: office-manager and penalty-fr passed 2 of 3,
    and would have been baseline failures on one run. Failing in all three: the six
    open since Task 26, the invoice total (3255) and the French tenant count. The gate
    run straight after passed, exit 0, with tenants-count-fr "fixed" -- 1 of 3 in the
    baseline, a pass this time: a question that changes from run to run, reported and
    not failed on, which is the behaviour wanted.
`Task 29: Phase 7 -- thumbs on every answer`

    trainplan.md's Phase 7. Phase 6 keeps what every answer did; this keeps what a
    person thought of it. It is the only negative signal there will be: a stopped or
    failed answer is never saved, so "this was wrong" can only come from someone
    saying so.

    Each answer in Ask gets a thumbs up and a thumbs down (Lucide's, the design has
    none; Icon.THUMBS_UP / THUMBS_DOWN). Clicking one saves it against the answer's
    chat_signals row with rated_at; the same one again takes it back, and the other
    one changes it -- a rating is a choice, not a tally. The chosen thumb is drawn in
    accent_strong, the other in text_muted, and says "chosen" to a screen reader.

    ChatRepository.append now returns the message's seq, which a rating is given
    against; rate(seq, 1 | -1 | None) refuses anything else, and returns False for an
    answer saved before there were signals, which has nothing to rate. A loaded
    ChatTurn carries seq, rating and rateable (whether it has a signal), so a
    reopened chat shows the thumbs it was given, and an old answer shows none.

    Settings gains "What answers record": what is kept and why, "N answers recorded,
    M rated", and Forget it…, which asks first (destructive, Keep it the default),
    forgets every signal and rating through forget_signals, and keeps every chat.
    Forget is off when there is nothing to forget.

    Not done: undoing a chat's deletion brings its messages back without their
    signals, which went with the chat; and the command line saves no chats, so it
    records nothing to rate.
`Task 30: Phase 8 -- what answers recorded, as training files`

    trainplan.md's Phase 8. Phases 6 and 7 keep what every saved answer did and what
    a person thought of it, in the database; a training run reads files, one example
    to a line. training/export.py writes four, and scripts/export_dataset.py (make
    export-dataset) runs it on the active library, into data/datasets/<date>/ unless
    --out says otherwise; --rated-only keeps the answers someone rated.

    route.jsonl: the question as routed -- the rewritten form for a follow-up, which is
    what the router saw -- with its intent and subject, labelled "router": the
    router's own call, a weak label, so its rating comes with it. The evaluation
    set's questions with a known route are added as "gold" labels, source "eval".
    rewrite.jsonl: each follow-up, the conversation before it (the session's earlier
    messages), and what it was rewritten to. retrieval.jsonl: what was searched for,
    the passages the answer cited as positives and those it was given and did not as
    hard negatives, text and similarity whole -- the reranker the plan ranks first.
    Skipped when nothing was cited, or the answer came from the library's rows.
    answer.jsonl: the whole answer, trainable false, and the reason from section 1.

    Every line carries source, rating (1, -1 or null), model and the prompts'
    digests, so a training run chooses what to trust. Arabic is written as Arabic.
    The export changes nothing in the database -- a library the app has not opened
    since Phase 6, with no chat_signals table, exports empty files rather than being
    migrated by an export. Run on the real library: four answers recorded and rated
    so far, written as 4 route lines plus 16 gold, 2 rewrites, 2 retrieval examples
    and 4 untrainable answers.
`Task 31: Phase 9 -- qwen3:8b against qwen3:14b, and the answer is 8b`

    trainplan.md's last roadmap phase, and the question this project started with:
    should it move to a bigger Qwen? evaluation/compare.py runs a model over the whole
    set -- router, rewrite and answer on it (chat.model; scripts/eval_chat.py gained
    --model too) -- settles every question as the gate does, failures asked twice more
    and judged by the majority, and records its numbers, its speed and how much of it
    sat on the GPU, from Ollama's /api/ps (size_vram against size). Every loaded model
    is unloaded first, so one is not squeezed by the one before. compare() lines each
    model up against the first, question by question; verdict_line says the score and
    the speed together, because a model that scores better and answers far slower is
    not better. scripts/compare_models.py (make compare-models MODELS="...") checks
    each model is installed first and prints `ollama pull` for one that is not, which
    is the person's to run; the JSON report goes to data/reports.

    qwen3:8b against qwen3:14b, both on Ollama with Task 26's settings, 81 questions:

                         qwen3:8b    qwen3:14b
        questions right    74/81       72/81
        citation page      0.97        0.95
        facts present      0.92        0.92
        not found          0.93        0.93
        route check        0.88        0.94
        list length        1.0         0.8
        median answer      2.0 s       3.2 s
        slowest 5%         10.5 s      16.5 s
        whole run          6.0 min     10.2 min
        on the GPU         100%        100%

    14b gets two questions 8b does not (the accountants, the unpaid total) and loses
    four (the Arabic lease's notice, the French contract asked in Arabic, the
    handbook's scope, the French tenant count): two fewer right, 1.6 times slower. It
    did fit on the 12 GB card -- the estimate of a spill was wrong -- so it is not
    slow for that reason; it is slower and no better on this library. Keep qwen3:8b.
    It is what section 2 predicted: what is still wrong is retrieval and prompts, and
    a bigger model does not fix a passage it was not given.
`Task 32: What can be done with a document in Documents`

    The detail panel could show a document and check its text, and nothing else. A
    row of actions now sits under its path and facts: Open, Show in folder, Ask about
    it, and More -- Summarize again, Change category..., Remove from library.

    Open and Show in folder hand the document's own path to AppServices.open_file and
    show_in_folder: Windows' program for it, and Explorer with the file selected
    (/select). A file that is not where the library says any more -- moved or renamed
    since the import -- is said so in a toast, not failed silently.

    Ask about it opens Ask on a new chat whose scope is that one document: the scope
    chip gains "Only <title>" beside Selected documents and the categories, and stays
    until another is chosen (SearchFilters(document_ids=[id])).

    Summarize again runs the import's own summarize stage on the one document, kept
    on the Container for it (Container.summarize). The summarizer also classifies, so
    a category the document already has is put back after: one chosen by hand is not
    the classifier's to undo. Without a summary model it is off, and says what it
    needs. Change category... offers the library's categories, editable for a new
    one, and saves the document with it.

    Remove from library takes out the document's pages, chunks, summary, jobs,
    mentions and states by cascade, the keyword index through the chunks' triggers,
    and the meaning index first, while its chunks still say which vectors are theirs
    (remove_from: SemanticSearch.remove_document, then DocumentRepository.delete,
    new). Two things did not cascade: Organize's undo log, file_moves, which held the
    document without ON DELETE and would have refused the delete, so its moves go
    first; and an entity only this document named, which would have stayed in
    Entities with no mention -- it goes too, unless others were merged into it. The
    file on disk is never touched, and importing it again brings it back. It leaves
    the list at once with an Undo toast, and is removed when the Undo has run out --
    or when the window closes -- so undoing never has to rebuild a deleted document.
    Removing refreshes the rest of the app.

    Also, on the way: services.py still had the comment from before settings were
    put to use in place; it says what apply_preferences does now.

`Task 33: Select all, and a right-click menu, in Documents`

    Select all sits beside the document count, and Ctrl+A in the list does the same:
    it ticks every document the filters show for export -- the ones a filter hides
    are left as they were -- and turns into Deselect all once they all are ticked.
    One change to the selection however many rows (DocumentSelection.set_many), so a
    thousand documents is one repaint.

    Right-clicking a row opens a menu for that row, not the one open: Open, Show in
    folder, Ask about it; Summarize again, Change category..., Remove from library;
    Select for export or Deselect, and Select all. When the row is ticked with
    others, two more act on all of them at once: Change category of N selected...
    and Remove N selected from library -- one toast, one Undo for all, and the
    removed ones leave the export selection too. Every action takes the row it is
    for (DocumentsScreen.row_menu); without one, it is the document open.

    Also, from Task 32: at the window's narrowest the action row cut "Show in
    folder" and "Ask about it" short (test_gui_layout caught it), so Show in folder
    moved into More -- three buttons, Open, Ask about it, More. And the row hides
    while reviewing words: the review bar needs the height, and is the task then.

    To try it: Documents -> Select all (or click the list, Ctrl+A); filter by a
    category and Select all again -- only that category is ticked. Right-click any
    row -> Open; tick two rows, right-click one -> Remove 2 selected from library ->
    Undo in the toast brings both back.

`Task 34: French documents summarized in English, as Settings asks`

    Settings had French -> English, and contrat_fr's summary came out in French
    anyway. Run step by step on qwen3:8b, two things did it. The first step's prompt
    said "Answer in the language of the excerpt", and the rule "French: write in
    English" came after the excerpt as a table for the model to apply -- it followed
    the first line and all but copied the French. And only that first step had the
    rules: the steps that combine, and the final one that writes the summary, key
    points and keywords, were told "the language of the sections", so once the first
    step stayed French, everything did.

    Now the language is settled in code, once per document, not by the model
    (summarizer.written_in): Arabic from the script as before, and French from
    English by counting the small words every page has -- le, la, des, est, pour /
    the, and, of, is, for -- which the import's script detector cannot tell apart.
    The rule for that language becomes one plain sentence, "Write in English. The
    text is in French: translate what it says into English, keeping names, numbers
    and dates exactly as written." (language_instruction), and every step gets it:
    each excerpt, each combining round, and the final JSON, keywords too. The prompts
    lost their own "answer in the language of ..." line, so nothing contradicts it.
    A language kept as it is is named too ("Write in French, the language of the
    text."). Too little text to tell -- a list of names -- takes the "other" rule.

    On the library: all 12 documents detected right (English, Arabic, contrat_fr
    French; staff_list too short to tell, so "other": English). contrat_fr on
    qwen3:8b, twice: summary, key points and keywords all English, names and
    amounts unchanged ("Lumière Conseil", "1200 EUR", "N° 45").

    Summaries already written stay as they were: to redo one, Documents -> open it
    -> More -> Summarize again (Task 32).

`Task 35: Summarize again writes French documents in English too`

    Summarize again (Documents -> More, or right-click a row) runs the import's own
    summarize stage on the one document (Container.summarize -> SummarizeService ->
    Summarizer), so Task 34's fix is already in it: no second path to change. Checked
    end to end on a copy of the library, not the library itself: contrat_fr's summary
    put back to the old French one, then _summarize_again on qwen3:8b -- summary,
    key points and keywords came back English, the category it had kept.

    The panel shows the new summary when it finishes: it reads the document again
    from the database, not the summary it had before. A test now holds that
    (test_summarize_again_shows_the_new_summary_in_place_of_the_old).

    One thing to know: an app opened before Task 34 still runs the old summarizer --
    Python loads the code when the app starts. Close it and open it again, then
    Summarize again.

`Task 36: Summarize again is a running task, in Activity, with Cancel`

    Summarize again ran out of sight: a toast at the start and one at the end, and
    the status bar said "No tasks running" for the minutes a long document takes.
    Now it is a task like an import. The status bar turns to "1 task running" with
    the spinner, and Activity lists "Summarizing <title> again" with Cancel. When
    it ends, Activity's toast says so -- "Done: Summarizing contrat_fr again.", or
    why it did not finish -- in place of the two toasts it had. Summarize again is
    off for that document while it runs, so it cannot be started twice.

    Cancel stops it for real, not just its toast. The summarizer takes a `check`
    and calls it before every model call (Summarizer.summarize, SummarizeService,
    the stage); Summarize again passes the worker's check, so Cancel stops it at
    the next call -- the one running finishes first -- and nothing is saved: the
    summary and category are written only at the end. The import does not use it;
    it still stops between files. Container.summarize is typed SummarizeOne for
    the new keyword; AppServices.summarize_again takes (document id, check).

    Also in Activity: a task that fails now says so even when it fails fast
    (Ollama not running fails in a moment); before, only tasks over 2 s did.

    Tests: it is listed in Activity and the status bar while it runs, and gone
    after; Cancel in Activity stops it with nothing saved; the summarizer makes no
    model call after check raises.

    To try it: Documents -> open a document -> More -> Summarize again; the status
    bar shows "1 task running" -- click it for Activity, and Cancel if you like.

`Task 37: Modified in Documents moves when a document is changed`

    Documents' Modified column was the file's own date on disk, so changing a
    document here -- a new category, a new summary -- left it showing a date from
    weeks ago. Now a change made to a document in the app makes Modified today.

    It is a second date, not the file's. documents.modified_at stays the file's
    date: Organize files documents into year folders by it, and Search's date
    filter searches it, so a category change must not move either. The new column
    is documents.changed_at (migration 0021), set only by DocumentRepository.touch
    -- upsert never writes it, so the import's own writes, and a stale document
    object written back, leave it alone. Documents shows the later of the two
    (Document.last_modified): the list, its sort and its date filter, and the
    "modified" line under the title.

    What counts as a change: Change category (one or several), Summarize again,
    Save on text corrections (when there was something to save), finishing a
    review, and Organize moving a file or Undo moving it back (a copy is not a
    change to the document). What does not: importing it, opening it, Show in
    folder, asking about it. Removing it takes it out of the list anyway.

    The list shows the new date at once: Change category reads the library again,
    and the others re-stamp the row in place (DocumentsScreen._changed_now), which
    keeps the selection and the document open -- re-listing would lose both.

    Checked on a copy of the library: the migration runs, and the 12 documents
    still show their file dates until changed. Tests: importing is not a change;
    touch sets it and leaves the file date; upsert does not clear it; Save with
    nothing to save is not a change, Save and finishing a review are; Organize's
    move is a change and its copy is not; Change category and Summarize again show
    today in the list and in the facts line.

`Task 38: Double-click Documents in the rail to start it over`

    Double-clicking Documents in the rail (the menu on the left) opens it started
    over: every filter cleared -- type, status, category, date -- the list back at
    the top, and the library read again, so documents imported since show up.
    A single click still just goes there, filters as they were. The document open
    stays open: it may have text corrections not saved yet, and starting over must
    not lose them.

    RailItem emits double_clicked, the rail passes it on as restart(ScreenId), and
    the window opens the screen and calls Screen.restart() -- which does nothing on
    screens with nothing to start over from, and on Documents is _clear_filters,
    scroll to top, refresh. Another screen can take it up by overriding restart.

    Tests: from another screen, a double-click opens Documents with no filter, the
    new document listed, at the top; a single click keeps the filters.

`Task 39: "List all employees" lists employees, and Arabic names in English answers`

    1. "List all employees" listed everyone the library has a record of -- Ali
    Haddad (a tenant) and Omar Nassar (in a lease) beside the six on the staff
    list. The router's words for "people" included "employees", "staff" and
    "tenants", so the question read as "list all people" and the whole register
    answered it. Those are roles: they narrow who is asked for, as "accountants"
    already did. They are out of the list, so the question goes to retrieval,
    which reads the staff list: the six employees, no one else (checked on
    qwen3:8b). "List all the people" still lists all nine from the records.

    On the way: the Arabic "اذكر كل الأشخاص في الوثائق" was declined as narrowing
    -- اذكر ("list") was not among the asking words -- and retrieval's answer
    named companies and places as people. اذكر, اعرض, أعطني, قائمة and a few more
    are asking words now; the same question gets the register's nine.

    2. An English or French answer writes a name in Arabic script in Latin letters
    first, with the Arabic after it: "Sara Khalil (سارة خليل) — lease_ar,
    lease_copy". The documents only ever wrote سارة خليل, so the spelling is the
    model's: asked once, for every such name an answer needs at a time
    (llm/prompts/transliterate_names.md), and kept on the record
    (entities.latin_name, migration 0022) -- the next answer asks nothing. The
    library's own Latin names go with the request, so a name it already has is
    spelled its way: شركة أكمي القابضة is "ACME Holding Ltd", not "Akmei Holding
    Company" as it was without them. A reply that is not Latin letters, or no
    reply, leaves the name as it was; renaming a record forgets its spelling.
    Not an alias: aliases are how the documents write a name, and new mentions are
    matched against them.

    Where: the router's own answers (the register list, "which documents mention
    ...") spell them as they are built. The model's answers were told to in
    chat_answer.md, and a record carries its spelling (latin="..."), but qwen3:8b
    still wrote "signed by سارة خليل and شركة أكمي القابضة" -- so every English and
    French answer goes through ChatRouter.spell_names after it is written: each
    name the library holds in Arabic script, not already in parentheses, becomes
    "Latin (Arabic)". Now: "The Arabic lease was signed by Sara Khalil (سارة خليل)
    and ACME Holding Ltd (شركة أكمي القابضة) [2]." An Arabic answer keeps the
    names as they are.

    It also fixes the line that showed scrambled: "- سارة خليل — lease_ar,
    lease_copy" in an English list began with Arabic, so the line read right to
    left; it begins with Latin letters now.

    Worth knowing: ACME Holding Ltd and شركة أكمي القابضة are still two records
    (the list shows both). Merge them on the Entities screen to make them one.

    Tests: a role (employees, staff, tenants) goes to retrieval; the Arabic
    question gets the register, in Arabic, with no model call; in English the
    Arabic name is spelled first, kept, and not asked for again; a model answer
    gets the spelling and one already spelled is left alone; a failed or
    non-Latin spelling leaves the name; the known Latin names reach the prompt.

`Task 40: A menu item that cannot be used now looks it`

    The right-click menu on text (Copy, Copy Link Location, Select All) showed
    every item in full colour, so Copy with nothing selected, or Copy Link
    Location with no link under the pointer, looked as usable as Select All.
    QMenu::item had no :disabled rule in the stylesheet, so a disabled item kept
    the menu's text colour. Now it takes text_subtle -- the colour a disabled
    button or label already has -- shortcut included, and it does not light up
    under the pointer as if it could be clicked. It holds for every menu in the
    app, in light and dark: these text menus, More in Documents, the right-click
    menu on a document (Summarize again without the summary model, Remove when
    removing is off).

    Checked on a rendered menu with two items off and one on; the theme tests pass.

`Task 41: "Which documents have money in them" -- every one, with its line`

    Two questions about money got two wrong answers that looked different. "List
    the names of the documents that have money inside" named all 10 passages it was
    sent, in the order sent -- staff_list too, which has none -- and missed lease_ar,
    which was never sent. "List the line of every document that includes money"
    was sent 11 passages and quoted 6: it passed over the handbook's "above 25 USD",
    the minutes' "budget of 12000 USD" and the Arabic lease's "3200 دولار". The
    library has 10 documents with money in them. Four causes, four fixes:

    1. Which documents hold an amount is a fact about the text, so the text
    answers it (ChatRouter.amounts). A question about money (money, amounts,
    prices, payments, argent, montant, مبالغ, مال ...) that asks which documents
    hold it is answered by reading every document in the chat's scope for a
    number with a currency before or after it (USD, EUR, $, €, دولار, يورو,
    ليرة ...), and listing each one with the lines that say it and a citation to
    its page -- no model, no passages. Now: "10 documents mention an amount of
    money", the right 10, lease_ar and lease_copy both, staff_list and policy_ar
    not. In English, French and Arabic. A question about some of the amounts --
    a total, "over 500", "unpaid", or about one document ("how much is the rent
    in the lease?") -- is still the model's to work out from the passages.

    2. A document whose text another one shares was dropped without a word: the
    second copy of a passage is not sent again, which is right, but nothing said
    the other document holds it. The passage now carries also_in="lease_ar"
    (ContextChunk.also_in), from copies anywhere in the ranking -- also past the
    passages that fit -- and chat_answer.md says those documents say it too.

    3. "Every document that ...", "which documents ...", "documents that ...",
    "tous les documents", "quels documents", "كل الوثائق", "ما هي الوثائق" now
    turn reasoning on (gathers_across_passages), as counting questions already
    did: picking every match out of a dozen passages in one pass is what the
    model got wrong.

    4. "You missed 4 documents" was rewritten as a question about the four the
    answer had found. The rewrite prompt says now that a message saying the last
    answer missed something asks the earlier question again, for every one, and
    has an example: "Which documents mention rent? List every one of them, not
    only lease_en and lease_en_2." -- which is what qwen3:8b now returns.

    On the way: Arabic in these patterns has to be written as fold_name leaves
    it -- ئ as ي, ة as ه, أ as ا -- or it never matches; "الوثائق" did not.

    Checked on a copy of the library with qwen3:8b: both questions from the
    screenshots, the same in Arabic and French, and "which documents mention
    Beirut?". Tests: the list, its lines and citations, in three languages; the
    questions about some amounts left to the model; the chat scope; reasoning on
    for "every document" questions; a shared passage names the other document;
    the rewrite rule.

    Not fixed, noticed: "what is the total of the unpaid invoices?" answered
    1345 USD; the unpaid ones are 1250 + 95 + 880 = 2225 USD. It is the
    unpaid-total failure already in the evaluation baseline.

`Task 42: The money list -- names when names are asked for, and Arabic lines in order`

    Three things wrong with Task 41's list, from the screenshots:

    1. "List the names of the documents that have money inside" got every line
    quoted, not the names. A question asking for names -- names, titles, noms,
    titres, أسماء, اسم, عناوين -- now gets "- contrat_fr [1]" and nothing more;
    "list the line of every document ..." still gets the lines.

    2. "Names only", asked after the list, got the same list again: the follow-up
    is rewritten to stand alone ("Which documents include money? ..."), and the
    list was built from the rewrite alone, which no longer said "names". The
    user's own words go with it now (ChatRouter.amounts(..., asked=question)), so
    "names only" is heard.

    3. An Arabic line quoted in an English answer showed scrambled: the full stop
    and the closing quote of "الأجرة 3200 دولار في الشهر." landed on the wrong
    side, because the line around it is left to right. A quoted line in the
    other script than the answer's is now put between U+2068 and U+2069 (first
    strong isolate, pop directional isolate), as the app already does for Arabic
    file names: it keeps its own direction inside the line. The same for a French
    or English line in an Arabic answer. A line in the answer's own script is left
    as it is, without invisible characters. Checked rendered with Windows fonts,
    before and after.

    On the way: مال ("money") matched inside اعمال ("business"), so "ما هي وثائق
    الأعمال؟" would have been taken for a question about money. The Arabic money
    words match as whole words now.

    Tests: names asked for are names only; "names only" as a follow-up is heard;
    a line in the other script is isolated, in both directions, and one in the
    answer's own script is not; business is not money.

`Task 43: The evaluation gate after Task 39 -- a citation the app could not read`

    The 81-question gate, run on Task 39, failed three questions that passed in the
    baseline: rent-ar 0/3 and lease-91-start-ar 0/3 ("citations the app cannot
    read"), office-manager 1/3. Looked at one by one:

    - office-manager passed 2 of 3 in the baseline too: it is a question that
      flips, not one Task 39 broke. Left as it is.
    - rent-ar and its follow-up: the Arabic answer put the passage's wording in
      square brackets -- 'هي 3200 دولار ["الأجرة 3200 دولار في الشهر" [1]]' -- which
      is no citation the app reads, so the answer reached the screen without its
      source. Task 39's sentence in chat_answer.md, with its example of a name and
      the Arabic in parentheses, went back to the line it replaced ("Keep names
      and the [n] citations as they are"): names in English and French answers
      are spelled by ChatRouter.spell_names after the answer is written, so the
      prompt does not need it. The model still wrote the brackets without it, so
      resolve_citations now reads that shape too, as it already read ["title" 1]:
      ["quote" [1]] and ["quote"] become ("quote") [1] and ("quote"). Each was
      asked once in the baseline, so "passed" there was one run.

    Also from that run: latency p50 17.8 s against the baseline's 2.0 s. It shared
    the GPU with the questions being checked live at the same time, so it is not
    a measurement; the gate runs again alone.

`Task 44: While an answer is on its way -- what it is doing, not a spinner`

    Waiting for an answer showed an empty card and Stop, for 2 seconds or 30 --
    a question that gathers across passages runs with reasoning on, and the first
    word comes after the reasoning. The card now says what is happening until the
    first word:

        Understanding your question · 0 s
        Searching your documents · 1 s .
        Reading 10 documents: lease_en, invoices_q3, contrat_fr and 7 more · 2 s ..
        Thinking it through, passage by passage · 9 s ...      (or: Writing the answer)
        While you wait: Right-click a document for Open, Ask about it, Change ...

    The seconds count and the dots move, so it is plainly alive. After 8 seconds a
    tip appears and changes every 8: things the app does that are worth knowing --
    double-click Documents to start it over, right-click a document, Ask about it,
    Ctrl+A, merging records in Entities, the thumbs, Ctrl+F, Summarize again, and
    why "which ones" questions take longer. All of it goes the moment the first
    word arrives; an answer that comes all at once (the router's own lists) never
    shows it for long. A chat left and reopened mid-wait picks the line up where
    it was, with the right count of seconds.

    The steps are real, not a timer: ChatService.ask takes on_step and calls it as
    it goes -- "understanding" (routing, the rewrite of a follow-up), "searching",
    "reading" with the documents the passages come from, then "thinking" or
    "writing" (ChatStep). Passed down the call, not kept on the service, because
    two chats can be answering at once. The chat screen turns them into words
    (step_text) and the card shows them (_Turn.wait / show_step).

    Checked in a screenshot of the running app. Tests: the service's steps for a
    plain question and for one that gathers; the line, its steps and a tip on the
    card; the wait gives way to the first word; the words for each step.

`Task 45: A scoped chat answers from its scope -- every answer, not only searches`

    A chat scoped to some documents ("Only <title>" from Ask about it, Selected
    documents, or categories) asked "list all documents" got an overview of the
    whole library. The scope reached two places only -- the passages a search
    sends, and the money list -- and every answer the router builds from the
    library's own rows read all of it: the router was handed the route and the
    language, never the scope.

    Now ChatService passes the chat's SearchFilters to every router call, and the
    router narrows each answer to the documents the scope takes in
    (ChatRouter._scope: the document ids, by ids, category, language, type,
    status, dates or an entity):

    - "list all documents", "which categories": the rows are the scope's, and
      <library> says scope="2 of 12 documents"; chat_library.md tells the model to
      say it is the documents in this chat's scope, never the whole library.
    - "how many documents / contracts": counted over the scope.
    - "list all people / organisations": who the scoped documents name, with only
      those documents beside each.
    - "which documents mention X": the scoped documents and pages; a name the
      scope never mentions gets "X is not mentioned in the documents this chat is
      scoped to.", not the library's list.
    - "summarize <title>" for a document outside the scope: "contrat_fr is not in
      this chat's scope. Change the scope to ask about it."
    - The records of who a question and its passages are about
      (ChatRouter._picture): their documents and what changed, according to the
      scoped documents only; a record with nothing in the scope is left out.
    - The answers that count or list open with "This chat is scoped to 2 of your
      12 documents." In English, French and Arabic.

    Checked on a copy of the library with qwen3:8b, scoped to lease_en and
    invoice_en: the six questions above each answered about those two, and
    "which documents mention Ali Haddad?" named lease_en only -- minutes_en,
    outside the scope, mentions him too. Tests: each answer with a scope by ids
    and by category, a name and a document outside it, the records, the scope
    reaching all four router calls, and no scope as before.

    Also, from the full suite: the migration and file-move tests inserted document
    rows by position, so Task 37's new changed_at column broke 17 of them ("table
    documents has 13 columns but 12 values were supplied"). The app names its
    columns and was not affected; the tests name them now too.

    Noticed, not changed: the list header says "1 people are named" when there is
    one; it predates this.

`Task 46: A document's People tab is its Entities tab`

    The third tab on a document in Documents was called People, and listed
    Beirut -- a place -- as one of them: it holds everything the document names,
    people, organisations and places, as the Entities screen it opens does. It is
    called Entities now. Its table's screen-reader label says "People,
    organizations and places in this document", and its empty state "No entities
    found in this document." The tests that switch to the tab, and the
    accessibility walk-through, use the new name.

`Task 47: Hello is not a question, and "make it prettier" is not a new one`

    Why: a chat that searches the documents for "hello" and answers from eleven
    passages, then re-runs that search when asked to tidy its answer, feels broken
    even when every answer is accurate. Ali's GUI session showed three of these:
    greetings searched as document questions; "same response make it prettier
    for the reader" re-asked as the rent question, with a fresh search and a
    different answer; and "your answer is not related to my question" re-asked
    the same way, giving the same kind of answer it was complaining about.

    What a message is, is now read before anything is searched, using the two
    calls that already run, so no turn costs an extra call:
    - The first message, with no history, goes to the router. chat_route.md gained
      a seventh intent, conversation: a greeting, thanks, small talk, or a
      question about the assistant, with examples in English, Arabic and French.
      "Hello, what is the rent?" stays a document question. A conversation is
      answered by the new chat_conversation.md: briefly, in the user's language,
      saying nothing about the documents. There is no search and there are no
      sources.
    - A follow-up already went through the rewrite. chat_rewrite.md now returns a
      kind with the question: question (as before), conversation ("thanks!"),
      about_last_answer, or complaint.
      - about_last_answer ("prettier", "shorter", "a table", "in Arabic") goes
        to the new chat_rework.md: the last answer, changed as asked, with every
        fact kept and nothing searched. The citation markers are left out,
        because the sources are under the answer it reworks.
      - complaint asks the earlier question again, in full. It now goes to the
        model with reasoning on and a note that the last answer missed it:
        answer exactly this, or say the passages do not say.
      - An unreadable or unknown kind is a question, so a bad reply never makes
        an answer worse than before.
    ChatTrace's answer_path gained "conversation" and "rework", and its call
    names gained the same two, so the trace says which way a turn went.

    Checked:
    - The 240 chat tests (service, router, CLI, GUI, eval) pass. The service
      tests' stand-in router now returns a real Route, not a string.
    - 6 new tests: a greeting with no search, no sources and the trace marked;
      thanks after an answer, with neither search nor route; "make it prettier"
      reworking the last answer with no search; a complaint asking the earlier
      question again with reasoning on and the note; an unknown or missing kind
      being a question.
    - Ali's session replayed on qwen3:8b against the real library:
      - "hello" and "how are you": conversation, 0 passages, 0 sources.
      - The rent question: 4500 USD per month, 1 source.
      - "same response make it prettier": rework, no search, the same rent
        reworded. It wrote "4,500" for "4500"; the value is the same, though
        the prompt asks for numbers as written.
      - The complaint: the rent question asked again, answered with 1 source.
      - "thanks!": conversation.
    - Ruff and mypy are clean. A full suite run that day passed (1733 passed,
      1 skipped). It started before this change, which the 240 chat tests
      above cover.

`Task 48: An answer written as a table is shown as a table`

    Why: asked to make an answer prettier, the model wrote a proper Markdown
    table, and the Ask screen showed it as plain text: rows of pipes, dashes and
    **stars** that were harder to read than the plain answer. Ali's screenshot
    showed a document overview like that. Models write lists, bold and tables
    unprompted, so every answer needs them laid out, not only reworked ones.

    Answers are now drawn from their Markdown:
    - theme/rich.py gained markdown_html. Qt's own QTextDocument reads the
      Markdown, in GitHub's dialect, tables included. Only the tables' look is
      set here, from the tokens: a 1 px rule in border_strong, collapsed
      borders, 6 px padding in the cells, full width, and the header row bold on
      the header colour.
    - Label gained set_markdown. The direction, alignment and room for Arabic
      strokes are worked out from the Markdown itself, as setText does, not from
      the HTML, whose first letters are always Latin tags. So an Arabic table
      reads right to left with its first column on the right. text() gives back
      the Markdown that was shown, not the HTML. Plain text set afterwards is
      plain again. On a theme change, retheme draws the table again in the new
      colours, as search marks already were.
    - In the Ask screen, an answer card renders its text as Markdown, while
      streaming and when finished. What the person typed is still shown exactly
      as typed, pipes and stars included.
    Citation markers such as [1] stay as they are.

    Checked:
    - 6 GUI tests:
      - a table answer is drawn as a table, keeps its citation and gives back
        its Markdown;
      - a streamed answer reaches the same layout;
      - the person's own message stays as typed;
      - an Arabic table stays right to left;
      - a theme change recolours the table;
      - plain text after Markdown is plain again.
    - The chat, widget, search, documents, right-to-left, theme, tokens and
      accessibility GUI tests pass (40 + 157 + 105 across runs).
    - Rendered offscreen with the real fonts, in light and dark: a three-column
      document table with wrapped descriptions, bold names and bullet points,
      and an Arabic table right to left.
    - Ruff and mypy are clean.

`Task 49: A long answer no longer stops mid-sentence`

    Why: both chats (Ask, and a document's conversation in the template
    filler) stopped in the middle of a long answer -- an internship report
    ended at "The project was part". Each answer has a token cap (Ask 2048,
    the template conversation 1024), and when the model reached it the
    stream simply ended, with no sign that anything was missing.

    What changed:
    - Ollama: a streamed free-text answer that stops because of the cap
      (done_reason "length") is carried on: the words so far are sent back
      as the start of the assistant's message and Ollama continues from
      there, mid-sentence, up to 3 more times. The pieces stream into the
      same answer, so on screen it simply keeps going.
    - qwen3 sometimes writes "</think>" and starts the answer over once it
      has really finished; a continuation now ends at that marker and what
      follows it is never shown.
    - llama.cpp: the same, by asking it to continue exactly where it
      stopped.
    - Structured (JSON) calls are not carried on: their caps are sized for
      them.
    - The template conversation's cap is 2048 (was 1024).

    Checked:
    - tests/unit/test_llm_adapters.py, 4 new tests: an Ollama answer cut at
      "The project was part" is carried on to the end and shown in full; one
      that keeps hitting the cap stops after 3 more rounds; a continuation
      ends at "</think>" even split over two pieces; llama.cpp carries on.
    - Real model (qwen3:8b on Ollama, cap set to 80 tokens on purpose): a
      ~250-word paragraph came out whole, 260 words over 5 rounds, each round
      going on mid-sentence ("...is often the" / " most valuable asset"),
      ending "...connected and vulnerable world."
    - Chat, document conversation, Ask screen and settings tests: 141
      passed. Ruff and mypy are clean.

    To try it: ask for something long (a full report) in Ask or in a
    document's conversation; it no longer stops partway.

`Task 50: Shift+Enter starts a new line in every chat`

    Why: both chats (Ask, and a document's conversation) typed into a
    one-line field, so Shift+Enter sent the message just like Enter, and a
    message of several lines (a list of corrections, a pasted paragraph)
    could not be written.

    What changed:
    - New widgets.MessageBox: Enter sends, Shift+Enter starts a new line. It
      grows with what is typed, up to five lines, then scrolls. It answers
      to text(), setText() and returnPressed like the old field, so the
      screens' code is unchanged.
    - The Ask screen's question box and the workspace's message box use it;
      the Ask tooltip says Shift+Enter starts a new line.

    Checked:
    - tests/unit/test_message_box.py, 3 tests: Shift+Enter adds a line and
      sends nothing, the box grows, Enter sends both lines; it stops growing
      at five lines; both chats use it.
    - Ask screen and workspace tests: 54 passed with these.
    - Ruff and mypy are clean.

    To try it: in Ask, type a line, Shift+Enter, another line, Enter.

`Task 51: Each turn on its side by the language of the request; add documents from the chat`

    Why: Localization of the app.txt asked for the chats to read naturally
    in Arabic and English: in English the user's message on the right and the
    answer on the left, in Arabic the other way round, the side decided by
    the primary language of the request; documents added from the chat; and
    Documents refreshing by themselves during an import.

    What changed:
    - Ask screen: each turn is a bubble four fifths wide on its side, by the
      primary language of the question it is or answers (the majority of its
      letters: an English question with an Arabic phrase stays English).
      Arabic turns are laid out right to left. Reopened chats lay out the
      same way.
    - Document conversation: the same sides, with "You" / "Assistant" in
      Arabic for an Arabic request, each paragraph right to left.
    - The model already answers in the request's language in both chats
      (checked: majority-based detection).
    - Ask: an "Add documents" button beside the question box picks files and
      imports them as the Import screen does, with progress in Activity.
    - Auto refresh: while an import runs, the Documents list (and Search,
      Organize and Entities) is read again a moment after each file is read,
      once per burst, and at the end; at once when on show, else when next
      opened.
    - Status bar: lays itself out again when health or counts arrive (the
      layout test caught "Summary model ready" still at the width of
      "Checking the model...").

    Checked:
    - tests/unit/test_localization.py, 6 tests: the sides rule and mixed
      text; an English question right and its answer left; an Arabic question
      left and its answer right, right to left; Add documents starts an
      import of the picked files; a burst of three files read refreshes
      Documents once; the document conversation's sides and direction.
    - Chat, workspace, shell, import, documents, RTL, a11y and demo GUI
      tests: 123 passed. The layout test still fails now and then on the
      Export screen ("Export 16 documents as CSV" squeezed); not caused by
      these changes, still to fix.

    Not done yet: the whole app's interface in Arabic (see the question in
    the summary).

`Task 52: The whole interface in Arabic`

    Why: Localization of the app.txt asks for the app in Arabic and English,
    and Ali chose the whole interface, not only the chats.

    What changed:
    - Settings: "Interface language" (English / العربية), saved as
      gui.language; used from the next start (the window says so).
    - New interfaces/gui/i18n.py. In Arabic, install("ar") at start-up:
      - mirrors the whole window right to left;
      - puts interface text through t() as it is set: labels, buttons,
        tooltips, placeholders, window titles, list and combo items, table
        headings, pills, the rail's names; text given to a constructor is
        caught the first time the widget is shown.
      - t() looks the English up in resources/i18n/ar.json (657 entries). A
        sentence with values in it ("Started {0}, filled from this
        document.") is matched as a pattern and its values kept; the user's
        own text (titles, names, answers) is never in the catalog, so it is
        shown as it is.
    - The rail paints its items itself, so it is mirrored by hand: icon on
      the right, name running left.
    - scripts/extract_ui_strings.py lists interface text the catalog lacks,
      for adding the Arabic when screens change.
    - The catalog was translated from a shared glossary so terms stay the
      same everywhere (المستندات, القوالب, اعتماد, مسودة ...).

    Checked:
    - tests/unit/test_i18n.py, 5 tests: every catalog entry keeps its
      placeholders; English is unchanged; known text translated with values
      kept; the user's own text untouched; and, in a process of its own, the
      whole demo window in Arabic: right to left, and on every screen at
      least half the text Arabic (the rest is the user's content and codes).
    - Screenshots of Overview and Templates in Arabic looked right after the
      rail fix.
    - English GUI tests (widgets, shell, settings, templates, overview,
      accessibility): pass.

    Not translated yet: the health checks' detail sentences (written by the
    services, e.g. "qwen2.5vl:7b is not installed in Ollama ..."), the
    Organize plan's sentence with a folder in it, the summary-language line,
    and month names in dates.

`Task 53: Files attached in a chat are for that chat only`

    Why: Ali's screenshot of the Ask screen: the button beside the question
    box imported the files into the library for the whole app. A file added
    in a chat should be for that chat, the way attaching a file works in
    ChatGPT or Claude.

    What changed:
    - The button is now a paperclip, "Attach files to this chat": the files
      are read the way a document's source is (same readers, OCR included)
      and their text is kept with that chat only -- no document, no chunks,
      no index, so no other chat and no search sees them. Migration 0032
      (chat_attachments, deleted with its chat).
    - Asking in that chat: the parts of its files that fit the question go
      first, as numbered passages the answer cites (80% of the passage
      budget; all of a small file, the best-matching parts of a long one),
      then library passages only when they clearly match (similarity >=
      0.45). The library shortcuts (counts, listings) are skipped in such a
      chat. Trace answer_path "attached".
    - Over the question box, one chip per file: "Reading ..." while it is
      read (shown under Tasks running; Ask waits for it), "(not read)" with
      why when it could not be. Clicking a chip: Open the file, Add to my
      library too (asks first, then imports as before), Remove from this
      chat (asks first). The × removes it too.
    - A source link to an attached file reads "[1] notes.txt (attached),
      page 1" and opens the file itself.
    - Opening a saved chat shows its files; a new chat has none; Undo of a
      deleted chat puts its files back. Arabic for all of it (catalog 968).

    Checked:
    - Real model (qwen3:8b, the user's library): an invoice attached, "how
      much do I owe and by when?" -> "You owe 840 USD by 30 April 2026 [1]",
      citing the invoice; asked in Arabic -> "المبلغ المستحق هو 840 دولارًا
      أمريكيًا [1]". 4 s once the model was loaded.
    - tests/unit/test_chat_attachments.py (7): kept per chat and deleted
      with it, unreadable and empty files say why, a small file whole and in
      order, a long file's matching part chosen within the budget, the
      answer cites the file first, a clear library match after it, no files
      (or an unread one) changes nothing.
    - test_gui_chat.py: attached in one chat and answered from it, nothing
      imported, a new chat does not see it, reopening shows it again; Add to
      my library too imports, Remove takes it off. test_localization's old
      "added from the chat" test now checks the file is attached, not
      imported. Chat, i18n, token and widget suites: 273 passed.
    - Screenshot: the chip over the box, the answer citing "[1] trip
      notes.txt (attached), page 1".

`Task 54: An attached file goes with its message, and stays to be talked about`

    Why: Ali's screenshot: README.md attached, "explain" asked, and the answer
    was "The question 'explain' is incomplete". "The attachment is for the
    request, not the whole chat, and I can still chat with the chatbot about
    it in other responses."

    What changed:
    - A file attached waits over the question box; sent, it goes with that
      message: its chip moves into the "You" bubble and the box is clear for
      the next file (migration 0033: chat_attachments.message_seq, NULL while
      waiting). A reopened chat shows each file in the message it came with.
    - The file stays in the chat: later questions still answer from it.
    - The answer is told which files came with this question ("The user
      attached "README.md" to this message. A short request such as
      "explain", "summarize" or "what is this" is about it") and which came
      earlier; this message's files go first in the passages. With a file
      sent, a bare "explain" is never taken for small talk (the follow-up
      reading of "conversation" is overridden).
    - Removing a file from a sent message takes its chip away at once; Undo
      of a deleted chat puts each file back with its message.

    Checked:
    - Real model (qwen3:8b), README.md attached: "explain" -> "Offline
      Analyzer is a fully offline document analysis tool ..." with its
      features; then "how do I install it?" (no new file) -> the install
      steps from the README. That second answer cited no [n], so it carries
      the usual "check it" note.
    - test_chat_attachments.py (11): waits then goes with the message, the
      file sent now comes first and is named, "explain" with a file is never
      small talk, a later question still answers from an earlier file.
    - test_gui_chat.py: after asking, the chip is in the message and the box
      is empty; a second question is still answered from the file; reopened,
      the chip is back in its message. Chat suites: 160 passed.
