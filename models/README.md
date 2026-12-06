# models/

Model weights live here and are **not** committed (see `.gitignore`).

| File | Purpose | Source |
|------|---------|--------|
| `qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf` and `-00002-of-00002.gguf` | Summaries, classification, LLM-based NER | Hugging Face `Qwen/Qwen2.5-7B-Instruct-GGUF` |
| `qwen3-embedding-0.6b-q8_0.gguf` | Embeddings for semantic search | Hugging Face `Qwen/Qwen3-Embedding-0.6B-GGUF` |

Fetch them once on a machine with internet access:

```bash
python scripts/download_models.py
```

After that, copy this folder to the offline machine next to the executable.
Paths and file names can be changed in `config/default.toml` under `[llm]` and `[embeddings]`.
