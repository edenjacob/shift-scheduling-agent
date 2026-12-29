import csv
import unittest
from collections import Counter

from data import generate


def read(name: str) -> list[dict[str, str]]:
    with (generate.DATA_DIR / f"{name}.csv").open(encoding=generate.ENCODING, newline="") as file:
        return list(csv.DictReader(file))


def as_text(rows: list[generate.Row]) -> list[dict[str, str]]:
    return [{key: str(value) for key, value in row.items()} for row in rows]


class DataTest(unittest.TestCase):
    def test_files_match_the_script(self) -> None:
        for name in ("employees", "availability", "requirements"):
            self.assertEqual(read(name), as_text(getattr(generate, name)()), name)

    def test_staff_size_and_roles(self) -> None:
        staff = read("employees")
        self.assertEqual(len(staff), 20)
        main_skill = Counter(e["skills"].split(";")[0] for e in staff)
        self.assertEqual(main_skill, {"shift_manager": 5, "machine_operator": 10, "quality_inspector": 5})
        self.assertGreaterEqual(sum(";" in e["skills"] for e in staff), 2)
        self.assertGreater(len({e["max_shifts_per_week"] for e in staff}), 1)

    def test_one_name_is_shared_by_two_employees(self) -> None:
        names = Counter(e["name"] for e in read("employees"))
        self.assertEqual([n for n in names.values() if n > 1], [2])

    def test_each_shift_needs_four_people(self) -> None:
        need: Counter = Counter()
        for row in read("requirements"):
            need[row["date"], row["shift"]] += int(row["count"])
        self.assertEqual(len(need), 42)
        self.assertEqual(set(need.values()), {4})

    def test_availability_covers_every_employee_and_shift(self) -> None:
        keys = {(r["employee_id"], r["date"], r["shift"]) for r in read("availability")}
        self.assertEqual(len(keys), 20 * 14 * 3)

    def test_shortage_day_has_two_managers_for_three_shifts(self) -> None:
        managers = {e["employee_id"] for e in read("employees") if "shift_manager" in e["skills"]}
        free = {r["employee_id"] for r in read("availability")
                if r["date"] == "2027-01-15" and r["available"] == "true"}
        self.assertEqual(len(managers & free), 2)
