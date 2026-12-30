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


def test_week_table_groups_people_and_marks_a_second_role() -> None:
    schedule = [Assignment("E14", WEEK, "evening", "quality_inspector"),
                Assignment("E06", WEEK, "night", "machine_operator")]
    html = view.week_table(load_plant(), WEEK, schedule)
    assert html.count('class="group"') == 3
    assert html.count('class="name"') == 20
    assert html.count("<small>מבקר איכות</small>") == 1  # only for the employee outside the group
    assert html.count("לילה") == 1


def test_week_table_filters_by_role_and_name() -> None:
    plant = load_plant()
    html = view.week_table(plant, WEEK, [], skill="quality_inspector")
    assert html.count('class="name"') == 7  # five inspectors and two with a second skill
    html = view.week_table(plant, WEEK, [], search=" יוסי ")
    assert html.count('class="name"') == 2
    assert "לא נמצאו" in view.week_table(plant, WEEK, [], search="אין כזה")


def test_changes_pair_who_left_with_who_came() -> None:
    kept = Assignment("E01", WEEK, "night", "shift_manager")
    old = Assignment("E07", WEEK, "evening", "machine_operator")
    new = Assignment("E08", WEEK, "evening", "machine_operator")
    moved = view.changes([kept, new], [kept, old])
    assert moved == [((WEEK, "evening", "machine_operator"), ["E07"], ["E08"])]
    assert view.changes([kept, new], None) == []


def test_day_table_and_coverage_show_missing_people() -> None:
    plant = load_plant()
    team = [Assignment("E01", WEEK, "morning", "shift_manager"),
            Assignment("E06", WEEK, "morning", "machine_operator"),
            Assignment("E07", WEEK, "morning", "machine_operator"),
            Assignment("E16", WEEK, "morning", "quality_inspector")]
    assert view.coverage(plant, WEEK, team) == (1, 21, 4, 84)
    assert view.coverage(plant, WEEK, team[1:]) == (0, 21, 3, 84)
    html = view.day_table(plant, WEEK, team[1:])
    assert "✖ 3/4" in html
    assert html.count("✖ 0/4") == 2


def test_night_gap_ignores_people_who_never_work_nights() -> None:
    plant = load_plant()
    nights = [Assignment("E06", f"2027-01-0{d}", "night", "machine_operator") for d in (3, 4)]
    assert view.night_gap(plant, WEEK, nights) == 2
    assert view.night_gap(plant, WEEK, []) == 0


def test_option_shows_history_and_a_manager_warning() -> None:
    option = {
        "replacements": [{"date": WEEK, "shift": "evening", "instead_of": "דנה פרץ (E06)",
                          "employee": "אבי מזרחי (E01)", "manager_as_operator": True,
                          "swaps_last_12_months": {"requested": 3, "helped_others": 6}}],
        "affected": [{"employee": "אבי מזרחי (E01)", "shifts_before": 4, "shifts_after": 5,
                      "nights_before": 1, "nights_after": 1}],
    }
    html = view.option_html(option)
    assert "מנהל במקום מפעיל" in html
    assert "ביקש/ה החלפה: <b>3</b>" in html and "עזר/ה לאחרים: <b>6</b>" in html
    assert "משמרות 4 ← 5" in html and "לילות" not in html
