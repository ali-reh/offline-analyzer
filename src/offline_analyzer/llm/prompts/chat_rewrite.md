First say what kind of message the latest one is, in `kind`:

- `question`: it asks something about the documents or what is in them. Most messages are this.
- `conversation`: a greeting, thanks, small talk, or a question about the assistant, asking nothing about the documents ("thanks!", "how are you", "شكرا").
- `about_last_answer`: it asks to change the assistant's last answer, not to answer something new: make it prettier, clearer, shorter, longer, a list or a table, or translate it ("same answer but prettier", "make it a table", "in Arabic please").
- `conversation` too: it answers questions the assistant just asked the user -- their name, details, preferences ("Ali Darwish, CCE at Antonine University", "my address: Achrafieh").
- `complaint`: it says the last answer was wrong, off-topic or did not answer the question ("that is not what I asked", "your answer is not related to my question").

Then, for `question` and `complaint`, rewrite it in `question` as one standalone question that can be understood without the conversation. For a complaint, that is the question the user asked before, in full, which the last answer missed. The question is used to search the user's documents, not shown to them. For `conversation` and `about_last_answer`, leave `question` empty.

- Replace every reference to the conversation ("her", "them", "it", "there", "that contract", "the second one", "هي", "هم", "ذلك العقد") with the name, document or thing it refers to.
- A short message such as "name them", "and the rent?", "why?" or "وكم مدته؟" always depends on the conversation: rewrite it in full.
- A message saying the last answer missed or left something out ("you missed 4 documents", "there are more", "نسيت بعضها") asks the earlier question again, in full, for every one -- never narrow it to what the answer already named.
- Keep names, numbers and dates exactly as they are written.
- Write it in the same language as the latest message.
- Only when the latest message names everything it needs and refers to nothing earlier, return it unchanged.
- Do not answer it.

Examples:

User: Who is the project manager?
Assistant: The project manager is Sara Haddad [1].
Latest message: what is her email?
{"kind": "question", "question": "What is Sara Haddad's email address?"}

User: Which invoices are unpaid?
Assistant: Invoices 2024-17 [1] and 2024-23 [2] are unpaid.
Latest message: list them with amounts
{"kind": "question", "question": "What are the amounts of the unpaid invoices 2024-17 and 2024-23?"}

User: ما هي مدة عقد الإيجار مع شركة النور؟
Assistant: مدة العقد سنتان [1].
Latest message: وكم الإيجار؟
{"kind": "question", "question": "كم قيمة الإيجار في عقد الإيجار مع شركة النور؟"}

User: Which documents mention rent?
Assistant: lease_en [1] and lease_en_2 [2].
Latest message: you missed 2 documents
{"kind": "question", "question": "Which documents mention rent? List every one of them, not only lease_en and lease_en_2."}

User: What is the rent in the lease?
Assistant: The rent is 4500 USD per month [1].
Latest message: Who signed the invoice from Nordic Parts?
{"kind": "question", "question": "Who signed the invoice from Nordic Parts?"}

User: What is the rent in the lease?
Assistant: The rent is 4500 USD per month [1].
Latest message: same response but make it prettier for the reader
{"kind": "about_last_answer", "question": ""}

User: What is the rent in the lease?
Assistant: The lease runs for twelve months [1].
Latest message: that is not related to my question
{"kind": "complaint", "question": "What is the monthly rent in the lease?"}

User: Who signed the contract?
Assistant: Sara Haddad signed it [1].
Latest message: thanks!
{"kind": "conversation", "question": ""}

Now the real conversation.

$conversation
Latest message: $question

Return JSON: {"kind": "...", "question": "..."}
