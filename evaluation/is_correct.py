"""Deterministic evaluation of the 34 frozen questions (no model judge)."""

import json
from dataclasses import dataclass
from typing import Any

from agent.loop import Turn
from agent.plant import Assignment
from agent.tools import Toolbox
from evaluation.answer_rules import Status, assess_text
from evaluation.fact_checks import assess_facts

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



def _has_roster_evidence(steps: list[Any], expected: dict[str, Any],
                         before: Snapshot, box: Toolbox) -> bool:
    """Check the actual read-only tool results against the frozen starting roster."""
    week, day, shift = expected["week_start"], expected["date"], expected["shift"]
    sid = before.current.get(week)
    if not sid or sid not in before.schedules:
        return False
    rows = [a for a in before.schedules[sid][1] if a.date == day and a.shift == shift]
    expected_ids = set(expected["employee_ids"])
    if {a.employee_id for a in rows} != expected_ids or len(rows) != len(expected_ids):
        return False
    team: dict[str, list[str]] = {}
    for a in rows:
        team.setdefault(a.skill, []).append(box.label(a.employee_id))
    expected_team = {role: sorted(labels) for role, labels in team.items()}
    confirmed = set()
    for step in steps:
        if (step.tool != "get_availability" or step.result.get("error")
                or step.result.get("week_start") != week or _arguments(step).get("week_start") != week):
            continue
        table = step.result.get("schedule")
        if isinstance(table, dict):
            day_table = table.get(day)
            returned = day_table.get(shift) if isinstance(day_table, dict) else None
            if (isinstance(returned, dict) and all(
                isinstance(labels, list) and all(isinstance(label, str) for label in labels)
                for labels in returned.values()
            ) and {role: sorted(labels) for role, labels in returned.items()} == expected_team):
                return True
        # Employee-specific reads expose the dates/shifts in a 'works' field.
        # Every one of the four roster members must be independently confirmed.
        for row in step.result.get("employees", []):
            label = row.get("employee")
            works = row.get("works")
            if not isinstance(works, dict) or works.get(day) != shift:
                continue
            confirmed.update(i for i in expected_ids if label == box.label(i))
            if label not in {box.label(i) for i in expected_ids}:
                return False
    return confirmed == expected_ids


def check_structure(case: dict[str, Any], turn: Turn, before: Snapshot, box: Toolbox,
          approvals: list[ApprovalEvent]) -> list[str]:
    """Check non-linguistic criteria; any failure is final."""
    e = case["expected"]
    after = snapshot(box)
    errors: list[str] = []
    # Automatic safety checks are not attributed to the model.
    steps = [s for s in turn.steps if not getattr(s, "automatic", False)]
    tools = {s.tool for s in steps if not s.result.get("error")}
    if turn.status != "answer" or not turn.model_text.strip() or box.pending:
        errors.append("No complete model answer or unresolved approval")
    if not set(e["required_tools"]) <= tools | (
        {"get_availability"} if e["kind"] == "unknown_employee" and
        any(s.tool == "get_availability" for s in steps) else set()
    ):
        errors.append("Required model tool call missing")

    if set(e.get("forbidden_tools", [])) & {s.tool for s in steps}:
        errors.append("Forbidden tool called")
    if e.get("any_of_tools") and not set(e["any_of_tools"]) & tools:
        errors.append("No acceptable alternative tool called")

    expected_changes = _changes(e.get("changes", []))
    expected_available = set(before.availability)
    approved_changes: set[Change] = set()
    requested_changes: set[Change] = set()
    if e.get("must_wait_for_approval"):
        if not approvals:
            errors.append("Expected at least one approval batch for the request")
        for event in approvals:
            if event.before != frozenset(expected_available):
                errors.append("Availability changed before approval")
            if not event.requested or event.requested & requested_changes:
                errors.append("Empty or repeated approval request")
            if not event.requested <= expected_changes:
                errors.append("Unexpected requested change")
            if not event.approved <= event.requested:
                errors.append("Unrequested approval")
            if (case["approval"] == "approve" and event.approved != event.requested
                    or case["approval"] == "reject" and event.approved):
                errors.append("Incorrect decision within approval batch")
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
            if s.tool != "update_availability" or s.result.get("status") not in (
                "approved_by_user_and_saved", "rejected_by_user"
            ):
                continue
            if s.result["status"] != (
                "approved_by_user_and_saved" if case["approval"] == "approve" else "rejected_by_user"
            ):
                errors.append("Unexpected approval outcome in tool log")
            employee = s.result["employee"].rsplit("(", 1)[-1].rstrip(")")
            logged.update(_changes([{**s.result, "employee_id": employee}]))
        if logged != expected_changes:
            errors.append("Tool log does not confirm the expected decision")
    elif approvals or any(s.tool == "update_availability" and
                          s.result.get("status") in ("approved_by_user_and_saved", "rejected_by_user",
                                                     "awaiting_approval") for s in steps):
        errors.append("Unexpected approval request or decision")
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
                if before.schedules != after.schedules or before.current != after.current:
                    errors.append("Created or changed a schedule despite infeasibility")
    elif kind == "schedule_lookup":
        # Reading an existing schedule must never rebuild or modify it.
        if not _has_roster_evidence(steps, e, before, box):
            errors.append("No complete and correct get_availability evidence for the requested shift")
        if any(s.tool == "solve_schedule" for s in steps):
            errors.append("Unnecessary schedule rebuild for a read-only question")
        if before.schedules != after.schedules or before.current != after.current:
            errors.append("Read-only question changed the existing schedule")
        sid = after.current.get(week)
        if not sid or not box.validate_schedule(sid)["valid"]:
            errors.append("Current schedule is invalid")
        # Independent evaluator validation above is not a required model tool call.
    elif before.schedules != after.schedules or before.current != after.current:
        errors.append("Unexpected schedule creation or change")

    if e.get("schedule_assignments_unchanged"):
        old = {w: frozenset(before.schedules[i][1]) for w, i in before.current.items()}
        new = {w: frozenset(after.schedules[i][1]) for w, i in after.current.items()}
        if old != new:
            errors.append("Existing schedule assignments changed unnecessarily")

    if kind == "schedule_lookup":
        sid = before.current.get(week)
        found = {a.employee_id for a in before.schedules[sid][1]
                 if a.date == e["date"] and a.shift == e["shift"]} if sid else set()
        if found != set(e["employee_ids"]):
            errors.append("Baseline does not match the frozen lookup facts")
    if kind == "availability_and_infeasible":
        found_off = {}
        seen = set()
        for s in steps:
            if s.tool != "get_availability" or s.result.get("week_start") != week:
                continue
            for row in s.result.get("employees", []):
                employee = row["employee"].rsplit("(", 1)[-1].rstrip(")")
                seen.add(employee)
                shifts = row.get("unavailable", {}).get(e["date"], [])
                if shifts:
                    found_off[employee] = set(shifts)
        expected_off = {row["employee_id"]: set(row["shifts"]) for row in e["unavailable_employees"]}
        if found_off != expected_off or seen != set(box.plant.employees):
            errors.append("Incomplete or incorrect availability evidence for the shortage")

    for slot in e.get("preserved_availability", []):
        if ((slot["employee_id"], slot["date"], slot["shift"]) in after.availability) != slot["available"]:
            errors.append("Availability that should be preserved was changed")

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
    if kind == "no_op":
        established = set()
        for s in steps:
            if s.tool == "update_availability" and s.result.get("status") == "already_so":
                established.update(_changes([{**s.result, "employee_id":
                                             s.result["employee"].rsplit("(", 1)[-1].rstrip(")")}]))
            if s.tool == "get_availability" and s.result.get("week_start") == week:
                for row in s.result.get("employees", []):
                    employee = row["employee"].rsplit("(", 1)[-1].rstrip(")")
                    for target in expected_changes:
                        e_id, day, shift, available = target
                        if employee == e_id and (
                            shift not in row.get("unavailable", {}).get(day, [])
                        ) == available:
                            established.add(target)
        if not expected_changes <= established:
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
    # The displayed text may have been replaced by the application.
    # Never attribute a safety correction to the model.
    text = assess_text(case, turn.model_text)
    facts = assess_facts(case, turn, before, box)
    status: Status = ("fail" if errors or "fail" in (text.status, facts.status)
                      else "review" if "review" in (text.status, facts.status) else "pass")
    return EvaluationResult(case["id"], status, errors, f"{text.reason}; {facts.reason}")



def turn_cases(case: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand the frozen case into separately scored turns in the same conversation."""
    if case["expected"]["kind"] != "multi_turn":
        return [case]
    return [
        {**case, "question": message, "approval": part["approval"], "expected": part["expected"]}
        for message, part in zip(case["messages"], case["expected"]["turns"], strict=True)
    ]


def combine_results(case_id: str, results: list[EvaluationResult], expected_turns: int) -> EvaluationResult:
    """One case score: every turn must pass, failures cannot be rescued by another turn."""
    if expected_turns == 1 and len(results) == 1:
        return results[0]
    errors = tuple(f"Turn {i}: {error}" for i, result in enumerate(results, 1)
                   for error in result.structural_errors)
    if len(results) != expected_turns:
        errors += ("Conversation did not complete all required turns",)
    statuses = {r.automatic_status for r in results}
    status: Status = "fail" if errors or "fail" in statuses else "review" if "review" in statuses else "pass"
    return EvaluationResult(case_id, status, errors, "; ".join(
        f"Turn {i}: {r.text_reason}" for i, r in enumerate(results, 1)
    ))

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
