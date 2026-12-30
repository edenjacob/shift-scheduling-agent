"""Find where the manager can handle a shortage, for the screen. The model does not use this."""

from collections.abc import Iterable
from dataclasses import dataclass, replace

from agent.plant import SHIFTS, Assignment, Plant, week_days
from agent.solver import solve


@dataclass(frozen=True)
class Place:
    """One shift where people are missing while everything else is covered."""
    date: str
    shift: str
    skill: str
    short: int
    filled: int
    total: int
    could_come: tuple[str, ...]  # qualified, but not available at that time


def find_places(plant: Plant, week_start: str, existing: Iterable[Assignment]) -> list[Place]:
    """Return the shifts where the shortage can be, or nothing if the week can be covered.

    The solver reports one place. When a single person is missing, the same gap can often be
    moved to another shift of that day, so each shift is checked.
    """
    existing = list(existing)
    missing = solve(plant, week_start, existing).missing
    days = set(week_days(week_start))
    total = sum(n for (day, _, _), n in plant.required.items() if day in days)
    short = sum(missing.values())
    found = dict(missing)
    if short == 1:
        (day, _, skill), = missing
        found = {(day, s, skill): 1 for s in SHIFTS
                 if (day, s, skill) in missing or _covers_without(plant, week_start, existing,
                                                                  (day, s, skill))}
    return [
        Place(day, shift, skill, count, total - short, total, tuple(
            i for i, e in plant.employees.items()
            if skill in e.skills and (i, day, shift) not in plant.available))
        for (day, shift, skill), count in sorted(
            found.items(), key=lambda item: (item[0][0], SHIFTS.index(item[0][1]), item[0][2]))
    ]


def can_solve(plant: Plant, week_start: str, existing: Iterable[Assignment], place: Place,
              employee_id: str) -> bool:
    """Check that the week is fully covered if this employee comes. Changes nothing."""
    if place.total - place.filled > 1:
        return False  # one more person can fill only one missing place
    available = {*plant.available, (employee_id, place.date, place.shift)}
    return solve(replace(plant, available=available), week_start, existing).feasible


def _covers_without(plant: Plant, week_start: str, existing: list[Assignment],
                    place: tuple[str, str, str]) -> bool:
    """Check that one person less in this place is enough to cover the rest of the week."""
    if not plant.required.get(place):
        return False
    required = {**plant.required, place: plant.required[place] - 1}
    return solve(replace(plant, required=required), week_start, existing).feasible
