"""Measuring Ask against a fixed question set (OA Task 10; trainplan.md, Phase 2).

questions  the set, and where its fixtures live
checks     the ways answers have actually gone wrong, one answer at a time
scoring    what each answer got right, and the totals -- pure, no model
runner     the corpus ingested once into a cache, and every question asked
report     the table and the list of misses, for a person

`scripts/eval_chat.py` is the command line over these. They live in the package so
what comes next -- per-question checks, the regression gate, the dataset exporter,
comparing models -- reads the same `Question` and scores the same way.

`runner` is not imported here: it pulls in the whole container, which scoring a
saved run never needs.
"""

from offline_analyzer.evaluation.checks import Check, check_answer
from offline_analyzer.evaluation.questions import DOCUMENTS, QUESTIONS, Question, load_questions
from offline_analyzer.evaluation.scoring import Metrics, Outcome, measure, went_wrong, why

__all__ = [
    "DOCUMENTS",
    "QUESTIONS",
    "Check",
    "Metrics",
    "Outcome",
    "Question",
    "check_answer",
    "load_questions",
    "measure",
    "went_wrong",
    "why",
]
