# Extraction fine-tune: "read this document and extract what I ask"

Trains Qwen3-8B (QLoRA, 12 GB card) to answer any question about **one document** as
grounded JSON — the answer, verbatim evidence, and `found: false` when the document does
not say. Fits trainplan.md §1: one document + request + reply stays under 2,048 tokens.
Questions across *all* documents ("how many…", "which agency…", "per year…") are answered
by running the trained model over the corpus into SQLite (`extract_corpus.py`) and
querying that — no model can count across 8,000 statements from a few retrieved passages.

## One command

```powershell
powershell -ExecutionPolicy Bypass -File scripts\train\extract\run_extract_ft.ps1 -Corpus C:\path\nna-chatbot.jsonl
# check train\data-extract\review.html (60 labels), then:
powershell -ExecutionPolicy Bypass -File scripts\train\extract\run_extract_ft.ps1 -Corpus C:\path\nna-chatbot.jsonl -SkipReview
```

`nna-chatbot.jsonl` is inside `nna-chatbot-corpus.zip`. Data goes to `train\data-extract`
(the document-builder fine-tune in `train\data` is left alone); the run to `train\runs\ex1`.

## The steps (each resumable, each runnable alone)

| step | script | time on the RTX 3060 (rough) |
|---|---|---|
| 1. choose 1,500 documents (≤2,500 chars), split by document into train/val/test, mix requests: full extraction 30%, a question 30%, an unanswerable question 15%, teacher-written questions 25% | `make_prompts.py` | seconds |
| 2. label with the teacher (`qwen3:14b`, temperature 0, schema-held); every reply checked — evidence must appear verbatim as whole words, every extracted name/place/item must be in the document, birth years must appear, unanswerable means `found: false` and nothing else, English question → English answer; retried once with the problems, else rejected | `label_with_teacher.py` | several hours — leave it overnight |
| 3. build `train/val/test.jsonl` (the format `train_qlora.py` reads) and `review.html` | `make_dataset.py` | seconds |
| 4. **you**: check the 60 labels in `review.html`. More than ~5 wrong → fix before training | — | 20 min |
| 5. train (`train_qlora.py --max-tokens 2048`), export to Ollama as `qwen3-extract:ex1` | existing scripts | ~1–3 h |
| 6. score `qwen3:8b` vs `qwen3-extract:ex1` on held-out documents | `eval_extract.py` | ~30 min |
| 7. extract every statement into SQLite | `extract_corpus.py` | ~8,000 × a few seconds |

## What to expect, honestly

- The labels come from qwen3:14b, filtered by mechanical checks. The checks catch invented
  values and unquoted evidence; they do **not** catch a wrong-but-quoted answer. That is
  what the hand review is for.
- Train only if `eval_extract.py` shows the fine-tuned 8B beating the base 8B on
  `valid_json`, `grounded` and `absent_accuracy` without losing `answer_f1`. If it does
  not, `extract_corpus.py --model qwen3:14b --force-schema` (no training) is the fallback.
- Scores are against the teacher's checked replies, so they compare models; they are not
  absolute accuracy.
