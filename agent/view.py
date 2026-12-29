"""Turn data into the Hebrew text and tables that the app shows."""

from collections.abc import Iterable
from datetime import date
from html import escape
from typing import Any

from agent.plant import SHIFTS, Assignment, Plant, week_days

DAYS = ("שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון")  # Monday first, as in Python
SHIFT_NAMES = {"morning": "בוקר", "evening": "ערב", "night": "לילה"}
SKILL_NAMES = {"shift_manager": "מנהל משמרת", "machine_operator": "מפעיל מכונות",
               "quality_inspector": "מבקר איכות"}
SKILL_SHORT = {"shift_manager": "מנ׳", "machine_operator": "מפ׳", "quality_inspector": "אכ׳"}
TOOL_NAMES = {"get_availability": "בדיקת זמינות", "update_availability": "עדכון זמינות",
              "solve_schedule": "בניית סידור", "validate_schedule": "בדיקת הסידור"}
RULE_NAMES = {
    "unknown_employee": "עובד לא מוכר", "outside_week": "שיבוץ מחוץ לשבוע",
    "missing_skill": "אין לעובד הכשרה לתפקיד", "not_available": "העובד לא זמין",
    "two_shifts_in_a_day": "שתי משמרות באותו יום", "too_many_shifts": "חריגה מהמכסה השבועית",
    "morning_after_night": "בוקר מיד אחרי לילה", "wrong_staffing": "מספר עובדים לא נכון",
}


def day_name(day: str) -> str:
    value = date.fromisoformat(day)
    return f"יום {DAYS[value.weekday()]} {value.day}.{value.month}"


def week_name(week_start: str) -> str:
    first, *_, last = (date.fromisoformat(d) for d in week_days(week_start))
    return f"{first.day}.{first.month} – {last.day}.{last.month}.{last.year}"


def change_texts(changes: Iterable[dict[str, Any]]) -> list[str]:
    """Describe the changes, with one line for each employee and day."""
    groups: dict[tuple[str, str, bool], set[str]] = {}
    for c in changes:
        groups.setdefault((c["employee"], c["date"], c["available"]), set()).update(c["shifts"])
    lines = []
    for (employee, day, available), shifts in groups.items():
        when = "כל היום" if len(shifts) == len(SHIFTS) else ", ".join(
            SHIFT_NAMES[s] for s in SHIFTS if s in shifts)
        state = "זמין/ה" if available else "לא זמין/ה"
        lines.append(f"{employee} · {day_name(day)} · {when} · {state}")
    return lines


def violation_text(plant: Plant, violation: dict[str, str]) -> str:
    where = f"{day_name(violation['date'])}, {SHIFT_NAMES[violation['shift']]}"
    if violation["rule"] == "wrong_staffing":
        return (f"{where}: {SKILL_NAMES[violation['skill']]} – "
                f"צריך {violation['required']}, משובצים {violation['assigned']}")
    employee = plant.employees.get(violation["employee_id"])
    name = employee.name if employee else violation["employee_id"]
    return f"{where}: {name} – {RULE_NAMES[violation['rule']]}"


def missing_text(gap: dict[str, Any]) -> str:
    text = (f"{day_name(gap['date'])}, {SHIFT_NAMES[gap['shift']]}: "
            f"חסר {SKILL_NAMES[gap['skill']]} ({gap['people_short']})")
    people = ", ".join(gap["could_be_asked_to_come"])
    return f"{text}. אפשר לבקש להגיע: {people}" if people else text


def schedule_table(plant: Plant, week_start: str, schedule: Iterable[Assignment],
                   previous: Iterable[Assignment] | None = None) -> str:
    """Return the week as an HTML table: a row for each employee, coloured by skill."""
    now = {(a.employee_id, a.date, a.shift): a.skill for a in schedule}
    before = None if previous is None else {
        (a.employee_id, a.date, a.shift): a.skill for a in previous}
    days = week_days(week_start)

    head = "".join(f'<th colspan="3" class="day">{day_name(d)}</th>' for d in days)
    shifts = "".join(
        f'<th class="{"day" if s == SHIFTS[0] else ""}">{SHIFT_NAMES[s]}</th>'
        for _ in days for s in SHIFTS)
    rows = []
    for employee_id, employee in plant.employees.items():
        cells = []
        for day in days:
            for shift in SHIFTS:
                key = (employee_id, day, shift)
                skill, old = now.get(key), (before or {}).get(key)
                edge = " day" if shift == SHIFTS[0] else ""
                if skill:
                    new = before is not None and skill != old
                    title = SKILL_NAMES[skill] + (" – שיבוץ חדש" if new else "")
                    mark = f'<span class="{skill}{" new" if new else ""}" title="{title}">' \
                           f'{SKILL_SHORT[skill]}</span>'
                elif old:
                    mark = f'<span class="gone" title="{SKILL_NAMES[old]} – הוסר">' \
                           f'{SKILL_SHORT[old]}</span>'
                else:
                    mark = ""
                cells.append(f'<td class="{edge.strip()}">{mark}</td>')
        total = sum(key[0] == employee_id for key in now)
        rows.append(f'<tr><th class="name">{escape(employee.name)} <small>{employee_id}</small></th>'
                    f'{"".join(cells)}<td class="day">{total}/{employee.max_shifts}</td></tr>')
    return (f'<div class="schedule"><table><thead><tr><th class="name" rowspan="2">עובד/ת</th>{head}'
            f'<th class="day" rowspan="2">סה״כ</th></tr><tr>{shifts}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')
