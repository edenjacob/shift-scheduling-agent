"""Turn data into the Hebrew text and tables that the app shows."""

from collections import Counter
from collections.abc import Iterable
from datetime import date
from html import escape
from typing import Any

from agent.plant import SHIFTS, Assignment, Plant, night_workers, week_days

DAYS = ("שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון")  # Monday first, as in Python
SHIFT_NAMES = {"morning": "בוקר", "evening": "ערב", "night": "לילה"}
SKILL_NAMES = {"shift_manager": "מנהל משמרת", "machine_operator": "מפעיל מכונות",
               "quality_inspector": "מבקר איכות"}
SKILL_SHORT = {"shift_manager": "מנ׳", "machine_operator": "מפ׳", "quality_inspector": "אכ׳"}
SHIFT_ICONS = {"morning": "☀\ufe0e", "evening": "◐", "night": "☾"}
SKILL_GROUPS = {"shift_manager": "מנהלי משמרת", "machine_operator": "מפעילי מכונות",
                "quality_inspector": "מבקרי איכות"}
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
    return (f'<div class="schedule full"><table><thead><tr><th class="name" rowspan="2">עובד/ת</th>{head}'
            f'<th class="day" rowspan="2">סה״כ</th></tr><tr>{shifts}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def _person(plant: Plant, employee_id: str) -> str:
    return f"{escape(plant.employees[employee_id].name)} <small>{employee_id}</small>"


def _table(kind: str, head: Iterable[str], rows: Iterable[str]) -> str:
    cells = "".join(f"<th>{h}</th>" for h in head)
    return (f'<div class="schedule {kind}"><table><thead><tr>{cells}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def _chip(a: Assignment, group: str, state: str = "") -> str:
    text = f"{SHIFT_ICONS[a.shift]} {SHIFT_NAMES[a.shift]}"
    if a.skill != group:
        text += f"<small>{SKILL_NAMES[a.skill]}</small>"
    note = {"new": " – שיבוץ חדש", "gone": " – הוסר"}.get(state, "")
    return (f'<span class="chip {a.skill} {a.shift} {state}" '
            f'title="{SKILL_NAMES[a.skill]}{note}">{text}</span>')


def week_table(plant: Plant, week_start: str, schedule: Iterable[Assignment],
               previous: Iterable[Assignment] | None = None,
               skill: str | None = None, search: str = "") -> str:
    """Return a row for each employee and a column for each day, grouped by role."""
    now = set(schedule)
    before = now if previous is None else set(previous)
    days = week_days(week_start)
    rows = []
    for group, title in SKILL_GROUPS.items():
        people = [
            i for i, e in plant.employees.items()
            if e.role == group
            and (skill is None or skill in e.skills
                 or any(a.employee_id == i and a.skill == skill for a in now))
            and search.strip() in f"{e.name} {i}"
        ]
        if people:
            rows.append(f'<tr class="group"><th colspan="9"><i class="{group}"></i>{title} '
                        f'<small>{len(people)}</small></th></tr>')
        for employee_id in people:
            cells = []
            for day in days:
                chips = [_chip(a, group, "gone") for a in sorted(before - now)
                         if a[:2] == (employee_id, day)]
                chips += [_chip(a, group, "" if a in before else "new") for a in sorted(now)
                          if a[:2] == (employee_id, day)]
                cells.append(f"<td>{''.join(chips) or '<b class=off>–</b>'}</td>")
            total = sum(a.employee_id == employee_id for a in now)
            rows.append(f'<tr><th class="name">{_person(plant, employee_id)}</th>{"".join(cells)}'
                        f"<td>{total}/{plant.employees[employee_id].max_shifts}</td></tr>")
    if not rows:
        return '<div class="empty">לא נמצאו עובדים מתאימים.</div>'
    head = [f"{DAYS[date.fromisoformat(d).weekday()]}<br><small>{date.fromisoformat(d).day}."
            f"{date.fromisoformat(d).month}</small>" for d in days]
    return _table("week", ["עובד/ת", *head, "סה״כ"], rows)


def day_table(plant: Plant, day: str, schedule: Iterable[Assignment],
              previous: Iterable[Assignment] | None = None) -> str:
    """Return who works in each shift of one day."""
    now = sorted(a for a in schedule if a.date == day)
    before = set(now if previous is None else previous)
    rows = []
    for skill, name in SKILL_NAMES.items():
        cells = []
        for shift in SHIFTS:
            people = "".join(
                f'<span class="chip {skill} morning {"" if a in before else "new"}">'
                f"{_person(plant, a.employee_id)}</span>"
                for a in now if a.shift == shift and a.skill == skill)
            cells.append(f"<td>{people or '<b class=off>–</b>'}</td>")
        rows.append(f'<tr><th class="name">{name}</th>{"".join(cells)}</tr>')
    status = []
    for shift in SHIFTS:
        needed = sum(n for (d, s, _), n in plant.required.items() if (d, s) == (day, shift))
        count = sum(a.shift == shift for a in now)
        status.append(f"<td>{'✔' if count == needed else '✖'} {count}/{needed}</td>")
    rows.append(f'<tr class="total"><th class="name">איוש</th>{"".join(status)}</tr>')
    return _table("day-view", ["תפקיד", *(f"{SHIFT_ICONS[s]} {SHIFT_NAMES[s]}" for s in SHIFTS)],
                  rows)


def changes(schedule: Iterable[Assignment], previous: Iterable[Assignment] | None,
            ) -> list[tuple[tuple[str, str, str], list[str], list[str]]]:
    """Return each changed place (date, shift, skill) with the ids before and after."""
    now = set(schedule)
    before = now if previous is None else set(previous)
    places: dict[tuple[str, str, str], tuple[list[str], list[str]]] = {}
    for side, moved in enumerate((before - now, now - before)):
        for a in sorted(moved):
            places.setdefault((a.date, a.shift, a.skill), ([], []))[side].append(a.employee_id)
    order = sorted(places, key=lambda p: (p[0], SHIFTS.index(p[1]), p[2]))
    return [(p, *places[p]) for p in order]


def changes_table(plant: Plant, moved: Iterable[tuple[tuple[str, str, str], list[str], list[str]]],
                  ) -> str:
    rows = []
    for (day, shift, skill), old, new in moved:
        sides = [
            "".join(f'<span class="chip {skill} morning {state}">{_person(plant, i)}</span>'
                    for i in people) or "<b class=off>–</b>"
            for people, state in ((old, "gone"), (new, "new"))]
        rows.append(f'<tr><th class="name">{day_name(day)}</th>'
                    f"<td>{SHIFT_ICONS[shift]} {SHIFT_NAMES[shift]}</td>"
                    f"<td>{SKILL_NAMES[skill]}</td><td>{sides[0]}</td><td>{sides[1]}</td></tr>")
    return _table("changes", ["תאריך", "משמרת", "תפקיד", "לפני", "אחרי"], rows)


def coverage(plant: Plant, week_start: str, schedule: Iterable[Assignment],
             ) -> tuple[int, int, int, int]:
    """Return fully staffed shifts, all shifts, filled places and all places in a week."""
    days = set(week_days(week_start))
    need = {place: n for place, n in plant.required.items() if place[0] in days}
    have = Counter((a.date, a.shift, a.skill) for a in schedule)
    shifts = {place[:2] for place in need}
    short = {place[:2] for place, n in need.items() if have[place] < n}
    filled = sum(min(have[place], n) for place, n in need.items())
    return len(shifts) - len(short), len(shifts), filled, sum(need.values())


def night_gap(plant: Plant, week_start: str, schedule: Iterable[Assignment]) -> int:
    """Return the largest gap between most and fewest nights inside one role."""
    nights = Counter(a.employee_id for a in schedule if a.shift == "night")
    groups = [[nights[i] for i in ids] for ids in night_workers(plant, week_start).values() if ids]
    return max((max(group) - min(group) for group in groups), default=0)


def option_html(option: dict[str, Any]) -> str:
    """Describe one replacement option for the manager to compare."""
    parts = []
    for r in option["replacements"]:
        swaps = r["swaps_last_12_months"]
        parts.append(
            f"<h4>{escape(r['employee'])}</h4>"
            f"<p>במקום {escape(r['instead_of'])}<br>{day_name(r['date'])}, "
            f"{SHIFT_NAMES[r['shift']]}</p>"
            + ("<p class=warn>מנהל במקום מפעיל</p>" if r["manager_as_operator"] else "")
            + f"<p>ביקש/ה החלפה: <b>{swaps['requested']}</b><br>"
              f"עזר/ה לאחרים: <b>{swaps['helped_others']}</b><br>"
              "<small>ב-12 החודשים האחרונים</small></p>")
    lines = []
    for person in option["affected"]:
        changed = [
            f"{name} {person[f'{key}_before']} ← {person[f'{key}_after']}"
            for key, name in (("shifts", "משמרות"), ("nights", "לילות"))
            if person[f"{key}_before"] != person[f"{key}_after"]]
        lines.append(f"<li>{escape(person['employee'])}: "
                     f"{', '.join(changed) or 'אותו מספר משמרות ולילות'}</li>")
    return (f'<div class="option">{"".join(parts)}<p>עובדים מושפעים: <b>{len(lines)}</b></p>'
            f"<ul>{''.join(lines)}</ul></div>")
