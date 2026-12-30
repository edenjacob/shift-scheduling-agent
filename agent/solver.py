"""Build a weekly schedule with an optimization solver."""

from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise

import pulp

from agent.plant import Assignment, Plant, night_workers, shift_day, week_days

TIME_LIMIT_SECONDS = 30  # usually 1-3 seconds, a free server is slower
USUAL_SHIFTS = 4

MAX_OPTIONS = 3
ENOUGH_OPTIONS = 2  # with fewer, a manager may be offered as an operator
MORE_CHANGES = 2  # how many more changes than the best option another option may have

# What the solver avoids, from the most important to the least
MISSING_COST = 10_000
BACKUP_COST = 1_000  # a manager who works as an operator
CHANGE_COST = 100
PROPOSAL_COST = 10  # dropping a change the manager already saw
NIGHT_GAP_COST = 2  # most nights minus fewest nights, in each role
EXTRA_SHIFT_COST = 1


@dataclass(frozen=True)
class Solution:
    feasible: bool
    schedule: list[Assignment]  # empty when not feasible
    missing: dict[tuple[str, str, str], int]  # date, shift, skill -> people short


def solve(plant: Plant, week_start: str, existing: Iterable[Assignment] = (),
          proposal: Iterable[Assignment] = ()) -> Solution:
    """Cover every requirement of the week, changing `existing` as little as possible.

    `existing` may include other weeks. They are not changed, but the rest rule
    between Saturday night and Sunday morning takes them into account.
    `proposal` is a newer schedule that was not approved. It only breaks ties.
    """
    existing, proposal = set(existing), set(proposal)
    solution = _solve(plant, week_start, existing, proposal)
    backups = {s for e in plant.employees.values() for s in e.backup_skills}
    if any(skill in backups for _, _, skill in solution.missing):
        return _solve(plant, week_start, existing, proposal, use_backups=True)
    return solution


def find_options(plant: Plant, week_start: str, existing: Iterable[Assignment],
                 best: list[Assignment]) -> list[list[Assignment]]:
    """Return `best` and up to two more schedules, each with a different replacement."""
    existing = set(existing)
    days = week_days(week_start)
    current = {a for a in existing if a.date in days}
    places = {a[1:] for a in current if a[:3] not in plant.available}  # left without an employee
    limit = len(current - set(best)) + MORE_CHANGES
    options = [best]
    for use_backups in (False, True):
        while places and len(options) < (ENOUGH_OPTIONS if use_backups else MAX_OPTIONS):
            used = [{a for a in option if a[1:] in places and a not in current}
                    for option in options]
            try:
                other = _solve(plant, week_start, existing, use_backups=use_backups,
                               avoid=used, max_changes=limit)
            except RuntimeError:  # out of time: show the options that were found
                break
            if not other.feasible:
                break
            options.append(other.schedule)
    return options


def _solve(plant: Plant, week_start: str, existing: set[Assignment],
           proposal: Iterable[Assignment] = (), *, use_backups: bool = False,
           avoid: Iterable[set[Assignment]] = (), max_changes: int | None = None) -> Solution:
    days = week_days(week_start)
    required = {key: n for key, n in plant.required.items() if key[0] in days}
    if not required:
        raise ValueError(f"No requirements for the week of {week_start}")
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
        if (skill in employee.skills
            or skill in employee.backup_skills
            and (use_backups or (employee_id, day, shift, skill) in current))
        and (employee_id, day, shift) in plant.available
        and (employee_id, day, shift) not in rested_out
    ]
    problem = pulp.LpProblem("shifts", pulp.LpMinimize)
    works = {a: problem.add_variable(f"works_{i}", cat="Binary") for i, a in enumerate(options)}
    short = {key: problem.add_variable(f"short_{i}", 0, n)
             for i, (key, n) in enumerate(required.items())}
    extra = {e: problem.add_variable(f"extra_{e}", 0) for e in plant.employees}

    groups = {role: ids for role, ids in night_workers(plant, week_start).items() if ids}
    most = {role: problem.add_variable(f"most_{role}", 0) for role in groups}
    fewest = {role: problem.add_variable(f"fewest_{role}", 0) for role in groups}

    kept = pulp.lpSum(works[a] for a in current if a in works)
    backups = pulp.lpSum(v for a, v in works.items() if a not in current
                         and a.skill not in plant.employees[a.employee_id].skills)
    problem += (
        MISSING_COST * pulp.lpSum(short.values())
        + BACKUP_COST * backups
        - CHANGE_COST * kept
        - PROPOSAL_COST * pulp.lpSum(works[a] for a in proposal if a in works and a not in current)
        + NIGHT_GAP_COST * pulp.lpSum(most[role] - fewest[role] for role in groups)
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

    for role, ids in groups.items():
        for employee_id in ids:
            nights = total(employee_id=employee_id, shift="night")
            problem += most[role] >= nights
            problem += fewest[role] <= nights
    for used in avoid:
        problem += pulp.lpSum(works[a] for a in used if a in works) <= len(used) - 1
    if max_changes is not None:
        problem += kept >= len(current) - max_changes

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
