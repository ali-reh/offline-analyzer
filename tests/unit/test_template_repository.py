"""The template library and fill projects in SQLite (TF5)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    ExtractedPage,
    FieldKind,
    FieldLocation,
    FieldPart,
    FieldStatus,
    FieldValue,
    FileType,
    FillProject,
    MarkerStyle,
    ProjectMessage,
    ProjectSource,
    ProjectStatus,
    ProjectVersion,
    SourceKind,
    Template,
    TemplateField,
    TemplateVersion,
)
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository
from offline_analyzer.storage.sqlite.template_repository import SqliteTemplateRepository


@pytest.fixture
def repos(settings: Settings) -> tuple[SqliteTemplateRepository, SqliteProjectRepository]:
    database = build_container(settings).database
    return SqliteTemplateRepository(database), SqliteProjectRepository(database)


def _template(
    templates: SqliteTemplateRepository, name: str = "CV", sha256: str = "h1", **extra: object
) -> Template:
    template = Template(name=name, file_type=FileType.DOCX, **extra)  # type: ignore[arg-type]
    version = TemplateVersion(
        template_id=template.id,
        path=Path(f"templates/{template.id}/v1.docx"),
        sha256=sha256,
        original_name=f"{name}.docx",
    )
    return templates.add(template, version)


def _project(
    projects: SqliteProjectRepository, template: Template, at: datetime | None = None
) -> FillProject:
    """`at` pins created_at and updated_at, for tests that compare them: Windows'
    clock can hand two calls in a row the same time."""
    stamps = {} if at is None else {"created_at": at, "updated_at": at}
    return projects.create(
        FillProject(name="My CV", template_id=template.id, template_version=1, **stamps)
    )


# --- templates -----------------------------------------------------------------


def test_a_template_comes_back_with_its_versions_numbered_in_order(repos) -> None:
    templates, _ = repos
    template = _template(templates)
    second = templates.add_version(
        TemplateVersion(
            template_id=template.id,
            number=99,  # ignored: numbered after the last one
            path=Path(f"templates/{template.id}/v2.docx"),
            sha256="h2",
            original_name="CV edited.docx",
        )
    )

    loaded = templates.get(template.id)
    assert second.number == 2
    assert loaded is not None and [v.number for v in loaded.versions] == [1, 2]
    assert loaded.latest is not None and loaded.latest.path == Path(
        f"templates/{template.id}/v2.docx"
    )
    assert templates.get("nope") is None


def test_an_upload_already_in_the_library_is_found_by_its_hash(repos) -> None:
    templates, _ = repos
    first = _template(templates, "CV", sha256="same")
    _template(templates, "CV (copy)", sha256="same")  # Duplicate keeps the file

    found = templates.version_by_hash("same")
    assert found is not None and found.template_id == first.id
    assert templates.version_by_hash("other") is None


def test_archiving_hides_a_template_and_never_deletes_it(repos) -> None:
    templates, _ = repos
    cv = _template(templates, "CV", category="CV")
    _template(templates, "Contract", sha256="h2", category="Contract")

    templates.save(cv.model_copy(update={"archived": True, "name": "Old CV"}))

    assert [t.name for t in templates.list_templates()] == ["Contract"]
    assert {t.name for t in templates.list_templates(include_archived=True)} == {
        "Old CV",
        "Contract",
    }
    assert [t.name for t in templates.list_templates(category="Contract")] == ["Contract"]
    kept = templates.get(cv.id)
    assert kept is not None and kept.archived and len(kept.versions) == 1


def test_a_versions_fields_round_trip_and_a_second_save_replaces_them(repos) -> None:
    templates, _ = repos
    template = _template(templates)
    version_id = template.versions[0].id
    experience = TemplateField(
        key="experience",
        label="Experience",
        kind=FieldKind.TABLE_ROW,
        columns=["job_title", "company"],
        locations=[
            FieldLocation(
                part=FieldPart.TABLE,
                style=MarkerStyle.PLACEHOLDER_ROW,
                marker="{{job_title}}",
                path="tbl[0]/tr[1]",
            )
        ],
    )
    name = TemplateField(key="full_name", label="Full name")

    templates.save_fields(version_id, [name, experience])
    templates.save_fields(version_id, [experience])

    loaded = templates.get(template.id)
    assert loaded is not None and loaded.versions[0].fields == [experience]


# --- projects ------------------------------------------------------------------


def test_a_project_comes_back_with_its_sources_and_values(repos) -> None:
    templates, projects = repos
    project = _project(projects, _template(templates))
    cv = projects.add_source(
        ProjectSource(
            project_id=project.id,
            name="old_cv.pdf",
            path=Path(f"projects/{project.id}/sources/old_cv.pdf"),
            sha256="s",
            pages=[ExtractedPage(number=2, text="BSc in Computer Science")],
        )
    )
    projects.add_source(
        ProjectSource(project_id=project.id, name="cv.docx", error="needs a password")
    )
    rows = [{"job_title": "Junior Developer", "company": "Northwind Labs"}]
    for value in (
        FieldValue(
            key="city",
            value="بيروت",
            status=FieldStatus.FOUND,
            source_id=cv.id,
            page=2,
            quote="بيروت",
        ),
        FieldValue(key="skills", value=["Python", "SQL"], status=FieldStatus.USER_ENTERED),
        FieldValue(key="experience", value=rows, status=FieldStatus.USER_ENTERED, locked=True),
        FieldValue(key="year", status=FieldStatus.UNCERTAIN, candidates=["2025", "2026"]),
    ):
        projects.set_value(project.id, value)

    loaded = projects.get(project.id)
    assert loaded is not None
    assert [s.name for s in loaded.sources] == ["old_cv.pdf", "cv.docx"]
    assert loaded.sources[0].pages[0].text == "BSc in Computer Science"
    assert (
        loaded.sources[1].error == "needs a password" and loaded.sources[1].kind is SourceKind.FILE
    )
    assert loaded.values["city"].value == "بيروت" and loaded.values["city"].page == 2
    assert loaded.values["skills"].value == ["Python", "SQL"]
    assert loaded.values["experience"].value == rows and loaded.values["experience"].locked
    assert loaded.values["year"].candidates == ["2025", "2026"]


def test_setting_a_value_again_replaces_it(repos) -> None:
    templates, projects = repos
    project = _project(projects, _template(templates))

    projects.set_value(project.id, FieldValue(key="year", status=FieldStatus.MISSING))
    projects.set_value(
        project.id, FieldValue(key="year", value="2026", status=FieldStatus.USER_ENTERED)
    )

    loaded = projects.get(project.id)
    assert loaded is not None and len(loaded.values) == 1
    assert loaded.values["year"].value == "2026"


def test_removing_a_source_sends_what_was_found_in_it_back_to_missing(repos) -> None:
    """A found value with no source behind it would be a guess shown as a fact."""
    templates, projects = repos
    project = _project(projects, _template(templates))
    notes = projects.add_source(
        ProjectSource(project_id=project.id, kind=SourceKind.PASTED, name="Notes")
    )
    projects.set_value(
        project.id,
        FieldValue(
            key="city",
            value="Beirut",
            status=FieldStatus.FOUND,
            source_id=notes.id,
            quote="Beirut",
            approved=True,
        ),
    )
    projects.set_value(
        project.id, FieldValue(key="phone", value="555", status=FieldStatus.USER_ENTERED)
    )

    assert projects.remove_source(notes.id)
    assert not projects.remove_source(notes.id)

    loaded = projects.get(project.id)
    assert loaded is not None and loaded.sources == []
    city = loaded.values["city"]
    assert (city.status, city.value, city.quote, city.approved) == (
        FieldStatus.MISSING,
        None,
        None,
        False,
    )
    assert loaded.values["phone"].value == "555"


def test_the_conversation_and_the_versions_come_back_in_order(repos) -> None:
    templates, projects = repos
    project = _project(projects, _template(templates))
    for role, text in (("assistant", "What is your phone number?"), ("user", "+961 70 555 018")):
        projects.append_message(project.id, ProjectMessage(role=role, content=text))  # type: ignore[arg-type]
    projects.append_message(
        project.id, ProjectMessage(role="assistant", content="Saved.", field_updates=["phone"])
    )
    snapshot = {
        "phone": FieldValue(key="phone", value="+961 70 555 018", status=FieldStatus.USER_ENTERED)
    }
    for number in (1, 2):
        projects.add_version(
            ProjectVersion(
                project_id=project.id,
                number=number,
                name=f"Draft {number}",
                path=Path(f"projects/{project.id}/versions/v{number}.docx"),
                sha256=f"v{number}",
                values=snapshot,
            )
        )

    messages = projects.messages(project.id)
    assert [m.content for m in messages] == [
        "What is your phone number?",
        "+961 70 555 018",
        "Saved.",
    ]
    assert messages[2].field_updates == ["phone"] and messages[0].seq is not None
    versions = projects.versions(project.id)
    assert [v.name for v in versions] == ["Draft 1", "Draft 2"]
    assert versions[0].values["phone"].value == "+961 70 555 018"


def test_projects_list_newest_first_by_template_and_status_is_saved(repos) -> None:
    templates, projects = repos
    cv, contract = _template(templates), _template(templates, "Contract", sha256="h2")
    hour_ago = datetime.now(UTC) - timedelta(hours=1)
    first = _project(projects, cv, at=hour_ago)
    other = _project(projects, contract, at=hour_ago + timedelta(minutes=1))
    second = _project(projects, cv, at=hour_ago + timedelta(minutes=2))

    projects.save(first.model_copy(update={"status": ProjectStatus.APPROVED, "style": "formal"}))

    assert [p.id for p in projects.list_projects(template_id=cv.id)] == [first.id, second.id]
    assert {p.id for p in projects.list_projects()} == {first.id, second.id, other.id}
    saved = projects.get(first.id)
    assert saved is not None and saved.status is ProjectStatus.APPROVED and saved.style == "formal"


def test_deleting_a_project_leaves_its_template_untouched(repos) -> None:
    templates, projects = repos
    template = _template(templates)
    project = _project(projects, template)
    projects.set_value(
        project.id, FieldValue(key="city", value="Beirut", status=FieldStatus.USER_ENTERED)
    )

    assert projects.delete(project.id)
    assert not projects.delete(project.id)
    assert projects.get(project.id) is None
    kept = templates.get(template.id)
    assert kept is not None and len(kept.versions) == 1
