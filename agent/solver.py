"""Build a weekly schedule with an optimization solver."""

from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise

import pulp

from agent.plant import Assignment, Plant, shift_day, week_days

TIME_LIMIT_SECONDS = 10
USUAL_SHIFTS = 4

# Each goal outweighs all the goals after it
MISSING_COST = 10_000
CHANGE_COST = 100
EXTRA_SHIFT_COST = 1


@dataclass(frozen=True)
class Solution:
    feasible: bool
    schedule: list[Assignment]  # empty when not feasible
    missing: dict[tuple[str, str, str], int]  # date, shift, skill -> people short


def solve(plant: Plant, week_start: str, existing: Iterable[Assignment] = ()) -> Solution:
    """Cover every requirement of the week, changing `existing` as little as possible.

    `existing` may include other weeks. They are not changed, but the rest rule
    between Saturday night and Sunday morning takes them into account.
    """
    days = week_days(week_start)
    required = {key: n for key, n in plant.required.items() if key[0] in days}
    if not required:
        raise ValueError(f"No requirements for the week of {week_start}")
    existing = set(existing)
    current = {a for a in existing if a.date in days}

    # The morning after a night shift, across the week border
    rested_out = {(a.employee_id, days[0], "morning") for a in existing
                  if a.shift == "night" and a.date == shift_day(days[0], -1)}
    rested_out |= {(a.employee_id, days[-1], "night") for a in existing
                   if a.shift == "morning" and a.date == shift_day(days[-1], 1)}

    options = [
        Assignment(employee_id, day, shift, skill)
        for day, shift, skill in required
        for employee_id, employee in plant.employees.items()
        if skill in employee.skills
        and (employee_id, day, shift) in plant.available
        and (employee_id, day, shift) not in rested_out
    ]
    problem = pulp.LpProblem("shifts", pulp.LpMinimize)
    works = {a: problem.add_variable(f"works_{i}", cat="Binary") for i, a in enumerate(options)}
    short = {key: problem.add_variable(f"short_{i}", 0, n)
             for i, (key, n) in enumerate(required.items())}
    extra = {e: problem.add_variable(f"extra_{e}", 0) for e in plant.employees}

    kept = pulp.lpSum(works[a] for a in current if a in works)
    problem += (
        MISSING_COST * pulp.lpSum(short.values())
        - CHANGE_COST * kept
        + EXTRA_SHIFT_COST * pulp.lpSum(extra.values())
    )

    def total(**match: str) -> pulp.LpAffineExpression:
        return pulp.lpSum(
            v for a, v in works.items() if all(getattr(a, k) == x for k, x in match.items())
        )

    for (day, shift, skill), count in required.items():
        problem += total(date=day, shift=shift, skill=skill) + short[day, shift, skill] == count
    for employee_id, employee in plant.employees.items():
        week = total(employee_id=employee_id)
        problem += week <= employee.max_shifts
        problem += extra[employee_id] >= week - USUAL_SHIFTS
        for day in days:
            problem += total(employee_id=employee_id, date=day) <= 1
        for day, next_day in pairwise(days):
            night = total(employee_id=employee_id, date=day, shift="night")
            problem += night + total(employee_id=employee_id, date=next_day, shift="morning") <= 1

    # One thread and no gap: the same input always gives the same schedule
    stats = problem.solve(
        pulp.HiGHS(msg=False, timeLimit=TIME_LIMIT_SECONDS, threads=1, gapRel=0)
    )
    if stats.status_str != "Optimal":
        raise RuntimeError(f"The solver stopped without a proven answer: {stats.status_str}")

    missing = {key: round(v.value()) for key, v in short.items() if v.value() > 0.5}
    schedule = sorted((a for a, v in works.items() if v.value() > 0.5),
                      key=lambda a: (a.date, a.shift, a.skill, a.employee_id))
    return Solution(not missing, [] if missing else schedule, missing)
