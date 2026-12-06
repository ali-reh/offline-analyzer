"""Scoring a made document against the reference made from the same brief."""

from __future__ import annotations

import json
from pathlib import Path

from offline_analyzer.authoring.spec import Block, Chart, DocumentSpec, Series, Slide, Table
from offline_analyzer.evaluation.documents import (
    CorpusDoc,
    fact_found,
    load_corpus,
    score,
    shape,
    summary,
)

REFERENCE = DocumentSpec(
    format="pptx",
    kind="deck",
    title="Revenue up 22% to $14.2M",
    organization="Cedar Logistics",
    slides=[
        Slide(layout="kpis", title="2025", kpis=[{"value": "$14.2M", "label": "Revenue"}]),  # type: ignore[list-item]
        Slide(
            layout="chart",
            title="Beirut leads",
            chart=Chart(categories=["Beirut", "North"], series=[Series(values=[6.0, 1.9])]),
        ),
        Slide(layout="table", title="Budget", table=Table(columns=["A"], rows=[["Total"]])),
        Slide(layout="closing", title="Asks", bullets=["Approve $4.6M, Maya Haddad"]),
    ],
)
DOC = CorpusDoc(
    id="t01-d01",
    topic="t01",
    brief="...",
    facts=["$14.2M", "22%", "Maya Haddad", "$4.6M", "Cedar Logistics"],
    spec=REFERENCE,
    path=Path("t01-d01.json"),
)


def test_facts_are_found_word_for_word_or_by_their_numbers_and_names() -> None:
    text = "Revenue reached 14.2 ($M) in 2025, said MAYA haddad, coo"
    assert fact_found("$14.2M", text)
    assert fact_found("Maya Haddad", text)
    assert not fact_found("$4.6M", text)
    assert not fact_found("Tripoli hub", text)


def test_the_reference_scores_full_marks_against_itself() -> None:
    result = score(DOC, REFERENCE)
    assert result.total == 100
    assert result.facts_found == 5


def test_a_thinner_document_loses_points_where_it_is_thinner() -> None:
    thin = DocumentSpec(
        format="pptx",
        title="Revenue",
        slides=[Slide(layout="bullets", title="Revenue", bullets=["$14.2M, up 22%"])],
    )
    result = score(DOC, thin, invented=["99"], warnings=["text does not fit: slide 2"])
    assert result.facts_found == 2
    assert result.visuals == 0
    assert result.clean == 15 - 3 - 1.5
    assert result.total < 50


def test_a_document_that_failed_scores_zero_with_its_error() -> None:
    result = score(DOC, None, error="ValueError: no JSON")
    assert result.total == 0 and result.error.startswith("ValueError")
    totals = summary([result, score(DOC, REFERENCE)])
    assert totals["failed"] == 1 and totals["score"] == 50.0


def test_shape_counts_blocks_and_their_kinds() -> None:
    doc = DocumentSpec(
        format="docx",
        blocks=[
            Block(type="heading", text="A"),
            Block(type="paragraph", text="b"),
            Block(type="kpis", kpis=[{"value": "1", "label": "x"}]),  # type: ignore[list-item]
        ],
    )
    counted = shape(doc)
    assert (counted.units, counted.charts, counted.visuals, counted.kinds) == (3, 0, 1, 3)


def test_the_corpus_is_read_by_topic_and_id(tmp_path: Path) -> None:
    for topic, number in (("t01", 1), ("t01", 2), ("t02", 1)):
        folder = tmp_path / topic
        folder.mkdir(exist_ok=True)
        doc_id = f"{topic}-d{number:02d}"
        (folder / f"{doc_id}.json").write_text(
            json.dumps(
                {"id": doc_id, "brief": "b", "facts": ["x"], "spec": REFERENCE.model_dump()}
            ),
            encoding="utf-8",
        )
    (tmp_path / "t01" / "truth.json").write_text("{}", encoding="utf-8")
    assert [d.id for d in load_corpus(tmp_path)] == ["t01-d01", "t01-d02", "t02-d01"]
    assert [d.id for d in load_corpus(tmp_path, topics=["t02"])] == ["t02-d01"]
    assert [d.id for d in load_corpus(tmp_path, ids=["t01-d02"])] == ["t01-d02"]
