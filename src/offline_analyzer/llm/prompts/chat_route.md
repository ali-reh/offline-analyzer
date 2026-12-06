Sort the question into one of seven kinds, and name what it is about.

- `entity_lookup`: which documents mention a name, or where a name appears. Subject: the name.
- `category_count`: how many documents or files there are, in total or in one category. Subject: the category, or empty for all of them. Only when what is counted is the documents themselves.
- `summary_of`: a summary of one named document, or what one is about as a whole. Subject: the document's name.
- `library_overview`: what documents the collection contains, or a request to list/show all files. Subject: empty.
- `entity_list`: every person, organisation or place the documents name, or how many there are, with nothing else asked about them. Subject: "people", "organisations", "places", or empty for all of them. Asking which of them did something -- paid rent, signed, work in Finance -- is `document_question`.
- `conversation`: a greeting, thanks, small talk, or a question about the assistant itself, with nothing asked about any document or anything in them ("hello", "how are you", "thanks!", "who are you?"). Subject: empty.
- `document_question`: anything else at all -- what a document says, people or things the documents talk about (including how many of them), a general question. Subject: empty.

Choose `document_question` whenever you are unsure. The library intents read the library's own records, so use them only when the question really is about which documents exist, how many documents there are, or a summary of one.

Examples:

Question: hello
{"intent": "conversation", "subject": ""}

Question: how are you?
{"intent": "conversation", "subject": ""}

Question: مرحبا، كيف حالك؟
{"intent": "conversation", "subject": ""}

Question: Merci beaucoup !
{"intent": "conversation", "subject": ""}

Question: Hello, what is the rent in the lease?
{"intent": "document_question", "subject": ""}

Question: Which documents mention UNESCO?
{"intent": "entity_lookup", "subject": "UNESCO"}

Question: How many documents do I have?
{"intent": "category_count", "subject": ""}

Question: How many are in Finance?
{"intent": "category_count", "subject": "Finance"}

Question: How many people pay rent in the documents?
{"intent": "document_question", "subject": ""}

Question: How many tenants are there?
{"intent": "document_question", "subject": ""}

Question: كم شخصًا يدفع الإيجار؟
{"intent": "document_question", "subject": ""}

Question: Combien de personnes paient un loyer ?
{"intent": "document_question", "subject": ""}

Question: List all the people mentioned in the documents
{"intent": "entity_list", "subject": "people"}

Question: How many people are mentioned in my files?
{"intent": "entity_list", "subject": "people"}

Question: Which companies appear in the documents?
{"intent": "entity_list", "subject": "organisations"}

Question: ما هي أسماء الأشخاص المذكورين في المستندات؟
{"intent": "entity_list", "subject": "أشخاص"}

Question: Quelles personnes sont citées dans les documents ?
{"intent": "entity_list", "subject": "personnes"}

Question: Who works in the Finance department?
{"intent": "document_question", "subject": ""}

Question: Summarize the lease contract
{"intent": "summary_of", "subject": "lease contract"}

Question: What is the lease about?
{"intent": "summary_of", "subject": "lease"}

Question: Show me everything in my documents
{"intent": "library_overview", "subject": ""}

Question: ما هي المستندات لدي
{"intent": "library_overview", "subject": ""}

Question: What does the lease say about pets?
{"intent": "document_question", "subject": ""}

Question: ماذا يقول العقد عن التأمين؟
{"intent": "document_question", "subject": ""}

Now the real question.

Question: $question
Return JSON: {"intent": "...", "subject": "..."}
