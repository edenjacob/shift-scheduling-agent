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


def test_tables_mark_only_what_changed() -> None:
    kept = Assignment("E06", WEEK, "night", "machine_operator")
    old = Assignment("E07", WEEK, "evening", "machine_operator")
    new = Assignment("E08", WEEK, "evening", "machine_operator")
    plant = load_plant()
    html = view.shift_table(plant, WEEK, [kept, new], [kept, old])
    assert html.count('p-E08 new"') == 1 and html.count(' new"') == 1
    assert "במקום יוסי לוי E07" in html
    for by_role in (False, True):
        html = view.people_table(plant, WEEK, [kept, new], [kept, old], by_role=by_role)
        assert html.count('evening new"') == 1 and html.count(' new"') == 1
        assert ' new"' not in view.people_table(plant, WEEK, [kept, new], by_role=by_role)


def test_who_agreed_to_come_is_marked() -> None:
    came = Assignment("E01", WEEK, "night", "shift_manager")
    html = view.shift_table(load_plant(), WEEK, [came], agreed={came[:3]})
    assert "הסכמה להגיע" in html


def test_every_rule_has_a_hebrew_name() -> None:
    violation = {"employee_id": "E06", "date": WEEK, "shift": "night"}
    for rule in view.RULE_NAMES.keys() - {"wrong_staffing"}:
        assert "דנה פרץ" in view.violation_text(load_plant(), {**violation, "rule": rule})


def test_people_table_shows_the_role_of_each_shift() -> None:
    schedule = [Assignment("E14", WEEK, "evening", "quality_inspector"),
                Assignment("E14", "2027-01-04", "night", "machine_operator")]
    for by_role in (False, True):
        html = view.people_table(load_plant(), WEEK, schedule, by_role=by_role)
        assert html.count('class="group"') == 3
        assert html.count('<tr class="p-') == 20
        assert 'class="work quality_inspector evening"' in html
        assert 'class="work machine_operator night"' in html
        assert ">ערב</span>" in html or not by_role  # the whole word, not one letter
        assert html.count(">לילה</th>") == (7 if by_role else 0)
        assert "2 מתוך" in html and '<td class="hours">16</td>' in html


def test_employee_card_sums_up_the_week() -> None:
    schedule = [Assignment("E01", WEEK, "night", "shift_manager")]
    card = view.employee_card(load_plant(), "E01", schedule)
    assert "<b>1 מתוך 5</b>" in card and "ראשון לילה" in card
    assert "רק כשאין ברירה: מפעיל מכונות" in card
    assert "אין משמרות" in view.employee_card(load_plant(), "E02", schedule)


def test_changes_pair_who_left_with_who_came() -> None:
    kept = Assignment("E01", WEEK, "night", "shift_manager")
    old = Assignment("E07", WEEK, "evening", "machine_operator")
    new = Assignment("E08", WEEK, "evening", "machine_operator")
    moved = view.changes([kept, new], [kept, old])
    assert moved == [((WEEK, "evening", "machine_operator"), ["E07"], ["E08"])]
    assert view.changes([kept, new], None) == []


def test_coverage_counts_missing_people() -> None:
    plant = load_plant()
    team = [Assignment("E01", WEEK, "morning", "shift_manager"),
            Assignment("E06", WEEK, "morning", "machine_operator"),
            Assignment("E07", WEEK, "morning", "machine_operator"),
            Assignment("E16", WEEK, "morning", "quality_inspector")]
    assert view.coverage(plant, WEEK, team) == (1, 21, 4, 84)
    assert view.coverage(plant, WEEK, team[1:]) == (0, 21, 3, 84)


def test_option_shows_history_and_a_manager_warning() -> None:
    option = {
        "replacements": [{"date": WEEK, "shift": "evening", "instead_of": "דנה פרץ (E06)",
                          "employee": "אבי מזרחי (E01)", "manager_as_operator": True,
                          "swaps_last_12_months": {"requested": 3, "helped_others": 6}}],
        "affected": [{"employee": "אבי מזרחי (E01)", "shifts_before": 4, "shifts_after": 5,
                      "nights_before": 1, "nights_after": 1}],
    }
    html = view.option_html(load_plant(), option)
    assert "מנהל במקום מפעיל" in html
    assert "<dt>בקשות להחלפה</dt><dd>3</dd>" in html
    assert "<dt>החלפות לטובת אחרים</dt><dd>6</dd>" in html
    assert "<dt>עובדים שהסידור שלהם משתנה</dt><dd>1</dd>" in html
    assert "מי יחליף את דנה פרץ ביום ראשון 3.1, משמרת ערב?" == view.options_title(load_plant(), [option])


def test_option_says_who_else_moves() -> None:
    plant = load_plant()
    friday = "2027-01-08"
    option = {"replacements": [{"date": "2027-01-05", "shift": "evening",
                                "instead_of": "דנה פרץ (E06)", "employee": "שירה גבאי (E13)",
                                "manager_as_operator": False,
                                "swaps_last_12_months": {"requested": 0, "helped_others": 0}}],
              "affected": []}
    before = [Assignment("E06", "2027-01-05", "evening", "machine_operator"),
              Assignment("E13", friday, "morning", "machine_operator")]
    direct = Assignment("E13", "2027-01-05", "evening", "machine_operator")
    assert view.more_changes(plant, option, [direct, before[1]], before) == []
    assert "שינויים נוספים" not in view.option_html(plant, option)

    # Two employees are named יוסי לוי, so the line has to say which one
    after = [direct, Assignment("E07", friday, "morning", "machine_operator")]
    more = view.more_changes(plant, option, after, before)
    assert more == ["יוסי לוי E07 במקום שירה גבאי, יום שישי 8.1, בוקר"]
    assert f"<p>{more[0]}</p>" in view.option_html(plant, option, more)

    # Dana and Shira trade shifts
    after = [direct, Assignment("E06", friday, "morning", "machine_operator")]
    assert view.more_changes(plant, option, after, before) == [
        "דנה פרץ במקום שירה גבאי, יום שישי 8.1, בוקר"]


def test_employees_with_the_same_name_are_told_apart() -> None:
    plant = load_plant()
    replacement = {"employee": "יוסי לוי (E07)", "instead_of": "יוסי לוי (E03)", "date": WEEK,
                   "shift": "morning", "manager_as_operator": False,
                   "swaps_last_12_months": {"requested": 0, "helped_others": 0}}
    option = {"replacements": [replacement], "affected": []}
    assert "<h4>יוסי לוי E07</h4>" in view.option_html(plant, option)
    assert "יוסי לוי E03" in view.options_title(plant, [option])
    violation = {"rule": "not_available", "employee_id": "E07", "date": WEEK, "shift": "morning"}
    assert "יוסי לוי E07" in view.violation_text(plant, violation)
