"""Hebrew words for the values in the data."""

from datetime import date
from typing import Any

DAYS = ("שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון")  # Monday first, as in Python
SHIFT_NAMES = {"morning": "בוקר", "evening": "ערב", "night": "לילה"}
SKILL_NAMES = {"shift_manager": "מנהל משמרת", "machine_operator": "מפעיל מכונות",
               "quality_inspector": "מבקר איכות"}


def day_name(day: str) -> str:
    value = date.fromisoformat(day)
    return f"יום {DAYS[value.weekday()]} {value.day}.{value.month}"


def missing_text(gap: dict[str, Any]) -> str:
    """Describe a requirement that cannot be covered, as the solver returned it."""
    text = (f"{day_name(gap['date'])}, {SHIFT_NAMES[gap['shift']]}: "
            f"חסר {SKILL_NAMES[gap['skill']]} ({gap['people_short']})")
    people = ", ".join(gap["could_be_asked_to_come"])
    return f"{text}. אפשר לבקש להגיע: {people}" if people else text
