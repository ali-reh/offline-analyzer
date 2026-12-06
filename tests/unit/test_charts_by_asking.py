"""Charts by asking (Ali, 2026-11-09: "i asked the model to add barcharts and pie graphs
and it didn't add them, it ruined the word doc"): native Word charts drawn from the
document's own tables, the layout never changed unasked, "revert" asked how far."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from offline_analyzer.builder import store
from offline_analyzer.builder.measure import EstimatedPages
from offline_analyzer.builder.ops import Op, chart_column, chart_numbers
from offline_analyzer.builder.rules import chart_ops
from offline_analyzer.builder.service import DocumentBuilder, _asked_only
from offline_analyzer.builder.state import DocState
from offline_analyzer.services.assistant import Assistant, Intent

ARABIC_REQUEST = (
    'أنشئ مستندًا باللغة العربية الفصحى بعنوان "التوزيع السكاني في لبنان".\n\n'
    "المتطلبات:\n1. مقدمة قصيرة عن لبنان.\n2. توزيع السكان حسب المحافظات مع جدول."
)


def _report(tmp_path: Path) -> tuple[DocumentBuilder, Path]:
    state = DocState.model_validate(
        {
            "doc_type": "report",
            "name": "Population",
            "role": "document",
            "language": "ar",
            "header": {"title": "التوزيع السكاني في لبنان"},
            "sections": [
                {"id": "intro", "title": "مقدمة", "kind": "text", "paragraphs": ["نص."]},
                {
                    "id": "gov",
                    "title": "توزيع السكان حسب المحافظات",
                    "kind": "table",
                    "table": {
                        "columns": ["المحافظة", "عدد السكان (تقدير)", "النسبة"],
                        "rows": [
                            ["بيروت", "1,200,000", "17.6%"],
                            ["جبل لبنان", "800,000", "11.7%"],
                            ["الشمال", "700,000", "10.3%"],
                        ],
                    },
                },
                {"id": "end", "title": "خاتمة", "kind": "text", "paragraphs": ["نص."]},
            ],
        }
    )
    builder = DocumentBuilder(None, counter=EstimatedPages())
    path = tmp_path / "report.docx"
    builder._saved(path, store.Record(state), "")
    return builder, path


def _charts(path: Path) -> list[str]:
    return [n for n in zipfile.ZipFile(path).namelist() if n.startswith("word/charts/chart")]


@pytest.mark.parametrize(
    ("request_", "kinds"),
    [
        ("add bar charts and pi graphs", ["bar", "pie"]),
        ("add charts and graphs", ["bar", "pie"]),
        ("add a line chart", ["line"]),
        ("أضف رسما بيانيا دائريا", ["pie"]),
    ],
)
def test_chart_requests_are_read(request_: str, kinds: list[str]) -> None:
    assert [op.kind for op in chart_ops(request_)] == kinds


def test_bar_and_pie_charts_are_drawn_under_the_table(tmp_path: Path) -> None:
    builder, path = _report(tmp_path)
    result = builder.edit(path, "add bar charts and pi graphs")
    assert result.changed, result.reply
    assert len(_charts(path)) == 2
    section = builder.state(path).sections[1]
    assert [c.type for c in section.charts] == ["bar", "pie"]
    assert section.charts[1].column == 2  # the pie of the shares in %, the bar of the counts
    assert section.charts[0].column == 1
    assert builder.state(path).layout.columns == 1


def test_charts_are_kept_and_undone_like_any_change(tmp_path: Path) -> None:
    builder, path = _report(tmp_path)
    builder.edit(path, "add a pie chart")
    builder.edit(path, "make the headings blue")
    assert len(_charts(path)) == 1
    builder.edit(path, "undo 2 changes")
    assert _charts(path) == []


def test_a_document_with_no_table_says_so(tmp_path: Path) -> None:
    builder = DocumentBuilder(None, counter=EstimatedPages())
    path = tmp_path / "letter.docx"
    state = DocState.model_validate(
        {"doc_type": "letter", "name": "L", "role": "document", "sections": [
            {"id": "b", "title": "Body", "kind": "text", "paragraphs": ["Hello."]}]}
    )  # fmt: skip
    builder._saved(path, store.Record(state), "")
    result = builder.edit(path, "add charts and graphs")
    assert not result.changed and "table of numbers" in result.reply


def test_numbers_are_read_from_cells() -> None:
    assert chart_numbers(["1,200,000", "17.6%", "١٢٠٠", "حوالي 1.5 مليون", "—"]) == [
        1_200_000.0, 17.6, 1200.0, 1_500_000.0, None,
    ]  # fmt: skip


def test_the_model_never_changes_the_layout_unasked() -> None:
    ops = [Op(op="set_section_column", section="a", column="side"), Op(op="set_columns", columns=2)]
    kept, dropped = _asked_only(ops, "add bar charts and pi graphs")
    assert kept == [] and len(dropped) == 2
    kept, _ = _asked_only(ops, "put the skills in a side column")
    assert len(kept) == 2


def test_a_pie_of_given_shares_is_labelled_as_given() -> None:
    from offline_analyzer.authoring.charts import chart_part_blobs
    from offline_analyzer.authoring.spec import Chart, Series
    from offline_analyzer.authoring.themes import theme

    chart = Chart(type="pie", categories=["a", "b"], series=[Series(values=[17.6, 11.7])], unit="%")
    xml, _ = chart_part_blobs(chart, theme("ocean"), 3_000_000, 2_000_000, font_pt=9)
    assert b'<c:showVal val="1"/>' in xml and b'<c:showPercent val="0"/>' in xml


# --- the chat's reading ----------------------------------------------------------------------


def test_an_arabic_document_with_its_requirements_is_made() -> None:
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    assert assistant.plan(ARABIC_REQUEST).intent is Intent.MAKE_DOCUMENT


def test_revert_asks_how_far_back() -> None:
    assistant = Assistant(None, lambda: [], lambda: [], lambda: [])
    assistant.set_editor(lambda name, message: True)
    plan = assistant.plan("revert", current="report.docx")
    assert plan.intent is Intent.CLARIFY
    assert dict(plan.choices) == {
        "Undo the last change": "undo",
        "Undo the last two changes": "undo 2 changes",
        "Back to how it was first made": "undo all changes",
    }


def test_chart_column_needs_numbers() -> None:
    state = DocState.model_validate(
        {"doc_type": "report", "name": "R", "role": "document", "sections": [
            {"id": "t", "title": "T", "kind": "table", "table": {
                "columns": ["Name", "Role"], "rows": [["A", "x"], ["B", "y"]]}}]}
    )  # fmt: skip
    assert chart_column(state.sections[0], "bar") is None


def test_columns_of_the_same_measure_are_drawn_side_by_side(tmp_path: Path) -> None:
    """Night run (2026-11-09): a table of 2024 and 2025 figures charted 2024 only; a
    column of shares in % is not drawn on the same axis as the amounts."""
    state = DocState.model_validate(
        {
            "doc_type": "report",
            "name": "Results",
            "role": "document",
            "sections": [
                {
                    "id": "t",
                    "title": "Results",
                    "kind": "table",
                    "table": {
                        "columns": ["Line", "2024 (USD m)", "2025 (USD m)", "Margin (%)"],
                        "rows": [["Software", "120", "150", "20"], ["Services", "60", "75", "15"]],
                    },
                    "charts": [{"type": "column", "title": "By line"}, {"type": "pie"}],
                }
            ],
        }
    )
    path = tmp_path / "results.docx"
    DocumentBuilder(None, counter=EstimatedPages())._saved(path, store.Record(state), "")
    with zipfile.ZipFile(path) as docx:
        xml = [docx.read(n).decode() for n in sorted(_charts(path))]
    assert [x.count("<c:ser>") for x in xml] == [2, 1]
