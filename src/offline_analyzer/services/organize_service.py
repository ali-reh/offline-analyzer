"""Plan, apply and undo folder reorganisation (OA-22).

`plan()` only reads. `apply()` writes a log row before every file operation and marks
it done after, so a run killed half way still says which files reached the disk.
`undo_last()` reads that log back, newest first, and never overwrites anything: a
file it cannot put back safely is reported and left where it is.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from offline_analyzer.analysis.organizer import build_plan, with_category
from offline_analyzer.core.models import (
    ApplyReport,
    FileMove,
    MoveStatus,
    OrganizePlan,
    OrganizeStrategy,
    PlanItem,
    PlanItemStatus,
    SkippedFile,
    UndoReport,
)
from offline_analyzer.core.ports import DocumentRepository, FileMoveRepository

logger = logging.getLogger(__name__)


class OrganizeService:
    def __init__(
        self,
        *,
        documents: DocumentRepository,
        moves: FileMoveRepository,
        base: Path,
        exists: Callable[[Path], bool] = Path.exists,
        low_confidence: float = 0.6,
    ) -> None:
        self._documents = documents
        #: Below this a row's category is a guess (summary.min_category_confidence):
        #: the screen makes those rows stand out.
        self.low_confidence = low_confidence
        self._moves = moves
        self._base = base
        # What planning believes is on disk. The disk, except for the UI's demo
        # library, whose files are described rather than present.
        self._exists = exists

    @property
    def base(self) -> Path:
        return self._base

    @base.setter
    def base(self, base: Path) -> None:
        """Another data folder chosen in Settings: plans from now on go under it."""
        self._base = base

    # --- plan ---------------------------------------------------------------

    def plan(self, base: Path | None = None) -> OrganizePlan:
        """Propose a destination for every document. Writes nothing, anywhere."""
        entries = []
        for document in self._documents.list_all():
            summary = self._documents.get_summary(document.id)
            entries.append((document, summary.confidence if summary else None))

        plan = build_plan(entries, base=base or self._base, exists=self._exists)

        # A copy leaves the original where it was, so without this the next plan
        # would propose copying it again as "name (2)". A move needs no check: the
        # library's path already is the destination, which build_plan skips.
        placed = {
            document_id
            for document_id, destination in self._moves.placed_destinations().items()
            if destination.exists()
        }
        plan.items = [
            _skip(item, "already organized")
            if item.document_id in placed and item.status is not PlanItemStatus.SKIPPED
            else item
            for item in plan.items
        ]
        return plan

    def recategorize(self, plan: OrganizePlan, document_id: str, category: str) -> OrganizePlan:
        """The plan with one row filed under another category. Writes nothing: the
        category reaches the library only if that row is applied."""
        return with_category(plan, document_id, category, exists=self._exists)

    def can_undo(self) -> bool:
        return self._moves.last_applied_run() is not None

    def finalize(self) -> int:
        """Done: the organized files stay where they are, for good. Every run so far
        becomes final, so Undo last run has nothing to take back. The file count."""
        return self._moves.finalize(datetime.now(UTC))

    # --- apply --------------------------------------------------------------

    def apply(self, plan: OrganizePlan, strategy: OrganizeStrategy) -> ApplyReport:
        """Copy or move every row of `plan` that is not skipped, as one undoable run."""
        report = ApplyReport(run_id=uuid4().hex)
        for item in plan.ready:
            reason = self._apply_one(report, item, strategy)
            if reason is not None:
                report.skipped.append(SkippedFile(document_id=item.document_id, reason=reason))
        logger.info(
            "Organize run %s: %d placed, %d skipped",
            report.run_id,
            len(report.placed),
            len(report.skipped),
        )
        return report

    def _apply_one(
        self, report: ApplyReport, item: PlanItem, strategy: OrganizeStrategy
    ) -> str | None:
        """Place one file. Returns why it was skipped, or None when it was placed."""
        destination = item.destination
        if destination is None:  # plan.ready never yields one, but the type allows it
            return "no destination"
        # The disk may have changed since the plan was shown. Checked again here,
        # because a plan is only a proposal and nothing is ever overwritten.
        if destination.exists():
            return "destination taken since planning"
        if not item.source.exists():
            return "file not found"
        document = self._documents.get(item.document_id)
        if document is None:
            return "no longer in the library"

        try:
            move = FileMove(
                run_id=report.run_id,
                document_id=item.document_id,
                source=item.source,
                destination=destination,
                strategy=strategy,
                sha256=_sha256(item.source),
            )
            # Logged before the operation: if the process dies during the copy, the
            # pending row still tells undo that this file may be on the disk.
            self._moves.record(move)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if strategy is OrganizeStrategy.COPY:
                shutil.copy2(item.source, destination)  # copy2 keeps the modified time
            else:
                shutil.move(item.source, destination)
            # The library follows the file: where it now is (a move), and a category
            # a person changed in the plan -- or the next plan would file it back.
            update: dict[str, object] = {}
            if strategy is OrganizeStrategy.MOVE:
                update["path"] = destination
            if item.category and item.category != document.category:
                update["category"] = item.category
            if update:
                self._documents.upsert(document.model_copy(update=update))
                self._documents.touch(document.id)
            self._moves.mark_done(report.run_id, item.document_id)
        except OSError as exc:
            logger.warning("Could not %s %s: %s", strategy.value, item.source, exc)
            return f"could not {strategy.value}: {exc}"

        report.placed.append(move.model_copy(update={"status": MoveStatus.DONE}))
        return None

    # --- undo ---------------------------------------------------------------

    def undo_last(self) -> UndoReport:
        """Reverse the newest run that is still applied, newest file first."""
        run_id = self._moves.last_applied_run()
        if run_id is None:
            return UndoReport()

        report = UndoReport(run_id=run_id)
        now = datetime.now(UTC)
        for move in reversed(self._moves.moves_in_run(run_id)):
            if move.undone_at is not None:
                continue
            try:
                reason = self._undo_one(move)
            except OSError as exc:
                logger.warning("Could not restore %s: %s", move.destination, exc)
                reason = f"could not restore: {exc}"
            if reason is None:
                self._moves.mark_undone(run_id, move.document_id, now)
                report.restored.append(move)
                _remove_empty_folders(move.destination)
            else:
                report.skipped.append(SkippedFile(document_id=move.document_id, reason=reason))
        return report

    def _undo_one(self, move: FileMove) -> str | None:
        """Reverse one file. Returns why it was left alone, or None when reversed."""
        if move.strategy is OrganizeStrategy.COPY:
            if not move.destination.exists():
                return None  # already gone, or a pending copy that never happened
            if _sha256(move.destination) != move.sha256:
                return "edited since it was organized; kept"
            move.destination.unlink()
            return None

        if not move.destination.exists():
            if move.status is MoveStatus.PENDING:
                return None  # the move never happened, so there is nothing to put back
            return "no longer where it was moved to"
        if move.source.exists():
            return "original location is taken; nothing was overwritten"
        move.source.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(move.destination, move.source)
        document = self._documents.get(move.document_id)
        if document is not None:
            self._documents.upsert(document.model_copy(update={"path": move.source}))
            self._documents.touch(document.id)
        return None


def _skip(item: PlanItem, reason: str) -> PlanItem:
    return item.model_copy(
        update={"status": PlanItemStatus.SKIPPED, "destination": None, "reason": reason}
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _remove_empty_folders(destination: Path) -> None:
    """Remove the year and category folders a run left empty.

    Destinations are always <base>/<category>/<year>/<name>, so at most those two
    levels are removed, and the base itself never is.
    """
    for folder in (destination.parent, destination.parent.parent):
        try:
            folder.rmdir()  # only succeeds when empty
        except OSError:
            return
