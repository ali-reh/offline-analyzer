"""What every saved answer did, written out as training files (trainplan.md Phase 8).

Phase 6 keeps it in chat_signals and chat_signal_passages, Phase 7 adds a person's
thumbs; a training run reads files, one example to a line. Four of them, one for each
part of the app that could learn from them:

route.jsonl      the question as routed and the router's call -- a weak label, the
                 router's own, so its rating comes with it -- and the evaluation
                 set's questions with a known route, as gold labels
rewrite.jsonl    a follow-up, the conversation before it, and what it was rewritten to
retrieval.jsonl  what was searched for, the passages the answer cited (positives) and
                 those it was given and did not cite (hard negatives)
answer.jsonl     the whole answer, marked trainable: false, with the reason -- so
                 nobody tries (trainplan.md section 1)

Every line says where it came from (`source`), how it was rated (`rating`: 1, -1 or
null), the model and the prompts' digests, so a training run can choose what to
trust. Read-only on the database; the files are written fresh each time.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from offline_analyzer.evaluation.questions import Question
from offline_analyzer.storage.sqlite.database import Database

FILES = ("route", "rewrite", "retrieval", "answer")

#: Why answer.jsonl is not for training on this machine (trainplan.md section 1).
NOT_TRAINABLE = (
    "The answer path serves about 10,500 tokens -- passages, prompt and a 2048-token "
    "answer -- and 4-bit QLoRA on a 12 GB card trains about 2048. Training at 2048 "
    "and serving at 10,500 teaches behaviour in a shape the model never meets."
)


def export_dataset(
    database: Database,
    out_dir: Path,
    *,
    rated_only: bool = False,
    gold: Sequence[Question] = (),
) -> dict[str, int]:
    """Write the four files to `out_dir`; returns how many lines each got.

    `rated_only` keeps only answers a person rated. `gold` is the evaluation set,
    whose questions with a `route` are known routes for route.jsonl.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    lines: dict[str, list[dict[str, Any]]] = {name: [] for name in FILES}
    connection = database.connection
    where = "WHERE s.rating IS NOT NULL" if rated_only else ""
    recording = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chat_signals'"
    ).fetchone()
    # A library the app has not opened since Phase 6 has no record yet -- not an error,
    # and not a reason to change its schema from an export.
    signals = (
        []
        if recording is None
        else connection.execute(
            f"""
        SELECT s.*, m.session_id AS session_id, m.content AS answer
        FROM chat_signals s
        JOIN chat_messages m ON m.seq = s.message_seq
        {where}
        ORDER BY s.message_seq
        """
        ).fetchall()
    )
    for signal in signals:
        passages = connection.execute(
            "SELECT * FROM chat_signal_passages WHERE message_seq = ? ORDER BY n",
            (signal["message_seq"],),
        ).fetchall()
        common = {
            "source": "chat",
            "rating": signal["rating"],
            "model": signal["model"],
            "prompts": json.loads(signal["prompts"]),
        }
        searched = signal["rewritten"] or signal["question"]
        lines["route"].append(
            {
                **common,
                "question": searched,
                "intent": signal["intent"],
                "subject": signal["route_subject"],
                "label": "router",
            }
        )
        if signal["rewritten"]:
            lines["rewrite"].append(
                {
                    **common,
                    "conversation": _before(database, signal["session_id"], signal["message_seq"]),
                    "question": signal["question"],
                    "rewritten": signal["rewritten"],
                }
            )
        cited = [_passage(p) for p in passages if p["cited"]]
        if signal["answer_path"] == "document" and cited:
            lines["retrieval"].append(
                {
                    **common,
                    "query": searched,
                    "positives": cited,
                    "hard_negatives": [_passage(p) for p in passages if not p["cited"]],
                }
            )
        lines["answer"].append(
            {
                **common,
                "question": signal["question"],
                "passages": [_passage(p) for p in passages],
                "answer": signal["answer"],
                "trainable": False,
                "reason": NOT_TRAINABLE,
            }
        )
    lines["route"].extend(
        {
            "source": "eval",
            "rating": None,
            "question": question.question,
            "intent": question.route,
            "subject": None,
            "label": "gold",
        }
        for question in gold
        if question.route
    )
    for name, rows in lines.items():
        _write(out_dir / f"{name}.jsonl", rows)
    return {name: len(rows) for name, rows in lines.items()}


def _before(database: Database, session_id: str, answer_seq: int) -> list[dict[str, str]]:
    """The conversation a follow-up was asked in: the session's messages before its
    question, which is the last one before the answer."""
    rows = database.connection.execute(
        "SELECT role, content FROM chat_messages WHERE session_id = ? AND seq < ? ORDER BY seq",
        (session_id, answer_seq),
    ).fetchall()
    turns = [{"role": row["role"], "content": row["content"]} for row in rows]
    return turns[:-1] if turns and turns[-1]["role"] == "user" else turns


def _passage(row: Any) -> dict[str, Any]:
    return {
        "text": row["text"],
        "document": row["title"],
        "pages": [row["page_start"], row["page_end"]],
        "similarity": row["similarity"],
    }


def _write(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    # ensure_ascii off: an Arabic question stays readable in the file it is in.
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
