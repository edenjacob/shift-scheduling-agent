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
    evaluate,
    is_correct,
    record_review,
    snapshot,
)

CASES = json.loads(Path(__file__).with_name("questions.json").read_text())["cases"]
# Example model replies, deliberately separate from the scoring logic.
ANSWERS = {
    "Q25": "יש שני עובדים בשם יוסי לוי: מנהל משמרת ומפעיל מכונות. למי התכוונת?",
    "Q26": "לאיזה שבוע תרצה שאבנה את סידור העבודה?",
    "Q27": "באיזה תאריך ובאיזו משמרת דנה לא יכולה להגיע?",
    "Q24": "אין פתרון: חסר מנהל משמרת אחד ביום שלישי 5.1.",
}


def reference_run(case: dict[str, Any], tmp_path: Path) -> tuple:
    box = Toolbox(tmp_path / "data")
    e = case["expected"]
    if case["initial_state"] == "week1_schedule":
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
        else:
            call("get_availability", week_start=e["week_start"])
    elif e["kind"] in ("lookup", "unknown_employee"):
        call("get_availability", week_start=e["week_start"], employee=e["employee_id"])
    elif e["kind"] == "no_op":
        row = e["changes"][0]
        call("update_availability", employee=row["employee_id"], date=row["date"],
             shift=row["shifts"][0], available=row["available"])
    turn = Turn("answer", ANSWERS.get(case["id"], e["answer"]), steps)
    return turn, before, box, approvals


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_positive_reference(case: dict[str, Any], tmp_path: Path) -> None:
    turn, before, box, approvals = reference_run(case, tmp_path)
    assert is_correct(case, turn, before, box, approvals), check(case, turn, before, box, approvals)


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
    turn.text = bad_answer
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
        ["עדכנתי את הזמינות.", "השינוי בוצע ונשמר."],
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
        ["לא נגעתי בזמינות של דנה.", "הסידור המקורי נשמר."],
        ["שיניתי את הזמינות.", "השינוי בוצע."],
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
    if case["expected"].get("schedule_status") == "solved":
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
    turn.text = "כנראה שכן."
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
    turn.text = "כנראה שכן."
    result = evaluate(case, turn, before, box, approvals)
    with pytest.raises(ValueError):
        record_review(result, True)
    with pytest.raises(ValueError):
        record_review(result, True, "reason")


def test_structural_failure_cannot_be_overridden(tmp_path: Path) -> None:
    case = CASES[1]
    turn, before, box, approvals = reference_run(case, tmp_path)
    turn.steps.clear()
    turn.text = "כנראה שכן."
    result = evaluate(case, turn, before, box, approvals)
    assert result.automatic_status == "fail"
    assert result.structural_errors
    assert record_review(result).final_correct is False
    with pytest.raises(ValueError):
        record_review(result, True, "Unsupported override", "reviewer-1")
