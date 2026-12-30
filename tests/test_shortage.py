from dataclasses import replace

from agent.plant import SHIFTS, Plant, load_plant
from agent.shortage import can_solve, find_places
from agent.solver import solve
from agent.view import shortage_texts

WEEK = "2027-01-10"
FRIDAY = "2027-01-15"


def test_one_missing_manager_can_be_handled_in_any_shift_of_that_day() -> None:
    places = find_places(load_plant(), WEEK, [])
    assert [(p.date, p.shift, p.skill, p.short) for p in places] == [
        (FRIDAY, shift, "shift_manager", 1) for shift in SHIFTS]
    assert all((p.filled, p.total) == (83, 84) and p.could_come for p in places)
    assert shortage_texts(places) == ["יום שישי 15.1: חסר מנהל משמרת (1)"]


def test_a_candidate_can_solve_the_shortage_without_changing_the_data() -> None:
    plant = load_plant()
    before = set(plant.available)
    place = find_places(plant, WEEK, [])[1]
    assert place.could_come and all(can_solve(plant, WEEK, [], place, i) for i in place.could_come)
    assert set(plant.available) == before


def only_e01_on_thursday_night() -> Plant:
    """E01 is needed on Thursday night, so the rest rule keeps E01 out of Friday morning."""
    plant = load_plant()
    return replace(plant, available={
        a for a in plant.available
        if a[1:] != ("2027-01-14", "night") or a[0] == "E01"
        or "shift_manager" not in plant.employees[a[0]].skills})


def test_a_candidate_who_is_needed_elsewhere_does_not_solve_the_shortage() -> None:
    plant = only_e01_on_thursday_night()
    place = next(p for p in find_places(plant, WEEK, []) if p.shift == "morning")
    assert {"E01", "E02"} <= set(place.could_come)
    assert not can_solve(plant, WEEK, [], place, "E01")
    assert can_solve(plant, WEEK, [], place, "E02")


def test_one_person_cannot_solve_two_missing_places() -> None:
    plant = load_plant()
    plant = replace(plant, available={a for a in plant.available
                                      if a[0] != "E04" or a[1] != FRIDAY})
    places = find_places(plant, WEEK, [])
    assert sum(p.short for p in places) == 2
    for place in places:
        for i in place.could_come:
            added = {*plant.available, (i, place.date, place.shift)}
            assert not solve(replace(plant, available=added), WEEK).feasible
            assert not can_solve(plant, WEEK, [], place, i)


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
