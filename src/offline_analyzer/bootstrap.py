"""Composition root: the one place that picks concrete adapters and wires them into services.

Interfaces (CLI, future GUI or local API) call `build_container()` and never
construct adapters themselves.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from offline_analyzer.builder.measure import best_counter
from offline_analyzer.builder.service import DocumentBuilder, house_typography
from offline_analyzer.config.paths import app_root, resolve
from offline_analyzer.config.preferences import Preferences
from offline_analyzer.config.settings import Settings, get_settings
from offline_analyzer.core.errors import AnalyzerError
from offline_analyzer.core.models import ExtractionResult
from offline_analyzer.core.ports import (
    ChatRepository,
    DocumentRepository,
    EntityRepository,
    ImportRunRepository,
    LanguageModel,
    OcrEngine,
    TextExtractor,
)
from offline_analyzer.ingestion.registry import ExtractorRegistry
from offline_analyzer.llm.factory import (
    build_embedder,
    build_language_model,
    build_token_counter,
)
from offline_analyzer.search.keyword import KeywordSearch
from offline_analyzer.search.mentions import MentionIndex
from offline_analyzer.search.retrieval import ChatRetriever
from offline_analyzer.search.semantic import SemanticSearch
from offline_analyzer.services.assistant import Assistant
from offline_analyzer.services.batch_service import BatchService
from offline_analyzer.services.chat_attachments import ChatAttachments
from offline_analyzer.services.chat_naming import ChatNamer
from offline_analyzer.services.chat_router import ChatRouter, asks_where_named
from offline_analyzer.services.chat_service import ChatService
from offline_analyzer.services.correlation import CorrelationService
from offline_analyzer.services.document_editor import DocumentEditor
from offline_analyzer.services.document_maker import DocumentMaker
from offline_analyzer.services.entity_service import (
    EntityService,
    build_entity_service,
    build_entity_stage,
)
from offline_analyzer.services.export_service import ExportService
from offline_analyzer.services.field_extraction import FieldExtractor
from offline_analyzer.services.fill_chat_service import FillChatService
from offline_analyzer.services.fill_guide import FillGuide
from offline_analyzer.services.health_service import HealthService
from offline_analyzer.services.house_style import HouseStyles
from offline_analyzer.services.ingest_service import IngestService, UnlockedExtractor
from offline_analyzer.services.organize_service import OrganizeService
from offline_analyzer.services.project_service import ProjectService, ReadSource
from offline_analyzer.services.records import RecordAnswers
from offline_analyzer.services.review_service import ReviewService
from offline_analyzer.services.revision_service import RevisionService
from offline_analyzer.services.rewrite_service import RewriteService, build_rewrite_service
from offline_analyzer.services.search_service import SearchService
from offline_analyzer.services.skills import Skills
from offline_analyzer.services.suggestion_service import SuggestionService
from offline_analyzer.services.summarize_service import SummarizeOne, build_summarize_stage
from offline_analyzer.services.template_drafts import DraftStore
from offline_analyzer.services.template_generation import TemplateGenerator
from offline_analyzer.services.template_modes import ModeCatalog
from offline_analyzer.services.template_profile import TemplateProfiler
from offline_analyzer.services.template_service import TemplateService
from offline_analyzer.services.user_profile import UserProfileService
from offline_analyzer.services.workflow_service import WorkflowService
from offline_analyzer.storage.exporters import build_exporters
from offline_analyzer.storage.sqlite.chat_project_repository import SqliteChatProjects
from offline_analyzer.storage.sqlite.chat_repository import SqliteChatRepository
from offline_analyzer.storage.sqlite.database import Database
from offline_analyzer.storage.sqlite.entity_repository import SqliteEntityRepository
from offline_analyzer.storage.sqlite.profile_repository import SqliteProfileRepository
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository
from offline_analyzer.storage.sqlite.record_repository import SqliteRecordStore
from offline_analyzer.storage.sqlite.repositories import (
    SqliteDocumentRepository,
    SqliteFileMoveRepository,
    SqliteImportRunRepository,
    SqliteJobRepository,
    SqliteRewriteRepository,
    SqliteSavedSearchRepository,
)
from offline_analyzer.storage.sqlite.suggestion_repository import (
    SqliteSuggestionRepository,
)
from offline_analyzer.storage.sqlite.template_repository import SqliteTemplateRepository
from offline_analyzer.templates.charts import ChartMaker as Charts
from offline_analyzer.templates.docx_builder import DocxBuilder
from offline_analyzer.templates.docx_fields import DocxFieldReader
from offline_analyzer.templates.docx_filler import DocxFiller
from offline_analyzer.templates.output_checks import OutputChecker
from offline_analyzer.templates.pdf_converter import LibreOfficeConverter
from offline_analyzer.templates.pdf_form import ByFileType, PdfPassThrough
from offline_analyzer.templates.pdf_pages import PdfPageRenderer
from offline_analyzer.utils.logging import configure_logging

logger = logging.getLogger(__name__)


@dataclass
class Container:
    settings: Settings
    database: Database
    extractors: ExtractorRegistry
    documents: DocumentRepository
    ingest: IngestService
    keyword_search: KeywordSearch
    # None when sqlite-vec or the embedding weights are missing. Semantic search is
    # the one feature that cannot degrade to something useful, so callers check.
    semantic_search: SemanticSearch | None
    search: SearchService
    organize: OrganizeService
    export: ExportService
    health: HealthService
    # Checking what OCR read, word by word (the Documents screen's review).
    review: ReviewService
    # Each import as it ended: the Overview's "last import".
    import_runs: ImportRunRepository
    # None on a machine with no language model, like summarising.
    rewrite: RewriteService | None
    # The entity tables. Always present: reading entities never needs a model,
    # only writing them does.
    entity_store: EntityRepository
    # None when ner.enabled is off or this machine has no language model.
    entities: EntityService | None
    # Questions answered from the documents. None on a machine with no language
    # model; without semantic search it still answers, from the keyword index.
    chat: ChatService | None
    # Saved conversations. Always present: reading or writing a chat needs no
    # model, so a machine with no weights can still open yesterday's thread.
    chats: ChatRepository
    #: Reads a chat message: a question, or something to do (the redesign).
    assistant: Assistant
    #: Files attached to one chat, read for it only and never imported.
    chat_attachments: ChatAttachments
    #: Summarizes one document again (Documents' "Summarize again"). None with no
    #: language model, like the import's summarize stage.
    summarize: SummarizeOne | None
    #: The template library (TF6). Always present: storing and listing templates
    #: needs no model.
    templates: TemplateService
    #: Fill projects (TF8): what a template is filled from. Always present: sources
    #: are only extracted, which needs no model.
    projects: ProjectService
    #: The guided conversation in a project (TF10). None with no language model.
    fill_chat: FillChatService | None
    #: Targeted revisions of a filled document (TF25). None with no language model.
    revisions: RevisionService | None
    #: One template filled from many records (TF28). Needs no model.
    batch: BatchService
    #: Templates drafted from a description (TF34). None with no language model.
    generator: TemplateGenerator | None
    #: New documents -- decks, reports, one-pagers -- written from a request and drawn
    #: by the design engine (authoring/). None with no language model.
    maker: DocumentMaker | None
    #: Templates and documents made, filled and changed in place from one state
    #: (builder/): the library's templates without a model, the rest with one.
    builder: DocumentBuilder
    #: A set of documents read together (similar, shared, figures that disagree). Without
    #: a language model it still groups them and finds what they share.
    correlation: CorrelationService
    #: The user's saved facts, offered to new projects (TF29).
    user_profile: UserProfileService
    #: The person's house style for every document made (1A-1C).
    house_style: HouseStyles
    #: Filling a template one question at a time, made in code (no model needed).
    fill_guide: FillGuide
    #: Several templates filled from one set of facts (TF31).
    workflows: WorkflowService
    #: The model's suggestions for a document (TF32). None with no language model.
    suggestions: SuggestionService | None
    #: Every model this container loaded weights for -- the shared one, chat's own when
    #: chat.model names another, the embedder -- for apply_preferences to move between
    #: GPU and CPU.
    models: list[object]
    #: The chat's projects and artifacts (0034). Always present: no model needed.
    chat_projects: SqliteChatProjects | None = None
    #: Names a chat from its first exchange (the AI's name). None with no chat model.
    namer: ChatNamer | None = None
    #: Changed copies of library documents, asked in the chat (Ali, 2026-11-05: "create,
    #: delete, modify, add"). None with no language model.
    editor: DocumentEditor | None = None
    # Services are added here as they are implemented, e.g.:
    # entities: EntityService | None   (None when graph.enabled = false)

    @property
    def db(self) -> sqlite3.Connection:
        """The calling thread's connection, for direct SQL. Anything long-lived
        should hold `database` instead and resolve a connection per call."""
        return self.database.connection


def build_container(settings: Settings | None = None) -> Container:
    settings = settings or get_settings()
    paths = settings.paths
    paths.ensure()
    configure_logging(settings.app.log_level, paths.logs)

    database = Database(paths.db_file)
    # On this thread, before any worker opens a connection of its own: a migration
    # running underneath a pool that is already reading is not worth the risk.
    database.migrate()

    documents = SqliteDocumentRepository(database)
    jobs = SqliteJobRepository(database)
    entity_store = SqliteEntityRepository(database)
    # Built once and shared: summarising and entity extraction are the same model,
    # and loading a second copy of the weights would double the memory for nothing.
    language_model = _language_model(settings)
    # Built once and shared: an OCR engine holds a session to the Ollama server, and
    # every extractor that needs one gets this same engine.
    engine = _ocr_engine(settings)
    extractors = build_extractor_registry(settings, engine)
    semantic = _semantic_search(settings, database)
    keyword = KeywordSearch(database, documents)
    # Built before the container so the entity service can be given it: searching
    # inside an entity has to behave exactly like the ordinary search.
    search = SearchService(
        documents=documents,
        keyword=keyword,
        semantic=semantic,
        top_k=settings.search.top_k,
        rrf_k=settings.search.rrf_k,
        saved=SqliteSavedSearchRepository(database),
    )

    # Built once: the import runs it as a stage, and Documents' "Summarize again" runs
    # it on one document.
    summarize = build_summarize_stage(settings, documents, language_model)
    ingest = IngestService(
        settings=settings,
        registry=extractors,
        documents=documents,
        jobs=jobs,
        count_tokens=build_token_counter(settings),
        unlocked_extractor=_pdf_unlocker(settings, engine),
        vectors=semantic,
        embed_batch=settings.embeddings.batch_size,
        summarize=summarize,
        entities=build_entity_stage(settings, documents, entity_store, language_model),
        runs=SqliteImportRunRepository(database),
        # Same condition as the stage: an OCR correction re-extracts the chunks it
        # changed only on a build that extracts entities at all.
        chunk_entities=(
            build_entity_service(settings, documents, entity_store, language_model)
            if language_model is not None and settings.ner.enabled
            else None
        ),
    )

    chat = _chat_service(
        settings, database, documents, entity_store, keyword, semantic, language_model
    )
    # The template filler's own model when templates.model names one (TF3 chose it).
    template_model = (
        _language_model(_with_model(settings, settings.templates.model))
        if settings.templates.model
        else language_model
    )
    # DOCX templates (TF7, TF12) and PDF forms (TF33), each to its own reader and filler.
    fill_any = ByFileType(DocxFieldReader(), DocxFiller())
    # The person's house style, given to every Word file made before it is handed over.
    house_style = HouseStyles(
        lambda: settings.paths.data,
        template_model,
        LibreOfficeConverter(settings.templates.soffice_path),
    )
    # The data folder is asked for on each call: Settings can switch libraries.
    templates = TemplateService(
        SqliteTemplateRepository(database),
        lambda: settings.paths.data,
        fill_any,
        TemplateProfiler(
            template_model if settings.templates.profile_with_model else None,
            max_tokens=settings.templates.max_tokens,
        ),
        styler=house_style.apply,
    )
    project_store = SqliteProjectRepository(database)
    projects = ProjectService(
        project_store,
        templates,
        _source_reader(extractors),
        lambda: settings.paths.data,
        _field_extractor(settings, template_model),
        fill_any,
        PdfPassThrough(LibreOfficeConverter(settings.templates.soffice_path)),
        renderer=PdfPageRenderer(),
        checker=OutputChecker(),
        check_pages=settings.templates.check_pages,
        modes=ModeCatalog(app_root() / "config" / "template_modes"),
        charts=Charts(),
        styler=house_style.apply,
    )
    loaded = [
        language_model,
        chat.model if chat else None,
        template_model,
        semantic.embedder if semantic else None,
    ]
    user_profile = UserProfileService(SqliteProfileRepository(database), projects)
    return Container(
        settings=settings,
        database=database,
        extractors=extractors,
        documents=documents,
        ingest=ingest,
        keyword_search=keyword,
        semantic_search=semantic,
        search=search,
        organize=OrganizeService(
            documents=documents,
            moves=SqliteFileMoveRepository(database),
            base=paths.organized,
            low_confidence=settings.summary.min_category_confidence,
        ),
        export=ExportService(
            documents=documents,
            exporters=build_exporters(),
            out_dir=paths.output,
            importing=ingest.importing,
        ),
        health=HealthService(settings),
        import_runs=SqliteImportRunRepository(database),
        review=ReviewService(
            documents, reindex=ingest.reindex, threshold=settings.ocr.min_confidence
        ),
        rewrite=build_rewrite_service(
            settings, documents, SqliteRewriteRepository(database), language_model
        ),
        entity_store=entity_store,
        chats=SqliteChatRepository(database),
        # One chat for everything (the 2026-11 redesign): it reads each message as a
        # question or as something to do. Plain commands need no model; the chat's
        # model reads the rest.
        assistant=Assistant(
            chat.model if chat is not None else None,
            templates=lambda: [
                (t.id, t.name, t.category)
                for t in templates.list_templates()
                if t.fillable and not t.archived
            ],
            documents=lambda: [(d.id, d.title or d.path.name) for d in documents.list_all()],
            categories=lambda: sorted({d.category for d in documents.list_all() if d.category}),
            projects=lambda: [(p.id, p.name) for p in projects.list_projects()],
            reader=settings.chat.reader,
        ),
        chat_attachments=ChatAttachments(
            _source_reader(extractors), SqliteChatRepository(database)
        ),
        entities=(
            build_entity_service(settings, documents, entity_store, language_model, search)
            if language_model is not None
            else None
        ),
        chat=chat,
        summarize=summarize,
        templates=templates,
        projects=projects,
        fill_chat=(
            FillChatService(
                projects,
                project_store,
                template_model,
                max_tokens=settings.templates.chat_max_tokens,
                history_turns=settings.templates.history_turns,
                draft_max_tokens=settings.templates.max_tokens,
            )
            if template_model is not None
            else None
        ),
        batch=BatchService(templates, fill_any, house_style.apply),
        house_style=house_style,
        user_profile=user_profile,
        fill_guide=FillGuide(
            projects,
            project_store,
            user_profile,
            template_model,
            max_tokens=settings.templates.chat_max_tokens,
            # Asked live: Settings can change the interface's language.
            interface_language=lambda: "Arabic" if settings.gui.language == "ar" else "English",
        ),
        workflows=WorkflowService(projects, project_store),
        suggestions=(
            SuggestionService(projects, SqliteSuggestionRepository(database), template_model)
            if template_model is not None
            else None
        ),
        generator=(
            TemplateGenerator(
                template_model,
                templates,
                fill_any,
                DocxBuilder(),
                max_tokens=settings.templates.max_tokens,
                converter=LibreOfficeConverter(settings.templates.soffice_path),
                renderer=PdfPageRenderer(),
                skills=Skills.office(settings.paths.data / "office_skills"),
                drafts=DraftStore(settings.paths.data / "template_drafts"),
            )
            if template_model is not None
            else None
        ),
        revisions=(
            RevisionService(projects, template_model, max_tokens=settings.templates.max_tokens)
            if template_model is not None
            else None
        ),
        maker=(
            DocumentMaker(template_model, skills=Skills.builtin(settings.paths.data / "skills"))
            if template_model is not None
            else None
        ),
        builder=DocumentBuilder(
            template_model,
            counter=best_counter(settings.templates.soffice_path),
            converter=LibreOfficeConverter(settings.templates.soffice_path),
            house=lambda: house_typography(house_style.get()),
        ),
        correlation=CorrelationService(lambda: database.connection, template_model),
        editor=(DocumentEditor(template_model) if template_model is not None else None),
        models=list({id(model): model for model in loaded if model is not None}.values()),
        chat_projects=SqliteChatProjects(database),
        namer=ChatNamer(chat.model) if chat is not None else None,
    )


def apply_preferences(
    container: Container, preferences: Preferences, *, move_library: bool = True
) -> bool:
    """Put saved preferences to use in the running app, without building anything
    again. Returns whether the library moved to another data folder.

    Every service was given its settings section itself, not a copy, and reads it
    when it works: the summariser its languages, OCR its hint, Ollama whether to use
    the GPU. Changing those sections in place is the whole of applying them. The
    models are the exception -- llama.cpp offloads when it loads -- so each one is told,
    and lets its weights go to load them again as told on the next call.

    The data folder is the library itself. Moving it points the one Database every
    repository holds at the other file, so only with nothing running: `move_library`
    False leaves it to the next start.
    """
    settings = container.settings
    settings.summary.output_languages = dict(preferences.summary_languages)
    settings.ocr.languages = list(preferences.ocr_languages)
    settings.gui.theme = preferences.theme  # type: ignore[assignment]
    layers = -1 if preferences.use_gpu else 0
    # The models first: each compares its section's value with the one asked for to
    # know whether its weights must load again, so the sections cannot be set before.
    for model in container.models:
        use = getattr(model, "use_gpu_layers", None)
        if callable(use):
            use(layers)
    settings.llm.n_gpu_layers = layers
    settings.embeddings.n_gpu_layers = layers

    if not move_library or resolve(Path(preferences.data_folder)) == settings.paths.data:
        return False
    settings.app.data_dir = Path(preferences.data_folder)
    paths = settings.paths
    paths.ensure()
    configure_logging(settings.app.log_level, paths.logs)
    container.database.switch(paths.db_file)
    container.database.migrate()
    container.organize.base = paths.organized
    container.export.out_dir = paths.output
    logger.info("Library moved to %s", paths.data)
    return True


# COMMENTED OUT with the rest of Neo4j (OA-25 runs on SQLite, ADR-0002).
# def _graph_store(settings: Settings) -> GraphStore | None:
#     """The Neo4j projection, or None when this machine has no graph.
#
#     Three ordinary reasons for None -- the flag is off, the driver is not installed,
#     the server is not running -- and none of them is an error: ADR-0002 makes the
#     graph derived, so every other feature works without it.
#     """
#     if not settings.graph.enabled:
#         return None
#     from offline_analyzer.storage.graph.entity_repository import Neo4jGraphStore
#     from offline_analyzer.storage.graph.neo4j_client import Neo4jClient
#
#     client = Neo4jClient(settings.graph)
#     health = client.health()
#     if not health.reachable:
#         logger.info("No graph (%s); entity history and merging are off", health.detail)
#         return None
#     client.ensure_schema()
#     return Neo4jGraphStore(client)


def _language_model(settings: Settings) -> LanguageModel | None:
    """None rather than an exception when the weights are not here. Summarising is the
    slowest, least essential stage; an import without it still leaves every document
    extracted, chunked and searchable."""
    try:
        return build_language_model(settings)
    except (AnalyzerError, ImportError, OSError) as exc:
        logger.info("No language model (%s); documents will not be summarized", exc)
        return None


def _chat_service(
    settings: Settings,
    database: Database,
    documents: DocumentRepository,
    entity_store: EntityRepository,
    keyword: KeywordSearch,
    semantic: SemanticSearch | None,
    shared: LanguageModel | None,
) -> ChatService | None:
    """Chat over the same indexes the Search screen uses, so a passage the screen finds
    is one chat can answer from. On the shared model unless chat.model names another."""
    cfg = settings.chat
    model = shared if cfg.model is None else _language_model(_with_model(settings, cfg.model))
    if model is None:
        return None
    retriever = ChatRetriever(
        documents=documents,
        keyword=keyword,
        semantic=semantic,
        # The chat model's own tokenizer: the budget is measured in what it is fed.
        count_tokens=model.count_tokens,
        rrf_k=settings.search.rrf_k,
        max_chunks=cfg.top_k,
        min_similarity=cfg.min_similarity,
        # The passages that name who a question is about, by any of their names.
        mentions=MentionIndex(database),
    )
    return ChatService(
        retriever=retriever,
        model=model,
        budget_tokens=cfg.context_tokens,
        # Chat's own cap, not [llm]'s: that one sizes a summary, and at 1024 an
        # answer listing seven documents stopped after three.
        max_tokens=cfg.max_tokens,
        temperature=cfg.temperature,
        history_turns=cfg.history_turns,
        grounded=cfg.grounded,
        # Lists over a period or a name: every row of the documents' tables, read by
        # the program on the model's choice of table and column.
        records=RecordAnswers(
            store=SqliteRecordStore(database),
            documents=documents,
            model=model,
            mentions=lambda name: list(
                dict.fromkeys(hit.document_id for hit in keyword.search(f'"{name}"', top_k=500))
            ),
            asks_where=asks_where_named,
        )
        if cfg.records
        else None,
        # Library questions -- which documents mention a name, how many are in a
        # category, a document's summary -- are answered from the rows that already
        # hold those answers, before any passage is retrieved.
        router=ChatRouter(
            model=model,
            documents=documents,
            entities=entity_store,
            count_tokens=build_token_counter(settings),
            # The library's rows go where the passages would, so they answer to the
            # same budget.
            facts_budget=cfg.context_tokens,
        ),
    )


def _with_model(settings: Settings, model: str) -> Settings:
    """`settings` with [llm] pointed at another model, on the configured backend: an
    Ollama model name, or a GGUF path for llama.cpp."""
    if settings.llm.backend == "ollama":
        llm = settings.llm.model_copy(update={"ollama_model": model})
    else:
        llm = settings.llm.model_copy(update={"model_path": Path(model)})
    return settings.model_copy(update={"llm": llm})


def _semantic_search(settings: Settings, database: Database) -> SemanticSearch | None:
    """None rather than an exception when this machine cannot do semantic search.

    Two separate things are optional here: the sqlite-vec extension (its migration is
    skipped without it, so the table will not exist) and the embedding weights, which
    are a 600MB download. Missing either is a normal first-run state, not an error.
    """
    if not database.has_vectors:
        logger.info("No vector table; semantic search is off (install the 'search' extra)")
        return None
    try:
        embedder = build_embedder(settings)
    except (AnalyzerError, ImportError, OSError) as exc:
        logger.info("No embedder (%s); semantic search is off", exc)
        return None
    return SemanticSearch(database, embedder)


def build_extractor_registry(
    settings: Settings, engine: OcrEngine | None = None
) -> ExtractorRegistry:
    """Map every file type to the adapter that reads it.

    Imports are local and each extractor is registered on its own, so a build
    missing one optional library loses that file type rather than the whole import:
    a machine without PyMuPDF can still take in .docx and .txt.
    """
    registry = ExtractorRegistry()
    builders: dict[str, Callable[[], TextExtractor]] = {
        "text": _text_extractor,
        "docx": _docx_extractor,
        "pdf": partial(_pdf_extractor, settings, engine),
        "pptx": partial(_pptx_extractor, settings, engine),
        "image": partial(_image_extractor, settings, engine),
    }
    for name, build in builders.items():
        try:
            registry.register(build())
        except ImportError as exc:
            logger.warning("No %s support (%s); files of that type will be skipped", name, exc)
    return registry


def _field_extractor(settings: Settings, model: LanguageModel | None) -> FieldExtractor | None:
    """Finds field values in a project's sources (TF9), or None with no model."""
    if model is None:
        return None
    cfg = settings.templates
    return FieldExtractor(
        model, budget_tokens=cfg.context_tokens, max_tokens=cfg.max_tokens, think=cfg.think
    )


def _source_reader(extractors: ExtractorRegistry) -> ReadSource:
    """A project's source read as the import reads a file -- the same extractors,
    OCR included -- without importing it (D4)."""
    from offline_analyzer.ingestion.scanner import detect_file_type

    def read(path: Path) -> ExtractionResult:
        return extractors.for_type(detect_file_type(path)).extract(path)

    return read


def _ocr_engine(settings: Settings) -> OcrEngine | None:
    """None when OCR cannot run here, which is a degraded import rather than a
    broken one: a scanned page comes back empty and is reported as such."""
    if settings.llm.backend != "ollama":
        logger.info("OCR needs llm.backend = 'ollama'; scanned pages will not be read")
        return None
    from offline_analyzer.ingestion.ocr.ollama_vision import OllamaVisionOcr

    return OllamaVisionOcr(settings.llm, settings.ocr)


def _text_extractor() -> TextExtractor:
    from offline_analyzer.ingestion.extractors.text import PlainTextExtractor

    return PlainTextExtractor()


def _docx_extractor() -> TextExtractor:
    from offline_analyzer.ingestion.extractors.docx import DocxExtractor

    return DocxExtractor()


def _pdf_extractor(settings: Settings, engine: OcrEngine | None) -> TextExtractor:
    from offline_analyzer.ingestion.extractors.pdf import PdfExtractor

    return PdfExtractor(
        ocr_engine=engine if settings.ingestion.ocr_scanned_pdf_pages else None,
        min_chars_per_page=settings.ingestion.min_chars_per_page,
    )


def _pptx_extractor(settings: Settings, engine: OcrEngine | None) -> TextExtractor:
    from offline_analyzer.ingestion.extractors.pptx import PptxExtractor

    return PptxExtractor(ocr_engine=engine if settings.ingestion.ocr_slide_pictures else None)


def _image_extractor(settings: Settings, engine: OcrEngine | None) -> TextExtractor:
    from offline_analyzer.ingestion.extractors.image import ImageExtractor

    return ImageExtractor(ocr_engine=engine, upscale_below_px=settings.ocr.upscale_below_px)


def _pdf_unlocker(settings: Settings, engine: OcrEngine | None) -> UnlockedExtractor:
    """A factory for a PDF extractor carrying one password, so the service can retry
    a locked file without importing an adapter of its own."""

    def unlock(password: str) -> TextExtractor:
        from offline_analyzer.ingestion.extractors.pdf import PdfExtractor

        return PdfExtractor(
            ocr_engine=engine if settings.ingestion.ocr_scanned_pdf_pages else None,
            min_chars_per_page=settings.ingestion.min_chars_per_page,
            password=password,
        )

    return unlock
