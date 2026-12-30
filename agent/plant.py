"""Load the plant data and define the types shared by the tools."""

import csv
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

DATA_DIR = Path(__file__).parent.parent / "data"
SHIFTS = ("morning", "evening", "night")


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
            r["name"], frozenset(r["skills"].split(";")), int(r["max_shifts_per_week"])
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
