"""Source traceability (TF23): every value says where it came from, a found one opens
at its page with its words marked, and a value with no source is plainly marked
"No source" -- never shown like a verified fact."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    ExtractedPage,
    ExtractionResult,
    FieldStatus,
    FieldValue,
)

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
NOTE = "Nadia Karam lives in\nTripoli, Lebanon. Phone 01 234 567."


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def _found(app: Container, project_id: str, key: str, value: str, quote: str) -> None:
    source = app.projects.open(project_id).sources[0]
    app.projects._projects.set_value(
        project_id,
        FieldValue(
            key=key,
            value=value,
            status=FieldStatus.FOUND,
            source_id=source.id,
            page=source.pages[0].number,
            quote=quote,
        ),
    )


def test_a_found_value_traces_to_its_words_on_the_page(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.add_text(project.id, NOTE, name="Note from Nadia")
    _found(app, project.id, "city", "Tripoli", "Tripoli, Lebanon")

    trace = app.projects.trace(project.id, "city")

    assert (trace.origin, trace.source_name, trace.page) == ("found", "Note from Nadia", 1)
    assert trace.span is not None
    assert trace.page_text[trace.span[0] : trace.span[1]] == "Tripoli, Lebanon"
    assert trace.file is None  # pasted text has no file


def test_a_quote_with_other_line_breaks_is_still_found(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.add_text(project.id, NOTE)
    _found(app, project.id, "full_name", "Nadia Karam", "nadia karam lives in Tripoli")

    trace = app.projects.trace(project.id, "full_name")

    assert trace.span is not None
    assert trace.page_text[trace.span[0] : trace.span[1]] == "Nadia Karam lives in\nTripoli"


def test_values_with_no_source_say_so(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects.set_value(project.id, "city", "Tripoli")
    app.projects._projects.set_value(
        project.id,
        FieldValue(key="phone", status=FieldStatus.UNCERTAIN, candidates=["1", "2"]),
    )

    assert app.projects.trace(project.id, "city").origin == "yours"
    assert app.projects.trace(project.id, "phone").origin == "disagree"
    assert app.projects.trace(project.id, "email").origin == "missing"
    with pytest.raises(KeyError):
        app.projects.trace(project.id, "nope")


def test_a_file_source_can_be_opened(app: Container, tmp_path: Path) -> None:
    project = app.projects.start("CV").project
    app.projects._read_source = lambda _path: ExtractionResult(  # type: ignore[assignment]
        pages=[ExtractedPage(number=1, text=NOTE)]
    )
    notes = tmp_path / "notes.txt"
    notes.write_text(NOTE, encoding="utf-8")
    app.projects.add_files(project.id, [notes])
    _found(app, project.id, "city", "Tripoli", "Tripoli")

    trace = app.projects.trace(project.id, "city")

    assert trace.file is not None and trace.file.exists() and trace.file.read_text() == NOTE


# --- in the window ----------------------------------------------------------------------

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
