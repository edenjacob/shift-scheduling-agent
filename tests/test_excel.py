import io
import json
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from agent.excel import schedule_xlsx
from agent.plant import Assignment
from agent.tools import Toolbox

WEEK = "2027-01-03"
TUESDAY = "2027-01-05"


@pytest.fixture(scope="module")
def box(tmp_path_factory: pytest.TempPathFactory) -> Toolbox:
    """A plant where Dana was replaced on Tuesday."""
    box = Toolbox(Path(tmp_path_factory.mktemp("work")))
    box.call("solve_schedule", json.dumps({"week_start": WEEK}))
    request = box.call("update_availability", json.dumps(
        {"employee": "E06", "date": TUESDAY, "shift": "all", "available": False}))
    box.approve(request["request_id"])
    box.call("solve_schedule", json.dumps({"week_start": WEEK}))
    return box


def read(box: Toolbox, approved: bool = False) -> tuple[Workbook, list[Assignment]]:
    schedule = box.schedules[box.current[WEEK]][1]
    before = box.schedules[box.previous(box.current[WEEK])][1]
    data = schedule_xlsx(box.plant, WEEK, schedule, before, approved=approved)
    return load_workbook(io.BytesIO(data)), schedule


def test_the_file_has_the_three_tables_right_to_left(box: Toolbox) -> None:
    book, _ = read(box)
    assert book.sheetnames == ["לפי משמרות", "לפי עובדים", "לפי תפקיד"]
    for sheet in book:
        assert sheet.sheet_view.rightToLeft
        assert sheet["A1"].value == "סידור משמרות · ממתין לאישור"
        assert sheet["A2"].value == "3.1 – 9.1.2027"
    assert read(box, approved=True)[0].worksheets[0]["A1"].value == "סידור משמרות · מאושר"


def test_every_assignment_is_under_its_day_and_shift(box: Toolbox) -> None:
    book, schedule = read(box)
    sheet = book["לפי משמרות"]
    assert [sheet.cell(4, c).value for c in (1, 2, 8)] == ["משמרת", "ראשון\n3.1", "שבת\n9.1"]
    # Four people in a shift: a manager, two operators and an inspector
    for first, shift in ((5, "morning"), (9, "evening"), (13, "night")):
        for day in range(7):
            shown = [sheet.cell(first + n, 2 + day).value.split("\n")[0] for n in range(4)]
            team = [a for a in schedule if a[1:3] == (f"2027-01-{3 + day:02}", shift)]
            names = []
            for a in team:
                name = box.plant.employees[a.employee_id].name
                names.append(f"● {name} {a.employee_id}" if name == "יוסי לוי" else f"● {name}")
            assert sorted(shown) == sorted(names)


def test_changes_are_marked_like_on_the_screen(box: Toolbox) -> None:
    book, _ = read(box)
    evening = [book["לפי משמרות"].cell(row, 4) for row in range(9, 13)]
    [changed] = [cell for cell in evening if "במקום דנה פרץ" in cell.value]
    assert changed.border.top.style == changed.border.bottom.style == "medium"
    people = {row[0].value: row for row in book["לפי עובדים"].iter_rows(min_row=5) if row[0].value}
    assert people["דנה פרץ"][3].value == "–"  # Tuesday


def test_each_employee_has_the_right_number_of_shifts(box: Toolbox) -> None:
    book, schedule = read(box)
    for name, first, last in (("לפי עובדים", 1, 8), ("לפי תפקיד", 1, 22)):
        rows = {r[0].value: r for r in book[name].iter_rows(min_row=5) if r[0].value}
        for employee_id, person in box.plant.employees.items():
            same = person.name == "יוסי לוי"
            row = rows[f"{person.name} {employee_id}" if same else person.name]
            count = sum(a.employee_id == employee_id for a in schedule)
            assert sum(c.value not in (None, "", "–") for c in row[first:last]) == count
            assert row[last].value == f"{count} מתוך {person.max_shifts}"
            assert row[last + 1].value == count * 8
