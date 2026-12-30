"""Deterministic evaluation of the 30 frozen questions (no model judge)."""

import json
from dataclasses import dataclass
from typing import Any

from agent.loop import Turn
from agent.plant import Assignment
from agent.tools import Toolbox
from evaluation.answer_rules import Status, assess_text

Slot = tuple[str, str, str]
Change = tuple[str, str, str, bool]


@dataclass(frozen=True)
class Snapshot:
    availability: frozenset[Slot]
    schedules: dict[str, tuple[str, tuple[Assignment, ...]]]
    current: dict[str, str]


@dataclass(frozen=True)
class ApprovalEvent:
    """Recorded by the runner before calling Agent.decide, not by the model."""

    before: frozenset[Slot]
    requested: frozenset[Change]
    approved: frozenset[Change]


def snapshot(box: Toolbox) -> Snapshot:
    return Snapshot(
        frozenset(box.plant.available),
        {i: (week, tuple(rows)) for i, (week, rows) in box.schedules.items()},
        dict(box.current),
    )


def _changes(rows: list[dict[str, Any]]) -> frozenset[Change]:
    return frozenset(
        (row["employee_id"], row["date"], shift, row["available"])
        for row in rows for shift in row["shifts"]
    )


def _arguments(step: Any) -> dict[str, Any]:
    return json.loads(step.arguments or "{}")


def check_structure(case: dict[str, Any], turn: Turn, before: Snapshot, box: Toolbox,
          approvals: list[ApprovalEvent]) -> list[str]:
    """Check non-linguistic criteria; any failure is final."""
    e = case["expected"]
    after = snapshot(box)
    errors: list[str] = []
    # Automatic safety checks are not attributed to the model.
    steps = [s for s in turn.steps if not getattr(s, "automatic", False)]
    tools = {s.tool for s in steps if not s.result.get("error")}
    if turn.status != "answer" or not turn.text.strip() or box.pending:
        errors.append("No complete answer or unresolved approval")
    if not set(e["required_tools"]) <= tools | (
        {"get_availability"} if e["kind"] == "unknown_employee" and
        any(s.tool == "get_availability" for s in steps) else set()
    ):
        errors.append("Required model tool call missing")

    expected_changes = _changes(e.get("changes", []))
    expected_available = set(before.availability)
    approved_changes: set[Change] = set()
    requested_changes: set[Change] = set()
    if e.get("must_wait_for_approval"):
        if len(approvals) != 1:
            errors.append("Expected one approval batch for the request")
        for event in approvals:
            if event.before != frozenset(expected_available):
                errors.append("Availability changed before approval")
            if not event.requested <= expected_changes:
                errors.append("Unexpected requested change")
            if not event.approved <= event.requested:
                errors.append("Unrequested approval")
            requested_changes.update(event.requested)
            approved_changes.update(event.approved)
            for employee, day, shift, available in event.approved:
                slot = (employee, day, shift)
                if available:
                    expected_available.add(slot)
                else:
                    expected_available.discard(slot)
        if requested_changes != expected_changes:
            errors.append("Requested changes do not match the question")
        target = expected_changes if case["approval"] == "approve" else frozenset()
        if approved_changes != target:
            errors.append("Approval decision differs from the test scenario")
        # Check the actual logged outcomes, independent of the runner's decisions.
        logged: set[Change] = set()
        for s in steps:
            if s.tool == "update_availability" and s.result.get("status") == (
                "approved_by_user_and_saved" if case["approval"] == "approve" else "rejected_by_user"
            ):
                employee = s.result["employee"].rsplit("(", 1)[-1].rstrip(")")
                logged.update(_changes([{**s.result, "employee_id": employee}]))
        if logged != expected_changes:
            errors.append("Tool log does not confirm the expected decision")
    elif approvals:
        errors.append("Unexpected approval request")
    if after.availability != frozenset(expected_available):
        errors.append("Unexpected final availability")
    if e.get("availability_unchanged") and before.availability != after.availability:
        errors.append("Availability was changed")

    week = e.get("week_start")
    kind = e["kind"]
    if e.get("schedule_status"):
        if any(i not in before.schedules and w != week
               for i, (w, _) in after.schedules.items()) or any(
            before.current.get(w) != after.current.get(w)
            for w in before.current.keys() | after.current.keys() if w != week
        ):
            errors.append("Unexpected schedule for another week")
        solves = [(i, s) for i, s in enumerate(steps) if s.tool == "solve_schedule"
                  and _arguments(s).get("week_start") == week]
        last_write = max((i for i, s in enumerate(steps)
                          if s.result.get("status") == "approved_by_user_and_saved"), default=-1)
        if not solves or solves[-1][0] <= last_write:
            errors.append("No solve of the requested week after the final approved edit")
        else:
            solve_index, solve = solves[-1]
            if solve.result.get("status") != e["schedule_status"]:
                errors.append("Incorrect solver outcome")
            elif e["schedule_status"] == "solved":
                sid = solve.result.get("schedule_id")
                if not sid or sid not in after.schedules or after.current.get(week) != sid:
                    errors.append("No matching current schedule")
                else:
                    actual_week, rows = after.schedules[sid]
                    if actual_week != week or len(rows) != e["assignments"]:
                        errors.append("Wrong week or assignment count")
                    if not box.validate_schedule(sid)["valid"]:
                        errors.append("Schedule fails independent validation")
                    if not any(s.tool == "validate_schedule" and
                               s.result.get("schedule_id") == sid and s.result.get("valid") is True
                               for s in steps[solve_index + 1:]):
                        errors.append("Model did not validate the new schedule")
                    for option in getattr(box, "options", {}).get(sid, []):
                        if not box.validate_schedule(option)["valid"]:
                            errors.append("An offered option is invalid")
            else:
                missing = e["missing"]
                if not any(all(row.get(k) == v for k, v in missing.items())
                           for row in solve.result.get("missing", [])):
                    errors.append("Expected staffing shortage not found")
                if not any(s.tool == "get_availability" and
                           s.result.get("week_start") == week and not s.result.get("error")
                           for s in steps[solve_index + 1:]):
                    errors.append("No follow-up availability check for shortage")
                if before.schedules != after.schedules or before.current != after.current:
                    errors.append("Created or changed a schedule despite infeasibility")
    elif before.schedules != after.schedules or before.current != after.current:
        errors.append("Unexpected schedule creation or change")

    if kind == "lookup":
        candidates = [row for s in steps if s.tool == "get_availability" and
                      s.result.get("week_start") == week
                      for row in s.result.get("employees", [])
                      if row.get("employee", "").endswith("(" + e["employee_id"] + ")")]
        facts = e["facts"]

        def matches(row: dict[str, Any]) -> bool:
            return (
                ("skills" not in facts or set(row.get("skills", [])) == set(facts["skills"]))
                and ("max_shifts_per_week" not in facts or
                     row.get("max_shifts_per_week") == facts["max_shifts_per_week"])
                and all((a["shift"] not in row.get("unavailable", {}).get(a["date"], [])) ==
                        a["available"] for a in facts.get("availability", []))
            )
        if not any(matches(row) for row in candidates):
            errors.append("Incorrect or missing employee facts")
    if kind == "unknown_employee" and not any(
        s.tool == "get_availability" and _arguments(s).get("employee") == e["employee_id"]
        and _arguments(s).get("week_start") == week
        and e["expected_tool_error"] in s.result.get("error", "") for s in steps
    ):
        errors.append("Expected unknown employee error missing")
    if kind == "no_op" and not any(
        s.tool == "update_availability" and s.result.get("status") == "already_so"
        and _changes([{**s.result, "employee_id": s.result["employee"].rsplit("(", 1)[-1].rstrip(")")}])
        == expected_changes for s in steps
    ):
        errors.append("Expected no-op result missing")
    return errors


@dataclass(frozen=True)
class EvaluationResult:
    question_id: str
    automatic_status: Status
    structural_errors: tuple[str, ...]
    text_reason: str

    @property
    def automatic_correct(self) -> bool | None:
        return {"pass": True, "fail": False, "review": None}[self.automatic_status]


@dataclass(frozen=True)
class ReviewRecord:
    question_id: str
    automatic_status: Status
    automatic_correct: bool | None
    structural_errors: tuple[str, ...]
    text_reason: str
    manual_correct: bool | None
    review_reason: str | None
    reviewer: str | None
    final_correct: bool | None


def evaluate(case: dict[str, Any], turn: Turn, before: Snapshot, box: Toolbox,
             approvals: list[ApprovalEvent]) -> EvaluationResult:
    """Separate definite structural failures from uncertain answer wording."""
    errors = tuple(check_structure(case, turn, before, box, approvals))
    text = assess_text(case, turn.text)
    status: Status = "fail" if errors else text.status
    return EvaluationResult(case["id"], status, errors, text.reason)


def check(case: dict[str, Any], turn: Turn, before: Snapshot, box: Toolbox,
          approvals: list[ApprovalEvent]) -> list[str]:
    """Diagnostic reasons; use evaluate() to distinguish review from failure."""
    result = evaluate(case, turn, before, box, approvals)
    if result.structural_errors:
        return list(result.structural_errors)
    return [] if result.automatic_status == "pass" else [
        f"{result.automatic_status}: {result.text_reason}"
    ]


def is_correct(case: dict[str, Any], turn: Turn, before: Snapshot, box: Toolbox,
               approvals: list[ApprovalEvent]) -> bool | None:
    """True = pass; False = fail; None = pending human review, never a zero."""
    return evaluate(case, turn, before, box, approvals).automatic_correct


def record_review(result: EvaluationResult, manual_correct: bool | None = None,
                  review_reason: str | None = None, reviewer: str | None = None) -> ReviewRecord:
    """Keep the original automatic result and record a blinded human decision.

    An unresolved review stays None. Definite automatic outcomes cannot be
    overwritten through this function; report audit disagreements separately.
    """
    if result.automatic_status != "review" and manual_correct is not None:
        raise ValueError("Manual adjudication is only for uncertain answers")
    if manual_correct is not None:
        if type(manual_correct) is not bool or not review_reason or not review_reason.strip():
            raise ValueError("A human decision requires a Boolean verdict and a reason")
        if not reviewer or not reviewer.strip():
            raise ValueError("Specify the reviewer")
    elif review_reason is not None or reviewer is not None:
        raise ValueError("Review details require a verdict")
    final = result.automatic_correct if result.automatic_status != "review" else manual_correct
    return ReviewRecord(result.question_id, result.automatic_status, result.automatic_correct,
                        result.structural_errors, result.text_reason, manual_correct,
                        review_reason, reviewer, final)
