"""Turn data into the Hebrew text and tables that the app shows."""

from collections import Counter
from collections.abc import Container, Iterable
from datetime import date
from html import escape
from typing import Any

from agent.plant import ROLES, SHIFTS, Assignment, Plant, week_days
from agent.shortage import Place
from agent.words import DAYS, SHIFT_NAMES, SKILL_NAMES, day_name

SHIFT_HOURS = {"morning": "06:00–14:00", "evening": "14:00–22:00", "night": "22:00–06:00"}
SHIFT_LENGTH = 8  # hours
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


def week_name(week_start: str) -> str:
    first, *_, last = (date.fromisoformat(d) for d in week_days(week_start))
    return f"{first.day}.{first.month} – {last.day}.{last.month}.{last.year}"


def short_day(day: str) -> str:
    value = date.fromisoformat(day)
    return f"{'בגדהושא'[value.weekday()]}׳ {value.day}.{value.month}"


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
    name = short_name(plant, violation["employee_id"]) if employee else violation["employee_id"]
    return f"{where}: {name} – {RULE_NAMES[violation['rule']]}"


def short_name(plant: Plant, employee_id: str) -> str:
    """Return the name, with the id only when two employees share it."""
    name = plant.employees[employee_id].name
    same = sum(e.name == name for e in plant.employees.values())
    return f"{name} {employee_id}" if same > 1 else name


def _label_name(plant: Plant, label: str) -> str:
    """Shorten a tool label such as "דנה פרץ (E06)" for the screen."""
    return short_name(plant, label.rsplit("(", 1)[1].rstrip(")"))


def _name_button(plant: Plant, employee_id: str, inside: str = "") -> str:
    # The browser opens the employee card by itself, without running the app again
    return (f'<button type="button" class="name" popovertarget="card-{employee_id}">'
            f"{inside}{escape(short_name(plant, employee_id))}</button>")


def _head(first: str, week_start: str, open_day: int, span: int = 1, extra: str = "") -> str:
    cells = []
    for i, day in enumerate(week_days(week_start)):
        value = date.fromisoformat(day)
        cells.append(f'<th colspan="{span}" class="d k{i} {"on" if i == open_day else ""}">'
                     f"{DAYS[value.weekday()]}<small>{value.day}.{value.month}</small></th>")
    rows = ' rowspan="2"' if span > 1 else ""
    return f'<tr><th class="first"{rows}>{first}</th>{"".join(cells)}{extra}</tr>'


def _new_notes(plant: Plant, schedule: Iterable[Assignment], previous: Iterable[Assignment] | None,
               agreed: Container[tuple[str, str, str]]) -> dict[Assignment, str]:
    """Describe each assignment that is new: whom it replaces, or who agreed to come."""
    notes = {}
    for place, old, new in changes(schedule, previous):
        for i, employee_id in enumerate(new):
            notes[Assignment(employee_id, *place)] = (
                f"במקום {short_name(plant, old[i])}" if i < len(old) else "שיבוץ חדש")
    return notes | {a: "הסכמה להגיע" for a in schedule if a[:3] in agreed}


def shift_table(plant: Plant, week_start: str, schedule: list[Assignment],
                previous: Iterable[Assignment] | None = None,
                agreed: Container[tuple[str, str, str]] = (), open_day: int = 0) -> str:
    """Return a row for each shift and a column for each day, with the names inside."""
    notes = _new_notes(plant, schedule, previous, agreed)
    rows = []
    for shift in SHIFTS:
        cells = []
        for i, day in enumerate(week_days(week_start)):
            people = []
            for a in sorted((a for a in schedule if a[1:3] == (day, shift)),
                            key=lambda a: (ROLES.index(a.skill), a.employee_id)):
                note = notes.get(a)
                people.append(
                    f'<div class="person {a.skill} p-{a.employee_id} {"new" if note else ""}" '
                    f'title="{SKILL_NAMES[a.skill]}">'
                    f'{_name_button(plant, a.employee_id, f"""<i class="{a.skill}"></i>""")}'
                    + (f"<em>{escape(note)}</em>" if note else "") + "</div>")
            cells.append(f'<td class="d {"on" if i == open_day else ""}">{"".join(people)}</td>')
        rows.append(f'<tr class="{shift}"><th><b class="icon {shift}"></b>{SHIFT_NAMES[shift]}'
                    f'<small dir="ltr">{SHIFT_HOURS[shift]}</small>'
                    f"</th>{''.join(cells)}</tr>")
    return _page(plant, schedule, "shifts", _head("משמרת", week_start, open_day), rows)


def people_table(plant: Plant, week_start: str, schedule: list[Assignment],
                 previous: Iterable[Assignment] | None = None,
                 agreed: Container[tuple[str, str, str]] = (), open_day: int = 0,
                 by_role: bool = False) -> str:
    """Return a row for each employee, grouped by main role.

    By default a day is one column, coloured by shift. With `by_role` every shift has its own
    column and the colour is the role the employee fills in it.
    """
    notes = _new_notes(plant, schedule, previous, agreed)
    works = {a[:3]: a for a in schedule}
    days = week_days(week_start)
    rows = []
    for role in ROLES:
        rows.append(f'<tr class="group"><th>{SKILL_GROUPS[role]}</th></tr>')
        for employee_id in (i for i, e in plant.employees.items() if e.role == role):
            cells = []
            for i, day in enumerate(days):
                found = [works.get((employee_id, day, s)) for s in SHIFTS]
                if not by_role:
                    found = [next(filter(None, found), None)]
                for n, a in enumerate(found):
                    css = f"d k{i}{' on' if i == open_day else ''}{' edge' if by_role and not n else ''}"
                    if not a:
                        cells.append(f'<td class="{css}"></td>' if by_role
                                     else f'<td class="{css} off">–</td>')
                        continue
                    note, name = notes.get(a), SHIFT_NAMES[a.shift]
                    title = " – ".join(filter(None, (name, SKILL_NAMES[a.skill], note)))
                    text = name if by_role else f'<b class="icon {a.shift}"></b>{name}'
                    text += "<em>שונה</em>" if note and not by_role else ""
                    cells.append(f'<td class="{css}"><span class="work {a.skill} {a.shift}'
                                 f'{" new" if note else ""}" title="{escape(title)}">{text}</span></td>')
            count = sum(a.employee_id == employee_id for a in schedule)
            rows.append(f'<tr class="p-{employee_id}"><th>{_name_button(plant, employee_id)}</th>'
                        f'{"".join(cells)}<td class="n">{count} מתוך '
                        f"{plant.employees[employee_id].max_shifts}</td>"
                        f'<td class="hours">{count * SHIFT_LENGTH}</td></tr>')
    span = ' rowspan="2"' if by_role else ""
    extra = (f'<th class="n"{span}>משמרות / מכסה</th><th class="hours"{span}>שעות בשבוע</th>')
    head = _head("עובד/ת", week_start, open_day, len(SHIFTS) if by_role else 1, extra)
    if by_role:
        head += "<tr>" + "".join(
            f'<th class="d {"on" if i == open_day else ""}">'
            f"{SHIFT_NAMES[s]}</th>" for i in range(len(days)) for s in SHIFTS) + "</tr>"
    return _page(plant, schedule, "people roles" if by_role else "people", head, rows)


def _page(plant: Plant, schedule: list[Assignment], kind: str, head: str,
          rows: Iterable[str]) -> str:
    """Put together a table, the employee cards and the marking of the chosen employee."""
    marks = "".join(f".schedule:has(#card-{i}:popover-open) .p-{i}{{background:#DCE5FA}}"
                    for i in plant.employees)
    cards = "".join(employee_card(plant, i, schedule) for i in plant.employees)
    return (f'<style>{marks}</style><div class="schedule {kind}"><table><thead>{head}</thead>'
            f"<tbody>{''.join(rows)}</tbody></table>{cards}</div>")


def employee_card(plant: Plant, employee_id: str, schedule: Iterable[Assignment]) -> str:
    """Return the hidden card that opens when the name is clicked."""
    person = plant.employees[employee_id]
    mine = sorted((a for a in schedule if a.employee_id == employee_id), key=lambda a: a.date)
    skills = ", ".join(SKILL_NAMES[r] for r in ROLES if r in person.skills)
    backup = ", ".join(SKILL_NAMES[r] for r in ROLES if r in person.backup_skills)
    when = " · ".join(f"{DAYS[date.fromisoformat(a.date).weekday()]} {SHIFT_NAMES[a.shift]}"
                      for a in mine)
    return (f'<div class="card" id="card-{employee_id}" popover="auto">'
            f"<p><b>{escape(person.name)} {employee_id}</b>{skills}"
            + (f"<small>רק כשאין ברירה: {backup}</small>" if backup else "")
            + f"</p><p><b>{len(mine)} מתוך {person.max_shifts}</b>משמרות השבוע</p>"
              f"<p><b>{sum(a.shift == 'night' for a in mine)}</b>לילות</p>"
              f"<p>{when or 'אין משמרות השבוע'}</p>"
              f'<button type="button" popovertarget="card-{employee_id}" '
              'popovertargetaction="hide">סגירה</button></div>')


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


def options_title(plant: Plant, options: Iterable[dict[str, Any]]) -> str:
    """Ask who replaces whom, when all the options are about the same place."""
    places = {(r["instead_of"], r["date"], r["shift"])
              for option in options for r in option["replacements"]}
    if len(places) != 1:
        return "איזו אפשרות להחלפה עדיפה לך?"
    (who, day, shift), = places
    return f"מי יחליף את {_label_name(plant, who)} ב{day_name(day)}, משמרת {SHIFT_NAMES[shift]}?"


def choice_text(plant: Plant, option: dict[str, Any]) -> str:
    """Say who replaces whom in the option the manager picked."""
    pairs = [f"{_label_name(plant, r['employee'])} במקום {_label_name(plant, r['instead_of'])}"
             for r in option["replacements"]]
    return f": {', '.join(pairs)}" if pairs else ""


def more_changes(plant: Plant, option: dict[str, Any], schedule: Iterable[Assignment],
                 previous: Iterable[Assignment]) -> list[str]:
    """Say who else moves in an option, besides the replacement itself."""
    replaced = {(r["date"], r["shift"], _label_name(plant, r["instead_of"]))
                for r in option["replacements"]}
    lines = []
    for (day, shift, _), before, after in changes(schedule, previous):
        left = [short_name(plant, i) for i in before]
        if all((day, shift, name) in replaced for name in left):
            continue
        came = ", ".join(short_name(plant, i) for i in after)
        lines.append(f"{came} במקום {', '.join(left)}, {day_name(day)}, {SHIFT_NAMES[shift]}")
    return lines


def option_html(plant: Plant, option: dict[str, Any], more: Iterable[str] = ()) -> str:
    """Describe one replacement option for the manager to compare."""
    parts = []
    several = len(option["replacements"]) > 1
    for r in option["replacements"]:
        swaps = r["swaps_last_12_months"]
        parts.append(
            f"<h4>{escape(_label_name(plant, r['employee']))}</h4>"
            + (f"<p>במקום {escape(_label_name(plant, r['instead_of']))}, {day_name(r['date'])}, "
               f"{SHIFT_NAMES[r['shift']]}</p>" if several else "")
            + ("<p class=warn>מנהל במקום מפעיל</p>" if r["manager_as_operator"] else "")
            + _numbers([("עובדים שהסידור שלהם משתנה", len(option["affected"])),
                        ("החלפות לטובת אחרים", swaps["helped_others"]),
                        ("בקשות להחלפה", swaps["requested"])]))
    if lines := [f"<p>{escape(line)}</p>" for line in more]:
        parts.append(f"<p><b>שינויים נוספים בסידור:</b></p>{''.join(lines)}")
    return f'<div class="option">{"".join(parts)}</div>'


def _numbers(items: Iterable[tuple[str, Any]]) -> str:
    return "<dl>" + "".join(f"<div><dt>{name}</dt><dd>{value}</dd></div>"
                            for name, value in items) + "</dl>"


def place_html(plant: Plant, place: Place) -> str:
    """Describe one shift where the manager can handle a shortage."""
    people = "<br>".join(escape(short_name(plant, i)) for i in place.could_come)
    numbers = _numbers([
        (f"כיסוי ({place.filled} מתוך {place.total})", f"{place.filled / place.total:.1%}"),
        (f"חסר: {SKILL_NAMES[place.skill]}", place.short)])
    return (f'<div class="option"><h4><b class="icon {place.shift}"></b>{SHIFT_NAMES[place.shift]}'
            f'</h4><p>{day_name(place.date)}, <bdi dir="ltr">{SHIFT_HOURS[place.shift]}</bdi></p>'
            f"{numbers}"
            f"<p><b>מועמדים לבדיקה:</b><br>{people or 'אין עובדים מתאימים'}</p></div>")


def shortage_texts(places: Iterable[Place]) -> list[str]:
    """Describe what is missing. Alternatives for the same missing person are one line."""
    places = list(places)
    if len(places) > 1 and places[0].total - places[0].filled == 1:
        return [f"{day_name(places[0].date)}: חסר {SKILL_NAMES[places[0].skill]} (1)"]
    return [f"{day_name(p.date)}, {SHIFT_NAMES[p.shift]}: חסר {SKILL_NAMES[p.skill]} ({p.short})"
            for p in places]
