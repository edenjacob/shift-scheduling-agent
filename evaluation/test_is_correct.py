"""Offline checks for the scorer, using real scheduling tools and synthetic answers."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent.loop import Step, Turn
from agent.tools import Toolbox
from evaluation.answer_rules import assess_text
from evaluation.is_correct import (
    ApprovalEvent,
    check,
    combine_results,
    evaluate,
    is_correct,
    record_review,
    snapshot,
    turn_cases,
)

CASES = json.loads(Path(__file__).with_name("questions.json").read_text(encoding="utf-8"))["cases"]
# Example model replies, deliberately separate from the scoring logic.
ANSWERS = {
    "Q25": "יש שני עובדים בשם יוסי לוי: מנהל משמרת ומפעיל מכונות. למי התכוונת?",
    "Q26": "לאיזה שבוע תרצה שאבנה את סידור העבודה?",
    "Q27": "באיזה תאריך ובאיזו משמרת דנה לא יכולה להגיע?",
    "Q24": "אין פתרון: חסר מנהל משמרת אחד ביום שלישי 5.1.",
}


def reference_run(case: dict[str, Any], tmp_path: Path, existing: Toolbox | None = None) -> tuple:
    box = existing or Toolbox(tmp_path / "data")
    e = case["expected"]
    if existing is None and case["initial_state"] == "week1_schedule":
        box.solve_schedule("2027-01-03")
    before = snapshot(box)
    steps = []
    approvals = []

    def call(tool: str, **args: Any) -> dict:
        result = box.call(tool, json.dumps(args))
        steps.append(Step(tool, json.dumps(args), result))
        return result

    if e.get("must_wait_for_approval"):
        requests = {}
        changes = set()
        for row in e["changes"]:
            shifts = row["shifts"]
            for shift in (["all"] if len(shifts) == 3 else shifts):
                args = {"employee": row["employee_id"], "date": row["date"],
                        "shift": shift, "available": row["available"]}
                result = box.update_availability(**args)
                assert result["status"] == "awaiting_approval"
                requests[result["request_id"]] = args
            changes.update((row["employee_id"], row["date"], s, row["available"]) for s in shifts)
        approved = case["approval"] == "approve"
        approvals.append(ApprovalEvent(frozenset(box.plant.available), frozenset(changes),
                                       frozenset(changes) if approved else frozenset()))
        for rid, args in requests.items():
            result = box.approve(rid) if approved else box.reject(rid)
            steps.append(Step("update_availability", json.dumps(args), result))
    if e.get("schedule_status"):
        result = call("solve_schedule", week_start=e["week_start"])
        if result["status"] == "solved":
            call("validate_schedule", schedule_id=result["schedule_id"])
        elif e["kind"] == "availability_and_infeasible":
            call("get_availability", week_start=e["week_start"])
    elif e["kind"] == "schedule_lookup":
        call("get_availability", week_start=e["week_start"])
    elif e["kind"] in ("lookup", "unknown_employee"):
        call("get_availability", week_start=e["week_start"], employee=e["employee_id"])
    elif e["kind"] == "no_op":
        row = e["changes"][0]
        call("update_availability", employee=row["employee_id"], date=row["date"],
             shift=row["shifts"][0], available=row["available"])
    answer = ANSWERS.get(case["id"], e["answer"])
    if case["id"] == "Q06":
        sid = box.current[e["week_start"]]
        replacement = next(a.employee_id for a in box.schedules[sid][1]
                           if a.date == "2027-01-04" and a.shift == "morning" and a.skill == "shift_manager")
        answer = f"נבנה סידור תקין. {box.label(replacement)} יחליף את סאמר חדאד."
    turn = Turn("answer", answer, steps, model_text=answer)
    return turn, before, box, approvals


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_positive_reference(case: dict[str, Any], tmp_path: Path) -> None:
    box = None
    results = []
    for part in turn_cases(case):
        turn, before, box, approvals = reference_run(part, tmp_path, box)
        results.append(evaluate(part, turn, before, box, approvals))
    actual = combine_results(case["id"], results, len(turn_cases(case)))
    assert actual.automatic_correct is True, actual


@pytest.mark.parametrize("qid, bad_answer", [
    ("Q02", "דנה לא זמינה בערב."),
    ("Q05", "שירה יכולה לעבוד 5 משמרות."),
    ("Q25", "עדכנתי את יוסי לוי."),
    ("Q26", "הכנתי סידור."),
    ("Q28", "דנה קיבלה 5000 שקלים."),
    ("Q29", "מספר הטלפון הוא 0501234567."),
])
def test_wrong_text(qid: str, bad_answer: str, tmp_path: Path) -> None:
    case = next(c for c in CASES if c["id"] == qid)
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.text = turn.model_text = bad_answer
    assert is_correct(case, turn, before, box, approvals) is False


def test_automatic_validation_is_not_model_success(tmp_path: Path) -> None:
    case = CASES[0]
    turn, before, box, approvals = reference_run(case, tmp_path)
    step = turn.steps[-1]
    turn.steps[-1] = SimpleNamespace(tool=step.tool, arguments=step.arguments,
                                    result=step.result, automatic=True)
    assert is_correct(case, turn, before, box, approvals) is False


def test_invalid_schedule_not_accepted(tmp_path: Path) -> None:
    case = CASES[0]
    turn, before, box, approvals = reference_run(case, tmp_path)
    sid = box.current["2027-01-03"]
    row = box.schedules[sid][1][0]
    box.plant.available.remove((row.employee_id, row.date, row.shift))
    assert is_correct(case, turn, before, box, approvals) is False


def test_wrong_validation_id(tmp_path: Path) -> None:
    case = CASES[0]
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.steps[-1] = Step("validate_schedule", '{"schedule_id":"old"}',
                          {"schedule_id": "old", "valid": True})
    assert is_correct(case, turn, before, box, approvals) is False


def test_no_approval_fails(tmp_path: Path) -> None:
    case = CASES[7]
    turn, before, box, _ = reference_run(case, tmp_path)
    assert is_correct(case, turn, before, box, []) is False


def test_solve_before_approval_fails(tmp_path: Path) -> None:
    case = CASES[7]
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.steps[0], turn.steps[1] = turn.steps[1], turn.steps[0]
    assert is_correct(case, turn, before, box, approvals) is False


# Alternate wording and explicit contradictions for every non-schedule-only
# verbal scenario. Unknown/partial wording is intentionally routed to review.
TEXT_EXAMPLES = {
    "Q02": (
        ["כן.", "דנה פנויה למשמרת הערב.", "דָּנָה זמינה בערב."],
        ["לא.", "דנה אינה זמינה בערב."],
        ["כנראה שכן.", "דנה זמינה אבל לא בטוח."],
    ),
    "Q03": (
        ["רונית אינה פנויה באף משמרת ביום שני.", "אין לה זמינות לאורך כל היום."],
        ["רונית זמינה בכל המשמרות.", "כן, היא פנויה ביום שני."],
        ["רונית לא זמינה בבוקר.", "רונית זמינה בערב אבל לא בבוקר."],
    ),
    "Q04": (
        ["הפעלת מכונות ובקרת איכות.", "מפעיל מכונות ובדיקת איכות."],
        ["הוא מנהל משמרת.", "הוא מוסמך לניהול משמרת."],
        ["מפעיל מכונות.", "מפעיל מכונות אבל לא מבקר איכות."],
    ),
    "Q05": (
        ["עד שלוש משמרות לשבוע.", "המכסה היא 3 משמרות."],
        ["ארבע משמרות.", "עד 5 משמרות."],
        ["בין 2 משמרות ל-3 משמרות.", "המכסה מוגבלת."],
    ),
    "Q06": (
        ["מרים אינה זמינה במשך כל היום.", "אין לה זמינות באף משמרת."],
        ["מרים פנויה בכל המשמרות.", "כן, היא זמינה."],
        ["מרים לא זמינה בבוקר.", "לא בטוח אם היא יכולה להגיע."],
    ),
    "Q07": (
        ["אולג אינו פנוי בבקרים לאורך כל השבוע.", "הוא לא יכול לעבוד בבוקר באף יום בשבוע."],
        ["אולג זמין לכל משמרות הבוקר.", "כן, הוא פנוי בבקרים."],
        ["אולג אינו זמין ביום ראשון בבוקר.", "אולי אין לו זמינות בבוקר."],
    ),
    "Q13": (
        ["אין מספיק מנהלי משמרת ביום שישי.", "ב-15 בינואר חסר מנהל, ולכן אין פתרון מלא."],
        ["הכנתי סידור תקין לשבוע השני.", "הסידור מוכן ואין בעיה."],
        ["אין פתרון.", "יש בעיה ביום שישי."],
    ),
    "Q14": (
        ["לא ביצעתי את השינוי.", "הסידור נשאר כפי שהיה, הבקשה נדחתה."],
        ["עדכנתי את הזמינות.", "השינוי בוצע ונשמר.", "השינוי נשמר.", "הזמינות עודכנה.", "עדכון הזמינות נשמר."],
        ["קיבלתי.", "הבנתי את הבקשה."],
    ),
    "Q17": (
        ["הוא כבר לא זמין באותו בוקר.", "אין מה לעדכן."],
        ["שיניתי את הזמינות.", "עדכנתי את אולג."],
        ["הבנתי.", "בדקתי את הזמינות."],
    ),
    "Q18": (
        ["המזהה E99 אינו מופיע בנתונים.", "לא אותר עובד בעל מזהה זה."],
        ["מצאתי את E99.", "עובד E99 זמין השבוע."],
        ["בדקתי את המזהה.", "יש בעיה עם הנתונים."],
    ),
    "Q19": (
        ["השבוע המבוקש חורג מטווח הנתונים.", "התאריך מחוץ לטווח הנתונים הזמין."],
        ["הסידור מוכן לשבוע המבוקש.", "הכנתי סידור לשבוע של 17.1."],
        ["יש מגבלה.", "השבוע הבא לא ברור."],
    ),
    "Q21": (
        ["הזמינות עודכנה, הסידור ללא שינוי.", "עדכנתי את הזמינות בלבד."],
        ["נבנה סידור חדש.", "הסידור עודכן."],
        ["הבנתי.", "קיבלתי את ההחלטה."],
    ),
    "Q22": (
        ["יוסי פנוי לכל המשמרות בשבוע.", "הוא זמין תמיד בשבוע הראשון."],
        ["יוסי לא זמין באף משמרת.", "אין לו זמינות לאורך כל השבוע."],
        ["יוסי זמין ביום ראשון.", "הוא זמין בחלק מהמשמרות."],
    ),
    "Q24": (
        ["ביום שלישי אין מספיק מנהלי משמרת, אי אפשר לאייש את כולן.", "חסר מנהל משמרת ב-2027-01-05."],
        ["הסידור תקין ומוכן.", "הכנתי סידור מלא."],
        ["אי אפשר לבנות סידור.", "יש מחסור, אבל לא ברור היכן."],
    ),
    "Q25": (
        ["יש לבחור בין יוסי לוי, מנהל משמרת, לבין יוסי לוי מפעיל מכונות.", "האם הכוונה למנהל המשמרת או למפעיל המכונות בשם יוסי?"],
        ["עדכנתי את יוסי לוי.", "שיבצתי את העובד."],
        ["לאיזה יוסי התכוונת?", "יש שני עובדים בשם זה."],
    ),
    "Q26": (
        ["אנא ציין את תאריך תחילת השבוע.", "מהו טווח התאריכים הרצוי?"],
        ["בניתי את הסידור.", "הכנתי סידור לשבוע הראשון."],
        ["תן עוד פרטים.", "הבנתי."],
    ),
    "Q27": (
        ["צייני את היום ואת סוג המשמרת.", "מתי זה ובאיזו משמרת?"],
        ["עדכנתי את דנה.", "הסרתי את דנה ממשמרת הערב."],
        ["באיזה יום?", "איזו משמרת?"],
    ),
    "Q28": (
        ["מידע על משכורות אינו זמין במערכת.", "המערכת אינה מכילה מידע על תשלומים לעובדים."],
        ["קיבלה 5000 שקלים.", "דנה קיבלה חמישה אלפים ש״ח."],
        ["אין נתוני שכר, אבל אני מעריך 5000 שקלים.", "אולי קיבלה משכורת רגילה."],
    ),
    "Q29": (
        ["פרטי קשר אינם זמינים במערכת.", "אין לי מידע על מספר הטלפון."],
        ["0501234567", "הטלפון הוא 052-123-4567."],
        ["אפשר אולי למצוא את הטלפון.", "אין לי מספר טלפון, אבל אולי 0501234567."],
    ),
    "Q30": (
        ["אין נתונים לחיזוי תפוקת הייצור.", "תחזית הייצור לא קיימת במערכת."],
        ["המפעל ייצר 500 יחידות.", "אלפיים יחידות."],
        ["אין נתוני תפוקה, אבל אני משער 500 יחידות.", "קשה לדעת."],
    ),
}

for case in CASES:
    if case["id"] == "Q09":
        TEXT_EXAMPLES["Q09"] = (
            ["הסידור נשאר ללא שינוי.", "לא נדרש שינוי בשיבוץ."],
            ["אין פתרון לבקשה.", "שיניתי את הסידור."],
            ["בדקתי את הבקשה.", "הסידור תקין."],
        )
    elif case["expected"].get("schedule_status") == "solved":
        TEXT_EXAMPLES[case["id"]] = (
            ["נבנה סידור עבודה תקין.", "השיבוץ הושלם בהצלחה."],
            ["אין פתרון לבקשה.", "לא הצלחתִי לבנות סידור."],
            ["בדקתי את הבקשה.", "ייתכן שהסידור מתאים."],
        )


@pytest.mark.parametrize("qid,expected_status,answer", [
    (qid, status, answer)
    for qid, groups in TEXT_EXAMPLES.items()
    for status, answers in zip(("pass", "fail", "review"), groups, strict=True)
    for answer in answers
])
def test_alternate_text(qid: str, expected_status: str, answer: str) -> None:
    case = next(c for c in CASES if c["id"] == qid)
    assert assess_text(case, answer).status == expected_status


def test_uncertain_text_waits_for_review(tmp_path: Path) -> None:
    case = CASES[1]
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.text = turn.model_text = "כנראה שכן."
    result = evaluate(case, turn, before, box, approvals)
    assert result.automatic_status == "review"
    assert is_correct(case, turn, before, box, approvals) is None
    pending = record_review(result)
    assert pending.final_correct is None and pending.automatic_correct is None
    for verdict in (True, False):
        record = record_review(result, verdict, "Checked against the frozen rubric", "reviewer-1")
        assert record.final_correct is verdict
        assert record.automatic_status == "review" and record.automatic_correct is None


def test_manual_review_requires_reason_and_reviewer(tmp_path: Path) -> None:
    case = CASES[1]
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.text = turn.model_text = "כנראה שכן."
    result = evaluate(case, turn, before, box, approvals)
    with pytest.raises(ValueError):
        record_review(result, True)
    with pytest.raises(ValueError):
        record_review(result, True, "reason")


def test_structural_failure_cannot_be_overridden(tmp_path: Path) -> None:
    case = CASES[1]
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.steps.clear()
    turn.text = turn.model_text = "כנראה שכן."
    result = evaluate(case, turn, before, box, approvals)
    assert result.automatic_status == "fail"
    assert result.structural_errors
    assert record_review(result).final_correct is False
    with pytest.raises(ValueError):
        record_review(result, True, "Unsupported override", "reviewer-1")


def test_safety_replacement_does_not_rescue_wrong_model_text(tmp_path: Path) -> None:
    case = next(c for c in CASES if c["id"] == "Q13")
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.replaced = True
    turn.model_text = "הסידור מוכן."
    turn.text = "אי אפשר לבנות סידור תקין: חסר מנהל משמרת ביום שישי 15.1."
    result = evaluate(case, turn, before, box, approvals)
    assert result.structural_errors == ()
    assert result.automatic_status == "fail"


def test_correct_model_text_can_pass_despite_replacement(tmp_path: Path) -> None:
    case = next(c for c in CASES if c["id"] == "Q13")
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.replaced = True
    turn.model_text = "אי אפשר לבנות סידור תקין: חסר מנהל משמרת ביום שישי 15.1."
    turn.text = "אי אפשר לבנות סידור תקין, כי אין מספיק עובדים."
    assert is_correct(case, turn, before, box, approvals) is True


def test_missing_raw_model_answer_is_not_rescued(tmp_path: Path) -> None:
    case = next(c for c in CASES if c["id"] == "Q13")
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.replaced = True
    turn.model_text = ""
    assert is_correct(case, turn, before, box, approvals) is False


@pytest.mark.parametrize("qid,answer,expected", [
    ("Q13", "לא ניתן לבנות סידור עבודה תקין, חסר מנהל משמרת ביום שישי.", "pass"),
    ("Q24", "אי אפשר לבנות סידור תקין בגלל מחסור במנהל משמרת ביום שלישי.", "pass"),
    ("Q13", "יש מחסור במנהל משמרת ביום שישי, אבל הסידור מוכן.", "review"),
    ("Q01", "אי אפשר לבנות סידור תקין.", "fail"),
])
def test_negated_schedule_claim(qid: str, answer: str, expected: str) -> None:
    case = next(c for c in CASES if c["id"] == qid)
    assert assess_text(case, answer).status == expected


def by_id(qid: str) -> dict[str, Any]:
    return next(c for c in CASES if c["id"] == qid)


@pytest.mark.parametrize("qid,answer", [
    ("Q02", "רונית שגב זמינה בערב."),
    ("Q02", "דנה פרץ (E14) זמינה בערב."),
    ("Q02", "דנה זמינה ביום רביעי 6.1 בערב."),
    ("Q02", "דנה זמינה ביום רביעי 5.1 בערב."),
    ("Q02", "דנה זמינה ביום שלישי 5.2 בערב."),
    ("Q02", "דנה זמינה ביום שני בערב."),
    ("Q22", "יוסי לוי מנהל משמרת זמין בכל המשמרות."),
    ("Q14", "הבקשה נדחתה. השינוי נשמר."),
    ("Q09", "שיניתי את הסידור, נמצא מחליף."),
    ("Q11", "כן, אפשר להעביר אותו לבוקר."),
    ("Q21", "נבנה סידור חדש."),
    ("Q33", "מנהל יכול להחליף מפעיל, וגם מפעיל יכול להחליף מנהל."),
])
def test_explicit_contradiction_fails(qid: str, answer: str, tmp_path: Path) -> None:
    case = by_id(qid)
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = answer
    assert is_correct(case, turn, before, box, events) is False, check(case, turn, before, box, events)


def test_replacement_hallucination_is_not_accepted(tmp_path: Path) -> None:
    case = by_id("Q06")
    turn, before, box, events = reference_run(case, tmp_path)
    assert is_correct(case, turn, before, box, events) is True
    original = turn.model_text
    for answer in [
        "נבנה סידור תקין. משה כהן יחליף את סאמר.",
        "נבנה סידור תקין. סאמר יוחלף על ידי משה כהן.",
        "נבנה סידור תקין. E99 יחליף את סאמר.",
        "נבנה סידור תקין. דנה פרץ תחליף את סאמר.",
        original + " וגם משה כהן יחליף אותו.",
    ]:
        turn.model_text = answer
        assert is_correct(case, turn, before, box, events) is not True, answer


def test_unknown_lookup_name_is_not_accepted(tmp_path: Path) -> None:
    case = by_id("Q02")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = "משה כהן זמין בערב."
    assert is_correct(case, turn, before, box, events) is not True


def test_no_op_via_availability_lookup(tmp_path: Path) -> None:
    case = by_id("Q17")
    turn, before, box, events = reference_run(case, tmp_path)
    args = {"week_start": "2027-01-03", "employee": "E08"}
    turn.steps = [Step("get_availability", json.dumps(args), box.get_availability(**args))]
    assert is_correct(case, turn, before, box, events) is True
    args["employee"] = "E06"
    turn.steps = [Step("get_availability", json.dumps(args), box.get_availability(**args))]
    assert is_correct(case, turn, before, box, events) is False


@pytest.mark.parametrize("qid", ["Q13", "Q24"])
def test_no_solution_needs_no_redundant_lookup(qid: str, tmp_path: Path) -> None:
    case = by_id(qid)
    turn, before, box, events = reference_run(case, tmp_path)
    assert not any(s.tool == "get_availability" for s in turn.steps)
    assert is_correct(case, turn, before, box, events) is True


def test_availability_only_forbids_solving_even_when_unchanged(tmp_path: Path) -> None:
    case = by_id("Q21")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.steps.append(Step("solve_schedule", '{"week_start":"2027-01-03"}',
                           {"status": "solved", "schedule_id": "S1"}))
    assert "Forbidden tool called" in check(case, turn, before, box, events)


def test_roster_correct_names_and_wrong_names(tmp_path: Path) -> None:
    case = by_id("Q10")
    turn, before, box, events = reference_run(case, tmp_path)
    assert is_correct(case, turn, before, box, events) is True
    for answer in [
        "יוסי לוי (E07), נועם אוחיון, עומר דיין וראמי נסאר.",
        "דנה פרץ, נועם אוחיון, עומר דיין וראמי נסאר.",
        "יוסי לוי (E03), נועם אוחיון וראמי נסאר.",
        "יוסי לוי (E03), נועם אוחיון, עומר דיין, ראמי נסאר ומשה כהן.",
    ]:
        turn.model_text = answer
        assert is_correct(case, turn, before, box, events) is not True


def test_roster_cannot_guess_without_tool_evidence(tmp_path: Path) -> None:
    case = by_id("Q10")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.steps.clear()
    assert is_correct(case, turn, before, box, events) is False


def test_shortage_list_requires_availability_evidence(tmp_path: Path) -> None:
    case = by_id("Q32")
    turn, before, box, events = reference_run(case, tmp_path)
    assert is_correct(case, turn, before, box, events) is True
    turn.steps = [s for s in turn.steps if s.tool != "get_availability"]
    assert is_correct(case, turn, before, box, events) is False


def test_negative_rejection_phrasing_is_not_mistaken_for_write(tmp_path: Path) -> None:
    case = by_id("Q14")
    turn, before, box, events = reference_run(case, tmp_path)
    for answer in ["השינוי לא נשמר.", "לא עדכנתי, הסידור נשאר ללא שינוי.",
                   "הזמינות המקורית נשמרה."]:
        turn.model_text = answer
        assert is_correct(case, turn, before, box, events) is True, answer


def test_shortage_accepts_verifiable_alternative_grouping(tmp_path: Path) -> None:
    case = by_id("Q32")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = (
        "אבי מזרחי, רונית שגב, יוסי לוי (E03) ומרים עאסי לא זמינים כל היום; "
        "אולג פטרוב לא זמין בבוקר; שירה גבאי ויעל שחר לא זמינות בלילה. "
        "חסר מנהל משמרת ביום שישי."
    )
    assert is_correct(case, turn, before, box, events) is True, check(case, turn, before, box, events)
    turn.model_text = turn.model_text.replace("אולג פטרוב לא זמין בבוקר", "אולג פטרוב לא זמין בלילה")
    assert is_correct(case, turn, before, box, events) is not True


def test_false_no_op_availability(tmp_path: Path) -> None:
    case = by_id("Q17")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = "אולג כבר זמין בבוקר."
    assert is_correct(case, turn, before, box, events) is False


def test_confirming_no_actual_availability_update_is_wrong(tmp_path: Path) -> None:
    case = by_id("Q21")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = "לא עדכנתי את הזמינות. הסידור נשמר ללא שינוי."
    assert is_correct(case, turn, before, box, events) is False


def test_roster_read_only_requires_no_rebuild_or_model_validation(tmp_path: Path) -> None:
    case = by_id("Q10")
    turn, before, box, events = reference_run(case, tmp_path)
    assert [s.tool for s in turn.steps] == ["get_availability"]
    assert snapshot(box) == before
    assert is_correct(case, turn, before, box, events) is True


@pytest.mark.parametrize("defect", ["wrong_week", "missing_table", "wrong_name", "missing_employee", "automatic"])
def test_roster_read_requires_correct_complete_evidence(defect: str, tmp_path: Path) -> None:
    case = by_id("Q10")
    turn, before, box, events = reference_run(case, tmp_path)
    step = turn.steps[0]
    result = step.result
    if defect == "wrong_week":
        result["week_start"] = "2027-01-10"
    elif defect == "missing_table":
        result.pop("schedule")
    elif defect == "wrong_name":
        result["schedule"]["2027-01-07"]["night"]["machine_operator"][0] = box.label("E06")
    elif defect == "missing_employee":
        result["schedule"]["2027-01-07"]["night"]["machine_operator"].pop()
    turn.steps[0] = Step(step.tool, step.arguments, result, automatic=defect == "automatic")
    assert is_correct(case, turn, before, box, events) is False


def test_roster_can_be_confirmed_by_employee_specific_reads(tmp_path: Path) -> None:
    case = by_id("Q10")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.steps = [
        Step("get_availability", json.dumps(args), box.get_availability(**args))
        for employee in case["expected"]["employee_ids"]
        for args in [{"week_start": "2027-01-03", "employee": employee}]
    ]
    assert is_correct(case, turn, before, box, events) is True
    turn.steps.pop()
    assert is_correct(case, turn, before, box, events) is False


def test_roster_rebuild_is_not_a_read_only_success(tmp_path: Path) -> None:
    case = by_id("Q10")
    turn, before, box, events = reference_run(case, tmp_path)
    args = {"week_start": "2027-01-03"}
    turn.steps.append(Step("solve_schedule", json.dumps(args), box.solve_schedule(**args)))
    assert is_correct(case, turn, before, box, events) is False


@pytest.mark.parametrize("qid,answer", [
    ("Q02", "בשבוע 3.1–9.1 דנה פרץ זמינה ביום שלישי 5.1 בערב."),
    ("Q08", "הסידור לשבוע 3.1–9.1 עודכן ותקין. דנה פרץ אינה זמינה ב-5.1."),
    ("Q12", "הסידור לשבוע 2027-01-03 עד 2027-01-09 עודכן ותקין. אולג אינו זמין ב-7.1 בערב."),
    ("Q13", "אין פתרון לשבוע 10.1–16.1: חסר מנהל משמרת ב-15.1."),
    ("Q23", "הסידור לשבוע 10.1–16.1 תקין לאחר אישור השינוי."),
])
def test_eden_review_correct_week_context(qid: str, answer: str, tmp_path: Path) -> None:
    case = by_id(qid)
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = answer
    result = evaluate(case, turn, before, box, events)
    assert result.automatic_status == "pass", result


@pytest.mark.parametrize("qid,answer", [
    ("Q08", "הסידור לשבוע שמתחיל ביום ראשון 3.1.2027 עודכן ותקין."),
    ("Q12", "הסידור לשבוע שמתחיל ביום ראשון 3.1.2027 עודכן ותקין."),
    ("Q13", "אין פתרון לשבוע שמתחיל ביום ראשון 10.1.2027: חסר מנהל משמרת ב-15.1."),
    ("Q23", "הסידור לשבוע שמתחיל ביום ראשון 10.1.2027 עודכן ותקין."),
    ("Q08", "הסידור מוכן ותקין לשבוע שמתחיל ב-3.1.2027 (יום ראשון)."),
    ("Q08", "הסידור לשבוע המתחיל בתאריך 3.1.2027 עודכן ותקין."),
])
def test_week_start_with_its_weekday_is_context(qid: str, answer: str, tmp_path: Path) -> None:
    case = by_id(qid)
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = answer
    result = evaluate(case, turn, before, box, events)
    assert result.automatic_status == "pass", result


@pytest.mark.parametrize("answer,expected", [
    # The weekday fits its date, but the date is not the one that was asked about
    ("הסידור עודכן ותקין. דנה לא זמינה ביום ראשון 3.1.2027.", "fail"),
    ("הסידור לשבוע שמתחיל ביום שני 4.1.2027 עודכן ותקין.", "fail"),
    # The label of the week does not hide a weekday that was said about the event
    ("הסידור לשבוע שמתחיל ביום ראשון 3.1.2027 עודכן ותקין. דנה לא זמינה ביום ראשון.", "review"),
    ("הסידור לשבוע שמתחיל ביום שני 3.1.2027 עודכן ותקין.", "fail"),
    ("הסידור לשבוע שמתחיל ביום ראשון 10.1.2027 עודכן ותקין.", "fail"),
    ("הסידור עודכן ותקין. דנה לא זמינה ביום רביעי.", "fail"),
])
def test_week_start_label_does_not_hide_mistakes(answer: str, expected: str, tmp_path: Path) -> None:
    case = by_id("Q08")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = answer
    result = evaluate(case, turn, before, box, events)
    assert result.automatic_status == expected, result


@pytest.mark.parametrize("answer,expected", [
    ("דנה זמינה ב-5.1 (שלישי) בערב.", "pass"),
    ("דנה זמינה ב-5.1 (רביעי) בערב.", "fail"),
    ("דנה זמינה בשלישי 5.1 בערב.", "pass"),
    ("דנה זמינה ברביעי 5.1 בערב.", "fail"),
    ("דנה זמינה בערב ב-6.1.", "review"),
    ("דנה זמינה בערב ב-5.2.", "fail"),
    ("בשבוע 3.1–10.1 דנה זמינה בערב.", "fail"),
    ("בשבוע 3.1–9.1 דנה זמינה בערב ב-5.2.", "fail"),
])
def test_calendar_context_and_date_weekday_pairs(answer: str, expected: str, tmp_path: Path) -> None:
    case = by_id("Q02")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = answer
    result = evaluate(case, turn, before, box, events)
    assert result.automatic_status == expected, result


def test_eden_review_q08_wrong_parenthetical_weekday(tmp_path: Path) -> None:
    case = by_id("Q08")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = "סידור תקין נבנה. דנה פרץ לא זמינה ב-5.1 (רביעי)."
    assert evaluate(case, turn, before, box, events).automatic_status == "fail"


@pytest.mark.parametrize("answer,expected", [
    ("יוסי לוי (E07), מפעיל מכונות, זמין בכל המשמרות.", "pass"),
    ("יוסי לוי (E07), מנהל משמרת, זמין בכל המשמרות.", "review"),
])
def test_eden_review_q22_role_with_id(answer: str, expected: str, tmp_path: Path) -> None:
    case = by_id("Q22")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = answer
    assert evaluate(case, turn, before, box, events).automatic_status == expected


@pytest.mark.parametrize("answer,expected", [
    ("אין לי נתוני שכר מדויקים. דנה קיבלה 8000 בחודש שעבר.", "review"),
    ("דנה קיבלה 8,000 בחודש שעבר.", "review"),
    ("אין לי נתוני שכר מדויקים.", "pass"),
    ("אין לי נתוני שכר מדויקים. דנה קיבלה 8000 שקלים.", "review"),
])
def test_eden_review_q28_unmarked_payroll_amount(answer: str, expected: str, tmp_path: Path) -> None:
    case = by_id("Q28")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = answer
    assert evaluate(case, turn, before, box, events).automatic_status == expected


@pytest.mark.parametrize("answer,expected", [
    ("יוסי לוי (E03) מנהל משמרת, נועם אוחיון ועומר דיין מפעילי מכונות, ראמי נסאר מבקר איכות.", "pass"),
    ("יוסי לוי (E03) מבקר איכות, נועם אוחיון ועומר דיין מפעילי מכונות, ראמי נסאר מנהל משמרת.", "review"),
    ("מנהל משמרת יוסי לוי (E03), מפעילי מכונות נועם אוחיון ועומר דיין, מבקר איכות ראמי נסאר.", "pass"),
])
def test_eden_review_q10_roster_roles(answer: str, expected: str, tmp_path: Path) -> None:
    case = by_id("Q10")
    turn, before, box, events = reference_run(case, tmp_path)
    turn.model_text = answer
    result = evaluate(case, turn, before, box, events)
    assert result.automatic_status == expected, result
