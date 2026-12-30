"""Check a schedule against every rule, independently of the solver."""

from collections import Counter
from collections.abc import Iterable

from agent.plant import Assignment, Plant, shift_day, week_days


def validate(
    plant: Plant, week_start: str, schedule: Iterable[Assignment],
    existing: Iterable[Assignment] = (),
) -> list[dict[str, str]]:
    """Return the violations, or an empty list for a valid schedule.

    `existing` holds the schedules of other weeks, for the rest rule.
    """
    days = week_days(week_start)
    schedule = list(schedule)
    found: list[dict[str, str]] = []

    def report(rule: str, a: Assignment) -> None:
        found.append({"rule": rule, "employee_id": a.employee_id, "date": a.date, "shift": a.shift})

    per_day: Counter[tuple[str, str]] = Counter()
    per_week: Counter[str] = Counter()
    covered: Counter[tuple[str, str, str]] = Counter()
    for a in schedule:
        employee = plant.employees.get(a.employee_id)
        if employee is None:
            report("unknown_employee", a)
            continue
        if a.date not in days:
            report("outside_week", a)
            continue
        if a.skill not in employee.skills | employee.backup_skills:
            report("missing_skill", a)
        if (a.employee_id, a.date, a.shift) not in plant.available:
            report("not_available", a)
        per_day[a.employee_id, a.date] += 1
        if per_day[a.employee_id, a.date] == 2:
            report("two_shifts_in_a_day", a)
        per_week[a.employee_id] += 1
        if per_week[a.employee_id] == employee.max_shifts + 1:
            report("too_many_shifts", a)
        covered[a.date, a.shift, a.skill] += 1

    other_weeks = [a for a in existing if a.date not in days]
    nights = {(a.employee_id, a.date) for a in [*schedule, *other_weeks] if a.shift == "night"}
    for a in [*schedule, *other_weeks]:
        day_before = shift_day(a.date, -1)
        touches_week = a.date in days or day_before in days
        if a.shift == "morning" and touches_week and (a.employee_id, day_before) in nights:
            report("morning_after_night", a)

    for day in days:
        needs = {(d, s, k): n for (d, s, k), n in plant.required.items() if d == day}
        slots = needs.keys() | {key for key in covered if key[0] == day}
        for key in sorted(slots):
            if covered[key] != needs.get(key, 0):
                found.append({"rule": "wrong_staffing", "date": key[0], "shift": key[1],
                              "skill": key[2], "required": str(needs.get(key, 0)),
                              "assigned": str(covered[key])})
    return found
