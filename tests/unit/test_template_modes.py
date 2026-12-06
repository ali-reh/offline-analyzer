"""Document modes (TF27): one file per mode in config/template_modes/, each with at
least one validation rule tested here, and a new mode added by a file alone."""

from __future__ import annotations

from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.paths import app_root
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.models import (
    FieldKind,
    FieldStatus,
    FieldValue,
    FillProject,
    SectionProfile,
    TemplateField,
    TemplateProfile,
)
from offline_analyzer.services.fill_chat_service import FillChatService
from offline_analyzer.services.template_modes import ModeCatalog
from offline_analyzer.services.template_validation import TemplateValidator
from offline_analyzer.storage.sqlite.project_repository import SqliteProjectRepository
from tests.fakes import FakeChatModel

MODES = app_root() / "config" / "template_modes"
TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"
catalog = ModeCatalog(MODES)


def _project(**values: object) -> FillProject:
    return FillProject(
        name="P",
        template_id="t",
        template_version=1,
        values={
            k: FieldValue(key=k, value=v, status=FieldStatus.USER_ENTERED, approved=True)  # type: ignore[arg-type]
            for k, v in values.items()
        },
    )


def _kinds(mode: str, fields: list[TemplateField], project: FillProject, profile=None) -> list[str]:  # type: ignore[no-untyped-def]
    rules = catalog.modes[mode].checks(profile)
    return [i.kind for i in TemplateValidator(rules).check(fields, project)]


def test_the_six_modes_are_files_each_with_a_rule() -> None:
    assert set(catalog.modes) == {
        "cv",
        "cover_letter",
        "business_proposal",
        "internship_report",
        "contract",
        "general",
    }
    assert all(mode.rules and mode.prompt and mode.style for mode in catalog.modes.values())


@pytest.mark.parametrize(
    ("name", "category", "document_type", "mode"),
    [
        ("My CV", None, "", "cv"),
        ("Template", "Cover letter", "", "cover_letter"),
        ("Q3 offer", None, "", "business_proposal"),
        ("Form", None, "internship report", "internship_report"),
        ("Service agreement", None, "", "contract"),
        ("السيرة الذاتية", None, "", "cv"),
        ("Meeting minutes", None, "minutes", "general"),
    ],
)
def test_a_template_gets_its_mode(
    name: str, category: str | None, document_type: str, mode: str
) -> None:
    profile = TemplateProfile(document_type=document_type)
    assert catalog.for_template(name, category, profile).id == mode


# --- one rule per mode ------------------------------------------------------------------

JOBS = TemplateField(
    key="experience", label="Experience", kind=FieldKind.TABLE_ROW, columns=["role", "years"]
)
EMAIL = TemplateField(key="email", label="Email")


def test_cv_dates_out_of_order_or_with_a_long_gap() -> None:
    in_order = [{"role": "B", "years": "2023 - 2025"}, {"role": "A", "years": "2021 - 2023"}]
    jumbled = [
        {"role": "B", "years": "2021 - 2022"},
        {"role": "A", "years": "2024 - 2025"},
        {"role": "C", "years": "2023"},
    ]
    gap = [{"role": "B", "years": "2024 - 2025"}, {"role": "A", "years": "2015 - 2016"}]

    assert _kinds("cv", [JOBS], _project(experience=in_order)) == []
    assert _kinds("cv", [JOBS], _project(experience=jumbled)) == ["mode:chronology"]
    assert _kinds("cv", [JOBS], _project(experience=gap)) == ["mode:chronology"]


def test_cv_email_must_be_an_email_and_sections_must_not_be_empty() -> None:
    profile = TemplateProfile(sections=[SectionProfile(title="Experience", keys=["experience"])])
    project = _project(email="lina at example")

    assert _kinds("cv", [EMAIL, JOBS], project, profile) == ["mode:section", "mode:pattern"]
    assert _kinds("cv", [EMAIL], _project(email="lina@example.org")) == []


def test_cover_letter_needs_recipient_and_stays_short() -> None:
    fields = [
        TemplateField(key="recipient_name", label="Recipient"),
        TemplateField(key="body", label="Body"),
    ]
    project = _project(body=" ".join(["word"] * 300))

    assert _kinds("cover_letter", fields, project) == ["mode:required", "mode:max_words"]


def test_proposal_client_named_the_same_everywhere() -> None:
    fields = [
        TemplateField(key="client", label="Client"),
        TemplateField(key="client_name", label="Client name"),
    ]

    assert _kinds("business_proposal", fields, _project(client="Acme", client_name="ACME ")) == []
    assert _kinds("business_proposal", fields, _project(client="Acme", client_name="Apex")) == [
        "mode:same_value"
    ]


def test_internship_report_needs_the_supervisor() -> None:
    fields = [TemplateField(key="supervisor_name", label="Supervisor")]
    assert _kinds("internship_report", fields, _project()) == ["mode:required"]


def test_contract_party_names_match_everywhere() -> None:
    fields = [
        TemplateField(key="provider_name", label="Provider"),
        TemplateField(key="for_the_provider_name", label="Name", leave_blank=False),
    ]
    project = _project(provider_name="Cedar Ltd", for_the_provider_name="Cedar Limited")
    assert _kinds("contract", fields, project) == ["mode:same_value"]


def test_general_email_check() -> None:
    assert _kinds("general", [EMAIL], _project(email="nope")) == ["mode:pattern"]


def test_a_new_mode_is_a_file_not_code(tmp_path: Path) -> None:
    (tmp_path / "recipe.toml").write_text(
        'name = "Recipe"\nmatch = ["recipe"]\nstyle = "concise"\nprompt = "A recipe."\n'
        '[[rules]]\nkind = "required"\nfields = ["servings"]\nseverity = "blocking"\n'
        'message = "a recipe says how many it serves"\n',
        encoding="utf-8",
    )
    mine = ModeCatalog(tmp_path)
    mode = mine.for_template("Grandma's recipe", None, None)
    fields = [TemplateField(key="servings", label="Servings")]

    assert mode.name == "Recipe" and "general" in mine.modes
    assert [i.blocking for i in TemplateValidator(mode.checks()).check(fields, _project())] == [
        True
    ]


def test_a_broken_mode_file_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "bad.toml").write_text("name = [", encoding="utf-8")
    assert list(ModeCatalog(tmp_path).modes) == ["general"]


# --- in a project -------------------------------------------------------------------------


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV", category="CV")
    return container


def test_a_cv_project_writes_concisely_and_its_rules_reach_the_checklist(app: Container) -> None:
    project = app.projects.start("CV").project
    assert project.style == "concise" and app.projects.mode(project).id == "cv"
    app.projects.set_value(project.id, "email", "not an email")

    kinds = [i.kind for i in app.projects.checklist(project.id)]

    assert "mode:pattern" in kinds


def test_the_mode_tells_the_conversation_what_kind_of_document_it_is(app: Container) -> None:
    project = app.projects.start("CV").project
    model = FakeChatModel("Hello.")
    FillChatService(app.projects, SqliteProjectRepository(app.database), model).opening(project.id)

    assert (
        "About this kind of document (CV): This is a CV." in model.conversations[-1][0]["content"]
    )
