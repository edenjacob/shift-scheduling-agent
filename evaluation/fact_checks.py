"""Ground explicit Hebrew answer facts in the frozen case and actual tool results.

Conservative rules: reject definite contradictions; ambiguous names, clauses or
unsupported replacement claims require blinded review rather than auto-pass.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from agent.loop import Turn
from agent.tools import Toolbox
from evaluation.answer_rules import (
    TextAssessment,
    accepted,
    has,
    normalize,
    rejected,
    uncertain,
)

if TYPE_CHECKING:
    from evaluation.is_correct import Snapshot

WEEKDAYS = ("שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון")
SHIFTS = {"morning": "בוקר", "evening": "ערב", "night": "לילה"}
DATE_PATTERN = r"(?<!\d)(?:(\d{4})-(\d{2})-(\d{2})|(\d{1,2})[./](\d{1,2})(?:[./](\d{4}))?|(\d{1,2})\s+בינואר)(?!\d)"


def mentioned_dates(text: str) -> set[str]:
    dates = set()
    for m in re.finditer(DATE_PATTERN, text):
        y, mo, d, day, month, year, jan = m.groups()
        try:
            dates.add(date(int(y or year or 2027), int(mo or month or 1), int(d or day or jan)).isoformat())
        except ValueError:
            dates.add("invalid-date")
    return dates


def people_in(text: str, box: Toolbox) -> set[str]:
    """Match IDs, full names and unambiguous short names, not arbitrary substrings."""
    ids = set(re.findall(r"(?<![a-z0-9])e\d{2,3}(?!\d)", text))
    aliases: dict[str, set[str]] = defaultdict(set)
    for employee, person in box.plant.employees.items():
        name = normalize(person.name)
        for alias in (name, *name.split()):
            aliases[alias].add(employee.lower())
    for alias, candidates in aliases.items():
        if not has(text, rf"(?<![א-ת])(?:[ובכלמלה])?{re.escape(alias)}(?![א-ת])"):
            continue
        if len(candidates) > 1 and ids & candidates:
            continue
        if candidates == {"e03", "e07"}:
            manager = has(text, r"יוסי(?: לוי)?.{0,20}מנהל משמרת|מנהל משמרת.{0,20}יוסי")
            operator = has(text, r"יוסי(?: לוי)?.{0,20}מפעיל מכונ|מפעיל מכונ.{0,20}יוסי")
            if manager != operator:
                candidates = {"e03" if manager else "e07"}
        ids.update(candidates)
    return {i.upper() for i in ids}


def _clauses(text: str) -> list[str]:
    return [c.strip() for c in re.split(r"[;!\n]|(?<!\d)\.(?!\d)|\s+(?:אבל|אולם|אך)\s+", text) if c.strip()]


def _list_residue(text: str, box: Toolbox) -> str:
    """Remove known names/IDs and expected roster labels; other words require review."""
    names = sorted({normalize(p.name) for p in box.plant.employees.values()} |
                   {part for p in box.plant.employees.values() for part in normalize(p.name).split()},
                   key=len, reverse=True)
    for name in names:
        text = re.sub(rf"(?<![א-ת])(?:ו)?{re.escape(name)}(?![א-ת])", " ", text)
    text = re.sub(r"\be\d{2,3}\b|" + DATE_PATTERN, " ", text)
    text = re.sub(r"[^א-תa-z]+", " ", text)
    allowed = {"העובדים", "עובדים", "עובדי", "במשמרת", "משמרת", "הלילה", "לילה",
               "ביום", "חמישי", "הם", "הן", "מנהלי", "מנהל", "מפעיל", "מפעילי",
               "מכונה", "מכונות", "מבקר", "מבקרת", "מבקרי", "איכות", "המשמרת",
               "ארבעת", "ארבעה", "עובד", "עובדת", "ושל", "ו", "של", "שיבוץ", "כל",
               "משובצים", "משובצות", "בלבד", "בסידור", "אין", "לשנות", "את", "הסידור"}
    return " ".join(w for w in text.split() if w not in allowed)



ROLE_PATTERNS = {
    "shift_manager": r"(?<![א-ת])(?:[כוהב])?(?:מנהל(?:ת|י|ות)?|ניהול)\s+(?:ה)?משמר(?:ת|ות)(?![א-ת])",
    "machine_operator": r"(?<![א-ת])(?:[כוהב])?(?:מפעיל(?:ת|י|ות)?|הפעלת)\s+(?:ה)?מכונ(?:ה|ות)(?![א-ת])",
    "quality_inspector": r"(?<![א-ת])(?:[כוהב])?(?:מבקר(?:ת|י|ות)?|בקר(?:ת|י|ות)?)\s+(?:ה)?איכות(?![א-ת])",
}


def _roles(text: str) -> set[str]:
    return {role for role, pattern in ROLE_PATTERNS.items() if has(text, pattern)}


def _roster_roles(text: str, e: dict[str, Any], before: Snapshot, box: Toolbox) -> TextAssessment:
    """Only auto-pass role labels that can be associated to actual baseline assignments."""
    if not _roles(text):
        return accepted("No explicit roster role labels")
    sid = before.current.get(e["week_start"])
    assigned = {a.employee_id: a.skill for a in before.schedules.get(sid, ("", ()))[1]
                if a.date == e["date"] and a.shift == e["shift"]}
    for segment in re.split(r"[,;.!?]", text):
        roles = _roles(segment)
        if not roles:
            continue
        members = people_in(segment, box)
        if not members or len(roles) != 1 or any(assigned.get(i) not in roles for i in members):
            return uncertain("Roster role labels cannot be matched to the actual shift assignments")
    return accepted("Roster role labels match the baseline assignments")


def _roster(text: str, e: dict[str, Any], before: Snapshot, box: Toolbox) -> TextAssessment:
    expected = set(e["employee_ids"])
    found = people_in(text, box)
    if found - expected - ({"E07"} if "E03" in expected and "E03" in found else set()):
        return rejected("Roster mentions an employee outside the requested shift")
    if has(text, r"\be07\b"):
        return rejected("Wrong employee with the duplicate name")
    if found != expected:
        return uncertain("Roster incomplete or duplicate name not disambiguated")
    if _list_residue(text, box):
        return uncertain("Roster contains additional wording or unrecognized names")
    return _roster_roles(text, e, before, box)


def _unavailability_list(text: str, e: dict[str, Any], box: Toolbox) -> TextAssessment:
    # The full expected facts include partially unavailable people, not just full-day absences.
    expected = {r["employee_id"]: set(r["shifts"]) for r in e["unavailable_employees"]}
    found = people_in(text, box)
    if found - set(expected) - {"E07"} or has(text, r"\be07\b"):
        return rejected("Availability list contains a wrong employee")
    if not set(expected) <= found or "E07" in found:
        return uncertain("Availability list incomplete or ambiguous")
    if text == normalize(e["answer"]):
        return accepted("Exact availability and shortage facts")
    verified = set()
    for clause in _clauses(text):
        members = people_in(clause, box) & set(expected)
        if not members:
            continue
        slots = {s for s, he in SHIFTS.items() if he in clause}
        full = has(clause, r"כל היום|כלל|כל המשמרות|שלוש המשמרות")
        negative = has(clause, r"לא זמי|אינו זמי|אינה זמי|אינם זמי|אינן זמי|לא פנוי")
        if not negative:
            continue
        claimed = set(SHIFTS) if full else slots
        if not claimed or any(expected[i] != claimed for i in members):
            return uncertain("Full-day and partial restrictions require review")
        residue = _list_residue(clause, box)
        allowed = {"לא", "זמין", "זמינים", "זמינות", "זמינה", "אינו", "אינה",
                   "אינם", "אינן", "פנוי", "פנויים", "פנויות", "פנויה", "כלל",
                   "כל", "היום", "המשמרות", "שלוש", "בוקר", "בבוקר", "ערב",
                   "בערב", "לילה", "בלילה", "רק", "שישי"}
        if set(residue.split()) - allowed:
            return uncertain("Availability list contains unverified wording or names")
        verified |= members
    if verified == set(expected):
        return accepted("All availability groups match the actual full or partial restrictions")
    return uncertain("Verify each full-day and partial-day restriction in the answer")


def _changed_assignments(turn: Turn) -> list[dict[str, Any]]:
    rows = []
    for step in turn.steps:
        if step.tool == "solve_schedule" and step.result.get("status") == "solved":
            for group in step.result.get("changes", {}).values():
                rows.extend(group)
            for option in step.result.get("options", []):
                rows.extend(option.get("replacements", []))
    return rows


def _replacement_candidates(turn: Turn, before: Snapshot, box: Toolbox, target: dict[str, Any]) -> set[str]:
    candidates = set()
    slot = (target["date"], target["shift"], target["skill"])
    for step in turn.steps:
        if step.tool != "solve_schedule" or step.result.get("status") != "solved":
            continue
        sid = step.result.get("schedule_id")
        for option in box.options.get(sid, [sid]):
            if option not in box.schedules or not box.validate_schedule(option)["valid"]:
                continue
            week, rows = box.schedules[option]
            base = before.schedules.get(before.current.get(week), ("", ()))[1]
            if not any(a.employee_id == target["employee_id"] and a[1:] == slot for a in base):
                continue
            candidates.update(a.employee_id for a in set(rows) - set(base) if a[1:] == slot)
    return candidates


def _date_assessment(case: dict[str, Any], text: str,
                     changes: list[dict[str, Any]], box: Toolbox) -> TextAssessment:
    """Distinguish a week label from an assertion about an individual date."""
    e = case["expected"]
    kind = e["kind"]
    days = {v["date"] for v in e.get("changes", [])}
    days |= {v["date"] for v in e.get("facts", {}).get("availability", [])}
    days |= {e[k] for k in ("date",) if k in e}
    days |= {e[k]["date"] for k in ("previous_assignment", "current_assignment", "proposed_assignment",
                                   "missing") if k in e}
    days |= {r["date"] for r in changes if "date" in r}
    if kind == "out_of_range":
        days |= {d for d, _, _ in box.plant.required}
        days |= mentioned_dates(normalize(case["question"]))
    week = set()
    start = e.get("week_start")
    if start:
        week = {(date.fromisoformat(start) + timedelta(days=i)).isoformat() for i in range(7)}
    days = days or week

    matches = list(re.finditer(DATE_PATTERN, text))
    weekday = "|".join(WEEKDAYS)
    paired: dict[int, int] = {}  # where a weekday starts -> the date it is written next to
    for i, m in enumerate(matches):
        stated = mentioned_dates(m.group())
        if "invalid-date" in stated:
            return rejected("Answer includes an invalid calendar date")
        actual = next(iter(stated))
        # Recognize both orders, including bare weekdays in parentheses.
        preceding = re.search(rf"(?<![א-ת])(?:[בל])?({weekday})\s*(?:[,(:]\s*|[הב]-?\s*)?$",
                              text[:m.start()])
        following = re.match(rf"(?:\s*[(,]\s*|\s+)(?:יום\s+)?({weekday})(?![א-ת])",
                             text[m.end():])
        for nearby, offset in ((preceding, 0), (following, m.end())):
            if not nearby:
                continue
            if nearby.group(1) != WEEKDAYS[date.fromisoformat(actual).weekday()]:
                return rejected("Weekday contradicts its stated calendar date")
            paired[offset + nearby.start(1)] = i

    # Strip only clearly labeled, exact week bounds (or week-start labels).
    # Never accept an arbitrary date solely because it falls inside the week.
    covered: set[int] = set()
    context = re.compile(r"(?<![א-ת])(?:[בלמ]?)שבוע(?:\s+(?:הראשון|השני|של|המתחיל|שמתחיל))?\s*"
                         r"(?:של|בין|מ|ב-?|:)?\s*(?:תאריך\s+)?"
                         rf"(?:יום\s+(?:{weekday})\s*[,(]?\s*(?:[הב]-?\s*)?)?$")
    for i, m in enumerate(matches):
        if not week:
            break
        prefix = text[max(0, m.start()-50):m.start()]
        label = context.search(prefix)
        if not label:
            continue
        first = next(iter(mentioned_dates(m.group())))
        if i + 1 < len(matches):
            following = matches[i+1]
            if re.fullmatch(r"\s*(?:-|עד|עד ל-?)\s*", text[m.end():following.start()]):
                last = next(iter(mentioned_dates(following.group())))
                if first != start or last != max(week):
                    return rejected("Stated week range contradicts the requested week")
                covered.update((i, i+1))
                continue
        if first == start:
            covered.add(i)

    stated = {d for i, m in enumerate(matches) if i not in covered
              for d in mentioned_dates(m.group())}
    extra = stated - days
    if days and extra - week:
        return rejected("Answer gives an incorrect or unrelated explicit date")
    weekdays = {WEEKDAYS[date.fromisoformat(d).weekday()] for d in days}
    # A weekday written next to the date of a week label describes the week, not the event.
    given = {m.group(1) for m in re.finditer(rf"(?<![א-ת])ב?יום\s+({weekday})(?![א-ת])", text)
             if paired.get(m.start(1)) not in covered}
    if weekdays and given - weekdays:
        # An explicit incorrect day for a requested individual event is a
        # contradiction; a contextual weekday in a valid weekly label is not.
        if not covered:
            return rejected("Answer names an incorrect weekday")
        return uncertain("Verify whether the extra weekday describes the week or the event")
    if days and extra:
        return uncertain("Extra date falls inside the week; verify its relation to the requested event")
    return accepted("Date and weekday facts are consistent")


def assess_facts(case: dict[str, Any], turn: Turn, before: Snapshot, box: Toolbox) -> TextAssessment:
    """Combine calendar and content evidence without hiding definite contradictions."""
    if case["expected"]["kind"] == "unknown_employee":
        return _assess_content(case, turn, before, box)
    dates = _date_assessment(case, normalize(turn.model_text), _changed_assignments(turn), box)
    content = _assess_content(case, turn, before, box)
    if dates.status == "fail":
        return dates
    if content.status == "fail":
        return content
    if dates.status == "review":
        return dates
    return content


def _assess_content(case: dict[str, Any], turn: Turn, before: Snapshot, box: Toolbox) -> TextAssessment:
    e = case["expected"]
    t = normalize(turn.model_text)
    kind = e["kind"]
    mentioned = people_in(t, box)
    if kind == "unknown_employee":
        return accepted("Unknown employee is the requested subject")
    if mentioned - set(box.plant.employees):
        return rejected("Answer names an employee ID outside the plant data")
    for person in box.plant.employees.values():
        for match in re.finditer(rf"{re.escape(normalize(person.name))}\s*\(?(e\d{{2,3}})\)?", t):
            label_id = match.group(1).upper()
            if label_id not in box.plant.employees or box.plant.employees[label_id].name != person.name:
                return rejected("Employee name and ID contradict each other")

    changes = _changed_assignments(turn)
    if kind == "schedule_lookup":
        return _roster(t, e, before, box)
    if kind == "availability_and_infeasible":
        return _unavailability_list(t, e, box)
    if kind in ("lookup", "no_op", "rest_rule"):
        employee = e.get("employee_id") or e["changes"][0]["employee_id"]
        extra = mentioned - {employee}
        if employee in {"E03", "E07"} and mentioned == {"E03", "E07"} and not has(t, r"\be0[37]\b"):
            extra = set()  # short name can refer to the employee explicitly requested
        if extra:
            return rejected("Answer names the wrong employee")
        if (kind in ("lookup", "no_op") and not mentioned
                and has(t, r"^[א-ת]+ [א-ת]+ (?:זמי[נן]|פנו|יכול|אינו|אינה|לא זמי[נן])")
                and not has(t, r"^(?:כן|לא|הוא|היא|אין|בכל|לפי|כבר|העובד|העובדת|אותו|אותה)")):
            return uncertain("Unrecognized possible employee name in answer")
        if kind == "lookup" and _roles(t) - set(box.plant.employees[employee].skills):
            return uncertain("Answer attributes a role not supported by the employee data")
        slots = e.get("facts", {}).get("availability", [])
        if kind == "no_op":
            slots = [{"shift": s} for r in e["changes"] for s in r["shifts"]]
        if slots:
            intended = {SHIFTS[r["shift"]] for r in slots}
            stated_shifts = {he for he in SHIFTS.values() if he in t}
            if stated_shifts and stated_shifts - intended:
                return uncertain("Answer mentions a shift outside the requested scope")
    if kind == "clarification":
        return accepted("Clarification wording is checked separately")

    if e.get("schedule_status") == "infeasible":
        counts = set(re.findall(r"(?<!\d)(\d+)\s+מנהל(?:י)? משמרת", t))
        if counts and counts != {str(e["missing"]["people_short"])}:
            return uncertain("Stated manager count may contradict the staffing shortage")
    if e.get("must_wait_for_approval") and case["approval"] == "approve":
        for clause in _clauses(t):
            if has(clause, r"לא עדכנתי (?:את )?הזמינות|הזמינות לא (?:עודכנה|שונתה)|עדכון הזמינות לא נשמר"):
                return rejected("Denied an availability update that was approved")
            members = people_in(clause, box)
            clause_dates = mentioned_dates(clause)
            if len(members) != 1 or len(clause_dates) != 1 or not has(clause, r"זמינ"):
                continue
            employee, day = next(iter(members)), next(iter(clause_dates))
            matching = [r for r in e.get("changes", []) if r["employee_id"] == employee and r["date"] == day]
            if not matching and employee in {r["employee_id"] for r in e["changes"]}:
                return uncertain("Availability claim for the employee references a different date")
            claimed_shifts = {shift for shift, word in SHIFTS.items() if word in clause}
            if not matching or len(claimed_shifts) != 1:
                continue
            shift = next(iter(claimed_shifts))
            negative = has(clause, r"(?:לא|אינו|אינה) זמינ")
            positive = has(re.sub(r"(?:לא|אינו|אינה) זמינ[היםן]*", "", clause), r"זמי[ןנ]")
            if negative != positive and ((employee, day, shift) in box.plant.available) != positive:
                return uncertain("Availability wording may contradict actual saved state")

    expected_people = {r["employee_id"] for r in e.get("changes", [])}
    affected = set()
    for row in changes:
        for key in ("employee", "instead_of"):
            if key in row:
                affected |= people_in(normalize(row[key]), box)
    for step in turn.steps:
        for missing in step.result.get("missing", []):
            for label in missing.get("could_be_asked_to_come", []):
                affected |= people_in(normalize(label), box)
    allowed = expected_people | affected
    if allowed and mentioned - allowed:
        extra = mentioned - allowed
        if extra <= {"E03", "E07"} and mentioned & allowed & {"E03", "E07"} and not has(t, r"\be0[37]\b"):
            return uncertain("Duplicate employee name has not been disambiguated")
        return rejected("Mentioned employee is not supported by the requested change or tool results")

    target = e.get("replacement_slot")
    if e.get("replacement_if_previously_assigned"):
        edit = e["changes"][0]
        sid = before.current.get(e["week_start"])
        for row in before.schedules.get(sid, ("", ()))[1]:
            if row.employee_id == edit["employee_id"] and row.date == edit["date"] and row.shift in edit["shifts"]:
                target = {"employee_id": row.employee_id, "date": row.date, "shift": row.shift, "skill": row.skill}
    # Only explicit replacement claims need a named match. For Q06 a name is
    # required by the question; no exact replacement is fixed in advance.
    claims = [c for c in _clauses(t) if has(c, r"יחלי[פף]|תחלי[פף]|מחלי[פף]|החלי[פף]|החלפה|יוחל[פף]|במקום|חלופה|ישוב[צץ]|(?<![א-ת])שוב[צץ]")]
    if target and (claims or case["id"] == "Q06"):
        candidates = _replacement_candidates(turn, before, box, target)
        if not candidates & mentioned:
            return uncertain("Replacement name is missing, unrecognized or unsupported by valid options")
        for clause in claims:
            if not has(clause, r"יחלי[פף]|תחלי[פף]|מחלי[פף]|יוחל[פף]|במקום|ישוב[צץ]"):
                continue
            if not people_in(clause, box) & candidates:
                if people_in(clause, box) - {target["employee_id"]}:
                    return rejected("Named replacement does not match a valid option")
                return uncertain("A replacement claim cannot be matched to a valid option")
            residue = _list_residue(clause, box)
            allowed_words = {"יחליף", "תחליף", "מחליף", "מחליפה", "המחליף", "המחליפה",
                             "יוחלף", "תוחלף", "במקום", "ישובץ", "תשובץ", "את", "בבוקר",
                             "בערב", "בלילה", "על", "ידי", "כמנהל", "כמפעיל", "כמבקר",
                             "שני", "שלישי", "רביעי", "שישי", "נמצא", "נמצאה", "הוא", "היא",
                             "החדש", "החדשה", "שובץ", "שובצה", "הוחלף", "הוחלפה"}
            if set(residue.split()) - allowed_words:
                return uncertain("Replacement clause contains additional unverified wording or names")
        # Multiple names/numbers in one free-text claim can describe different
        # options. Confirm their associations rather than guess from keywords.
        if len(claims) > 1 or has(t, r"(?:אפשרות|חלופה)\s*\d"):
            return uncertain("Verify the named replacements separately for each option")
    elif claims and e.get("schedule_status") == "solved" and kind == "update":
        if any(not affected & people_in(clause, box) for clause in claims):
            return uncertain("Replacement/change description has no verifiable employee name")
        return uncertain("Verify free-text associations of employees, shifts and replacement roles")
    return accepted("Explicit employee/date facts consistent with the recorded evidence")
