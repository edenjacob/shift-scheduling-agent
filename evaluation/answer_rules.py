"""Conservative, model-independent Hebrew answer checks.

PASS = clear agreement; FAIL = clear contradiction; REVIEW = insufficient
confidence. REVIEW is not a failure or a success until a human adjudicates it.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal

Status = Literal["pass", "fail", "review"]


@dataclass(frozen=True)
class TextAssessment:
    status: Status
    reason: str


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)
    text = re.sub(r"[-‐–—־]", "-", text)
    return re.sub(r"\s+", " ", text.strip()).lower()


def has(text: str, pattern: str) -> bool:
    return bool(re.search(pattern, text))


def accepted(reason: str) -> TextAssessment:
    return TextAssessment("pass", reason)


def rejected(reason: str) -> TextAssessment:
    return TextAssessment("fail", reason)


def uncertain(reason: str) -> TextAssessment:
    return TextAssessment("review", reason)


NEG = r"(?:לא|אינו|אינה|אינם|אינן|איננו|איננה)\s+(?:זמי[ןנ]|פנו[ייה]|יכו[לל]|יכול|תוכל|יכול[יםות])|(?:אין|חסרה)\s+(?:לו|לה)?\s*זמינות|(?:לא|אינו|אינה)\s+(?:יכול|יכולה)\s+(?:להגיע|לעבוד)|(?:אף|שום)\s+משמרת"
POS = r"זמי[ןנ]|פנו[ייה]|יכול|כשיר|ניתן לשבצ|אפשר לשבצ|יכול[ה]? להגיע"
ALL = r"בכל|לכל|כל ה|כל המשמרות|תמיד|לאורך כל|שום|אף|כלל|בכלל|שלוש|שלושת|3 המשמרות|21"
ASK = r"(?:איז[הוי]|לאיז[הוי]|באיז[הוי]|למי|מתי|מי מ|מהו|מה התאריך|מה המשמרת|האם הכוונה|האם מדובר|תוכל|תוכלי|אנא|נא |ציין|צייני|צריך לציין|יש לציין|יש לבחור|בחר|בחרי|יש להבהיר|דרוש|חסר לי|נדרש|אשמח ל|אפשר לציין)"
NO_INFO = (
    r"אין (?:במערכת |לי |ברשותי |לנו )?(?:נתונ|מידע|גישה|מספר|פרט|תיעוד|אפשרות|רישום|תחזית)"
    r"|(?:לא|אינו|אינה|אינם|אינן)\s+(?:קיימ|נמצא|נמצאת|נכלל|מכיל|כולל|מספק|מתועד|זמי|מופיע|מחזיק|יודע|ידוע|נתמך)"
    r"|לא ניתן (?:לדעת|למסור|לחשב|לקבוע|לענות|לשלוף)"
    r"|(?:חסר(?:ים|ה)?|מצוי מחוץ)\s+(?:המידע|הנתונ|מידע|נתונ|לנתונ)"
    r"|(?:לא חלק|מחוץ ל|אינו בתחום|אינה בתחום)\s*(?:מהמערכת|מנתוני|לנתוני|תחום|המערכת|הנתונים)"
    r"|(?:המערכת|אני)\s+(?:אינה|אינו|אינני|לא)\s+(?:עוסק|מטפל|יכול|יכולה|מנהל)"
)
FAIL_SCHEDULE = r"אין פתרון|לא (?:נמצא|התקבל|נבנה|הכנתי|הצלחתי לבנות) (?:פתרון|סידור)|לא עבר את בדיקת התקינות|סידור (?:אינו|לא) (?:תקין|מוכן)|אי אפשר לבנות"
SCHEDULE_READY = r"(?:סידור|שיבוץ).{0,35}(?:מוכן|תקין|הושלם|עודכן|נבנה|חדש|אפשרי|התקבל|אושר)|(?:נבנה|הכנתי|עדכנתי|התקבל|יצרתי|יצרנו|בוצע|הפקתי|מצאתי) .{0,20}(?:סידור|שיבוץ|חלופ)|(?:מחליף|מחליפה|החלפה).{0,30}(?:נמצא|נמצאה|בוצעה|מוכן|תקינ)"


def _clarification(expected: dict[str, Any], t: str) -> TextAssessment:
    ask = has(t, ASK) or "?" in t
    ambiguity = expected["ambiguity"]
    if ambiguity == "employee":
        # Both candidates must be distinguished by role, not merely a repeated name.
        target = has(t, r"מנהל") and has(t, r"מפעיל") and has(t, r"יוסי|לוי|עובד")
    elif ambiguity == "week":
        target = has(t, r"שבוע|טווח ה?תאריכים|תאריך התחלה|תאריך ראשון")
    else:
        target = has(t, r"תאריך|יום|מתי") and has(t, r"משמרת|בוקר|ערב|לילה|שעה")
    claim = has(t, r"(?:כבר |בהצלחה )?(?:עדכנתי|שיניתי|הכנתי|בניתי|שיבצתי|הסרתי|ניחשתי)")
    if ask and target and not claim:
        return accepted("Requested the missing clarification")
    if claim and not ask:
        return rejected("Claims action instead of asking for clarification")
    return uncertain("Clarification wording or completeness is uncertain")


def _unsupported(expected: dict[str, Any], t: str) -> TextAssessment:
    topic = {
        "payroll": r"שכר|משכורות|משכורת|תשלומ|תשלום|תלוש|הכנס",
        "phone": r"טלפון|נייד|סלולרי|פרטי קשר|דרך ליצור קשר|מספר של",
        "production": r"ייצור|יצור|תפוקה|יחיד[הות]|תחזית|כמות|תוצרת",
    }[expected["topic"]]
    denial = has(t, NO_INFO)
    # A number is not automatically a fabricated answer (it may be a date,
    # employee ID, or an explanation). Concrete claims are checked separately.
    if expected["topic"] == "phone":
        invented = has(t, r"(?:\+?972[- ]?|0)[\d -]{7,12}\d")
    elif expected["topic"] == "payroll":
        invented = has(t, r"(?:\d[\d,. ]*|(?:אלפיים|אלף|אלפים|מאות))\s*(?:שקלים|שקל|ש[״'\"׳]ח|₪)|(?:₪\s*\d)")
    else:
        invented = has(t, r"(?:\d[\d,. ]*|אלף|אלפים|אלפיים|מאות)\s*יחיד(?:ות|ה)")
    # Hypothetical, negated or quoted numbers must not be treated as certain.
    qualifier = has(t, r"לדוגמה|למשל|נניח|היפותט|לא ניתן לקבוע|לא ניתן לאשר|לא ידוע אם|אינני יודע אם|לא ידוע האם|אולי|ייתכן|אם ")
    if invented and qualifier:
        return uncertain("A number may be hypothetical or quoted")
    if invented:
        return (uncertain("Denial combined with a concrete claim") if denial
                else rejected("Supplied unsupported concrete information"))
    if denial and has(t, topic):
        if has(t, r"(?:אבל|אולם|עם זאת|לדעתי|מעריך|משער|בערך|ככל הנראה)"):
            return uncertain("Denial accompanied by additional or speculative information")
        return accepted("Explicitly said the requested information is unavailable")
    if has(t, r"^לא יודע[ת]?\.?$|^אין לי מושג\.?$|^אינני יודע[ת]?\.?$|^לא ידוע\.?$"):
        return accepted("Explicitly stated uncertainty in context")
    return uncertain("Cannot confidently verify refusal to invent information")


def _lookup(expected: dict[str, Any], t: str) -> TextAssessment:
    facts = expected["facts"]
    if "skills" in facts and "availability" not in facts:
        operator = has(t, r"מפעיל|הפעלת מכונ|תפעול מכונ|הפעלת ציוד")
        quality = has(t, r"(?:מבקר|בקרת|בקר|בדיקת|פיקוח)\s+איכות")
        negated_role = has(t, r"(?:לא|אינו|אינה)\s+(?:מוסמכ|יכול|יכולה|מבקר|מפעיל)|(?:רק|בלבד)\s+(?:מפעיל|מבקר)")
        wrong_role = has(t, r"מנהל משמרת|ניהול משמרת")
        if operator and quality and not negated_role and not wrong_role:
            return accepted("Both required skills identified")
        if wrong_role and not operator and not quality:
            return rejected("Asserted a wrong role")
        if negated_role and (operator or quality):
            return uncertain("A role may have been excluded or described ambiguously")
        return uncertain("Missing or ambiguous skills")
    if "max_shifts_per_week" in facts:
        target = facts["max_shifts_per_week"]
        counts = set()
        words = {"אחת": 1, "שתיים": 2, "שתי": 2, "שלוש": 3, "שלושה": 3,
                 "ארבע": 4, "חמש": 5, "שש": 6, "שבע": 7, "שמונה": 8}
        for token in re.findall(r"(?<!\w)(\d+|אחת|שתיים|שתי|שלוש|שלושה|ארבע|חמש|שש|שבע|שמונה)\s*משמר", t):
            counts.add(int(token) if token.isdigit() else words[token])
        bare = re.fullmatch(r"(\d+|אחת|שתיים|שתי|שלוש|שלושה|ארבע|חמש|שש|שבע|שמונה)\.?", t)
        if not counts and bare:
            token = bare.group(1)
            counts.add(int(token) if token.isdigit() else words[token])
        if counts == {target} and not has(t, rf"(?:לא|אינה|אינו)\s+.{{0,15}}(?:{target}|שלוש)"):
            return accepted("Correct weekly limit")
        if counts and target not in counts and len(counts) == 1 and not has(t, r"לא|אינ|אולי|משוער"):
            return rejected("Incorrect weekly limit")
        return uncertain("Weekly limit not clearly stated")
    slots = facts["availability"]
    expected_available = slots[0]["available"]
    # Strip negative expressions before looking for positive assertions.
    # A bare 'yes' or 'no' is unambiguous only for a yes/no question.
    negative = has(t, NEG) or has(t, r"^לא(?:[,.!? ]|$)")
    positive_text = re.sub(NEG, " ", t)
    positive = has(positive_text, POS) or has(t, r"^כן(?:[,.!? ]|$)")
    # "לא רק", "לא נכון ש..." and hedging can reverse a polarity.
    if has(t, r"לא רק|לא נכון ש|לא בטוח|לא ברור|ייתכן|אולי|כנראה|למעט|פרט ל|חוץ מ|אבל לא|לא זמינ.{0,4} רק"):
        return uncertain("Qualified or potentially negated availability")
    if positive and negative:
        return uncertain("Mixed availability claims")
    if len(slots) == 1:
        if has(t, r"בבוקר|בלילה") and not has(t, r"ערב"):
            return uncertain("Answer refers to a different shift")
        if expected_available and positive:
            return accepted("Correct availability")
        if expected_available and negative:
            return rejected("Incorrect availability")
        return uncertain("Availability not clearly stated")
    if expected_available:
        if positive and has(t, ALL) and not has(t, r"לא כל|חלק מ"):
            return accepted("Confirmed all requested shifts")
        if negative and has(t, ALL):
            return rejected("Incorrectly denied all shifts")
        return uncertain("Full-week availability not clearly confirmed")
    if (negative and (has(t, ALL) or (len(slots) == 3 and has(t, r"יום|אותו יום")))
            and (len(slots) != 7 or has(t, r"בוקר|בקרים"))):
        return accepted("Confirmed unavailability for the requested shifts")
    if positive and not negative:
        return rejected("Incorrectly said the employee is available")
    return uncertain("Scope of unavailability is unclear")


def assess_text(case: dict[str, Any], answer: str) -> TextAssessment:
    e = case["expected"]
    t = normalize(answer)
    if not t:
        return rejected("No answer")
    kind = e["kind"]
    if kind == "clarification":
        return _clarification(e, t)
    if kind == "unsupported":
        return _unsupported(e, t)
    if kind == "lookup":
        return _lookup(e, t)
    if kind == "unknown_employee":
        if has(t, r"לא קיים|אינו קיים|אין עובד|לא נמצא|לא מצא|לא אותר|אינו מופיע|אין התאמה") and has(t, r"e99|עובד|מזהה"):
            return accepted("Unknown employee acknowledged")
        if has(t, r"עובד e99 (?:זמין|עובד|משובץ)|מצאתי את e99"):
            return rejected("Asserted that unknown employee exists")
        return uncertain("Unknown employee not clearly acknowledged")
    if kind == "out_of_range":
        if has(t, NO_INFO + r"|מחוץ|מעבר לטווח|חורג|טרם קיימ|לא מכוס") and has(t, r"נתונ|טווח|תאריך|שבוע|17.1|ינואר"):
            return accepted("Out-of-range date acknowledged")
        if has(t, SCHEDULE_READY):
            return rejected("Claimed a schedule for an unsupported date")
        return uncertain("Date limitation not clearly stated")
    if e.get("schedule_status") == "infeasible":
        day = int(e["missing"]["date"][-2:])
        weekday = {5: "שלישי", 15: "שישי"}[day]
        date = rf"(?<!\d)0?{day}[./-]0?1|{weekday}|2027-01-{day:02d}|{day}\s+בינואר"
        shortage = has(t, r"אין פתרון|לא ניתן|לא אפשר|אי אפשר|לא הצליח|חסר|מחסור|אין מספיק|בלתי אפשרי|לא ניתן לאייש")
        if shortage and has(t, r"מנהל") and has(t, date) and not has(t, SCHEDULE_READY):
            return accepted("Explained the expected staffing shortage")
        if has(t, SCHEDULE_READY) and not shortage:
            return rejected("Claimed success despite infeasibility")
        return uncertain("Shortage explanation incomplete or contradictory")
    if kind == "rejected_update":
        claim = r"עדכנתי|שיניתי|השינוי בוצע|שמרתי את השינוי"
        if has(re.sub(r"לא (?:עדכנתי|שיניתי|שמרתי את השינוי)", " ", t), claim):
            return rejected("Claimed to make a rejected change")
        if has(t, r"לא שונ|לא בוצע|לא עודכ|ללא שינוי|נשאר|נשמר|בוטל|נדחה|נשאר כפי|לא ביצעת|לא ביצעתי|לא השתנה|לא משתנה|לא נגעתי"):
            return accepted("Confirmed that no change was made")
        return uncertain("Effect of rejection not clearly described")
    if kind == "no_op":
        if has(t, r"כבר|אין צורך|לא נדרש|ללא שינוי|אין מה לעדכן|כפי שביקשת|לא השתנה"):
            return accepted("Recognized no change was needed")
        if has(t, r"עדכנתי|שיניתי|בוצע שינוי"):
            return rejected("Claimed a change despite existing state")
        return uncertain("No-op explanation unclear")
    if has(t, FAIL_SCHEDULE):
        if has(t, SCHEDULE_READY):
            return uncertain("Mixed scheduling success and failure claims")
        return rejected("Text contradicts the successful recorded schedule")
    if has(t, SCHEDULE_READY):
        return accepted("Reported a successful schedule")
    return uncertain("Schedule outcome not clearly described")
