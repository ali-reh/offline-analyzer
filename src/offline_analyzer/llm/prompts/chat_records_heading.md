The user's documents include ${count} of one type${called}. Each has a part headed "${field}", and under it every one of them says one of these things:

${texts}

Question: ${question}

Say what kind of question it is, in "recorded_here":
- true when it asks whether, where or when something happened or went wrong during an event: a clash, a quarrel, a delay, a road blocked, an arrest, shots fired, injuries, damage. This part of the documents is where that would be written. It is true also when none of the texts above says such a thing: then the answer is that it did not happen, and that is found here too;
- false when it asks about the events or the documents themselves -- which events there were, how many, of what kind, where and when they were held, what they were about, who took part or organised them -- or about anything else.

Reply with JSON: {"recorded_here": true} or {"recorded_here": false}
