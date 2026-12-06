"""How a set of documents relate (services/correlation.py), and how that is scored
against a ground truth (evaluation/correlation.py)."""

from __future__ import annotations

import json
import sqlite3
import struct
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.evaluation.correlation import (
    corpus_id,
    group_purity,
    key_terms,
    neighbour_precision,
    score_answer,
    score_entities,
    score_figures,
)
from offline_analyzer.services.correlation import CorrelationService, group, same_values

#: Two documents about the hubs, one about the farm.
VECTORS = {"d1": [1.0, 0.1, 0.0], "d2": [0.9, 0.2, 0.0], "d3": [0.0, 0.1, 1.0]}


def _library() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE documents (id TEXT PRIMARY KEY, path TEXT, title TEXT);
        CREATE TABLE chunks (seq INTEGER PRIMARY KEY, id TEXT, document_id TEXT, idx INT,
                             text TEXT);
        CREATE TABLE chunk_vectors (chunk_seq INTEGER PRIMARY KEY, embedding BLOB);
        CREATE TABLE entities (id TEXT PRIMARY KEY, entity_type TEXT, canonical_name TEXT);
        CREATE TABLE mentions (id TEXT PRIMARY KEY, entity_id TEXT, document_id TEXT);
        """
    )
    texts = {
        "d1": "Board deck. Tripoli hub opens July 2026. Revenue $14.2M.",
        "d2": "Memo. The Tripoli hub opening moved to September 2026. Revenue 14.2 million.",
        "d3": "Farm report. 340 member farms.",
    }
    for n, (doc, vector) in enumerate(VECTORS.items(), 1):
        conn.execute(
            "INSERT INTO documents VALUES (?, ?, ?)",
            (doc, f"C:/lib/t01-d0{n} x.pptx", f"Document {n}"),
        )
        conn.execute("INSERT INTO chunks VALUES (?, ?, ?, 0, ?)", (n, f"c{n}", doc, texts[doc]))
        conn.execute(
            "INSERT INTO chunk_vectors VALUES (?, ?)", (n, struct.pack(f"{len(vector)}f", *vector))
        )
    conn.execute("INSERT INTO entities VALUES ('e1', 'PERSON', 'Maya Haddad')")
    conn.execute("INSERT INTO entities VALUES ('e2', 'LOCATION', 'Zahle')")
    for n, (entity, doc) in enumerate([("e1", "d1"), ("e1", "d2"), ("e1", "d2"), ("e2", "d3")]):
        conn.execute("INSERT INTO mentions VALUES (?, ?, ?)", (f"m{n}", entity, doc))
    return conn


class _Model:
    name = "scripted"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def chat(self, messages: Sequence[dict[str, str]], **options: Any) -> str:
        prompt = messages[-1]["content"]
        self.prompts.append(prompt)
        if "were all listed as" in prompt:  # one thing, as the quotes say
            lines = [int(line.split(".")[0]) for line in prompt.splitlines() if line[:1].isdigit()]
            return json.dumps({"groups": [{"about": "same", "lines": lines}]})
        if "names given to facts" in prompt:  # no two names merged
            return json.dumps({"groups": []})
        if "Tripoli hub opens July" in prompt:
            facts = [
                {"about": "Tripoli hub opening", "value": "July 2026", "quote": "opens"},
                {"about": "2025 revenue", "value": "$14.2M", "quote": "Revenue"},
            ]
        elif "September" in prompt:
            facts = [
                {"about": "Tripoli hub opening", "value": "September 2026", "quote": "moved"},
                {"about": "2025 revenue", "value": "14.2 million", "quote": "Revenue"},
            ]
        else:
            facts = [{"about": "member farms", "value": "340", "quote": "340"}]
        return json.dumps({"facts": facts})

    def complete(self, prompt: str, **options: Any) -> str:
        return self.chat([{"role": "user", "content": prompt}], **options)

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


def test_documents_about_the_same_thing_are_grouped_by_meaning() -> None:
    conn = _library()
    service = CorrelationService(lambda: conn)
    result = service.analyse(["d1", "d2", "d3"], figures=False)
    assert result.groups == [["d1", "d2"], ["d3"]]
    assert result.related(1)[0][:2] == ("d1", "d2")
    assert result.members[0].name == "t01-d01 x.pptx"


def test_people_named_in_two_documents_are_shared_once() -> None:
    conn = _library()
    shared = CorrelationService(lambda: conn).shared_entities(["d1", "d2", "d3"])
    assert [(s.name, s.documents) for s in shared] == [("Maya Haddad", ["d1", "d2"])]


def test_figures_that_disagree_are_flagged_and_alike_ones_are_not() -> None:
    conn = _library()
    result = CorrelationService(lambda: conn, _Model()).analyse(["d1", "d2", "d3"])  # type: ignore[arg-type]
    by_name = {f.about: f for f in result.figures}
    assert not by_name["Tripoli hub opening"].agree
    assert by_name["2025 revenue"].agree  # $14.2M and 14.2 million are one figure
    assert [f.about for f in result.conflicts()] == ["Tripoli hub opening"]


def test_each_document_is_read_with_the_names_the_earlier_ones_gave_their_facts() -> None:
    conn = _library()
    model = _Model()
    CorrelationService(lambda: conn, model).analyse(["d1", "d2", "d3"])  # type: ignore[arg-type]
    first, second = model.prompts[0], model.prompts[1]
    assert "Other documents" not in first
    assert "- Tripoli hub opening\n" in second and "- 2025 revenue\n" in second


def test_facts_named_alike_are_one_figure_of_one_kind_of_value() -> None:
    facts = {
        "a": [{"about": "2025 system-wide sales", "value": "$8.4M", "quote": "q"}],
        "b": [{"about": "System-wide sales (2025)", "value": "$8.7M", "quote": "q"}],
        "c": [{"about": "2025 system-wide sales", "value": "3 minutes", "quote": "q"}],
        "d": [{"about": "Opening date of the Saida cafe", "value": "May 2026", "quote": "q"}],
        "e": [{"about": "Saida cafe opening date", "value": "31 May 2026", "quote": "q"}],
    }
    figures = CorrelationService(lambda: None).compare(facts, {})
    by_name = {f.about: f for f in figures}
    sales = by_name["2025 system-wide sales"]
    assert [c.document_id for c in sales.claims] == ["a", "b"] and not sales.agree
    assert by_name["Opening date of the Saida cafe"].agree


@pytest.mark.parametrize(
    ("about", "value", "bare"),
    [
        ("Saida cafe opening in May 2026", "May 2026", "Saida cafe opening"),
        (
            "Tripoli hub opening date (14 September 2026)",
            "14 September 2026",
            "Tripoli hub opening date",
        ),
        ("Tripoli hub opening date (other references)", "July 2026", "Tripoli hub opening date"),
        ("Fit-out budget (revised)", "$1.4M", "Fit-out budget"),
        ("System-wide sales (2025)", "$8.4M", "System-wide sales (2025)"),
        ("New jobs (Tripoli)", "26", "New jobs (Tripoli)"),
        ("2025 total revenue", "$14.2M", "2025 total revenue"),
    ],
)
def test_a_facts_name_says_what_it_is_not_its_value(about: str, value: str, bare: str) -> None:
    from offline_analyzer.services.correlation import _bare_name

    assert _bare_name(about, value) == bare


class _Lister(_Model):
    def chat(self, messages: Sequence[dict[str, str]], **options: Any) -> str:
        prompt = messages[-1]["content"]
        self.prompts.append(prompt)
        if "names given to facts" in prompt:
            lines = [line for line in prompt.splitlines() if line[:1].isdigit()]
            saida = [int(line.split(".")[0]) for line in lines if "Saida" in line]
            return json.dumps({"groups": [{"about": "Saida opening", "lines": saida}]})
        return json.dumps(
            {
                "facts": [
                    {"about": "Saida cafe opening in May 2026", "value": "May 2026"},
                    {"about": "Franchise fee refund", "value": "not stated"},
                ]
            }
        )


def test_names_of_one_fact_in_other_words_are_merged_and_unstated_facts_dropped() -> None:
    conn = _library()
    model = _Lister()
    service = CorrelationService(lambda: conn, model)  # type: ignore[arg-type]
    assert service.facts("d1") == [
        {"about": "Saida cafe opening", "value": "May 2026", "quote": ""}
    ]
    facts = {
        "a": [{"about": "Saida cafe opening", "value": "May 2026", "quote": ""}],
        "b": [{"about": "2026 Saida opening date", "value": "19 September 2026", "quote": ""}],
        "c": [{"about": "Zahle opening date", "value": "12 October 2026", "quote": ""}],
    }
    service._confirmed = lambda about, claims, titles: [(about, claims)]  # type: ignore[method-assign]
    (figure,) = service.compare(facts, {})
    assert [c.document_id for c in figure.claims] == ["a", "b"] and not figure.agree


class _Splitter(_Model):
    def chat(self, messages: Sequence[dict[str, str]], **options: Any) -> str:
        self.prompts.append(messages[-1]["content"])
        return json.dumps({"groups": [{"about": "Budget 2026", "lines": [0, 1]}]})


def test_the_model_keeps_only_the_lines_a_disagreement_is_truly_about() -> None:
    facts = {
        "a": [{"about": "budget", "value": "$1.65M", "quote": "asks $1.65M for 2026"}],
        "b": [{"about": "budget", "value": "$1.48M", "quote": "approved $1.48M for 2026"}],
        "c": [{"about": "budget", "value": "$0.9M", "quote": "the 2027 budget"}],
    }
    model = _Splitter()
    (figure,) = CorrelationService(lambda: None, model).compare(facts, {"a": "Deck"})  # type: ignore[arg-type]
    assert [c.document_id for c in figure.claims] == ["a", "b"] and not figure.agree
    assert '0. [Deck] $1.65M -- "asks $1.65M for 2026"' in model.prompts[0]


def test_the_correlation_is_drawn_as_a_report(tmp_path: Path) -> None:
    pytest.importorskip("docx")
    from offline_analyzer.authoring.render import render

    conn = _library()
    service = CorrelationService(lambda: conn, _Model())  # type: ignore[arg-type]
    spec = service.report(service.analyse(["d1", "d2", "d3"]), title="How they relate")
    kinds = [b.type for b in spec.blocks]
    assert kinds[:2] == ["heading", "kpis"] and "callout" in kinds
    done = render(spec, tmp_path / "relate")
    assert done.path.exists() and done.tables >= 3


@pytest.mark.parametrize(
    ("values", "agree"),
    [
        (["$4.2M", "$4.2 million", "4,200,000"], True),
        (["July 2026", "September 2026"], False),
        (["38%", "38 percent"], True),
        (["64 people", "60 people"], False),
        (["Saida", "saida"], True),
        (["14 September 2026", "September 2026"], True),
        (["14 September 2026", "15 September 2026"], False),
        (["$1.48M", "$1.48M, 47% spent by 30 June"], True),
        (["$1.65M (including the $170,000 pilot)", "$1.48M"], False),
    ],
)
def test_values_agree_when_they_say_the_same(values: list[str], agree: bool) -> None:
    assert same_values(values) is agree


def test_grouping_stops_when_no_groups_are_close_enough() -> None:
    similarity = [[1, 0.9, 0.1], [0.9, 1, 0.2], [0.1, 0.2, 1]]
    assert group(["a", "b", "c"], similarity, at=0.5) == [["a", "b"], ["c"]]
    assert group(["a", "b", "c"], similarity, at=0.95) == [["a"], ["b"], ["c"]]


# --- scoring against the truth ------------------------------------------------------------


def test_grouping_is_scored_by_neighbours_and_purity() -> None:
    ids = ["a", "b", "c", "d"]
    topic = {"a": "t1", "b": "t1", "c": "t2", "d": "t2"}
    sim = [[1, 0.9, 0.2, 0.1], [0.9, 1, 0.3, 0.2], [0.2, 0.3, 1, 0.8], [0.1, 0.2, 0.8, 1]]
    assert neighbour_precision(ids, sim, topic) == 1.0
    assert group_purity([["a", "b", "c"], ["d"]], topic) == 0.75


def test_entities_are_scored_by_the_documents_found_and_splits() -> None:
    truth = {
        "entities": [
            {"name": "Maya Haddad", "documents": ["t01-d01", "t01-d02", "t01-d05"]},
            {"name": "Saida", "documents": ["t01-d03"]},  # one document: not scored
            {"name": "Rami Khoury", "documents": ["t01-d04", "t01-d06"]},
        ]
    }
    app = [("Maya Haddad", "PERSON", {"t01-d01"}), ("Haddad", "PERSON", {"t01-d02"})]
    scores = {s.name: s for s in score_entities(truth, app)}
    assert set(scores) == {"Maya Haddad", "Rami Khoury"}
    assert scores["Maya Haddad"].split == 2
    assert scores["Maya Haddad"].recall == pytest.approx(2 / 3)
    assert scores["Rami Khoury"].found == []


def test_a_planted_contradiction_is_found_only_with_both_documents_and_values() -> None:
    truth = {
        "contradictions": [
            {
                "about": "Tripoli opening",
                "claims": [
                    {"document": "t01-d01", "says": "July 2026"},
                    {"document": "t01-d06", "says": "September 2026"},
                ],
            }
        ],
        "shared_facts": [{"value": "$14.2M", "documents": ["t01-d01", "t01-d02"]}],
    }
    flagged = {
        "about": "opening",
        "agree": False,
        "claims": [
            {"document": "t01-d01", "value": "July 2026"},
            {"document": "t01-d06", "value": "September 2026"},
        ],
    }
    alike = {
        "about": "revenue",
        "agree": True,
        "claims": [
            {"document": "t01-d01", "value": "$14.2M"},
            {"document": "t01-d02", "value": "14.2M"},
        ],
    }
    wrong = {
        "about": "staff",
        "agree": False,
        "claims": [{"document": "t01-d01", "value": "64"}, {"document": "t01-d03", "value": "60"}],
    }
    scored = score_figures(truth, [flagged, alike, wrong])
    assert (scored.contradictions_found, scored.flagged, scored.flagged_true) == (1, 2, 1)
    assert scored.shared_found == 1
    assert score_figures(truth, [alike]).contradictions_found == 0
    one_side = {**flagged, "claims": flagged["claims"][:1]}
    other_values = {
        **flagged,
        "claims": [
            {"document": "t01-d01", "value": "June 2026"},
            {"document": "t01-d06", "value": "September 2026"},
        ],
    }
    assert score_figures(truth, [one_side, other_values]).contradictions_found == 0


def test_a_contradiction_is_found_from_two_of_its_documents_and_their_headline_values() -> None:
    truth = {
        "contradictions": [
            {
                "about": "Truck price",
                "claims": [
                    {"document": "t01-d06", "says": "$96,000 per box truck, fixed"},
                    {"document": "t01-d08", "says": "$98,500 per truck, 6 trucks = $591,000"},
                    {"document": "t01-d09", "says": "$96,000 a truck"},
                ],
            }
        ]
    }
    flagged = {
        "about": "box truck price",
        "agree": False,
        "claims": [
            {"document": "t01-d06", "value": "$96,000"},
            {"document": "t01-d08", "value": "$98,500"},
        ],
    }
    assert score_figures(truth, [flagged]).contradictions_found == 1


def test_an_answer_is_right_when_it_holds_the_answers_figures_and_names() -> None:
    question = {
        "question": "When does Tripoli open?",
        "kind": "contradiction",
        "answer": "The board deck says July 2026 but the June memo moved it to "
        "September 2026; Maya Haddad signed the memo.",
        "documents": ["t01-d01", "t01-d06"],
    }
    good = score_answer(
        "t01",
        question,
        "July 2026 in the deck, then September 2026 per Maya Haddad's memo.",
        ["t01-d01", "t01-d06"],
    )
    poor = score_answer("t01", question, "It opens in July 2026.", ["t01-d01"])
    assert good.right and good.cited_all
    assert not poor.right and not poor.cited_all
    assert "Maya Haddad" in key_terms(question["answer"])


def test_library_files_are_traced_back_to_the_corpus_by_name() -> None:
    assert corpus_id("t01-d03 Q3 operations review.pptx") == "t01-d03"
    assert corpus_id("notes.docx") is None


def test_the_dated_facts_of_all_the_documents_make_one_timeline() -> None:
    from offline_analyzer.services.correlation import timeline, when_of

    assert when_of("14 September 2026") == (2026, 9, 14)
    assert when_of("July 2026") == (2026, 7, 0)
    assert when_of("Q1 2027") == (2027, 1, 0)
    assert when_of("$4.6M") is None
    assert when_of("market share 2026") is None
    assert when_of("Sept 2026") == (2026, 9, 0)
    events = timeline(
        {
            "d2": [
                {"about": "Tripoli hub opening", "value": "14 September 2026"},
                {"about": "budget", "value": "$4.6M"},
            ],
            "d1": [
                {"about": "Board approval", "value": "10 March 2026"},
                {"about": "Tripoli hub opening", "value": "July 2026"},
                {"about": "invoice total", "value": "$591,000 (18 May 2026)"},
            ],
            "d3": [{"about": "Opening of the Tripoli hub", "value": "14 Sept 2026"}],
        }
    )
    assert events[0][2] == "Board approval"
    assert [(e[1], e[3]) for e in events] == [
        ("10 March 2026", ["d1"]),
        ("July 2026", ["d1"]),
        ("14 September 2026", ["d2", "d3"]),
    ]


def test_the_report_shows_the_timeline(tmp_path: Path) -> None:
    conn = _library()
    service = CorrelationService(lambda: conn, _Model())  # type: ignore[arg-type]
    spec = service.report(service.analyse(["d1", "d2", "d3"]), title="How they relate")
    assert "timeline" in [b.type for b in spec.blocks]


class _Empty(_Model):
    def chat(self, messages: Sequence[dict[str, str]], **options: Any) -> str:
        self.prompts.append(messages[-1]["content"])
        self.think = options.get("think")
        return json.dumps({"groups": [{"about": "2025 fleet", "lines": []}]})


def test_groups_answered_with_no_lines_keep_the_disagreement() -> None:
    # qwen3:14b thinking first answered groups with no lines; the planted conflicts went.
    facts = {
        "a": [{"about": "Box truck unit price", "value": "$96,000", "quote": "fixed"}],
        "b": [{"about": "Box truck unit price", "value": "$98,500", "quote": "billed"}],
    }
    model = _Empty()
    service = CorrelationService(lambda: None, model)  # type: ignore[arg-type]
    (figure,) = service.compare(facts, {})
    assert [c.value for c in figure.claims] == ["$96,000", "$98,500"] and not figure.agree
    assert model.think is False


def test_a_documents_fact_under_the_name_itself_wins_over_one_merged_into_it() -> None:
    from offline_analyzer.services.correlation import _by_name, _name_key

    facts = {
        "d4": [
            {"about": "Saida hub lease signed date", "value": "28 May 2026", "quote": ""},
            {"about": "Saida hub opening date", "value": "January 2027", "quote": ""},
        ],
        "d1": [{"about": "Saida hub opening date", "value": "January 2027", "quote": ""}],
    }
    aliases = {
        _name_key("Saida hub lease signed date"): _name_key("Saida hub opening date"),
    }
    ((_, claims),) = _by_name(facts, aliases)
    assert {c.document_id: c.value for c in claims} == {"d4": "January 2027", "d1": "January 2027"}
