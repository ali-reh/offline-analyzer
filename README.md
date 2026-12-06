# Offline Analyzer

Fully offline document analysis, shipped as a portable executable:

- **Extract** text from PDF, DOCX, PPTX, TXT/MD and images (OCR, including scanned PDF pages)
- **Summarize and classify** with a local Qwen model (llama.cpp, GGUF)
- **Reorganize** files into category folders (dry run, apply, undo)
- **Search**: keyword (FTS5), semantic (embeddings) and hybrid
- **Export** to TXT, JSONL, CSV or a SQLite snapshot
- **Entities** (optional): NER into Neo4j, with search by entity and a full history of each entity's changes

## Project layout

```
offline-analyzer/
├── config/default.toml          shipped defaults (override in config/local.toml or OA_* env vars)
├── models/                      GGUF weights (gitignored)
├── data/                        runtime: db/, output/, organized/, cache/, logs/ (gitignored)
├── docs/                        architecture.md, adr/, design/ (UI designs), notes/ (work logs)
├── packaging/                   PyInstaller spec, Windows build script
├── scripts/                     model download, evaluation, dataset and benchmark scripts
├── src/offline_analyzer/
│   ├── core/                    domain models, ports (interfaces), errors
│   ├── config/                  settings, frozen-exe path resolution
│   ├── ingestion/               scanner, extractor registry, extractors/, ocr/
│   ├── processing/              cleaning, chunking, language detection
│   ├── llm/                     llama.cpp / Ollama adapters, prompts/
│   ├── analysis/                summarizer, classifier, organizer
│   ├── search/                  keyword, semantic, hybrid (RRF)
│   ├── nlp/                     ner/ (llm, spacy, gliner), normalization, resolution
│   ├── storage/                 sqlite/ (+migrations), graph/ (Neo4j, +migrations), exporters/
│   ├── services/                use cases
│   ├── pipeline/                resumable staged runner
│   ├── interfaces/              cli/ (Typer), gui/ (planned)
│   ├── utils/
│   └── bootstrap.py             composition root
└── tests/                       unit/, integration/, fixtures/
```

See [docs/architecture.md](docs/architecture.md) for layering, storage and the entity-history model.

## Development (macOS / Linux)

```bash
make venv && make install        # Python 3.12, all extras + dev tools
cp .env.example .env
python scripts/download_models.py
.venv/bin/offline-analyzer system init
.venv/bin/offline-analyzer system doctor
make test
```

Tesseract: `brew install tesseract tesseract-lang` (for Arabic, English and other languages).

## Windows executable

```powershell
.\packaging\windows\build.ps1
```

Produces `dist\offline-analyzer\` with `config\`, `models\` and `data\` next to `offline-analyzer.exe`.
Copy the whole folder to the offline machine.

## Optional: Neo4j for entities

Install Neo4j Desktop or Community locally, then set `graph.enabled = true` and the credentials
in `config/local.toml` or `.env`.
# offline-analyzer
