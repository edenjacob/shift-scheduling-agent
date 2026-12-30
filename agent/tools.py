"""The four tools the agent can call, and the approval step it cannot."""

import csv
import inspect
import io
import json
import shutil
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.plant import DATA_DIR, SHIFTS, Assignment, load_plant, week_days
from agent.solver import find_options, solve
from agent.validator import validate
from agent.words import day_name

Result = dict[str, Any]


@dataclass(frozen=True)
class AvailabilityChange:
    employee_id: str
    date: str
    shifts: tuple[str, ...]
    available: bool


def _schema(name: str, description: str, properties: Result, required: list[str]) -> Result:
    parameters = {"type": "object", "properties": properties, "required": required,
                  "additionalProperties": False}
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": parameters}}


_WEEK = {"type": "string", "description": "The Sunday that starts the week, YYYY-MM-DD"}
_EMPLOYEE = {"type": "string",
             "description": "Employee id such as E06, or the name exactly as the user wrote it, "
                            "in Hebrew letters"}

TOOL_SCHEMAS = [
    _schema(
        "get_availability",
        "Show skills, weekly limit, unavailable shifts and who works when in the current schedule, "
        "for one employee or for everyone. Changes nothing.",
        {"week_start": _WEEK, "employee": _EMPLOYEE}, ["week_start"],
    ),
    _schema(
        "update_availability",
        "Ask to change when an employee can work. Nothing changes until the user approves.",
        {
            "employee": _EMPLOYEE,
            "date": {"type": "string", "description": "YYYY-MM-DD"},
            "shift": {"type": "string", "enum": [*SHIFTS, "all"]},
            "available": {"type": "boolean"},
        },
        ["employee", "date", "shift", "available"],
    ),
    _schema(
        "solve_schedule",
        "Build the week's schedule, keeping the current one as much as possible. "
        "Returns a schedule_id, or the requirements that cannot be covered. "
        "When someone has to be replaced it also returns up to three options.",
        {"week_start": _WEEK}, ["week_start"],
    ),
    _schema(
        "validate_schedule",
        "Check a schedule against every rule. An empty violations list means it is valid.",
        {"schedule_id": {"type": "string", "description": "The id from solve_schedule"}},
        ["schedule_id"],
    ),
]


class Toolbox:
    """Holds the state of one conversation: data, schedules and pending requests."""

    def __init__(self, workspace: Path, source: Path = DATA_DIR) -> None:
        # Work on a copy, so the original data never changes
        workspace.mkdir(parents=True, exist_ok=True)
        for name in ("employees.csv", "availability.csv", "requirements.csv"):
            if not (workspace / name).exists():
                shutil.copyfile(source / name, workspace / name)
        self._workspace = workspace
        self.plant = load_plant(workspace)
        self.schedules: dict[str, tuple[str, list[Assignment]]] = {}  # id -> week, schedule
        self.current: dict[str, str] = {}  # week -> id of its latest schedule
        self.approved: dict[str, str] = {}  # week -> id of the schedule the user approved
        self.approved_before: set[str] = set()  # every id that was approved
        self.compared: dict[str, str] = {}  # id -> id of the schedule it was built from
        self.options: dict[str, list[str]] = {}  # id -> ids of all the options it belongs to
        self.pending: dict[str, AvailabilityChange] = {}
        self._requests = 0
        self._tools: dict[str, Callable[..., Result]] = {
            "get_availability": self.get_availability,
            "update_availability": self.update_availability,
            "solve_schedule": self.solve_schedule,
            "validate_schedule": self.validate_schedule,
        }

    def call(self, name: str, arguments: str) -> Result:
        """Run a tool the model asked for. Mistakes come back as an error, never raised."""
        tool = self._tools.get(name)
        if tool is None:
            return {"error": f"Unknown tool: {name}"}
        try:
            values = json.loads(arguments or "{}")
            if not isinstance(values, dict):
                return {"error": "Arguments must be a JSON object"}
            inspect.signature(tool).bind(**values)
        except (ValueError, TypeError) as error:
            return {"error": f"Bad arguments: {error}"}
        for key, value in values.items():
            expected = bool if key == "available" else str
            if not isinstance(value, expected):
                return {"error": f"{key} must be a {expected.__name__}"}
        try:
            return tool(**values)
        except (ValueError, RuntimeError) as error:
            return {"error": str(error)}

    # Tools

    def get_availability(self, week_start: str, employee: str = "") -> Result:
        days = self._week(week_start)
        ids = [self._find(employee)] if employee else list(self.plant.employees)
        current_id = self.current.get(week_start)
        schedule = self.schedules[current_id][1] if current_id else []
        rows = []
        for employee_id in ids:
            person = self.plant.employees[employee_id]
            off = {day: [s for s in SHIFTS if (employee_id, day, s) not in self.plant.available]
                   for day in days}
            rows.append({
                "employee": self.label(employee_id),
                "skills": sorted(person.skills),
                "max_shifts_per_week": person.max_shifts,
                "unavailable": {day: shifts for day, shifts in off.items() if shifts},
            })
            if employee:
                rows[-1]["works"] = {a.date: a.shift for a in sorted(schedule, key=lambda a: a.date)
                                     if a.employee_id == employee_id}
                rows[-1]["swaps_last_12_months"] = self.swaps(employee_id)
                if person.backup_skills:
                    rows[-1]["only_if_no_other_way"] = sorted(person.backup_skills)
        result: Result = {"week_start": week_start, "employees": rows}
        if not current_id:
            return {**result, "schedule": "not built yet"}
        approved = self.approved.get(week_start) == current_id
        result["schedule_status"] = ("approved by the user" if approved
                                     else "proposed, not approved by the user yet")
        if not employee:
            result["schedule"] = self._table(schedule)
        return result

    def update_availability(self, employee: str, date: str, shift: str, available: bool) -> Result:
        employee_id = self._find(employee)
        self._known_date(date)
        if shift not in (*SHIFTS, "all"):
            raise ValueError(f"Unknown shift: {shift}. Use one of {', '.join(SHIFTS)} or all")
        shifts = SHIFTS if shift == "all" else (shift,)
        change = AvailabilityChange(employee_id, date, shifts, available)
        if all(((employee_id, date, s) in self.plant.available) == available for s in shifts):
            return {"status": "already_so", **self._describe(change)}
        self._requests += 1
        request_id = f"R{self._requests}"
        self.pending[request_id] = change
        return {"status": "awaiting_approval", "request_id": request_id, **self._describe(change)}

    def solve_schedule(self, week_start: str) -> Result:
        self._week(week_start)
        # What the employees already know is the approved schedule, not a newer proposal
        latest_id = self.current.get(week_start)
        base_id = self.approved.get(week_start, latest_id)
        base = self.schedules[base_id][1] if base_id else []
        existing = [*base, *(a for week, i in self.current.items() if week != week_start
                             for a in self.schedules[i][1])]
        proposal = self.schedules[latest_id][1] if latest_id else []
        solution = solve(self.plant, week_start, existing, proposal)
        if not solution.feasible:
            return {"status": "infeasible", "week_start": week_start, "missing": [
                {"date": day, "shift": shift, "skill": skill, "people_short": count,
                 "could_be_asked_to_come": self._qualified_off(day, shift, skill)}
                for (day, shift, skill), count in solution.missing.items()
            ], "note": "Everyone else with that skill already works that day or cannot help"}
        found = [solution.schedule]
        if base_id:
            found = find_options(self.plant, week_start, existing, solution.schedule)
            found.sort(key=lambda s: self._disruption(base, s))
        ids = []
        for schedule in found:
            ids.append(f"S{len(self.schedules) + 1}")
            self.schedules[ids[-1]] = (week_start, schedule)
            if base_id:
                self.compared[ids[-1]] = base_id
        schedule_id, schedule = ids[0], found[0]
        self.current[week_start] = schedule_id
        # Every option is checked by the validator before the user can see it
        ids = [i for i in ids if i == schedule_id or not self.violations(i)]
        self.options.update(dict.fromkeys(ids, ids))

        if (base_id and base_id == latest_id == self.approved.get(week_start)
                and set(base) == set(schedule)):
            # The same schedule under a new id does not need another approval
            self.approved[week_start] = schedule_id
            self.approved_before.add(schedule_id)

        result = {"status": "solved", "schedule_id": schedule_id,
                  "schedule": self._table(schedule)}
        if base_id:
            old, new = set(base), set(schedule)
            result["changes"] = {"removed": self._rows(old - new), "added": self._rows(new - old)}
        if len(ids) > 1:
            result["options"] = [{"option": n, **self.option(i)} for n, i in enumerate(ids, 1)]
        return result

    def validate_schedule(self, schedule_id: str) -> Result:
        if schedule_id not in self.schedules:
            raise ValueError(f"Unknown schedule: {schedule_id}")
        week_start, schedule = self.schedules[schedule_id]
        others = [a for week, i in self.current.items() if week != week_start
                  for a in self.schedules[i][1]]
        violations = validate(self.plant, week_start, schedule, others)
        return {"schedule_id": schedule_id, "valid": not violations, "violations": violations}

    # Called by the interface when the user decides. Not offered to the model.

    def approve(self, request_id: str) -> Result:
        change = self._take(request_id)
        slots = {(change.employee_id, change.date, s) for s in change.shifts}
        path = self._workspace / "availability.csv"
        with path.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        for row in rows:
            if (row["employee_id"], row["date"], row["shift"]) in slots:
                row["available"] = str(change.available).lower()
        # Replace the file in one step, so a failure cannot leave half of it
        temporary = path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        temporary.replace(path)
        self.plant = load_plant(self._workspace)
        return {"status": "approved_by_user_and_saved", **self._describe(change),
                "next": "If the user asked only to update the availability, stop here. "
                        "Otherwise continue now: solve_schedule, then validate_schedule"}

    def reject(self, request_id: str) -> Result:
        return {"status": "rejected_by_user", **self._describe(self._take(request_id))}

    def open_with(self, week_start: str, schedule: list[Assignment]) -> None:
        """Start from a schedule that was already built from the same data."""
        schedule_id = f"S{len(self.schedules) + 1}"
        self.schedules[schedule_id] = (week_start, schedule)
        self.current[week_start] = schedule_id

    def describe(self, request_id: str) -> Result:
        return self._describe(self.pending[request_id])

    def violations(self, schedule_id: str) -> list[dict[str, str]]:
        return self.validate_schedule(schedule_id)["violations"]

    def previous(self, schedule_id: str) -> str | None:
        """Return the schedule this one was built from: the approved one, if there is one."""
        return self.compared.get(schedule_id)

    def swaps(self, employee_id: str) -> dict[str, int]:
        person = self.plant.employees[employee_id]
        return {"requested": person.swaps_requested, "helped_others": person.swaps_helped}

    def option(self, schedule_id: str) -> Result:
        """Describe who replaces whom, and what changes for each employee."""
        schedule = self.schedules[schedule_id][1]
        base = self.schedules[self.compared[schedule_id]][1]
        old, new = set(base), set(schedule)
        replacements = []
        for left in sorted(old - new, key=lambda a: a[1:]):
            if left[:3] in self.plant.available:
                continue  # moved only to make room
            for came in sorted(new - old):
                if came[1:] == left[1:]:
                    person = self.plant.employees[came.employee_id]
                    replacements.append({
                        "date": left.date, "day": day_name(left.date), "shift": left.shift,
                        "instead_of": self.label(left.employee_id),
                        "employee": self.label(came.employee_id),
                        "manager_as_operator": came.skill not in person.skills,
                        "swaps_last_12_months": self.swaps(came.employee_id),
                    })
        shifts = [Counter(a.employee_id for a in s) for s in (old, new)]
        nights = [Counter(a.employee_id for a in s if a.shift == "night") for s in (old, new)]
        return {
            "replacements": replacements,
            "affected": [
                {"employee": self.label(i), "shifts_before": shifts[0][i],
                 "shifts_after": shifts[1][i], "nights_before": nights[0][i],
                 "nights_after": nights[1][i]}
                for i in sorted({a.employee_id for a in old ^ new})
            ],
        }

    def choose(self, schedule_id: str) -> None:
        """Show another option instead of the current one. Nothing is approved yet."""
        self.current[self.schedules[schedule_id][0]] = schedule_id

    def schedule_csv(self, schedule_id: str) -> bytes:
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["date", "shift", "skill", "employee_id", "name"])
        for a in self.schedules[schedule_id][1]:
            name = self.plant.employees[a.employee_id].name
            writer.writerow([a.date, a.shift, a.skill, a.employee_id, name])
        return output.getvalue().encode("utf-8-sig")

    def save_schedule(self, schedule_id: str, folder: Path) -> Path:
        """Save a schedule the user approved. Later changes are measured from it."""
        if self.violations(schedule_id):
            raise ValueError("A schedule with violations cannot be approved")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"schedule_{self.schedules[schedule_id][0]}.csv"
        path.write_bytes(self.schedule_csv(schedule_id))
        self.approved[self.schedules[schedule_id][0]] = schedule_id
        self.approved_before.add(schedule_id)
        return path

    # Helpers

    def label(self, employee_id: str) -> str:
        return f"{self.plant.employees[employee_id].name} ({employee_id})"

    def _table(self, schedule: list[Assignment]) -> Result:
        """Group a schedule by date, shift and role."""
        table: Result = {}
        for a in schedule:
            team = table.setdefault(a.date, {}).setdefault(a.shift, {})
            team.setdefault(a.skill, []).append(self.label(a.employee_id))
        return table

    def _disruption(self, base: list[Assignment], schedule: list[Assignment]) -> tuple[int, ...]:
        """Sort options: managers as operators last, then by people and by changes."""
        moved = set(base) ^ set(schedule)
        backups = sum(a.skill not in self.plant.employees[a.employee_id].skills
                      for a in set(schedule) - set(base))
        return backups, len({a.employee_id for a in moved}), len(moved)

    def _find(self, employee: str) -> str:
        """Match an id, a full name or one word of a name."""
        text = " ".join(employee.split())
        if text.upper() in self.plant.employees:
            return text.upper()
        # The form the tools themselves return, such as "דנה פרץ (E06)"
        for employee_id in self.plant.employees:
            if text == self.label(employee_id):
                return employee_id
        people = self.plant.employees.items()
        found = ([i for i, e in people if e.name == text]
                 or [i for i, e in people if text in e.name.split()])
        if not found:
            raise ValueError(f"No employee matches: {employee}")
        if len(found) > 1:
            options = ", ".join(f"{self.label(i)} {'/'.join(sorted(self.plant.employees[i].skills))}"
                                for i in found)
            raise ValueError(f"Several employees match, ask the user which one: {options}")
        return found[0]

    def _known_date(self, day: str) -> None:
        known = sorted({d for d, _, _ in self.plant.required})
        if day not in known:
            raise ValueError(f"No data for {day}. The data covers {known[0]} to {known[-1]}")

    def _week(self, week_start: str) -> list[str]:
        self._known_date(week_start)
        return week_days(week_start)

    def _take(self, request_id: str) -> AvailabilityChange:
        if request_id not in self.pending:
            raise ValueError(f"No pending request: {request_id}")
        return self.pending.pop(request_id)

    def _describe(self, change: AvailabilityChange) -> Result:
        return {"employee": self.label(change.employee_id), "date": change.date,
                "shifts": list(change.shifts), "available": change.available}

    def _rows(self, assignments: set[Assignment]) -> list[Result]:
        return [{"employee": self.label(a.employee_id), "date": a.date, "day": day_name(a.date),
                 "shift": a.shift, "skill": a.skill} for a in sorted(assignments, key=lambda a: a[1:] + a[:1])]

    def _qualified_off(self, day: str, shift: str, skill: str) -> list[str]:
        return [self.label(i) for i, e in self.plant.employees.items()
                if skill in e.skills and (i, day, shift) not in self.plant.available]
