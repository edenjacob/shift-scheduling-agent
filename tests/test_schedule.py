from dataclasses import replace

import pytest

from agent.plant import SHIFTS, Assignment, Plant, load_plant, night_workers
from agent.solver import find_options, solve
from agent.validator import validate

WEEK_1, WEEK_2 = "2027-01-03", "2027-01-10"
DANA, YOSSI_MANAGER, YOSSI_OPERATOR = "E06", "E03", "E07"
TUESDAY = "2027-01-05"


@pytest.fixture(scope="module")
def plant() -> Plant:
    return load_plant()


@pytest.fixture(scope="module")
def week_1(plant: Plant) -> list[Assignment]:
    solution = solve(plant, WEEK_1)
    assert solution.feasible
    return solution.schedule


def absent(plant: Plant, employee_ids: set[str], day: str) -> Plant:
    gone = {(e, day, s) for e in employee_ids for s in SHIFTS}
    return replace(plant, available=plant.available - gone)


def rules(violations: list[dict[str, str]]) -> set[str]:
    return {v["rule"] for v in violations}


# Scenarios

def test_regular_week_is_valid(plant: Plant, week_1: list[Assignment]) -> None:
    assert len(week_1) == 84
    assert validate(plant, WEEK_1, week_1) == []


def test_same_input_gives_same_schedule(plant: Plant, week_1: list[Assignment]) -> None:
    assert solve(plant, WEEK_1).schedule == week_1


def test_example_questions_touch_people_who_work(week_1: list[Assignment]) -> None:
    # Several schedules are equally good. The examples in the app rely on this one
    places = {a[:3] for a in week_1}
    assert (DANA, TUESDAY, "evening") in places
    assert ("E05", "2027-01-04", "morning") in places
    assert places & {("E15", "2027-01-08", "evening"), ("E15", "2027-01-08", "night")}


def test_nothing_changes_without_a_reason(plant: Plant, week_1: list[Assignment]) -> None:
    assert solve(plant, WEEK_1, week_1).schedule == week_1


def test_late_cancellation_moves_few_people(plant: Plant, week_1: list[Assignment]) -> None:
    cancelled = next(a for a in week_1 if a.skill == "machine_operator")
    changed = absent(plant, {cancelled.employee_id}, cancelled.date)
    new = solve(changed, WEEK_1, week_1).schedule
    assert validate(changed, WEEK_1, new) == []
    assert cancelled not in new
    assert len(set(week_1) - set(new)) <= 3


def test_second_skill_covers_a_shortage(plant: Plant) -> None:
    # Three inspectors are needed and only one regular inspector is free
    changed = absent(plant, {"E16", "E17", "E18", "E20"}, TUESDAY)
    solution = solve(changed, WEEK_1)
    assert validate(changed, WEEK_1, solution.schedule) == []
    inspectors = {a.employee_id for a in solution.schedule
                  if a.date == TUESDAY and a.skill == "quality_inspector"}
    assert inspectors == {"E14", "E15", "E19"}


def test_replacement_respects_weekly_limit(plant: Plant, week_1: list[Assignment]) -> None:
    counts = {e: sum(a.employee_id == e for a in week_1) for e in plant.employees}
    cancelled = next(a for a in week_1 if a.skill == "machine_operator")
    changed = absent(plant, {cancelled.employee_id}, cancelled.date)

    def with_limits(limits: dict[str, int]) -> Plant:
        return replace(changed, employees={
            e: replace(x, max_shifts=limits[e]) for e, x in changed.employees.items()
        })

    # The cancelled shift is lost, and nobody has room for one more
    full = {**counts, cancelled.employee_id: counts[cancelled.employee_id] - 1}
    assert not solve(with_limits(full), WEEK_1, week_1).feasible

    # Only one employee has room, so that employee must take the extra shift
    spare = "E07"
    assert counts[spare] < plant.employees[spare].max_shifts
    one_free = with_limits({**full, spare: counts[spare] + 1})
    schedule = solve(one_free, WEEK_1, week_1).schedule
    assert validate(one_free, WEEK_1, schedule) == []
    assert sum(a.employee_id == spare for a in schedule) == counts[spare] + 1


def test_nights_are_shared_fairly(plant: Plant, week_1: list[Assignment]) -> None:
    groups = night_workers(plant, WEEK_1)
    assert not {"E13", "E20"} & {i for ids in groups.values() for i in ids}  # never work nights
    for ids in groups.values():
        nights = [sum(a.employee_id == i and a.shift == "night" for a in week_1) for i in ids]
        assert max(nights) - min(nights) <= 1


def test_manager_is_an_operator_only_when_there_is_no_other_way(
    plant: Plant, week_1: list[Assignment]
) -> None:
    managers = {i for i, e in plant.employees.items() if e.role == "shift_manager"}
    assert {a.skill for a in week_1 if a.employee_id in managers} == {"shift_manager"}

    changed = absent(plant, {"E06", "E07", "E08", "E09", "E10"}, TUESDAY)
    free = {i for i, day, _ in changed.available
            if day == TUESDAY and changed.employees[i].role == "machine_operator"}
    assert len(free) < 6  # three shifts, two operators in each
    schedule = solve(changed, WEEK_1).schedule
    assert validate(changed, WEEK_1, schedule) == []
    helpers = [a for a in schedule if a.employee_id in managers and a.skill == "machine_operator"]
    assert {a.date for a in helpers} == {TUESDAY}
    assert len(helpers) == 6 - len(free)

    # The opposite is never allowed
    wrong = Assignment(DANA, WEEK_1, "evening", "shift_manager")
    assert "missing_skill" in rules(validate(plant, WEEK_1, [*week_1, wrong]))


def test_options_offer_different_valid_replacements(
    plant: Plant, week_1: list[Assignment]
) -> None:
    cancelled = next(a for a in week_1 if a.employee_id == DANA and a.date == TUESDAY)
    changed = absent(plant, {DANA}, TUESDAY)
    best = solve(changed, WEEK_1, week_1).schedule
    options = find_options(changed, WEEK_1, week_1, best)
    assert options[0] == best
    assert 2 <= len(options) <= 3
    replacements = set()
    for schedule in options:
        assert validate(changed, WEEK_1, schedule) == []
        assert len(set(week_1) - set(schedule)) <= len(set(week_1) - set(best)) + 2
        replacements |= {a.employee_id for a in set(schedule) - set(week_1)
                         if a[1:] == cancelled[1:]}
    assert len(replacements) == len(options)
    assert find_options(plant, WEEK_1, week_1, week_1) == [week_1]  # nobody has to be replaced


def test_friday_shortage_is_named(plant: Plant) -> None:
    solution = solve(plant, WEEK_2)
    assert not solution.feasible
    assert solution.schedule == []
    assert [(day, skill, n) for (day, _, skill), n in solution.missing.items()] == [
        ("2027-01-15", "shift_manager", 1)
    ]


def test_employees_with_the_same_name_stay_separate(plant: Plant) -> None:
    assert plant.employees[YOSSI_MANAGER].name == plant.employees[YOSSI_OPERATOR].name
    schedule = solve(absent(plant, {YOSSI_OPERATOR}, TUESDAY), WEEK_1).schedule
    assert {a.skill for a in schedule if a.employee_id == YOSSI_MANAGER} == {"shift_manager"}
    assert not [a for a in schedule if a.employee_id == YOSSI_OPERATOR and a.date == TUESDAY]


def test_rest_rule_holds_between_weeks(plant: Plant) -> None:
    free_friday = {(e, "2027-01-15", s) for e in ("E01", "E02", "E03") for s in SHIFTS}
    open_plant = replace(plant, available=plant.available | free_friday)
    saturday = [Assignment(e, "2027-01-09", "night", "machine_operator") for e in ("E06", "E09")]
    solution = solve(open_plant, WEEK_2, saturday)
    assert solution.feasible
    assert validate(open_plant, WEEK_2, solution.schedule, saturday) == []
    sunday_morning = {a.employee_id for a in solution.schedule
                      if a.date == WEEK_2 and a.shift == "morning"}
    assert not sunday_morning & {"E06", "E09"}


def test_week_must_start_on_sunday(plant: Plant) -> None:
    with pytest.raises(ValueError, match="not a Sunday"):
        solve(plant, "2027-01-04")


# The validator must catch each broken rule

def test_validator_reports_each_rule(plant: Plant, week_1: list[Assignment]) -> None:
    def broken(*extra: Assignment, existing: tuple[Assignment, ...] = ()) -> set[str]:
        return rules(validate(plant, WEEK_1, [*week_1, *extra], existing))

    first = week_1[0]
    other_shift = next(s for s in SHIFTS if s != first.shift)
    assert "two_shifts_in_a_day" in broken(first._replace(shift=other_shift))
    assert "unknown_employee" in broken(first._replace(employee_id="E99"))
    assert "outside_week" in broken(first._replace(date=WEEK_2))
    assert "missing_skill" in broken(Assignment(DANA, WEEK_1, "evening", "shift_manager"))
    assert "not_available" in broken(Assignment("E20", WEEK_1, "night", "quality_inspector"))
    assert "too_many_shifts" in broken(
        *(Assignment(DANA, f"2027-01-0{d}", "evening", "machine_operator") for d in range(3, 10)))
    assert rules(validate(plant, WEEK_1, week_1[1:])) == {"wrong_staffing"}
    sunday = next(a for a in week_1 if a.date == WEEK_1 and a.shift == "morning")
    night_before = Assignment(sunday.employee_id, "2027-01-02", "night", sunday.skill)
    assert broken(existing=(night_before,)) == {"morning_after_night"}
