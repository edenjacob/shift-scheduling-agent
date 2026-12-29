"""The four tools the agent can call, and the approval step it cannot."""

import csv
import inspect
import io
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.plant import DATA_DIR, SHIFTS, Assignment, load_plant, week_days
from agent.solver import solve
from agent.validator import validate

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
        "Show skills, weekly limit and unavailable shifts, for one employee or for everyone.",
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
        "Returns a schedule_id, or the requirements that cannot be covered.",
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
        return {"week_start": week_start, "employees": rows}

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
        existing = [a for i in self.current.values() for a in self.schedules[i][1]]
        solution = solve(self.plant, week_start, existing)
        if not solution.feasible:
            return {"status": "infeasible", "week_start": week_start, "missing": [
                {"date": day, "shift": shift, "skill": skill, "people_short": count,
                 "could_be_asked_to_come": self._qualified_off(day, shift, skill)}
                for (day, shift, skill), count in solution.missing.items()
            ], "note": "Everyone else with that skill already works that day or cannot help"}
        previous_id = self.current.get(week_start)
        previous = set(self.schedules[previous_id][1]) if previous_id else None
        schedule_id = f"S{len(self.schedules) + 1}"
        self.schedules[schedule_id] = (week_start, solution.schedule)
        self.current[week_start] = schedule_id

        table: Result = {}
        for a in solution.schedule:
            team = table.setdefault(a.date, {}).setdefault(a.shift, {})
            team.setdefault(a.skill, []).append(self.label(a.employee_id))
        result = {"status": "solved", "schedule_id": schedule_id, "schedule": table}
        if previous is not None:
            new = set(solution.schedule)
            result["changes"] = {"removed": self._rows(previous - new),
                                 "added": self._rows(new - previous)}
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
                "next": "Continue now: solve_schedule, then validate_schedule"}

    def reject(self, request_id: str) -> Result:
        return {"status": "rejected_by_user", **self._describe(self._take(request_id))}

    def describe(self, request_id: str) -> Result:
        return self._describe(self.pending[request_id])

    def violations(self, schedule_id: str) -> list[dict[str, str]]:
        return self.validate_schedule(schedule_id)["violations"]

    def previous(self, schedule_id: str) -> str | None:
        """Return the id of the version before this one, for the same week."""
        week = self.schedules[schedule_id][0]
        ids = [i for i, (w, _) in self.schedules.items() if w == week]
        position = ids.index(schedule_id)
        return ids[position - 1] if position else None

    def schedule_csv(self, schedule_id: str) -> bytes:
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["date", "shift", "skill", "employee_id", "name"])
        for a in self.schedules[schedule_id][1]:
            name = self.plant.employees[a.employee_id].name
            writer.writerow([a.date, a.shift, a.skill, a.employee_id, name])
        return output.getvalue().encode("utf-8-sig")

    def save_schedule(self, schedule_id: str, folder: Path) -> Path:
        """Save a schedule the user approved. An invalid schedule is refused."""
        if self.violations(schedule_id):
            raise ValueError("A schedule with violations cannot be approved")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"schedule_{self.schedules[schedule_id][0]}.csv"
        path.write_bytes(self.schedule_csv(schedule_id))
        return path

    # Helpers

    def label(self, employee_id: str) -> str:
        return f"{self.plant.employees[employee_id].name} ({employee_id})"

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
        return [{"employee": self.label(a.employee_id), "date": a.date, "shift": a.shift,
                 "skill": a.skill} for a in sorted(assignments, key=lambda a: a[1:] + a[:1])]

    def _qualified_off(self, day: str, shift: str, skill: str) -> list[str]:
        return [self.label(i) for i, e in self.plant.employees.items()
                if skill in e.skills and (i, day, shift) not in self.plant.available]
