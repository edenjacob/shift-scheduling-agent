"""Create the synthetic data of a fictional plastics plant."""

import csv
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 42
DATA_DIR = Path(__file__).parent
ENCODING = "utf-8-sig"  # lets Excel show Hebrew correctly

FIRST_DAY = date(2027, 1, 3)  # Sunday
WEEKS = 2
SHIFTS = ("morning", "evening", "night")
REQUIRED = {"shift_manager": 1, "machine_operator": 2, "quality_inspector": 1}

# Second week, Friday: only two managers for three shifts
SHORTAGE_DAY = date(2027, 1, 15)
ABSENT_MANAGERS = ("E01", "E02", "E03")

# name, skills, max shifts per week. The name יוסי לוי appears twice on purpose.
STAFF = [
    ("אבי מזרחי", "shift_manager", 5),
    ("רונית שגב", "shift_manager", 5),
    ("יוסי לוי", "shift_manager", 5),
    ("מיכל ברק", "shift_manager", 5),
    ("סאמר חדאד", "shift_manager", 4),
    ("דנה פרץ", "machine_operator", 5),
    ("יוסי לוי", "machine_operator", 5),
    ("אולג פטרוב", "machine_operator", 5),
    ("נועם אוחיון", "machine_operator", 5),
    ("לינה חורי", "machine_operator", 5),
    ("עומר דיין", "machine_operator", 5),
    ("טל רוזן", "machine_operator", 5),
    ("שירה גבאי", "machine_operator", 3),
    ("איתי נחום", "machine_operator;quality_inspector", 5),
    ("מרים עאסי", "machine_operator;quality_inspector", 4),
    ("גלית אדרי", "quality_inspector", 5),
    ("בוריס קליין", "quality_inspector", 5),
    ("הדס ביטון", "quality_inspector", 5),
    ("ראמי נסאר", "quality_inspector", 5),
    ("יעל שחר", "quality_inspector", 3),
]
# A manager may fill in for an operator when there is no other way, never the opposite
BACKUP_SKILLS = {"shift_manager": "machine_operator"}
# Shifts these employees can never work
FIXED_LIMITS = {"E08": {"morning"}, "E13": {"night"}, "E20": {"night"}}

Row = dict[str, str | int]


def employees(seed: int = SEED) -> list[Row]:
    rng = random.Random(seed)  # its own generator, so the availability does not depend on it
    return [
        {"employee_id": f"E{i:02}", "name": name, "skills": skills, "max_shifts_per_week": limit,
         "backup_skills": BACKUP_SKILLS.get(skills, ""),
         "swaps_requested_12m": rng.randrange(8), "swaps_helped_12m": rng.randrange(8)}
        for i, (name, skills, limit) in enumerate(STAFF, start=1)
    ]


def days() -> list[date]:
    return [FIRST_DAY + timedelta(days=i) for i in range(7 * WEEKS)]


def availability(seed: int = SEED) -> list[Row]:
    rng = random.Random(seed)
    rows: list[Row] = []
    for employee in employees():
        employee_id = str(employee["employee_id"])
        # About half the staff ask for one day off each week
        off = {
            FIRST_DAY + timedelta(days=7 * week + rng.randrange(7))
            for week in range(WEEKS)
            if rng.random() < 0.5
        }
        if employee_id in ABSENT_MANAGERS:
            off.add(SHORTAGE_DAY)
        blocked = FIXED_LIMITS.get(employee_id, set())
        for day in days():
            for shift in SHIFTS:
                free = day not in off and shift not in blocked
                rows.append({"employee_id": employee_id, "date": day.isoformat(),
                             "shift": shift, "available": str(free).lower()})
    return rows


def requirements() -> list[Row]:
    return [
        {"date": day.isoformat(), "shift": shift, "skill": skill, "count": count}
        for day in days()
        for shift in SHIFTS
        for skill, count in REQUIRED.items()
    ]


def write_csv(path: Path, rows: list[Row]) -> None:
    with path.open("w", newline="", encoding=ENCODING) as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    for name, rows in (("employees", employees()), ("availability", availability()),
                       ("requirements", requirements())):
        write_csv(DATA_DIR / f"{name}.csv", rows)
        print(f"{name}.csv: {len(rows)} rows")


if __name__ == "__main__":
    main()
