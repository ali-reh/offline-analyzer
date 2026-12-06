"""Fill projects (TF8) on the real container: starting one, giving it sources,
setting values by hand, and finding it all again after the app is closed."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import (
    ModelNotAvailableError,
    ProjectNotFoundError,
    UnsupportedFileTypeError,
)
from offline_analyzer.core.models import FieldStatus, FieldValue, SourceKind
from offline_analyzer.services.field_extraction import FieldExtractor
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
SOURCES = TEMPLATES / "sources"


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_project_is_pinned_to_the_templates_latest_version(app: Container) -> None:
    started = app.projects.start("CV")

    project = started.project
    assert (project.name, project.template_version, started.dropped) == ("CV", 1, [])
    assert {f.key for f in app.projects.fields(project)} >= {"full_name", "phone", "experience"}
    app.templates.add_version("CV", TEMPLATES / "cv_classic.docx")
    assert app.projects.open(project.id).template_version == 1  # a later edit does not move it


def test_a_flat_pdf_template_is_kept_but_not_filled(app: Container) -> None:
    # A PDF with form fields is filled since TF33 (test_pdf_forms.py); one with its
    # blanks drawn as text stays a reference (D1).
    app.templates.add(TEMPLATES / "flat_application.pdf", name="Course form")

    with pytest.raises(
        UnsupportedFileTypeError, match="only DOCX templates and PDF forms are filled"
    ):
        app.projects.start("Course form")


def test_sources_are_copied_in_and_read_and_one_that_fails_does_not_stop_the_rest(
    app: Container, fixtures_dir: Path, tmp_path: Path, settings: Settings
) -> None:
    project = app.projects.start("CV").project
    odd = tmp_path / "notes.xyz"
    odd.write_text("Name: Maya", encoding="utf-8")
    old_cv = SOURCES / "cv_modern" / "old_cv.pdf"
    before = _sha(old_cv)

    added = app.projects.add_files(
        project.id,
        [
            old_cv,
            fixtures_dir / "protected.pdf",
            odd,
            SOURCES / "cv_modern" / "notes.txt",
            tmp_path / "gone.pdf",
        ],
    )

    by_name = {source.name: source for source in added}
    assert [p.number for p in by_name["old_cv.pdf"].pages] == [1, 2]
    assert "EDUCATION" in by_name["old_cv.pdf"].pages[1].text
    assert "2026" in by_name["notes.txt"].pages[0].text
    assert by_name["protected.pdf"].error == "protected.pdf is password-protected"
    assert by_name["notes.xyz"].error == "There is no reader for .xyz files"
    assert by_name["gone.pdf"].error is not None and "gone.pdf" in by_name["gone.pdf"].error
    copy = settings.paths.data / by_name["old_cv.pdf"].path  # type: ignore[operator]
    assert copy.is_relative_to(settings.paths.data / "projects" / project.id)
    assert _sha(copy) == _sha(old_cv) == before  # read, never changed
    # Extracted for the project only, never imported into the library (D4).
    assert app.documents.list_all() == []


def test_pasted_text_is_a_source_of_its_own(app: Container) -> None:
    project = app.projects.start("CV").project

    pasted = app.projects.add_text(project.id, "  My phone is +961 70 555 300  ", name="From chat")

    assert (pasted.kind, pasted.name, pasted.path) == (SourceKind.PASTED, "From chat", None)
    assert pasted.pages[0].text == "My phone is +961 70 555 300"
    with pytest.raises(ValueError, match="no text"):
        app.projects.add_text(project.id, "   ")


def test_a_value_typed_by_hand_takes_the_shape_of_its_field(app: Container) -> None:
    project = app.projects.start("CV").project

    city = app.projects.set_value(project.id, "city", "  Beirut ")
    rows = [{"job_title": "Junior Developer", "company": "Northwind Labs"}]
    jobs = app.projects.set_value(project.id, "experience", rows)

    assert (city.value, city.status, city.source_id) == ("Beirut", FieldStatus.USER_ENTERED, None)
    assert jobs.value == [
        {"job_title": "Junior Developer", "company": "Northwind Labs", "job_years": ""}
    ]
    with pytest.raises(ValueError, match="no column salary"):
        app.projects.set_value(project.id, "experience", [{"salary": "1"}])
    with pytest.raises(ValueError, match="takes one text"):
        app.projects.set_value(project.id, "city", ["Beirut"])
    with pytest.raises(KeyError, match="not a field"):
        app.projects.set_value(project.id, "favourite_colour", "blue")


def test_a_locked_value_is_not_changed_by_hand(app: Container) -> None:
    project = app.projects.start("CV").project
    SqliteProjectRepository(app.database).set_value(
        project.id,
        FieldValue(key="city", value="Beirut", status=FieldStatus.USER_ENTERED, locked=True),
    )

    with pytest.raises(PermissionError, match="locked"):
        app.projects.set_value(project.id, "city", "Tripoli")


def test_a_project_is_all_there_after_the_app_is_closed(app: Container, settings: Settings) -> None:
    project = app.projects.start("CV", name="My CV").project
    app.projects.add_files(project.id, [SOURCES / "cv_modern" / "notes.txt"])
    app.projects.set_value(project.id, "city", "Beirut")
    app.database.close()

    reopened = build_container(settings).projects.open("my cv")

    assert reopened.id == project.id
    assert [s.name for s in reopened.sources] == ["notes.txt"]
    assert reopened.values["city"].value == "Beirut"


def test_a_new_version_from_a_project_carries_what_still_fits_and_leaves_the_old_one(
    app: Container, settings: Settings
) -> None:
    first = app.projects.start("CV", name="CV for banks").project
    (notes,) = app.projects.add_files(first.id, [SOURCES / "cv_modern" / "notes.txt"])
    repository = SqliteProjectRepository(app.database)
    repository.set_value(
        first.id,
        FieldValue(
            key="full_name",
            value="Maya Rahal",
            status=FieldStatus.FOUND,
            source_id=notes.id,
            quote="Maya Rahal",
        ),
    )
    app.projects.set_value(first.id, "city", "Beirut")
    app.projects.set_value(first.id, "email", "maya.rahal@example.com")
    app.templates.add_version(
        "CV", TEMPLATES / "cv_classic.docx"
    )  # has city and full_name, not email

    assert [p.id for p in app.projects.existing("CV")] == [first.id]
    started = app.projects.start("CV", from_project=first.id)

    second = started.project
    assert second.id != first.id and second.template_version == 2 and second.name == "CV for banks"
    assert started.dropped == ["email"]
    assert set(second.values) == {"full_name", "city"}
    (copied,) = second.sources
    assert copied.id != notes.id and second.values["full_name"].source_id == copied.id
    assert (settings.paths.data / copied.path).exists()  # type: ignore[operator]
    assert app.projects.open(first.id).values.keys() == {"full_name", "city", "email"}


def test_a_project_is_found_by_id_prefix_or_name_and_never_guessed(app: Container) -> None:
    one = app.projects.start("CV", name="Mine").project
    app.projects.start("CV", name="mine")

    assert app.projects.open(one.id[:6]).id == one.id
    with pytest.raises(ProjectNotFoundError, match="matches 2 projects"):
        app.projects.open("Mine")
    with pytest.raises(ProjectNotFoundError, match="No project called"):
        app.projects.open("Theirs")
    assert len(app.projects.list_projects("CV")) == 2


# --- finding values (TF9) ----------------------------------------------------------


class _Evidence:
    """A model that reports Maya's city and name wherever the prompt shows them."""

    name = "evidence"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def chat(self, messages: Any, **options: Any) -> str:
        prompt = messages[-1]["content"]
        self.prompts.append(prompt)
        source = prompt.split('<source id="')[1].split('"')[0]

        def seen(value: str) -> dict[str, Any]:
            return {"occurrences": [{"value": value, "source": source, "page": 1, "quote": value}]}

        return json.dumps({"city": seen("Beirut"), "full_name": seen("Maya Rahal")})

    def count_tokens(self, text: str) -> int:
        return len(text) // 4


def _with_model(app: Container) -> _Evidence:
    model = _Evidence()
    app.projects._extractor = FieldExtractor(model, budget_tokens=4000, max_tokens=500, think=True)
    return model


def test_found_values_are_kept_and_the_users_own_are_never_replaced(app: Container) -> None:
    project = app.projects.start("CV").project
    model = _with_model(app)
    app.projects.add_text(project.id, "Maya Rahal lives in Beirut.", name="Notes")
    app.projects.add_files(project.id, [Path("missing.pdf")])  # kept with an error
    app.projects.set_value(project.id, "city", "Tripoli")  # typed by the user

    report = app.projects.extract(project.id)

    values = app.projects.open(project.id).values
    assert (
        values["full_name"].status is FieldStatus.FOUND
        and values["full_name"].quote == "Maya Rahal"
    )
    assert values["city"].value == "Tripoli" and report.kept == ["city"]
    assert values["phone"].status is FieldStatus.MISSING
    assert "missing.pdf" not in model.prompts[0]  # a source that was not read is left out


def test_finding_values_without_a_model_says_so(app: Container) -> None:
    project = app.projects.start("CV").project
    app.projects._extractor = None

    with pytest.raises(ModelNotAvailableError, match="needs a language model"):
        app.projects.extract(project.id)
