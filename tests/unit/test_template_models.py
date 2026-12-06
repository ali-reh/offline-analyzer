"""The template filler's domain (TF4): what the models allow, and core staying core."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from pydantic import ValidationError

from offline_analyzer.core.models import (
    FieldKind,
    FieldStatus,
    FieldValue,
    FileType,
    FillProject,
    ProjectStatus,
    Template,
    TemplateVersion,
)

CORE = Path(__file__).resolve().parents[2] / "src" / "offline_analyzer" / "core"


def test_a_found_value_needs_the_source_and_the_words_it_came_from() -> None:
    with pytest.raises(ValidationError, match="needs its source and quote"):
        FieldValue(key="city", value="Beirut", status=FieldStatus.FOUND)
    with pytest.raises(ValidationError):
        FieldValue(key="city", value="Beirut", status=FieldStatus.FOUND, source_id="s1")

    found = FieldValue(
        key="city", value="Beirut", status=FieldStatus.FOUND, source_id="s1", page=1, quote="Beirut"
    )
    assert found.status is FieldStatus.FOUND


def test_what_the_user_typed_and_what_is_unsettled_need_no_quote() -> None:
    typed = FieldValue(key="phone", value="+961 70 555 018", status=FieldStatus.USER_ENTERED)
    unsure = FieldValue(key="year", status=FieldStatus.UNCERTAIN, candidates=["2025", "2026"])

    assert typed.quote is None and unsure.value is None


def test_a_value_holds_text_a_list_or_table_rows() -> None:
    rows = [{"job_title": "Junior Developer", "company": "Northwind Labs"}]

    assert FieldValue(key="skills", value=["Python", "SQL"]).value == ["Python", "SQL"]
    assert FieldValue(key="experience", value=rows).value == rows
    assert {kind.value for kind in FieldKind} == {"text", "paragraph", "date", "list", "table_row"}


def test_only_a_docx_template_is_fillable_and_latest_is_the_highest_version() -> None:
    template = Template(name="CV", file_type=FileType.DOCX)
    template.versions = [
        TemplateVersion(
            template_id=template.id,
            number=n,
            path=Path(f"v{n}.docx"),
            sha256=f"{n}",
            original_name="cv.docx",
        )
        for n in (1, 3, 2)
    ]

    assert template.fillable and template.latest is not None and template.latest.number == 3
    assert not Template(name="Form", file_type=FileType.PDF).fillable
    assert Template(name="Empty", file_type=FileType.DOCX).latest is None


def test_a_new_project_is_a_draft_pinned_to_its_template_version() -> None:
    project = FillProject(name="My CV", template_id="t1", template_version=2)

    assert project.status is ProjectStatus.DRAFT and project.template_version == 2


def test_core_imports_nothing_from_the_other_layers() -> None:
    for path in CORE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                if name.startswith("offline_analyzer"):
                    assert name.startswith("offline_analyzer.core"), f"{path.name}: {name}"
