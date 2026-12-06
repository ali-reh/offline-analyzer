"""The stages a document goes through, and the order they run in.

A stage is a named unit of work the runner can record, retry and resume. The runner
only needs to know what to call and what to write in the jobs table, so the work
itself arrives as a plain callable from the composition root: that keeps the runner
free of every adapter the real stages will eventually pull in, and lets a test drive
it with functions that do nothing at all.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from offline_analyzer.core.models import Document, DocumentStatus


class Stage(StrEnum):
    EXTRACT = "extract"
    CHUNK = "chunk"
    INDEX = "index"
    SUMMARIZE = "summarize"
    ENTITIES = "entities"


# Indexing runs before summarising even though neither needs the other's output:
# search starts working as soon as the chunks land, instead of queueing behind the
# slowest stage in the pipeline. The names are persisted in jobs.stage, so changing
# one is a migration, not a rename.
STAGE_ORDER: tuple[Stage, ...] = (
    Stage.EXTRACT,
    Stage.CHUNK,
    Stage.INDEX,
    Stage.SUMMARIZE,
    Stage.ENTITIES,
)

StageFunction = Callable[[Document], None]

_COMPLETION_STATUS: dict[Stage, DocumentStatus] = {
    Stage.EXTRACT: DocumentStatus.EXTRACTED,
    Stage.CHUNK: DocumentStatus.CHUNKED,
    Stage.INDEX: DocumentStatus.INDEXED,
    Stage.SUMMARIZE: DocumentStatus.SUMMARIZED,
    Stage.ENTITIES: DocumentStatus.ENTITIES_EXTRACTED,
}


@dataclass(frozen=True, slots=True)
class StageDefinition:
    stage: Stage
    run: StageFunction
    # Where the document stands once this stage is done. Written as each stage
    # finishes rather than at the end of the run, so a cancelled or crashed run
    # still says how far every document got.
    completes_with: DocumentStatus


def build_pipeline(
    *,
    extract: StageFunction,
    chunk: StageFunction,
    index: StageFunction | None = None,
    summarize: StageFunction | None = None,
    entities: StageFunction | None = None,
) -> list[StageDefinition]:
    """Assemble the stages this run actually has, in STAGE_ORDER.

    Everything past chunking is optional, and a None here is a configuration choice
    rather than a wiring bug: `ingest --no-summarize`, a machine with graph.enabled
    off, or a build where search indexing is not implemented yet. Extract and chunk
    are required -- a run that does neither has nothing to record.
    """
    supplied: dict[Stage, StageFunction | None] = {
        Stage.EXTRACT: extract,
        Stage.CHUNK: chunk,
        Stage.INDEX: index,
        Stage.SUMMARIZE: summarize,
        Stage.ENTITIES: entities,
    }
    return [
        StageDefinition(stage=stage, run=function, completes_with=_COMPLETION_STATUS[stage])
        for stage in STAGE_ORDER
        if (function := supplied[stage]) is not None
    ]
