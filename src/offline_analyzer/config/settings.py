"""Typed settings. Precedence (highest first): OA_* env vars, .env,
config/local.toml, config/default.toml, the defaults below."""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, SecretStr, ValidationError, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from offline_analyzer.config.paths import AppPaths, app_root, resolve
from offline_analyzer.core.errors import ConfigurationError

#: Set to "1" to read config/default.toml without config/local.toml.
IGNORE_LOCAL_CONFIG = "OA_IGNORE_LOCAL_CONFIG"


class AppSection(BaseModel):
    data_dir: Path = Path("data")
    models_dir: Path = Path("models")
    log_level: str = "INFO"
    workers: int = 4


class IngestionSection(BaseModel):
    include_extensions: list[str] = [".pdf", ".docx", ".pptx", ".txt", ".md", ".png", ".jpg"]
    max_file_size_mb: int = 200
    ocr_scanned_pdf_pages: bool = True
    min_chars_per_page: int = 30
    ocr_slide_pictures: bool = True


class OcrSection(BaseModel):
    # A vision model is multilingual, so this is a hint in the prompt rather than a
    # set of language packs to install.
    languages: list[str] = ["English", "Arabic", "French"]
    # Below this a word is treated as a poor reading: the UI underlines it and the
    # page is flagged rather than presented as fact.
    min_confidence: float = 0.6
    # A page read below this puts its document in "Needs review" (the Import table
    # says the same). Higher than min_confidence: one poor word is marked on the page,
    # a poor page as a whole needs a person.
    review_below: float = 0.7
    # Images whose longest side is under this are upscaled before reading; 0 reads
    # them as they are.
    # Off by default: the vision model reads at native resolution, and enlarging a
    # 900 px page to 1024 blurred its letters enough to drop words.
    upscale_below_px: int = 0
    # A dense page needs more room than a chat reply, or the text is cut short.
    max_tokens: int = 4096
    # The vision model's own window. It used to inherit llm.n_ctx, so raising the chat
    # context also made Ollama load the vision model with it: on a 12 GB card, 32768
    # took qwen3:8b to 9.8 GB and left nothing for the model reading the page. A page
    # is about 2.5k image tokens plus `max_tokens` of output, so this is ample.
    n_ctx: int = 8192
    # The most pixels sent to the vision model for one image. Its work grows with the
    # pixel count; past this an image is scaled down (an A4 scan to about 150 dpi,
    # still clear for body text) instead of read at full scan resolution.
    max_pixels: int = 2_000_000
    # Images read at once. Ollama serves one request at a time unless
    # OLLAMA_NUM_PARALLEL is raised, and a request waiting in its queue runs down
    # its own timeout; more only helps with that raised and a GPU to share.
    parallel: int = 1


class SummarySection(BaseModel):
    # Offered to the model as a starting list; classify.md lets it propose a new one
    # rather than forcing a bad fit.
    categories: list[str] = [
        "Contract",
        "Invoice",
        "Report",
        "Letter",
        "Policy",
        "Identity document",
        "Receipt",
        "Other",
    ]
    # Below this the category is not shown as fact: the document is filed under
    # "Needs review" and summaries.needs_review is set, which the UI filters on.
    min_category_confidence: float = 0.6
    # Chunk summaries combined per round. A round has to fit llm.n_ctx, and going
    # wider than this risks the combine prompt overflowing on verbose summaries.
    combine_batch: int = 8
    # Give up rather than loop forever on a document that will not reduce.
    max_rounds: int = 4
    # The language each summary is written in, by the language the document is in:
    # a language's English name, or "same" for the document's own. "other" covers
    # every language not listed. The model tells the languages apart as it reads --
    # the import's detector reads scripts, so to it French and English are both "en".
    output_languages: dict[str, str] = {
        "English": "same",
        "Arabic": "same",
        "French": "same",
        "other": "English",
    }


class ProcessingSection(BaseModel):
    chunk_size_tokens: int = 800
    chunk_overlap_tokens: int = 120


class LlmSection(BaseModel):
    backend: Literal["llama_cpp", "ollama"] = "llama_cpp"
    model_path: Path = Path("models/qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf")
    # Both shipped models hold far more -- qwen3:8b reports 40960 -- but on the default
    # llama_cpp backend the KV cache is this machine's RAM, and doubling this was
    # enough to run the test suite out of memory on a 7B model. Ollama keeps that cache
    # in its own process, so raise it there; the Chat health row names what the model
    # actually offers, which makes that an informed choice rather than a guess.
    n_ctx: int = 8192
    n_gpu_layers: int = -1
    temperature: float = 0.2
    # Summarising and classifying. Chat has its own (chat.max_tokens): an answer that
    # lists every document needs far more room than one chunk summary.
    max_tokens: int = 1024
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    ollama_vision_model: str = "qwen2.5vl:7b"
    # Qwen3 reasons before it answers unless told not to: ~30 s instead of ~2 s on a
    # one-line question. Sent to Ollama on every text call; models that cannot think
    # accept it and ignore it.
    think: bool = False


class EmbeddingsSection(BaseModel):
    # "ollama" embeds on the GPU through the Ollama server (llm.ollama_url): the
    # llama-cpp-python wheel installed from PyPI has no GPU build, and on the CPU one
    # 800-token passage takes about 5 s -- hours for one book of hundreds of pages
    # (2026-11-10: 32 passages in 2.3 s through Ollama, about 70x faster). Its vectors
    # are the same model's (cosine 0.996-0.9998 with llama.cpp's on the same file), so a
    # library imported with either is searched with either.
    backend: Literal["llama_cpp", "ollama"] = "llama_cpp"
    model_path: Path = Path("models/qwen3-embedding-0.6b-q8_0.gguf")
    # The Ollama name of the embedding model, for backend "ollama". Made from the file
    # above with `ollama create <name> -f Modelfile` (Modelfile: FROM <model_path>), or
    # pulled: `ollama pull qwen3-embedding:0.6b`.
    ollama_model: str = "qwen3-embedding:0.6b"
    dimensions: int = 1024
    n_ctx: int = 8192
    # An embedding model reads each text in one pass: both batch sizes must be at least
    # processing.chunk_size_tokens, or llama.cpp cuts the end off every chunk.
    n_batch: int = 2048
    n_ubatch: int = 2048
    n_gpu_layers: int = -1
    # Chunks per embed call during import. Every call costs a fixed setup, so one at a
    # time turns a large folder from minutes into hours.
    batch_size: int = 16


class SearchSection(BaseModel):
    default_mode: Literal["keyword", "semantic", "hybrid"] = "hybrid"
    top_k: int = 20
    rrf_k: int = 60


class ChatSection(BaseModel):
    # The model reads every message first, the rules behind it (services/reader.py).
    reader: bool = True
    # Passages handed to the model per question, at most. Not "more is better": a 7-8B
    # model reads every passage it is given, and unrelated ones lead it astray.
    top_k: int = 8
    # How much of llm.n_ctx the passages may take. The system prompt, the history and
    # the answer need the rest, which `overhead_tokens` and `max_tokens` account for.
    context_tokens: int = 4500
    # The answer's own cap. Separate from llm.max_tokens, which sizes a summary: at
    # 1024 an answer listing seven documents stopped after three.
    max_tokens: int = 2048
    # Kept back for the system prompt and the conversation so far. Neither is counted
    # anywhere else -- the retriever's budget covers passages only -- so without this
    # the three together can exceed the window and the model silently drops the start
    # of the prompt, which is where its instructions are.
    overhead_tokens: int = 1500
    # Earlier exchanges sent with each question; one turn is a question and its answer.
    history_turns: int = 6
    # Low: the answer should be what the documents say, the same way every time.
    temperature: float = 0.1
    # Meaning matches below this cosine similarity are left out. On the Qwen3 embedding
    # an answering passage scores ~0.45-0.65, an unrelated document ~0.25-0.40.
    min_similarity: float = 0.30
    # A question the search matched closely is said to be about the documents and
    # answered from the passages, instead of the model deciding (2026-11-11).
    grounded: bool = True
    # A question about a period ("who took part between 2010 and 2015?") or a name the
    # documents' tables hold is answered from every row of those tables, read by the
    # program: the model only says which table and column (services/records.py).
    records: bool = True
    # A different model for chat than for summarising: an Ollama model name when
    # llm.backend = "ollama", a GGUF path when "llama_cpp". Unset uses [llm]'s.
    model: str | None = None


class TemplatesSection(BaseModel):
    # The template filler's own model, like chat.model: an Ollama model name when
    # llm.backend = "ollama", a GGUF path when "llama_cpp". Unset uses [llm]'s. Chosen
    # by measurement (docs/templates/model-choice.md), not by size.
    model: str | None = None
    # Reasoning before extracting values: on TF3's set it was the only setting in which
    # either model caught two sources disagreeing, for ~16 s more a template on 14B.
    think: bool = True
    # One extraction call's reply, the reasoning included when think is on.
    max_tokens: int = 6144
    # The sources' share of one call. Longer sources are read in batches of this. With
    # max_tokens and the prompt it fits llm.n_ctx 16384, the most 14B keeps on the GPU.
    context_tokens: int = 8000
    # The guided conversation (TF10): one answer's cap, and how many earlier
    # exchanges go with each turn.
    chat_max_tokens: int = 2048
    history_turns: int = 6
    # Understanding a template when it is added (TF18): the model reads it once and
    # writes its profile. Off, or with no model, the profile is read by rules.
    profile_with_model: bool = True
    # After generating, count the pages of the template and the output (TF22): two
    # LibreOffice runs, a few seconds. Off: the other output checks still run.
    check_pages: bool = True
    # LibreOffice's soffice program, for PDF export (TF13). Unset finds it on PATH
    # or where its installer puts it; without it, export is DOCX only.
    soffice_path: Path | None = None


class OrganizerSection(BaseModel):
    dry_run: bool = True
    strategy: Literal["copy", "move", "symlink"] = "copy"


class ExportSection(BaseModel):
    formats: list[Literal["txt", "jsonl", "csv", "sqlite"]] = ["txt", "jsonl"]


class NerSection(BaseModel):
    enabled: bool = False
    backend: Literal["llm", "spacy", "gliner"] = "llm"
    # Things with a history. Dates and amounts are values, kept as attributes of the
    # entity they belong to (llm_ner.VALUE_TYPES), and never filed as entities.
    entity_types: list[str] = ["PERSON", "ORGANIZATION", "LOCATION"]
    min_confidence: float = 0.6
    # How alike two names have to be, 0..1, once normalised. At or above
    # match_threshold they are one entity; between the two they are a question for a
    # person; below candidate_threshold they are simply different names.
    match_threshold: float = 0.87
    candidate_threshold: float = 0.75


class GraphSection(BaseModel):
    enabled: bool = False
    uri: str = "bolt://localhost:7687"
    user: str = "neo4j"
    password: SecretStr = SecretStr("")
    database: str = "neo4j"


class GuiSection(BaseModel):
    #: Light unless the user picks otherwise (Ali, 2026-11-11); "system" follows Windows'
    #: light or dark setting, read when the app starts.
    theme: Literal["system", "light", "dark"] = "light"
    #: The interface's language: "en", or "ar" (mirrored right to left). Read when the
    #: app starts.
    language: Literal["en", "ar"] = "en"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OA_",
        env_nested_delimiter="__",
        env_file=app_root() / ".env",
        extra="ignore",
    )

    app: AppSection = AppSection()
    ingestion: IngestionSection = IngestionSection()
    ocr: OcrSection = OcrSection()
    processing: ProcessingSection = ProcessingSection()
    summary: SummarySection = SummarySection()
    llm: LlmSection = LlmSection()
    embeddings: EmbeddingsSection = EmbeddingsSection()
    search: SearchSection = SearchSection()
    chat: ChatSection = ChatSection()
    templates: TemplatesSection = TemplatesSection()
    organizer: OrganizerSection = OrganizerSection()
    export: ExportSection = ExportSection()
    ner: NerSection = NerSection()
    graph: GraphSection = GraphSection()
    gui: GuiSection = GuiSection()

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        toml_files = [app_root() / "config" / "default.toml"]
        # This machine's own values, unless told to leave them out: the test suite does,
        # so one person's local.toml cannot decide whether tests pass.
        if os.environ.get(IGNORE_LOCAL_CONFIG) != "1":
            toml_files.append(app_root() / "config" / "local.toml")
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            # Merged key by key, not table by table. Without deep_merge, any [chat] in
            # local.toml replaced default.toml's whole [chat]: a local.toml holding only
            # min_similarity ran chat on the code's 4500 tokens and 8 passages instead
            # of the 8000 and 10 set here, and a [ner] there lost EVENT and PRODUCT.
            TomlConfigSettingsSource(settings_cls, toml_file=toml_files, deep_merge=True),
        )

    @model_validator(mode="after")
    def _chunks_fit_embedding_pass(self) -> Settings:
        chunk = self.processing.chunk_size_tokens
        emb = self.embeddings
        if chunk > min(emb.n_ctx, emb.n_batch, emb.n_ubatch):
            raise ValueError(
                f"processing.chunk_size_tokens ({chunk}) is larger than one embedding pass "
                f"(embeddings.n_ctx={emb.n_ctx}, n_batch={emb.n_batch}, "
                f"n_ubatch={emb.n_ubatch}), so the end of every chunk would be lost. "
                "Raise the embeddings values or lower the chunk size."
            )
        return self

    @model_validator(mode="after")
    def _chat_fits_context(self) -> Settings:
        """Everything sent in one chat turn has to fit the window.

        Unchecked, the overflow is silent and lands in the worst place: the model
        drops the start of the prompt, which is where its instructions are, so it
        stops citing and starts inventing rather than reporting an error.
        """
        chat, window = self.chat, self.llm.n_ctx
        needed = chat.context_tokens + chat.max_tokens + chat.overhead_tokens
        if needed > window:
            raise ValueError(
                f"A chat turn needs {needed} tokens (chat.context_tokens="
                f"{chat.context_tokens} + chat.max_tokens={chat.max_tokens} + "
                f"chat.overhead_tokens={chat.overhead_tokens}) but llm.n_ctx is "
                f"{window}. Raise llm.n_ctx, or lower chat.context_tokens."
            )
        return self

    @property
    def paths(self) -> AppPaths:
        return AppPaths(data=resolve(self.app.data_dir))


@cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        problems = []
        for error in exc.errors():
            message = str(error["msg"]).removeprefix("Value error, ")
            where = ".".join(str(part) for part in error["loc"])
            problems.append(f"{where}: {message}" if where else message)
        raise ConfigurationError("Invalid configuration: " + "; ".join(problems)) from exc
