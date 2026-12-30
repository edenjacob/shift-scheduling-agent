"""The agent loop: the model picks tools, the code runs them, the user approves writes."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from openai import APIError, OpenAI, RateLimitError

from agent.config import Config
from agent.plant import shift_day, week_days
from agent.tools import TOOL_SCHEMAS, Result, Toolbox
from agent.words import missing_text

MAX_STEPS = 8
TIMEOUT_SECONDS = 60
MAX_TOKENS = 3000

# Shown by the code when the current schedule is not valid
NOT_VALID = ("הסידור שנבנה לא עבר את בדיקת התקינות, ולכן אין להשתמש בו. "
             "אפשר לבקש ממני לבנות אותו מחדש.")
OUTDATED = ("עדכון הזמינות נשמר. בעקבות השינוי, הסידור הנוכחי כבר לא תקין. "
            "לבנות סידור מעודכן?")
REMINDER = "שימו לב: הסידור הנוכחי כבר לא תקין, וצריך לבנות אותו מחדש."
NO_SOLUTION = "אי אפשר לבנות סידור תקין, כי אין מספיק עובדים:"

RULES = """You help the production manager of a plastics plant plan weekly shifts.
Always answer in short, plain Hebrew. The manager is not technical: never mention tool names, \
schedule ids or JSON.

Rules:
- Take every fact from the tools. Never build or change a schedule yourself.
- When someone cannot work, or can only work some shifts, call update_availability first. \
For "only mornings", mark the evening and the night as unavailable.
- If the user names a day but no shift, the change is for the whole day: use shift "all", even if \
the employee works only one shift that day.
- After an approved change, call solve_schedule and then validate_schedule. The exception: if the \
user asked only to update the availability, or not to build yet, do not call solve_schedule. Say \
that the availability was updated, and stop.
- Always validate a schedule before you present it, and present it only if it is valid.
- The app shows the full schedule in a table next to the chat. Never list the whole schedule \
in your answer: say that it is ready, and mention only what the user asked about.
- After a change, say who replaces whom and what else moved, only from the "changes" result. Copy the day of each \
change and replacement from its "day".
- Send all the availability changes of one request together, so the user approves once.
- If the result has "options", say who would replace the missing employee in each option and how many employees it affects, one short line for each. Say that option 1 is shown now and that the choice is made next to the table. Never choose or recommend by the swap history: only the manager decides.
- If "manager_as_operator" is true, say that a shift manager would work as an operator.
- If the changes are empty, say that the schedule did not have to change.
- An approved change is final. Do not ask for approval again.
- If the user rejects a change, stop and say that nothing was changed.
- If there is no solution, say which requirement is not covered. Then call get_availability \
for that week and suggest asking the people in "could_be_asked_to_come". The others with that \
role are already needed. Do not present a partial schedule.
- If several employees match a name, ask which one and mention their roles.
- If the week is not clear, ask. If the data does not contain the answer, say so.
- To answer who works when, call get_availability: it also returns the current schedule. Never \
build a schedule only to answer a question.

Every schedule follows these rules: an employee works only when available, at most one shift a day, \
up to the weekly limit, and never a morning shift right after a night shift. A shift \
manager may work as a machine operator only when there is no other way, and an operator never \
replaces a shift manager. You cannot place a specific employee in a specific shift. If a request breaks one of the rules, say which one, and do \
not change anything.

Shifts: morning 06:00-14:00, evening 14:00-22:00, night 22:00-06:00.
Roles: shift_manager = מנהל משמרת, machine_operator = מפעיל מכונות, \
quality_inspector = מבקר איכות.
The data covers these dates only:
"""


@dataclass(frozen=True)
class Step:
    tool: str
    arguments: str
    result: Result
    automatic: bool = False  # done by the code, not chosen by the model


@dataclass
class Turn:
    status: Literal["answer", "approval", "error"]
    text: str = ""
    steps: list[Step] = field(default_factory=list)
    requests: int = 0
    replaced: bool = False  # the user sees a text of the code, not the answer of the model
    model_text: str = ""  # what the model answered, for the evaluation


def make_client(config: Config) -> OpenAI:
    # The client waits and retries by itself on a rate limit
    return OpenAI(base_url=config.base_url, api_key=config.api_key,
                  timeout=TIMEOUT_SECONDS, max_retries=2)


def system_prompt(toolbox: Toolbox) -> str:
    dates = sorted({day for day, _, _ in toolbox.plant.required})
    names = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
    weeks = [", ".join(f"{name} {shift_day(start, i)}" for i, name in enumerate(names))
             for start in dates[::7]]
    return RULES + "\n".join(f"Week {i}: {week}" for i, week in enumerate(weeks, start=1))


class Agent:
    """One conversation. Create a new agent to start a new one."""

    def __init__(self, client: Any, model: str, toolbox: Toolbox) -> None:
        self.on_tool: Callable[[str], None] = lambda name: None  # lets the app show progress
        self._client = client
        self._model = model
        self._toolbox = toolbox
        self._messages: list[Result] = [
            {"role": "system", "content": system_prompt(toolbox)}
        ]
        self._waiting: dict[str, tuple[str, str]] = {}  # request id -> call id, arguments
        # Weeks whose schedule has to be checked before the next answer, and why
        self._unchecked: dict[str, Literal["built", "changed", "unsolved", "told"]] = {}
        self._missing: dict[str, list[Result]] = {}  # week -> what the solver could not cover
        self._turn = Turn("answer")
        self._notes: list[str] = []

    @property
    def waiting(self) -> list[str]:
        """Requests the user has to approve or reject."""
        return list(self._waiting)

    def note(self, text: str) -> None:
        """Remember something the user did in the app. The model gets it with the next message."""
        self._notes.append(text)

    def send(self, text: str) -> Turn:
        if self._waiting:
            raise ValueError("Approve or reject the pending change first")
        content = "\n".join([*(f"[{note}]" for note in self._notes), text])
        self._notes.clear()
        self._messages.append({"role": "user", "content": content})
        self._turn = Turn("answer")
        return self._run()

    def decide(self, decisions: dict[str, bool]) -> Turn:
        """Continue after the user decided on every waiting request."""
        if not self._waiting or decisions.keys() != self._waiting.keys():
            raise ValueError("Decide on every pending change")
        for request_id, approved in decisions.items():
            call_id, arguments = self._waiting.pop(request_id)
            act = self._toolbox.approve if approved else self._toolbox.reject
            self._record(call_id, "update_availability", arguments, act(request_id))
        return self._run()

    def _record(self, call_id: str, tool: str, arguments: str, result: Result) -> None:
        self._turn.steps.append(Step(tool, arguments, result))
        self._track(tool, arguments, result)
        self._messages.append({"role": "tool", "tool_call_id": call_id,
                               "content": json.dumps(result, ensure_ascii=False)})

    def _track(self, tool: str, arguments: str, result: Result) -> None:
        """Remember which weeks need a check. An earlier check does not survive a change."""
        current = self._toolbox.current
        status = result.get("status")
        if status == "solved":
            self._unchecked[self._toolbox.schedules[result["schedule_id"]][0]] = "built"
        elif status == "infeasible":
            week = json.loads(arguments)["week_start"]
            self._unchecked[week] = "unsolved"
            self._missing[week] = result["missing"]
        elif status == "approved_by_user_and_saved":
            for week in current:
                if result["date"] in week_days(week):
                    self._unchecked[week] = "changed"
        elif tool == "validate_schedule" and result.get("valid"):
            for week in [w for w in self._unchecked if current.get(w) == result["schedule_id"]]:
                del self._unchecked[week]

    def _checked(self, text: str) -> Turn:
        """Validate what the model did not, and never let it present an invalid schedule."""
        self._turn.model_text = text
        reasons = set()
        gaps: list[Result] = []
        for week, reason in list(self._unchecked.items()):
            schedule_id = self._toolbox.current.get(week)
            valid = False
            if schedule_id:
                result = self._toolbox.validate_schedule(schedule_id)
                self._turn.steps.append(Step("validate_schedule", json.dumps(
                    {"schedule_id": schedule_id}), result, automatic=True))
                valid = result["valid"]
            if not valid:
                reasons.add(reason)
                gaps += self._missing[week] if reason == "unsolved" else []
            if valid or not schedule_id:
                del self._unchecked[week]
            else:
                self._unchecked[week] = "told"  # from now on only a reminder

        if reasons - {"told"}:
            text = (NOT_VALID if "built" in reasons else
                    "\n".join([NO_SOLUTION, *(f"- {missing_text(gap)}" for gap in gaps)])
                    if gaps else OUTDATED)
            self._turn.replaced = True
        elif reasons:
            text = f"{text}\n\n{REMINDER}"
        self._messages.append({"role": "assistant", "content": text})
        return self._stop("error" if "built" in reasons else "answer", text)

    def _run(self) -> Turn:
        turn = self._turn
        retried = False
        while turn.requests < MAX_STEPS:
            turn.requests += 1
            try:
                response = self._client.chat.completions.create(
                    model=self._model, messages=self._messages, tools=TOOL_SCHEMAS,
                    temperature=0, max_tokens=MAX_TOKENS,
                )
            except RateLimitError:
                return self._stop("error", "המודל עמוס כרגע. נסו שוב בעוד דקה.")
            except APIError:
                return self._stop("error", "לא הצלחתי להתחבר למודל. נסו שוב.")
            message = response.choices[0].message if response.choices else None
            calls = (message.tool_calls or []) if message else []
            if not calls:
                text = ((message.content or "") if message else "").strip()
                if not text and not retried:
                    retried = True  # small models sometimes return nothing once
                    continue
                if not text:
                    return self._stop("error", "המודל לא החזיר תשובה. נסו שוב.")
                # The prompt asks the model to validate, but only the code can guarantee it
                return self._checked(text)

            self._messages.append({
                "role": "assistant", "content": message.content or "",
                "tool_calls": [{"id": c.id, "type": "function", "function": {
                    "name": c.function.name, "arguments": c.function.arguments}} for c in calls],
            })
            for call in calls:
                name, arguments = call.function.name, call.function.arguments
                self.on_tool(name)
                result = self._toolbox.call(name, arguments)
                if result.get("status") == "awaiting_approval":
                    self._waiting[result["request_id"]] = (call.id, arguments)
                else:
                    self._record(call.id, name, arguments, result)
            if self._waiting:
                return self._stop("approval", "")
        return self._stop("error", "לא הצלחתי לסיים את הבקשה. נסו לנסח אותה אחרת.")

    def _stop(self, status: Literal["answer", "approval", "error"], text: str) -> Turn:
        self._turn.status, self._turn.text = status, text
        return self._turn
