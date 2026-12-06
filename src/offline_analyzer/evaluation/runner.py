"""Running the set: the corpus ingested once into a cache, then every question asked.

Embedding the corpus takes far longer than asking the questions, so the cache is
reused between runs; `prepare(rebuild=True)` starts over.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import ChatAnswer, ChatTrace
from offline_analyzer.core.ports import ChatMessage
from offline_analyzer.evaluation.questions import DOCUMENTS, Question
from offline_analyzer.evaluation.scoring import Outcome

CACHE = Path(tempfile.gettempdir()) / "offline-analyzer-chat-eval"


def prepare(settings: Settings, *, rebuild: bool) -> Any:
    """Ingest the corpus once, then hand back a container pointed at it."""
    if rebuild and CACHE.exists():
        shutil.rmtree(CACHE, ignore_errors=True)
    settings.app.data_dir = CACHE
    container = build_container(settings)
    if container.chat is None:
        raise SystemExit(
            "Ask is not available: no chat model. Start Ollama, or set [llm] to a "
            "backend with weights on this machine."
        )
    stored = {d.title for d in container.documents.list_all()}
    expected = {p.stem for p in DOCUMENTS.iterdir() if p.is_file()}
    if not expected <= stored:
        print(f"Ingesting {len(expected)} documents into {CACHE} ...", file=sys.stderr)
        report = container.ingest.ingest(DOCUMENTS)
        failed = [o.path.name for o in report.failed]
        if failed:
            raise SystemExit(f"Could not ingest: {', '.join(failed)}")
    return container


def run(container: Any, questions: list[Question], top_k: int) -> list[Outcome]:
    chat = container.chat
    outcomes: list[Outcome] = []
    #: Each question and its answer, for the follow-ups that come after it.
    turns: dict[str, list[ChatMessage]] = {}
    for question in questions:
        # A follow-up is asked in the conversation of the question it follows, as a
        # person would ask it: "who else?" right after "who is the tenant?".
        history = turns.get(question.follows, []) if question.follows else []
        # The trace says what the answer did: the route it took, for the route check,
        # what a follow-up was rewritten to, and what each call cost, for the latency.
        trace = ChatTrace()
        answer: ChatAnswer = chat.ask(question.question, history=history, trace=trace)
        turns[question.id] = [
            {"role": "user", "content": question.question},
            {"role": "assistant", "content": answer.text},
        ]
        # Retrieval is measured on its own, so a miss can be told from a model that
        # was given the right passage and still answered badly -- with what was really
        # searched for, which for a follow-up is its rewritten form.
        retrieved = chat._retriever.retrieve(
            trace.rewritten or question.question,
            None,
            budget_tokens=container.settings.chat.context_tokens,
        )
        outcomes.append(
            Outcome(
                question=question,
                answer=answer.text,
                retrieved=list(retrieved)[:top_k],
                cited=list(answer.citations),
                trace=trace,
            )
        )
        print(".", end="", flush=True, file=sys.stderr)
    print(file=sys.stderr)
    return outcomes


def run_again(
    container: Any, wanted: list[Question], every: list[Question], top_k: int
) -> list[Outcome]:
    """Ask `wanted` again, for the gate's retries. A follow-up is asked after the
    question it follows, as in the full run, or it would be asked with no
    conversation at all; only the wanted ones' outcomes come back."""
    by_id = {question.id: question for question in every}
    asked: list[Question] = []
    for question in wanted:
        chain = [question]
        while chain[0].follows is not None and chain[0].follows in by_id:
            chain.insert(0, by_id[chain[0].follows])
        asked.extend(q for q in chain if q not in asked)
    keep = {question.id for question in wanted}
    return [outcome for outcome in run(container, asked, top_k) if outcome.question.id in keep]
