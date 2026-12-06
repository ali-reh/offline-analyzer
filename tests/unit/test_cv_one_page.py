# ruff: noqa: E501 -- test data, one record a line
"""A one-page CV with a lot in it (Ali, 2026-11-09: "create me a cv one page with a lot of
content and the model should still be able to fit it into 1 page")."""

from __future__ import annotations

from pathlib import Path

from docx import Document

from offline_analyzer.builder import library
from offline_analyzer.builder.fill import filled
from offline_analyzer.builder.fit import fit
from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.render import write_docx
from offline_analyzer.builder.rules import pages_asked
from offline_analyzer.builder.service import DocumentBuilder, _asked
from tests.builder_support import ScriptedModel

JOBS = [
    {"title": f"Engineer {n}", "company": f"Company {n}", "location": "Beirut",
     "dates": f"{2010 + n} - {2011 + n}",
     "achievements": [f"Built system number {n} for many users", "Short point", "Another short one"]}
    for n in range(6)
]  # fmt: skip
PROJECTS = [
    {
        "project": f"Project {n}",
        "description": f"A tool for job {n}",
        "details": ["React", "10k users"],
    }
    for n in range(5)
]


def test_a_one_page_cv_asked_in_a_longer_sentence_is_read() -> None:
    assert pages_asked("create me a one page cv with a lot of content") == 1
    assert pages_asked("write a two-page report about solar energy") == 2
    assert pages_asked("add one page of references") is None


def test_the_cv_template_has_projects_and_grouped_skills() -> None:
    template = library.load("cv")
    assert "projects" in [s.id for s in template.sections]
    assert "group" in template.hints["skills"]


def test_the_language_is_the_requests_not_the_notes() -> None:
    assert _asked("make me a one page cv\n\nNotes:\nLanguages: Arabic (native)") == (
        "make me a one page cv"
    )


def test_compact_entries_put_the_place_and_short_points_on_one_line(tmp_path: Path) -> None:
    state = filled(
        library.load("cv"), {"full_name": "Rami", "experience": JOBS[:1], "projects": PROJECTS[:1]}
    )
    state.typography.compact_entries = True
    path = write_docx(state, tmp_path / "cv.docx")
    lines = [p.text for p in Document(str(path)).paragraphs if p.text.strip()]
    assert any(line.startswith("Engineer 0, Company 0 \u2014 Beirut") for line in lines)
    assert "A tool for job 0 \u00b7 React \u00b7 10k users" in lines
    assert "Beirut" not in lines  # no line of its own


def test_a_full_cv_is_fitted_on_one_page_with_nothing_left_out() -> None:
    state = filled(
        library.load("cv"),
        {"full_name": "Rami", "summary": "Engineer. " * 30, "experience": JOBS, "projects": PROJECTS,
         "skills": ["Languages: Python, Go", "Cloud: AWS, Kubernetes"]},
    )  # fmt: skip
    counter = EstimatedPages()
    assert counter.pages(state) > 1
    fitted, report = fit(state, 1, counter)
    assert report.after == 1, report.summary()
    assert fitted.typography.compact_entries
    words = " ".join(state.texts())
    assert all(
        w in " ".join(fitted.texts()) for w in ("Engineer 5", "Project 4", "Another short one")
    )
    assert len(" ".join(fitted.texts())) == len(words)


def test_making_a_one_page_cv_fits_it(tmp_path: Path) -> None:
    values = {"full_name": "Rami Khoury", "summary": "Engineer. " * 30, "experience": JOBS,
              "projects": PROJECTS}  # fmt: skip
    model = ScriptedModel(lambda prompt: values if "full_name" in prompt else {})
    builder = DocumentBuilder(model, counter=EstimatedPages())  # type: ignore[arg-type]
    notes = (
        "Rami Khoury, engineer. "
        + " ".join(
            f"Engineer {j['title']} at {j['company']}, Beirut, {j['dates']}: "
            + "; ".join(j["achievements"])
            for j in JOBS
        )
        + " "
        + " ".join(f"{p['project']}: {p['description']}, React, 10k users." for p in PROJECTS)
    )
    result = builder.make_document(f"create me a one page cv\n\nNotes:\n{notes}", tmp_path, "docx")
    state = builder.state(result.path)
    assert state.page_target == 1 and EstimatedPages().pages(state) == 1
    assert "1 page" in result.reply


def test_a_cv_with_fake_content_is_a_whole_sample(tmp_path: Path) -> None:
    def reply(prompt: str) -> object:
        if "NOTES" in prompt:
            return {
                "notes": "Maya Saad, maya@example.com, +961 70 000 000, Beirut. "
                + "Data analyst at Byblos Bank 2020-2024, cut report time by 40%. " * 6
            }
        if "full_name" in prompt:
            return {"full_name": "Maya Saad", "email": "maya@example.com", "phone": "+961 70 000 000",
                    "location": "Beirut", "experience": [{"title": "Data analyst", "company": "Byblos Bank",
                    "dates": "2020-2024", "achievements": ["cut report time by 40%"]}]}  # fmt: skip
        return {}

    model = ScriptedModel(reply)
    builder = DocumentBuilder(model, counter=EstimatedPages())  # type: ignore[arg-type]
    request = "make me a cv filled with fake content so i can make a one that looks like it alone"
    assert builder.is_sample(request)
    result = builder.make_document(request, tmp_path, "docx")
    lines = [p.text for p in Document(str(result.path)).paragraphs if p.text.strip()]
    assert lines[0] == "Maya Saad" and "maya@example.com" in lines[1]
    assert "sample" in result.reply and "made-up" in result.reply
    assert not builder.is_sample("make me a cv with my details: Ali Darwish")
