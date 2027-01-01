"""Write a schedule as an Excel file that looks like the three tables of the app."""

import io
from collections.abc import Container, Iterable
from copy import copy
from datetime import date

from openpyxl import Workbook
from openpyxl.cell import Cell
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from agent.plant import ROLES, SHIFTS, Assignment, Plant, week_days
from agent.view import (
    SHIFT_HOURS,
    SHIFT_LENGTH,
    SKILL_GROUPS,
    new_notes,
    short_name,
    week_name,
)
from agent.words import DAYS, SHIFT_NAMES, SKILL_NAMES

# The same colours as in style.css
NAVY, GREY, PALE = "1B2A5C", "DDE2EC", "F4F6FA"
ROLE_COLOURS = {"shift_manager": "5B4BC4", "machine_operator": "0E8A64",
                "quality_inspector": "B8327F"}
SHIFT_COLOURS = {"morning": "FFF3C4", "evening": "FFDFC8", "night": "D3DEF6"}

FONT = "Arial"
HEAD = 4  # the first row of every table
LINE = Side(style="thin", color=GREY)
MARK = Side(style="medium", color=NAVY)  # around what changed
RTL, LTR = 2, 1


def schedule_xlsx(plant: Plant, week_start: str, schedule: list[Assignment],
                  previous: Iterable[Assignment] | None = None,
                  agreed: Container[tuple[str, str, str]] = (), approved: bool = False) -> bytes:
    """Return the file, with one sheet for each table."""
    notes = new_notes(plant, schedule, previous, agreed)
    status = "מאושר" if approved else "ממתין לאישור"
    book = Workbook()
    book.remove(book.active)
    _shifts(_sheet(book, "לפי משמרות", week_start, status), plant, week_start, schedule, notes)
    for name, by_role in (("לפי עובדים", False), ("לפי תפקיד", True)):
        _people(_sheet(book, name, week_start, status), plant, week_start, schedule, notes, by_role)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def _sheet(book: Workbook, name: str, week_start: str, status: str) -> Worksheet:
    """Add a right-to-left sheet with a title, ready to print on one page."""
    sheet = book.create_sheet(name)
    sheet.sheet_view.rightToLeft = True
    sheet.sheet_view.showGridLines = False
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = sheet.page_setup.fitToHeight = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_options.horizontalCentered = True
    sheet.page_margins.left = sheet.page_margins.right = 0.3
    sheet["A1"] = f"סידור משמרות · {status}"
    sheet["A1"].font = Font(name=FONT, size=16, bold=True, color=NAVY)
    sheet["A1"].alignment = Alignment(horizontal="right", vertical="center", readingOrder=RTL)
    sheet["A2"] = week_name(week_start)
    sheet["A2"].font = Font(name=FONT, size=12, color=NAVY)
    # A cell of its own, left to right, so the first date stays first
    sheet["A2"].alignment = Alignment(horizontal="right", vertical="center", readingOrder=LTR)
    sheet.row_dimensions[1].height = 26
    return sheet


def _put(sheet: Worksheet, row: int, column: int, value: str | int | CellRichText = "",
         fill: str = "FFFFFF", color: str = "1D2433", bold: bool = False, size: int = 11,
         align: str = "center", reading: int = RTL, rows: int = 1, columns: int = 1) -> Cell:
    """Fill one cell, or several that are joined into one."""
    for r in range(row, row + rows):
        for c in range(column, column + columns):
            sheet.cell(r, c).fill = PatternFill("solid", fgColor=fill)
            sheet.cell(r, c).border = Border(left=LINE, right=LINE, top=LINE, bottom=LINE)
    cell = sheet.cell(row, column, value)
    cell.font = Font(name=FONT, size=size, bold=bold, color=color)
    cell.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True,
                               readingOrder=reading, indent=1 if align == "right" else 0)
    if rows * columns > 1:
        sheet.merge_cells(start_row=row, start_column=column,
                          end_row=row + rows - 1, end_column=column + columns - 1)
    return cell


def _mark(sheet: Worksheet, row: int, column: int) -> None:
    """Draw a frame around a changed cell. The cells above and below share its lines."""
    for r, sides in ((row, ("left", "right", "top", "bottom")), (row - 1, ("bottom",)),
                     (row + 1, ("top",))):
        border = copy(sheet.cell(r, column).border)
        for side in sides:
            setattr(border, side, MARK)
        sheet.cell(r, column).border = border


def _dotted(role: str, text: str, note: str | None = None, bold: bool = False) -> CellRichText:
    """Put the coloured dot of the role before the text, and a note under it."""
    parts = [TextBlock(InlineFont(rFont=FONT, sz=11, color=ROLE_COLOURS[role]), "● "),
             TextBlock(InlineFont(rFont=FONT, sz=11, b=bold, color="1D2433"), text)]
    if note:
        parts.append(TextBlock(InlineFont(rFont=FONT, sz=9, color="2F4B9B"), f"\n{note}"))
    return CellRichText(*parts)


def _head(sheet: Worksheet, first: str, week_start: str, span: int = 1) -> None:
    rows = 2 if span > 1 else 1
    _put(sheet, HEAD, 1, first, NAVY, "FFFFFF", bold=True, rows=rows)
    for i, day in enumerate(week_days(week_start)):
        value = date.fromisoformat(day)
        _put(sheet, HEAD, 2 + i * span, f"{DAYS[value.weekday()]}\n{value.day}.{value.month}",
             NAVY, "FFFFFF", bold=True, columns=span)
    sheet.row_dimensions[HEAD].height = 34
    sheet.print_title_rows = f"{HEAD}:{HEAD + rows - 1}"
    sheet.freeze_panes = sheet.cell(HEAD + rows, 2)


def _legend(sheet: Worksheet, row: int, step: int = 2) -> None:
    for i, role in enumerate(ROLES):
        cell = sheet.cell(row, 2 + i * step, _dotted(role, SKILL_NAMES[role]))
        cell.alignment = Alignment(horizontal="right", readingOrder=RTL)


def _shifts(sheet: Worksheet, plant: Plant, week_start: str, schedule: list[Assignment],
            notes: dict[Assignment, str]) -> None:
    """A block of rows for each shift and a column for each day."""
    _head(sheet, "משמרת", week_start)
    row = HEAD + 1
    marked = []
    for shift in SHIFTS:
        teams = [sorted((a for a in schedule if a[1:3] == (day, shift)),
                        key=lambda a: (ROLES.index(a.skill), a.employee_id))
                 for day in week_days(week_start)]
        size = max(2, *(len(team) for team in teams))
        colour = SHIFT_COLOURS[shift]
        _put(sheet, row, 1, SHIFT_NAMES[shift], colour, bold=True, size=13, rows=size - 1)
        _put(sheet, row + size - 1, 1, SHIFT_HOURS[shift], colour, size=10, reading=LTR)
        for n in range(size):
            people = [team[n] if n < len(team) else None for team in teams]
            for column, a in enumerate(people, start=2):
                note = notes.get(a)
                text = _dotted(a.skill, short_name(plant, a.employee_id), note,
                               bold=a.skill == "shift_manager") if a else ""
                _put(sheet, row + n, column, text, align="right")
            noted = any(a in notes for a in people)
            sheet.row_dimensions[row + n].height = 34 if noted else 21
            marked += [(row + n, c) for c, a in enumerate(people, start=2) if a in notes]
        row += size
    for place in marked:
        _mark(sheet, *place)
    _legend(sheet, row + 1)
    sheet.column_dimensions["A"].width = 15
    for column in range(2, 9):
        sheet.column_dimensions[get_column_letter(column)].width = 21


def _people(sheet: Worksheet, plant: Plant, week_start: str, schedule: list[Assignment],
            notes: dict[Assignment, str], by_role: bool) -> None:
    """A row for each employee, coloured by shift, or by role with a column for each shift."""
    days = week_days(week_start)
    span = len(SHIFTS) if by_role else 1
    total = 2 + len(days) * span  # the column after the week
    first_row = HEAD + (2 if by_role else 1)
    _head(sheet, "עובד/ת", week_start, span)
    for column, text in enumerate(("משמרות / מכסה", "שעות בשבוע"), start=total):
        _put(sheet, HEAD, column, text, NAVY, "FFFFFF", bold=True, size=10, rows=first_row - HEAD)
        sheet.column_dimensions[get_column_letter(column)].width = 12
    for column in range(2, total):
        if by_role:
            _put(sheet, HEAD + 1, column, SHIFT_NAMES[SHIFTS[(column - 2) % span]], "E9EDF6", NAVY,
                 size=10)
        sheet.column_dimensions[get_column_letter(column)].width = 6.5 if by_role else 13

    works = {a[:3]: a for a in schedule}
    row = first_row
    marked = []
    for role in ROLES:
        _put(sheet, row, 1, SKILL_GROUPS[role], PALE, NAVY, bold=True, align="right",
             columns=total + 1)
        row += 1
        for employee_id in (i for i, e in plant.employees.items() if e.role == role):
            _put(sheet, row, 1, short_name(plant, employee_id), bold=True, align="right")
            for i, day in enumerate(days):
                found = [works.get((employee_id, day, s)) for s in SHIFTS]
                for n, a in enumerate(found if by_role else [next(filter(None, found), None)]):
                    column = 2 + i * span + n
                    if a in notes:
                        marked.append((row, column))
                    if by_role:
                        _put(sheet, row, column, SHIFT_NAMES[a.shift] if a else "",
                             ROLE_COLOURS[a.skill] if a else "FFFFFF", "FFFFFF", bold=True,
                             size=10)
                    elif a:
                        _put(sheet, row, column, _dotted(a.skill, SHIFT_NAMES[a.shift],
                             "שונה" if a in notes else None), SHIFT_COLOURS[a.shift])
                    else:
                        _put(sheet, row, column, "–", "F5F6F8", "6B7487")
            count = sum(a.employee_id == employee_id for a in schedule)
            _put(sheet, row, total, f"{count} מתוך {plant.employees[employee_id].max_shifts}")
            _put(sheet, row, total + 1, count * SHIFT_LENGTH)
            changed = any(a in notes for a in schedule if a.employee_id == employee_id)
            sheet.row_dimensions[row].height = 30 if changed and not by_role else 20
            row += 1
    for place in marked:
        _mark(sheet, *place)
    _legend(sheet, row + 1, 5 if by_role else 2)
    sheet.column_dimensions["A"].width = 18
