"""Load the plant data and define the types shared by the tools."""

import csv
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

DATA_DIR = Path(__file__).parent.parent / "data"
SHIFTS = ("morning", "evening", "night")
ROLES = ("shift_manager", "machine_operator", "quality_inspector")


class Assignment(NamedTuple):
    employee_id: str
    date: str
    shift: str
    skill: str


@dataclass(frozen=True)
class Employee:
    name: str
    skills: frozenset[str]
    max_shifts: int
    backup_skills: frozenset[str] = frozenset()  # used only when there is no other way
    swaps_requested: int = 0  # in the last 12 months
    swaps_helped: int = 0

    @property
    def role(self) -> str:
        """The main role. Some employees have two skills."""
        return next(r for r in ROLES if r in self.skills)


@dataclass(frozen=True)
class Plant:
    employees: dict[str, Employee]
    available: set[tuple[str, str, str]]  # employee_id, date, shift
    required: dict[tuple[str, str, str], int]  # date, shift, skill


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def load_plant(folder: Path = DATA_DIR) -> Plant:
    employees = {
        r["employee_id"]: Employee(
            r["name"], frozenset(r["skills"].split(";")), int(r["max_shifts_per_week"]),
            frozenset(filter(None, r["backup_skills"].split(";"))),
            int(r["swaps_requested_12m"]), int(r["swaps_helped_12m"]),
        )
        for r in _read(folder / "employees.csv")
    }
    available = {
        (r["employee_id"], r["date"], r["shift"])
        for r in _read(folder / "availability.csv")
        if r["available"] == "true"
    }
    required = {
        (r["date"], r["shift"], r["skill"]): int(r["count"])
        for r in _read(folder / "requirements.csv")
    }
    return Plant(employees, available, required)


def shift_day(day: str, offset: int) -> str:
    """Return the ISO date that is `offset` days after `day`."""
    return (date.fromisoformat(day) + timedelta(days=offset)).isoformat()


def week_days(week_start: str) -> list[str]:
    """Return the seven dates of a week. A week starts on Sunday."""
    if date.fromisoformat(week_start).weekday() != 6:
        raise ValueError(f"{week_start} is not a Sunday")
    return [shift_day(week_start, i) for i in range(7)]


def night_workers(plant: Plant, week_start: str) -> dict[str, list[str]]:
    """Return, for each role, the employees who can work at least one night this week."""
    days = week_days(week_start)
    groups: dict[str, list[str]] = {role: [] for role in ROLES}
    for employee_id, employee in plant.employees.items():
        if any((employee_id, day, "night") in plant.available for day in days):
            groups[employee.role].append(employee_id)
    return groups
