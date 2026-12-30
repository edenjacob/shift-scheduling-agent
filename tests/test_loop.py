import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import FakeModel, say, use
from openai import APITimeoutError

from agent.loop import MAX_STEPS, Agent, system_prompt
from agent.tools import Toolbox
from agent.words import SHIFT_NAMES

WEEK, TUESDAY = "2027-01-03", "2027-01-05"


def day_off(shift: str = "all") -> tuple[str, dict[str, Any]]:
    return "update_availability", {"employee": "E06", "date": TUESDAY, "shift": shift,
                                   "available": False}


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    return Toolbox(tmp_path / "work")


def tools(turn: Any) -> list[str]:
    return [step.tool for step in turn.steps]


def test_tool_results_go_back_to_the_model(box: Toolbox) -> None:
    model = FakeModel(use(("solve_schedule", {"week_start": WEEK})),
                      use(("validate_schedule", {"schedule_id": "S1"})), say("הסידור מוכן"))
    turn = Agent(model, "fake", box).send("בנה סידור")
    assert (turn.status, turn.text, turn.requests) == ("answer", "הסידור מוכן", 3)
    assert tools(turn) == ["solve_schedule", "validate_schedule"]
    assert json.loads(model.sent[-1][-1]["content"])["valid"] is True


def test_write_waits_for_the_user(box: Toolbox) -> None:
    model = FakeModel(use(day_off()), say("עודכן"))
    agent = Agent(model, "fake", box)
    assert agent.send("דנה לא זמינה").status == "approval"
    assert len(model.sent) == 1  # the model is not asked again before the decision
    assert ("E06", TUESDAY, "evening") in box.plant.available
    with pytest.raises(ValueError, match="pending"):
        agent.send("עוד משהו")

    turn = agent.decide(dict.fromkeys(agent.waiting, True))
    assert turn.text == "עודכן"
    assert turn.steps[0].result["status"] == "approved_by_user_and_saved"
    assert ("E06", TUESDAY, "evening") not in box.plant.available


def test_model_is_told_about_a_rejection(box: Toolbox) -> None:
    model = FakeModel(use(day_off()), say("לא שיניתי"))
    agent = Agent(model, "fake", box)
    agent.send("דנה לא זמינה")
    agent.decide(dict.fromkeys(agent.waiting, False))
    assert "rejected_by_user" in model.sent[-1][-1]["content"]
    assert ("E06", TUESDAY, "evening") in box.plant.available


def test_two_changes_are_decided_together(box: Toolbox) -> None:
    model = FakeModel(use(day_off("evening"), day_off("night")), say("עודכן"))
    agent = Agent(model, "fake", box)
    agent.send("דנה רק בבוקר")
    assert len(agent.waiting) == 2
    with pytest.raises(ValueError, match="every pending"):
        agent.decide({agent.waiting[0]: True})
    agent.decide(dict.fromkeys(agent.waiting, True))
    assert ("E06", TUESDAY, "morning") in box.plant.available
    # Every tool call must get exactly one result
    calls = [c["id"] for m in model.sent[-1] for c in m.get("tool_calls", [])]
    assert calls == [m["tool_call_id"] for m in model.sent[-1] if m["role"] == "tool"]


def test_loop_stops_at_the_step_limit(box: Toolbox) -> None:
    model = FakeModel(use(("get_availability", {"week_start": WEEK, "employee": "E06"})))
    turn = Agent(model, "fake", box).send("שוב ושוב")
    assert turn.status == "error"
    assert len(model.sent) == MAX_STEPS


@pytest.mark.parametrize("reply", [
    say(""), APITimeoutError(request=SimpleNamespace(headers={})),
])
def test_model_failure_is_a_readable_message(box: Toolbox, reply: Any) -> None:
    turn = Agent(FakeModel(reply), "fake", box).send("שלום")
    assert turn.status == "error"
    assert "נסו שוב" in turn.text


def test_prompt_lists_the_real_dates(box: Toolbox) -> None:
    prompt = system_prompt(box)
    assert "Tuesday 2027-01-05" in prompt
    assert "Saturday 2027-01-16" in prompt


def test_one_empty_reply_is_tried_again(tmp_path: Path) -> None:
    model = FakeModel(say(""), say("הסידור מוכן"))
    turn = Agent(model, "m", Toolbox(tmp_path / "work")).send("שלום")
    assert (turn.status, turn.text) == ("answer", "הסידור מוכן")


def test_what_the_user_did_in_the_app_reaches_the_model_once(tmp_path: Path) -> None:
    model = FakeModel(say("בסדר"))
    agent = Agent(model, "m", Toolbox(tmp_path / "work"))
    agent.note("בחרתי באפשרות 2")
    agent.send("תודה")
    agent.send("עוד שאלה")
    questions = [m["content"] for m in model.sent[-1] if m["role"] == "user"]
    assert questions == ["[בחרתי באפשרות 2]\nתודה", "עוד שאלה"]


# The code checks every new schedule, even when the model does not

def test_skipped_validation_is_done_by_the_code(box: Toolbox) -> None:
    model = FakeModel(use(("solve_schedule", {"week_start": WEEK})), say("הסידור מוכן"))
    turn = Agent(model, "fake", box).send("בנה סידור")
    assert (turn.status, turn.text) == ("answer", "הסידור מוכן")
    assert [(s.tool, s.automatic) for s in turn.steps] == [
        ("solve_schedule", False), ("validate_schedule", True)]
    assert turn.steps[-1].result["valid"] is True


def test_validating_another_schedule_is_not_enough(box: Toolbox) -> None:
    old = box.solve_schedule(WEEK)["schedule_id"]
    model = FakeModel(use(("solve_schedule", {"week_start": WEEK})),
                      use(("validate_schedule", {"schedule_id": old})), say("הסידור מוכן"))
    turn = Agent(model, "fake", box).send("בנה סידור")
    new = turn.steps[0].result["schedule_id"]
    assert new != old
    assert turn.steps[-1].automatic
    assert turn.steps[-1].result["schedule_id"] == new


@pytest.mark.parametrize("model_validates", [False, True])
def test_invalid_schedule_is_never_presented_as_ready(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch, model_validates: bool
) -> None:
    broken = [{"rule": "not_available", "employee_id": "E06", "date": TUESDAY, "shift": "night"}]
    monkeypatch.setattr("agent.tools.validate", lambda *_: broken)
    check = [use(("validate_schedule", {"schedule_id": "S1"}))] if model_validates else []
    model = FakeModel(use(("solve_schedule", {"week_start": WEEK})), *check, say("הסידור מוכן"))
    turn = Agent(model, "fake", box).send("בנה סידור")
    assert turn.status == "error"
    assert "לא עבר את בדיקת התקינות" in turn.text
    assert "מוכן" not in turn.text


def test_validation_by_the_model_is_not_repeated(box: Toolbox) -> None:
    model = FakeModel(use(("solve_schedule", {"week_start": WEEK})),
                      use(("validate_schedule", {"schedule_id": "S1"})), say("הסידור מוכן"))
    turn = Agent(model, "fake", box).send("בנה סידור")
    assert [s.automatic for s in turn.steps] == [False, False]


# A schedule that was valid can stop being valid when the availability changes

BUILD = ("solve_schedule", {"week_start": WEEK})


def cancel(employee_id: str, day: str = TUESDAY) -> tuple[str, dict[str, Any]]:
    return "update_availability", {"employee": employee_id, "date": day, "shift": "all",
                                   "available": False}


def operators(box: Toolbox, day: str = TUESDAY) -> tuple[list[str], list[str]]:
    """Return the operators who work that day and those who do not."""
    working = {a.employee_id for a in box.schedules[box.current[WEEK]][1] if a.date == day}
    everyone = [i for i, e in box.plant.employees.items() if "machine_operator" in e.skills]
    return [i for i in everyone if i in working], [
        i for i in everyone if i not in working and (i, day, "morning") in box.plant.available]


def ask(agent: Agent, text: str = "בקשה", approve: bool = True) -> Any:
    turn = agent.send(text)
    while turn.status == "approval":
        turn = agent.decide(dict.fromkeys(agent.waiting, approve))
    return turn


@pytest.mark.parametrize("built_in_this_turn", [True, False])
def test_approved_change_cancels_an_earlier_validation(
    box: Toolbox, built_in_this_turn: bool
) -> None:
    box.solve_schedule(WEEK)
    worker = operators(box)[0][0]
    build = [use(BUILD), use(("validate_schedule", {"schedule_id": "S2"}))]
    model = FakeModel(*(build if built_in_this_turn else []), use(cancel(worker)),
                      say("הסידור מוכן"))
    turn = ask(Agent(model, "fake", box))
    assert turn.replaced
    assert "הסידור הנוכחי כבר לא תקין" in turn.text
    assert "מוכן" not in turn.text
    assert (worker, TUESDAY, "morning") not in box.plant.available  # the change itself was saved
    assert turn.steps[-1].automatic
    assert turn.steps[-1].result["valid"] is False


def test_rejected_change_keeps_the_schedule_valid(box: Toolbox) -> None:
    box.solve_schedule(WEEK)
    model = FakeModel(use(cancel(operators(box)[0][0])), say("לא שיניתי"))
    turn = ask(Agent(model, "fake", box), approve=False)
    assert (turn.status, turn.text, turn.replaced) == ("answer", "לא שיניתי", False)


def test_change_that_does_not_touch_the_schedule(box: Toolbox) -> None:
    box.solve_schedule(WEEK)
    model = FakeModel(use(cancel(operators(box)[1][0])), say("עודכן"))
    turn = ask(Agent(model, "fake", box))
    assert (turn.text, turn.replaced) == ("עודכן", False)
    assert turn.steps[-1].result["valid"] is True


def test_no_solution_after_a_change_is_explained_by_the_code(box: Toolbox) -> None:
    box.solve_schedule(WEEK)
    managers = [i for i, e in box.plant.employees.items() if "shift_manager" in e.skills
                and (i, TUESDAY, "morning") in box.plant.available]
    model = FakeModel(use(*(cancel(i) for i in managers)), use(BUILD), say("חסר מנהל משמרת"))
    turn = ask(Agent(model, "fake", box))
    assert turn.steps[len(managers)].result["status"] == "infeasible"
    assert "אי אפשר לבנות סידור תקין" in turn.text
    assert "יום שלישי 5.1" in turn.text
    assert turn.model_text == "חסר מנהל משמרת"  # kept for the evaluation


def test_no_solution_is_never_presented_as_ready(box: Toolbox) -> None:
    model = FakeModel(use(("solve_schedule", {"week_start": "2027-01-10"})), say("הסידור מוכן"))
    turn = ask(Agent(model, "fake", box))
    assert turn.steps[0].result["status"] == "infeasible"
    assert "מוכן" not in turn.text
    shift = SHIFT_NAMES[turn.steps[0].result["missing"][0]["shift"]]
    assert f"יום שישי 15.1, {shift}: חסר מנהל משמרת (1)" in turn.text
    assert "E01" in turn.text  # someone who could be asked to come
    assert (turn.replaced, turn.model_text) == (True, "הסידור מוכן")


def test_changes_in_separate_messages(box: Toolbox) -> None:
    box.solve_schedule(WEEK)
    first, second = operators(box)[0][:2]
    model = FakeModel(use(cancel(first)), use(BUILD), say("מוכן"),  # rebuilt
                      use(cancel(second, "2027-01-06")), use(cancel(first, "2027-01-07")),
                      say("מוכן"),  # not rebuilt
                      say("התשובה לשאלה"), use(BUILD), say("מוכן"), say("בבקשה"))
    agent = Agent(model, "fake", box)
    assert ask(agent).text == "מוכן"

    works = {(a.employee_id, a.date) for a in box.schedules[box.current[WEEK]][1]}
    broken = bool({(second, "2027-01-06"), (first, "2027-01-07")} & works)
    assert broken
    assert ask(agent).replaced
    # Until it is rebuilt, other answers stay as they are, with a reminder
    later = ask(agent)
    assert later.text.startswith("התשובה לשאלה")
    assert "כבר לא תקין" in later.text
    assert (ask(agent).text, ask(agent).text) == ("מוכן", "בבקשה")


def test_an_outage_does_not_hide_the_problem(box: Toolbox) -> None:
    box.solve_schedule(WEEK)
    model = FakeModel(use(cancel(operators(box)[0][0])),
                      APITimeoutError(request=SimpleNamespace(headers={})), say("הסידור מוכן"))
    agent = Agent(model, "fake", box)
    assert ask(agent).status == "error"
    assert ask(agent).replaced


def test_instructions_allow_an_update_without_a_new_schedule(box: Toolbox) -> None:
    # The prompt and the tool result must not contradict each other
    box.update_availability("E06", TUESDAY, "all", False)
    for instruction in (system_prompt(box), box.approve("R1")["next"]):
        assert "asked only to update" in instruction


def test_prompt_says_a_day_without_a_shift_is_the_whole_day(box: Toolbox) -> None:
    assert 'names a day but no shift' in system_prompt(box)


def test_prompt_has_the_rules_of_the_schedule(box: Toolbox) -> None:
    prompt = system_prompt(box)
    assert "never a morning shift right after a night shift" in prompt
    assert "at most one shift a day" in prompt
    assert "an operator never replaces a shift manager" in prompt
