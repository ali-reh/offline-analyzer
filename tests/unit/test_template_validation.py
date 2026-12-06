"""The checklist before approval (TF17): one test per check, and approval waiting on
the blocking ones."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from offline_analyzer.bootstrap import Container, build_container
from offline_analyzer.config.settings import Settings
from offline_analyzer.core.errors import NotApprovedError
from offline_analyzer.core.models import (
    FieldKind,
    FieldStatus,
    FieldValue,
    FillProject,
    ProjectSource,
    SourceKind,
    TemplateField,
)
from offline_analyzer.services.template_validation import (
    CheckItem,
    Severity,
    TemplateValidator,
    parse_date,
)

TEMPLATES = Path(__file__).resolve().parents[1] / "fixtures" / "templates"

FIELDS = [
    TemplateField(key="full_name", label="Full name"),
    TemplateField(key="nickname", label="Nickname", required=False),
    TemplateField(key="start_date", label="Start date", kind=FieldKind.DATE),
    TemplateField(key="end_date", label="End date", kind=FieldKind.DATE),
    TemplateField(
        key="experience",
        label="Experience",
        kind=FieldKind.TABLE_ROW,
        columns=["role", "from", "to"],
        required=False,
    ),
    TemplateField(key="signature", label="Signature", leave_blank=True),
]


def _project(**values: FieldValue) -> FillProject:
    return FillProject(name="P", template_id="t", template_version=1, values=values)


def _typed(key: str, value: object, approved: bool = True) -> FieldValue:
    return FieldValue(
        key=key,
        value=value,
        status=FieldStatus.USER_ENTERED,
        approved=approved,  # type: ignore[arg-type]
    )


def _settled(**more: FieldValue) -> FillProject:
    base = {
        "full_name": _typed("full_name", "Lina Haddad"),
        "start_date": _typed("start_date", "2024-01-01"),
        "end_date": _typed("end_date", "2024-06-30"),
    }
    return _project(**{**base, **more})


def _kinds(project: FillProject) -> list[tuple[str, str, Severity]]:
    return [(i.kind, i.key, i.severity) for i in TemplateValidator().check(FIELDS, project)]


def test_a_settled_project_has_nothing_to_settle() -> None:
    assert _kinds(_settled()) == []


def test_a_required_field_with_no_value_blocks_and_a_signed_line_does_not() -> None:
    project = _settled(full_name=FieldValue(key="full_name"))
    assert _kinds(project) == [("missing", "full_name", Severity.BLOCKING)]


def test_sources_that_disagree_block_with_both_values() -> None:
    project = _settled(
        full_name=FieldValue(
            key="full_name", status=FieldStatus.UNCERTAIN, candidates=["Lina", "Leena"]
        )
    )
    items = TemplateValidator().check(FIELDS, project)
    assert [(i.kind, i.blocking) for i in items] == [("disagree", True)]
    assert "Lina or Leena" in items[0].message and items[0].question.endswith("?")


def test_an_end_date_before_its_start_blocks() -> None:
    project = _settled(end_date=_typed("end_date", "March 2023"))
    assert _kinds(project) == [("date_order", "end_date", Severity.BLOCKING)]


def test_a_table_row_that_ends_before_it_starts_blocks() -> None:
    rows = [{"role": "Intern", "from": "06/2024", "to": "01/2024"}]
    project = _settled(experience=_typed("experience", rows))
    items = TemplateValidator().check(FIELDS, project)
    assert [(i.kind, i.key) for i in items] == [("date_order", "experience")]
    assert "row 1" in items[0].message


def test_a_typed_value_never_confirmed_is_a_warning() -> None:
    project = _settled(nickname=_typed("nickname", "Lin", approved=False))
    assert _kinds(project) == [("unconfirmed", "nickname", Severity.WARNING)]


def test_a_found_value_whose_source_is_gone_is_a_warning() -> None:
    found = FieldValue(
        key="nickname", value="Lin", status=FieldStatus.FOUND, source_id="gone", quote="Lin"
    )
    assert _kinds(_settled(nickname=found)) == [("no_source", "nickname", Severity.WARNING)]
    kept = _settled(nickname=found).model_copy(
        update={
            "sources": [
                ProjectSource(id="gone", project_id="p", name="cv.pdf", kind=SourceKind.PASTED)
            ]
        }
    )
    assert _kinds(kept) == []


def test_blocking_items_come_before_warnings() -> None:
    project = _settled(
        nickname=_typed("nickname", "Lin", approved=False), full_name=FieldValue(key="full_name")
    )
    assert [s for _k, _key, s in _kinds(project)] == [Severity.BLOCKING, Severity.WARNING]


def test_more_rules_plug_in() -> None:
    def always(fields, project):  # type: ignore[no-untyped-def]
        return [CheckItem("", "Document", Severity.WARNING, "mine", "Said.", "Ask?")]

    assert [i.kind for i in TemplateValidator().with_rules(always).check(FIELDS, _settled())] == [
        "mine"
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2024-03-05", date(2024, 3, 5)),
        ("05/03/2024", date(2024, 3, 5)),
        ("03/2024", date(2024, 3, 1)),
        ("March 2024", date(2024, 3, 1)),
        ("5 Mar 2024", date(2024, 3, 5)),
        ("2024", date(2024, 1, 1)),
        ("Present", None),
        ("31/02/2024", None),
    ],
)
def test_dates_as_documents_write_them(text: str, expected: date | None) -> None:
    assert parse_date(text) == expected


# --- in the project service --------------------------------------------------------


@pytest.fixture
def app(settings: Settings) -> Container:
    container = build_container(settings)
    container.templates.add(TEMPLATES / "cv_modern.docx", name="CV")
    return container


def _fill(app: Container, project_id: str) -> None:
    project = app.projects.open(project_id)
    for item in app.projects.fields(project):
        if item.leave_blank:
            continue
        value: object = (
            ["one"]
            if item.kind is FieldKind.LIST
            else [{c: "x" for c in item.columns}]
            if item.kind is FieldKind.TABLE_ROW
            else f"{item.key} value"
        )
        app.projects.set_value(project_id, item.key, value)  # type: ignore[arg-type]


def test_approval_waits_on_a_blocking_item(app: Container) -> None:
    project = app.projects.start("CV").project
    _fill(app, project.id)
    fields = app.projects.fields(app.projects.open(project.id))
    first, second = [f for f in fields if f.kind is FieldKind.TEXT and not f.leave_blank][:2]

    def same_twice(fields, p):  # type: ignore[no-untyped-def]
        """A blocking rule of a test's own: two fields may not hold the same text."""
        if p.values[first.key].value != p.values[second.key].value:
            return []
        return [CheckItem(second.key, second.label, Severity.BLOCKING, "x", "Not yet.", "?")]

    app.projects._validator = TemplateValidator().with_rules(same_twice)
    app.projects.set_value(project.id, second.key, f"{first.key} value")

    with pytest.raises(NotApprovedError, match="Not yet"):
        app.projects.approve(project.id)

    app.projects.set_value(project.id, second.key, "something else")
    app.projects.approve(project.id)


def test_back_to_chat_puts_the_question_in_the_conversation(app: Container) -> None:
    project = app.projects.start("CV").project
    first = app.projects.checklist(project.id)[0]
    assert first.blocking and first.kind == "missing"

    app.projects.ask_in_chat(project.id, first)

    said = app.projects.messages(project.id)
    assert [(m.role, m.content) for m in said] == [("assistant", first.question)]
