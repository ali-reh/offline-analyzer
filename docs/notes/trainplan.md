# Training the chat model: what is possible on this machine

A standing document. `add-ons.md` records what was built; this records what was learned
about training, why the shape of the work is what it is, and what to do next.

Written against: `qwen3:8b` on Ollama, an **RTX 3060 12 GB**, everything offline at
inference time.

---

## 1. The constraint that decides everything

Fine-tuning memory is dominated by **activations**, which grow with sequence length — not
by the weights, which 4-bit quantisation already shrinks. Measured elsewhere on the same
model family: **Qwen3-8B under 4-bit QLoRA fits 2048-token training sequences on a 16 GB
card and runs out of memory at 4096.** A 12 GB card is below that, so ~2048 tokens is the
working ceiling here, with LoRA rank 4–8 and batch 1–2.

Now the app's own numbers, from `config/default.toml` and `settings.py`:

| Part of one document answer | Tokens |
|---|---|
| `chat.context_tokens` — the retrieved passages | 8000 |
| `chat_answer.md` system prompt + the question | ~450 |
| `chat.max_tokens` — room for the answer | 2048 |
| **Total the model sees** | **~10,500** |

**Training at 2048 and serving at 10,500 teaches behaviour in a shape the model never
meets at inference.** The document-answer path is therefore not trainable on this
hardware. That is a hardware fact, not a preference, and no amount of clever data fixes
it.

### What fits

| Target | Sequence | Fits 12 GB? | Why it is worth it |
|---|---|---|---|
| **Router** (`chat_route.md` → intent + subject JSON) | ~200 tok | Comfortably | Runs on **every** question. Wrong routing sends the whole answer the wrong way. Also the speed lever: a fine-tuned 1.7B would replace an 8B call. |
| **Rewrite** (`chat_rewrite.md` → standalone question) | ~600 tok | Comfortably | Only fires on follow-ups, but a bad rewrite silently poisons retrieval. |
| **Retriever / reranker** (embedding model) | short pairs | Yes | The biggest measured correctness bug in this app was retrieval ranking, not generation. See §2. |
| **Answer** (`chat_answer.md`) | ~10,500 tok | **No** | See above. |

---

## 2. Why retrieval and format beat fine-tuning here anyway

This project's own record is the best evidence available, and it says the same thing
three times:

- **Task 17 (QA audit).** The worst bug — three confidently wrong answers, including
  "there is no mention of Sara Khalil in the provided documents" about a document that
  names her — was **RRF fusion dropping the only relevant passage**. The model was never
  shown the answer. No amount of fine-tuning fixes a passage that was not retrieved.
- **Task 18 (listing documents with entities).** Two attempts at fixing behaviour by
  **prompt wording** each fixed one question and broke another. What fixed it was changing
  the record **format** from `- name | Category | summary: …` to
  `<document name="…" category="…"/>`, because markup plainly is not prose and the model
  stopped copying it back.
- **Task 16 (library listing).** Reasoning off → a 381-line loop. `repeat_penalty 1.2` →
  drift instead of looping, "not a fix". Reasoning **on** → correct and stopped. A decode
  setting, not a weight update.

Fine-tuning is good at style and format compliance — exactly the Task 17 class of bug
(padding lists, echoing the record format, narrating the routing). But those have already
been fixed by prompt and format work, for free, with no training rig to maintain.

**Order of leverage on this hardware, cheapest first:** retrieval quality → prompt format
→ decode settings per call → base model → fine-tuning the small structured calls →
(unreachable here) fine-tuning the answer.

---

## 3. If a bigger GPU ever appears

The technique for the answer path is **RAFT** (retrieval-augmented fine-tuning): train on
the oracle passage **plus distractors**, in the exact `<passage n= doc= category=
language= pages=>` format the app really uses, with `[n]` citations in the target answer.
The model learns to ignore irrelevant context and to cite verbatim, which is precisely
what this app asks of it. Needs ~4–8k sequences, so ~24 GB and up.

The `retrieval.jsonl` export in the roadmap below is deliberately shaped to feed this
later — positives and hard negatives are the same data RAFT wants.

---

## 4. How a trained adapter would actually be served

Nothing in the app supports an adapter today, and nothing should until the first one
exists — designing the port before there is anything to load designs it wrong.

When the time comes:

- **Ollama.** Convert the PEFT output with llama.cpp's `convert_lora_to_gguf.py`, then a
  `Modelfile`:
  ```
  FROM qwen3:8b
  ADAPTER ./router-lora.gguf
  ```
  `ollama create oa-router -f Modelfile` bakes it in; runtime cost equals the base model.
  Point the app at it — `chat.model` already exists for exactly this kind of override, and
  `bootstrap._with_model` already applies it.
- **llama.cpp.** `Llama(..., lora_path=...)`; `llm/llama_cpp.py` passes only
  `model_path`, `n_ctx`, `n_gpu_layers`, `verbose` today.
- A **per-call** model override (a small fine-tuned router beside the big answer model)
  would reuse `_with_model` unchanged, but costs a second resident model. Do not add it
  before a measurement says it pays.

Licence: Qwen3 is Apache-2.0, so a fine-tune can be kept and shipped.

---

## 5. Why nothing can be trained yet

Two gaps, and they are the whole of the current work:

**No data.** The app saves chats (`0019_chat.sql`) but records only the question, the
answer, and the cited passages. It does **not** record which route the router chose, the
rewritten question, the passages it retrieved and then ignored, the model name, the
generation parameters, the latency, or whether the person liked the answer. Every one of
those is needed: the route labels *are* the router dataset, and the retrieved-but-uncited
passages *are* the hard negatives.

**No measurement.** The eval set is 15 questions. One question moves a metric by ~9
points, so it cannot distinguish a real improvement from noise, and its thresholds
(`hit@3 ≥ 0.7`, `facts_present ≥ 0.7`) are floors against catastrophe rather than a gate.
It also measures none of the failure modes the QA audit actually found: list padding,
format echo, wrong-language answers, invented categories, arithmetic, filtering,
multi-document comparison.

---

## 6. Roadmap

Phases 0–9 are the approved plan; `add-ons.md` records each as it lands.

| Phase | What | Why it is in this order |
|---|---|---|
| 0 | This document | — |
| 1 | `ChatTrace` through `ask()` | Everything needs to know what happened inside one answer. Built once, used by the eval and the app. |
| 2 | Extract `evaluation/` from `scripts/` | Pure refactor; the exporter needs the same `Question` model. |
| 3 | Checks for the real failure modes; per-question JSON; latency | Aggregates cannot say which question flipped. |
| 4 | Grow to ~60–100 questions, ~12 fixture documents | Derived deterministically from the library, never generated by the model under test. |
| 5 | Baseline + regression gate (`make eval-gate`) | Kept out of pytest: needs a GPU, minutes, and is non-deterministic. |
| 6 | `0020_chat_signal.sql` — ratings, route, retrieved passages, latency | The data. Separate tables, so "forget my training data" is one `DELETE`. |
| 7 | Thumbs up/down in the chat screen | The only negative signal there will be: stopped and failed turns are deliberately not saved. |
| 8 | `scripts/export_dataset.py` → route / rewrite / answer / retrieval JSONL | `answer.jsonl` is exported marked `"trainable": false`, with the reason, so nobody tries. |
| 9 | `--model` + `scripts/compare_models.py` | Comparing base models is cheaper than training and often wins. Reports latency too: a 14B that scores two points better and answers in 90 s is not better. |

### After that, the decision this buys

With a real eval set and real collected data, choose on evidence between:

1. **A reranker trained from `retrieval.jsonl`** — fits this GPU, and attacks the failure
   class that has actually hurt this app most.
2. **A fine-tuned small router/rewriter** (Qwen3-1.7B QLoRA, 200/600-token sequences) —
   fits comfortably, and because the route call runs on every question it is the speed
   lever as well as an accuracy one.
3. **A different base model** — no training at all.

What it rules out, on measured grounds rather than taste: fine-tuning the answer path on
a 12 GB card.

---

## Sources

- [Unsloth: fine-tuning requirements](https://unsloth.ai/docs/get-started/fine-tuning-for-beginners/unsloth-requirements)
- [Profiling LoRA/QLoRA efficiency on consumer GPUs](https://arxiv.org/html/2509.12229v1)
- [Long-context fine-tuning with limited VRAM](https://arxiv.org/html/2607.15105)
- [Ollama Modelfile reference](https://ollama.readthedocs.io/en/modelfile/)
- [RAFT: adapting language models to domain-specific RAG](https://arxiv.org/abs/2403.10131)