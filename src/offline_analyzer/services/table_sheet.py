"""A list answer as a spreadsheet: the rows of an AnswerTable on one sheet, what they are
and what limited them on another."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from offline_analyzer.core.models import AnswerTable

#: The widest a column is made for its longest cell, in characters.
_WIDEST = 60
#: Rows read to size the columns: enough to be right, not all hundred thousand.
_SIZED_BY = 500


def write_table(table: AnswerTable, target: Path, *, right_to_left: bool = False) -> Path:
    """Write `table` to `target` (.xlsx): a header row that stays in view, numbers as
    numbers, the columns as wide as what they hold; then a second sheet that says what
    the list is. `right_to_left` lays both sheets out for an Arabic list."""
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "List"
    sheet.sheet_view.rightToLeft = right_to_left
    sheet.append(table.columns)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    numeric = set(table.numeric)
    for row in table.rows:
        sheet.append(
            [
                int(value) if column in numeric and value.strip().isdigit() else value
                for column, value in enumerate(row)
            ]
        )
    sheet.freeze_panes = "A2"
    for column, title in enumerate(table.columns, 1):
        longest = max(
            [len(title), *(len(row[column - 1]) for row in table.rows[:_SIZED_BY])], default=8
        )
        sheet.column_dimensions[get_column_letter(column)].width = min(_WIDEST, longest + 3)

    about = book.create_sheet("About")
    about.sheet_view.rightToLeft = right_to_left
    about.append([table.count, table.caption])
    about["A1"].font = Font(bold=True, size=14)
    for line in (*table.conditions, *table.notes):
        about.append(["", line])
    about.column_dimensions["B"].width = 100
    for row in about.iter_rows():
        row[1].alignment = Alignment(wrap_text=True, vertical="top")
    target.parent.mkdir(parents=True, exist_ok=True)
    book.save(target)
    return target
