from agent import view
from agent.plant import Assignment, load_plant

WEEK = "2027-01-03"


def test_day_names_match_the_calendar() -> None:
    assert view.day_name("2027-01-03") == "יום ראשון 3.1"
    assert view.day_name("2027-01-15") == "יום שישי 15.1"
    assert view.week_name(WEEK) == "3.1 – 9.1.2027"


def test_changes_of_one_day_become_one_line() -> None:
    change = {"employee": "דנה פרץ (E06)", "date": "2027-01-05", "available": False}
    assert view.change_texts({**change, "shifts": [s]} for s in ("night", "morning")) == [
        "דנה פרץ (E06) · יום שלישי 5.1 · בוקר, לילה · לא זמין/ה"]
    assert "כל היום" in view.change_texts([{**change, "shifts": ["morning", "evening", "night"]}])[0]


def test_table_marks_only_what_changed() -> None:
    kept = Assignment("E06", WEEK, "night", "machine_operator")
    old = Assignment("E07", WEEK, "evening", "machine_operator")
    new = Assignment("E08", WEEK, "evening", "machine_operator")
    html = view.schedule_table(load_plant(), WEEK, [kept, new], [kept, old])
    assert html.count('machine_operator new"') == 1
    assert html.count('class="gone"') == 1
    assert "new" not in view.schedule_table(load_plant(), WEEK, [kept, new])


def test_every_rule_has_a_hebrew_name() -> None:
    violation = {"employee_id": "E06", "date": WEEK, "shift": "night"}
    for rule in view.RULE_NAMES.keys() - {"wrong_staffing"}:
        assert "דנה פרץ" in view.violation_text(load_plant(), {**violation, "rule": rule})
