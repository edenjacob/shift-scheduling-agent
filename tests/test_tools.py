import json
from pathlib import Path
from typing import Any

import pytest

from agent.plant import DATA_DIR
from agent.tools import TOOL_SCHEMAS, Toolbox
from agent.words import day_name

WEEK_1, WEEK_2, TUESDAY = "2027-01-03", "2027-01-10", "2027-01-05"


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    return Toolbox(tmp_path / "work")


def call(box: Toolbox, name: str, **arguments: Any) -> dict[str, Any]:
    result = box.call(name, json.dumps(arguments))
    json.dumps(result)  # every result must be valid JSON
    return result


def dana_off(box: Toolbox) -> dict[str, Any]:
    return call(box, "update_availability", employee="דנה", date=TUESDAY, shift="all",
                available=False)


def test_model_sees_only_the_four_tools(box: Toolbox) -> None:
    names = {s["function"]["name"] for s in TOOL_SCHEMAS}
    assert names == {"get_availability", "update_availability", "solve_schedule",
                     "validate_schedule"}
    for hidden in ("approve", "reject", "_find"):
        assert "Unknown tool" in call(box, hidden)["error"]


def test_get_availability_for_one_and_for_all(box: Toolbox) -> None:
    one = call(box, "get_availability", week_start=WEEK_1, employee="E13")["employees"]
    assert [e["employee"] for e in one] == ["שירה גבאי (E13)"]
    assert all("night" in shifts for shifts in one[0]["unavailable"].values())
    assert len(one[0]["unavailable"]) == 7
    assert len(call(box, "get_availability", week_start=WEEK_1)["employees"]) == 20


def test_nothing_is_written_before_approval(box: Toolbox, tmp_path: Path) -> None:
    file = tmp_path / "work" / "availability.csv"
    before = file.read_bytes()
    request = dana_off(box)
    assert request["status"] == "awaiting_approval"
    assert file.read_bytes() == before
    assert ("E06", TUESDAY, "evening") in box.plant.available


def test_approval_saves_only_the_requested_change(box: Toolbox, tmp_path: Path) -> None:
    original = (DATA_DIR / "availability.csv").read_bytes()
    before = box.plant.available
    box.approve(dana_off(box)["request_id"])
    expected = {("E06", TUESDAY, s) for s in ("morning", "evening", "night")}
    assert before - box.plant.available == expected
    assert box.plant.available <= before
    assert Toolbox(tmp_path / "work").plant.available == box.plant.available  # saved to disk
    assert (DATA_DIR / "availability.csv").read_bytes() == original


def test_rejection_changes_nothing_and_ends_the_request(box: Toolbox) -> None:
    before = box.plant.available
    request_id = dana_off(box)["request_id"]
    assert box.reject(request_id)["status"] == "rejected_by_user"
    assert box.plant.available == before
    with pytest.raises(ValueError, match="No pending request"):
        box.approve(request_id)


def test_full_cancellation_flow(box: Toolbox) -> None:
    first = call(box, "solve_schedule", week_start=WEEK_1)
    assert "changes" not in first
    box.approve(dana_off(box)["request_id"])
    assert not call(box, "validate_schedule", schedule_id=first["schedule_id"])["valid"]

    second = call(box, "solve_schedule", week_start=WEEK_1)
    assert call(box, "validate_schedule", schedule_id=second["schedule_id"])["valid"]
    assert {"employee": "דנה פרץ (E06)", "date": TUESDAY, "day": "יום שלישי 5.1",
            "shift": "evening", "skill": "machine_operator"} in second["changes"]["removed"]
    assert len(second["changes"]["removed"]) == len(second["changes"]["added"]) <= 3


def test_infeasible_week_names_the_gap_and_who_is_off(box: Toolbox) -> None:
    result = call(box, "solve_schedule", week_start=WEEK_2)
    assert result["status"] == "infeasible"
    assert "schedule_id" not in result
    [gap] = result["missing"]
    assert (gap["date"], gap["skill"], gap["people_short"]) == ("2027-01-15", "shift_manager", 1)
    assert gap["could_be_asked_to_come"] == [
        "אבי מזרחי (E01)", "רונית שגב (E02)", "יוסי לוי (E03)"]


def test_label_from_a_tool_result_is_accepted(box: Toolbox) -> None:
    for label in ("יוסי לוי (E03)", "יוסי לוי (E07)"):
        found = call(box, "get_availability", week_start=WEEK_1, employee=label)["employees"]
        assert [e["employee"] for e in found] == [label]


def test_change_that_changes_nothing_needs_no_approval(box: Toolbox) -> None:
    result = call(box, "update_availability", employee="E06", date=TUESDAY, shift="morning",
                  available=True)
    assert result["status"] == "already_so"
    assert box.pending == {}


def test_shared_name_asks_which_employee(box: Toolbox) -> None:
    for name in ("יוסי לוי", "יוסי"):
        error = call(box, "get_availability", week_start=WEEK_1, employee=name)["error"]
        assert "ask the user" in error and "E03" in error and "E07" in error


@pytest.mark.parametrize(("name", "arguments", "message"), [
    ("get_availability", {"week_start": WEEK_1, "employee": "משה"}, "No employee"),
    ("get_availability", {"week_start": "2027-01-04"}, "not a Sunday"),
    ("solve_schedule", {"week_start": "2027-03-07"}, "No data"),
    ("solve_schedule", {"week_start": "next week"}, "No data"),
    ("solve_schedule", {}, "Bad arguments"),
    ("solve_schedule", {"week_start": WEEK_1, "force": "yes"}, "Bad arguments"),
    ("validate_schedule", {"schedule_id": "S9"}, "Unknown schedule"),
    ("update_availability",
     {"employee": "E06", "date": TUESDAY, "shift": "noon", "available": False}, "Unknown shift"),
    ("update_availability",
     {"employee": "E06", "date": TUESDAY, "shift": "all", "available": "false"}, "must be a bool"),
])
def test_mistakes_return_an_error(
    box: Toolbox, name: str, arguments: dict[str, Any], message: str
) -> None:
    assert message in call(box, name, **arguments)["error"]
    assert box.pending == {}


def test_broken_json_returns_an_error(box: Toolbox) -> None:
    assert "Bad arguments" in box.call("solve_schedule", "{week")["error"]


def test_only_a_valid_schedule_is_saved(box: Toolbox, tmp_path: Path) -> None:
    schedule_id = call(box, "solve_schedule", week_start=WEEK_1)["schedule_id"]
    path = box.save_schedule(schedule_id, tmp_path / "output")
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0] == "date,shift,skill,employee_id,name"
    assert len(lines) == 85

    box.approve(dana_off(box)["request_id"])
    with pytest.raises(ValueError, match="violations"):
        box.save_schedule(schedule_id, tmp_path / "other")
    assert not (tmp_path / "other").exists()


def test_previous_version_is_from_the_same_week(box: Toolbox) -> None:
    first = call(box, "solve_schedule", week_start=WEEK_1)["schedule_id"]
    second = call(box, "solve_schedule", week_start=WEEK_1)["schedule_id"]
    assert box.previous(first) is None
    assert box.previous(second) == first


def test_options_describe_the_replacement_and_the_impact(box: Toolbox) -> None:
    first = call(box, "solve_schedule", week_start=WEEK_1)
    assert "options" not in first
    box.approve(dana_off(box)["request_id"])
    result = call(box, "solve_schedule", week_start=WEEK_1)
    ids = box.options[result["schedule_id"]]
    assert len(ids) == len(result["options"]) >= 2
    people = [len(o["affected"]) for o in result["options"]]
    assert people == sorted(people)
    for schedule_id, option in zip(ids, result["options"], strict=True):
        assert box.violations(schedule_id) == []
        [replacement] = option["replacements"]
        assert replacement["day"] == day_name(replacement["date"])
        assert replacement["instead_of"] == "דנה פרץ (E06)"
        person = box.plant.employees[box._find(replacement["employee"])]
        assert replacement["swaps_last_12_months"] == {
            "requested": person.swaps_requested, "helped_others": person.swaps_helped}
        dana = next(a for a in option["affected"] if a["employee"] == "דנה פרץ (E06)")
        assert dana["shifts_after"] <= dana["shifts_before"]


def test_changes_are_measured_from_the_approved_schedule(box: Toolbox, tmp_path: Path) -> None:
    first = call(box, "solve_schedule", week_start=WEEK_1)["schedule_id"]
    box.save_schedule(first, tmp_path / "output")
    box.approve(dana_off(box)["request_id"])
    chosen = box.options[call(box, "solve_schedule", week_start=WEEK_1)["schedule_id"]][1]
    box.choose(chosen)

    # A second change, before the first proposal was approved
    request = call(box, "update_availability", employee="E05", date="2027-01-04",
                   shift="morning", available=False)
    box.approve(request["request_id"])
    second = call(box, "solve_schedule", week_start=WEEK_1)["schedule_id"]
    assert box.previous(second) == first
    # The replacement the manager picked for Dana stays
    came = {a for a in box.schedules[chosen][1] if a.date == TUESDAY and a.shift == "evening"}
    assert came <= set(box.schedules[second][1])


# Reading the current schedule does not build a new one

def test_current_schedule_can_be_read(box: Toolbox) -> None:
    assert box.get_availability(WEEK_1)["schedule"] == "not built yet"
    built = box.solve_schedule(WEEK_1)
    seen = box.get_availability(WEEK_1)
    assert seen["schedule"] == built["schedule"]
    assert seen["schedule_status"] == "proposed, not approved by the user yet"
    assert list(box.schedules) == ["S1"]

    a = box.schedules["S1"][1][0]
    row = box.get_availability(WEEK_1, a.employee_id)["employees"][0]
    assert row["works"][a.date] == a.shift
    assert len(row["works"]) == sum(x.employee_id == a.employee_id for x in box.schedules["S1"][1])


def test_the_same_schedule_stays_approved(box: Toolbox, tmp_path: Path) -> None:
    box.solve_schedule(WEEK_1)
    box.save_schedule("S1", tmp_path)
    assert box.get_availability(WEEK_1)["schedule_status"] == "approved by the user"
    again = box.solve_schedule(WEEK_1)["schedule_id"]
    assert box.approved[WEEK_1] == box.current[WEEK_1] == again

    worker = box.schedules[again][1][0]
    box.update_availability(worker.employee_id, worker.date, "all", False)
    box.approve(next(iter(box.pending)))
    changed = box.solve_schedule(WEEK_1)["schedule_id"]
    assert box.approved[WEEK_1] == again != changed  # a real change waits for approval


def test_changes_name_the_day_so_the_model_does_not_work_it_out(box: Toolbox) -> None:
    box.solve_schedule(WEEK_1)
    box.approve(box.update_availability("E06", "2027-01-05", "all", False)["request_id"])
    changes = box.solve_schedule(WEEK_1)["changes"]
    rows = changes["removed"] + changes["added"]
    assert rows and all(r["day"] == day_name(r["date"]) for r in rows)
    assert {"date": "2027-01-05", "day": "יום שלישי 5.1"}.items() <= changes["removed"][0].items()
