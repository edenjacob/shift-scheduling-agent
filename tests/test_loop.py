import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from openai import APITimeoutError

from agent.loop import MAX_STEPS, Agent, system_prompt
from agent.tools import Toolbox

WEEK, TUESDAY = "2027-01-03", "2027-01-05"


class FakeModel:
    """Plays back prepared replies and keeps the messages it was sent."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.sent: list[list[dict[str, Any]]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **request: Any) -> Any:
        self.sent.append(list(request["messages"]))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(choices=[SimpleNamespace(message=reply)])


def say(text: str) -> Any:
    return SimpleNamespace(content=text, tool_calls=None)


def use(*calls: tuple[str, dict[str, Any]]) -> Any:
    return SimpleNamespace(content=None, tool_calls=[
        SimpleNamespace(id=f"call_{i}_{name}",
                        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)))
        for i, (name, arguments) in enumerate(calls)
    ])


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
