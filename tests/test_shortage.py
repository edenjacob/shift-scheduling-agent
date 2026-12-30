from dataclasses import replace

from agent.plant import SHIFTS, load_plant
from agent.shortage import find_places
from agent.view import shortage_texts

WEEK = "2027-01-10"
FRIDAY = "2027-01-15"


def test_one_missing_manager_can_be_handled_in_any_shift_of_that_day() -> None:
    places = find_places(load_plant(), WEEK, [])
    assert [(p.date, p.shift, p.skill, p.short) for p in places] == [
        (FRIDAY, shift, "shift_manager", 1) for shift in SHIFTS]
    assert all((p.filled, p.total) == (83, 84) and p.could_come for p in places)
    assert shortage_texts(places) == ["יום שישי 15.1: חסר מנהל משמרת (1)"]


def test_covered_week_has_no_shortage() -> None:
    assert find_places(load_plant(), "2027-01-03", []) == []


def test_several_missing_people_are_listed_as_they_are() -> None:
    plant = load_plant()
    # Nobody at all can come on Friday morning
    plant = replace(plant, available={a for a in plant.available if a[1:] != (FRIDAY, "morning")})
    places = find_places(plant, WEEK, [])
    short = sum(p.short for p in places)
    assert short >= 4 and all(p.filled == 84 - short for p in places)
    assert len(shortage_texts(places)) == len(places)
