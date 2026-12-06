# Model choice for the template filler (TF3)

**Decision: `templates.model = "qwen3:14b"`** (Ali, 2026-10-26). Chat and summaries stay on `qwen3:8b`.

Every number below comes from one run on this machine (RTX 3060 12 GB, Ollama 0.40.7, both models Q4_K_M), saved as [`model-choice-2026-10-26.json`](model-choice-2026-10-26.json):

```
python scripts/compare_models.py qwen3:8b qwen3:14b --set templates --n-ctx 16384
```

The set is TF2's ten templates with sources, scored against `tests/fixtures/templates/manifest.yaml` (90 fields), plus six writing cases from `writing.yaml`. Each case ran once at `llm.temperature` 0.2, so a difference of one or two fields is within what a second run could change.

## Results

| | 8B think off | 8B think on | 14B think off | 14B think on |
|---|---|---|---|---|
| valid JSON | 10/10 | 10/10 | 10/10 | 10/10 |
| fields correct | 82/90 | **83/90** | 81/90 | **83/90** |
| **invented** (a value no source holds) | **0** | **0** | **0** | **0** |
| wrong (a value the sources hold, in the wrong place) | 8 | 7 | 8 | 7 |
| missed | 0 | 0 | 1 | 0 |
| sources that disagree, flagged as uncertain (of 2) | 1 | **2** | 0 | 1 |
| prose fields filled from a source instead of left missing (of 6) | 0 | 2 | 1 | 2 |
| writing checks passed (of 6) | 5 | 5 | **6** | 5 |
| seconds per template (median) | **12.0** | 24.2 | 20.5 | 36.6 |
| seconds per written field (median) | **1.6** | 6.5 | 2.3 | 14.7 |
| on the GPU at n_ctx 16384 | 100% | 100% | 100% | 100% |

## What the numbers say

**Neither model invents facts.** There were no invented values in any of the four runs: every value either came from a source or was left missing. That is the property the filler cannot do without, and both models have it.

**Extraction is a tie.** The four runs are within two fields of each other, which one run cannot separate. Most errors in every run are of one kind, a value copied with the words around it: 7 of 8 in 8B thinking off, 5 of 8 in 14B thinking off, 4 of 7 in each thinking-on run. Four of them appear in all four runs, so they belong to the prompt, not the model:

- "Nadia Karam, Managing Director" instead of "Nadia Karam"
- "30 days from invoice" instead of "30", which would read "within 30 days from invoice days" in the contract
- "8 weeks from signing." instead of "8 weeks"
- "we agreed to move 2,000 USD from ads to user research" instead of "move 2,000 USD from ads to user research"

TF9's prompt has to ask for the value alone, as it will read in the template's sentence.

**The one difference that matters most went against 14B.** When two sources disagree, the filler must say so, not pick one. On the proposal's total (12,400 vs 11,900 USD), 14B picked 12,400 in both runs. 8B flagged it as uncertain in both runs. On the CV's graduation year (2025 vs 2026), each model caught it only with thinking on.

**Writing is where 14B is better.** Asked for a formal CV profile, the two models wrote:

- 8B, thinking off: "Maya Rahal is a junior developer at Northwind Labs, 2023-2024, building internal reporting tools… **She** was a software intern…"
- 14B, thinking off: "Driven and detail-oriented Junior Developer with experience in building internal reporting tools using Python and SQL, and testing mobile applications…"

8B writes about the person in the third person, which is not how a CV reads. Both times it also gave them a gender the facts never state, and the pronoun check caught it. 14B writes in CV style and, with thinking off, passed every writing check. With thinking on it said "she" once, in the internship introduction. The other texts are in the JSON for anyone to read.

**Speed:** 14B is about 1.7 times slower with thinking off and 1.5 times slower with it on. Thinking on nearly doubles each model's time per template (2.0× on 8B, 1.8× on 14B).

## Context window

| | largest n_ctx fully on the GPU | above it |
|---|---|---|
| qwen3:8b | 40960 (its maximum) | — |
| qwen3:14b | **16384** | 93% GPU at 20480, falling to 80% at 40960 |

**Does a full CV and template fit?** Yes, with room to spare. A realistic two-page CV (3,566 characters) with the CV template's fields and the extraction prompt comes to **1,337 tokens** on 14B. The reply is capped at 6,144 tokens, thinking included, so one call needs at most about 7.5k of the 16,384 window. On that CV, 14B stayed 100% on the GPU and returned valid JSON in 37.7 s with thinking off and 55.8 s with it on.

The probe ran with nothing else on the card. In the app, the embedder also sits on the GPU, so 14B's fit at 16384 needs checking again once TF9 wires it in.

## The decision, and what it means for the next tasks

The measurements do not show 14B extracting better than 8B, and 14B was slower and worse at flagging the disputed total. They do show 14B writing better. The filler both extracts and writes, and Ali chose 14B. For the tasks that build on it:

- **Keep `llm.n_ctx` at 16384**, the largest window where 14B stays on the GPU.
- **Thinking on for extraction (TF9).** It was the only setting in which either model caught the graduation-year conflict, and it costs about 16 s more per template on 14B. Thinking off for writing one field (TF10, TF25): 14B was 6/6 there with it off, against 5/6 with it on and six times slower.
- **TF9's prompt and checks:**
  - Ask for the bare value (the copied-with-context errors above).
  - Tell prose fields from facts, since thinking on made both models fill an objective or a summary from a source sentence.
  - Check disagreements in code as well as asking the model, since 14B missed the total. When two sources give different values for one field, the field is uncertain, whatever the model says.
- **Re-measure when TF9's prompt exists.** This set uses TF3's prompt. TF9 should rerun the same command with `--think on` and update this page.

## Re-measured with TF9's extractor (2026-11-03)

The same set and command, `--think on`, now run through the app's own extractor (`services/field_extraction.py`). The model reports evidence and code decides. Raw report: [`model-choice-2026-11-03-tf9.json`](model-choice-2026-11-03-tf9.json).

| qwen3:14b, think on | TF3 (2026-10-26) | TF9 (2026-11-03) |
|---|---|---|
| fields correct (of 90) | 83 | **86** |
| invented | 0 | **0** |
| found without a real quote | 2 | **0** |
| prose fields filled from a source | 2 | 0 |
| writing checks passed (of 6) | 5 | **6** |
| seconds per template (median) | 36.6 | 44.2 |

**What changed it:**
- Code now refuses any value no source holds, and replaces any quote the page does not hold.
- Code decides "uncertain" from the evidence instead of trusting the model.
- The prompt asks for the bare value, and says a date belongs to a field only when the source says so. Before that rule, 14B put the kick-off meeting's date into the proposal's date.

**Still wrong (4):**
- **Extra words (2):** "30 days from invoice" and "8 weeks from signing", despite the prompt's examples.
- **A disagreement the model never reported (2):** for the proposal total it reported only 12,400 USD. In this run it also reported only the old CV's graduation year. Code can only mark a field uncertain when the model lists both values. In another run the model listed both years, and code merged them into one disputed row.

**Both backends.** `tests/integration/test_field_extraction_models.py` passes on Ollama (qwen3:14b) and on llama.cpp (the local qwen2.5-7b GGUF, which runs on the CPU here because the installed llama-cpp-python has no GPU support). On both, every found value is in its source with a real quote, and every fact the sources leave out comes back missing.
