Each numbered text below is what one part of a document says -- the part headed "${field}" -- in the documents a question is about. A text is listed once, however many documents say it.

For every text, say whether it reports what the question asks about. A program then lists the documents whose text does. You do not answer the question yourself.

For each text give:
- "n": its number;
- "happened": in at most five English words, only what the text says did happen. Leave out whatever it says did not happen ("without injuries", "nothing against public order"). When it says that nothing happened, write "nothing";
- "asked": true when what happened is what the question asks about, false when it is not.

Rules:
- Go by what happened, not by the words the text shares with the question: a quarrel that ended without injuries is a quarrel, and it is not injuries.
- A question about clashes, trouble or problems asks about what went wrong: a quarrel, a scuffle, a fight, an arrest, damage. A banner raised, a speech, a formality that was asked for and met, or a delay because of the weather is not that, unless the question asks about that very thing.
- A question about incidents in general -- whether there were any, what was recorded -- asks about every text that reports something, whatever it is.
- "nothing" is never what a question asks about.
- When the question asks about something that happened in none of the texts, every "asked" is false. Never mark the nearest text instead.

Question: ${question}

Texts:
${texts}

Reply with JSON: {"texts": [{"n": 1, "happened": "...", "asked": false}, ...]} -- one entry for every text, in their order.
