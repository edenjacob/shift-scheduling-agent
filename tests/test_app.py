from pathlib import Path
from typing import Any

import pytest
import streamlit as st
from conftest import FakeModel, say, use
from streamlit.testing.v1 import AppTest

import agent.loop
import agent.shortage
import agent.solver
import agent.tools
from agent.tools import Toolbox

APP = Path(__file__).parent.parent / "app.py"
WEEK = "2027-01-03"
DANA_OFF = ("update_availability", {"employee": "E06", "date": "2027-01-05", "shift": "all",
                                    "available": False})
SAVE = Toolbox.save_schedule  # the real one, before the tests replace it


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setenv("LLM_BASE_URL", "https://example.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODELS", "maker/big,maker/small")
    ids: list[str] = []
    monkeypatch.setattr(Toolbox, "save_schedule", lambda self, i, folder: ids.append(i))
    return ids


def open_app(monkeypatch: pytest.MonkeyPatch, *replies: Any) -> AppTest:
    model = FakeModel(*replies)
    monkeypatch.setattr(agent.loop, "make_client", lambda config: model)
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not app.exception
    return app


def press(app: AppTest, label: str) -> AppTest:
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception
    return app


def proposals(app: AppTest) -> int:
    return sum("הסידור הזה הוא הצעה" in i.value for i in app.info)


def labels(app: AppTest) -> list[str]:
    return [b.label for b in app.button]


def html(app: AppTest) -> str:
    return "".join(h.value for h in app.get("html"))


def test_opens_with_a_valid_schedule_and_examples(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, say("שלום"))
    assert "סידור תקין" in html(app)
    assert "21/21" in html(app)
    assert 3 <= sum("2027" in label or "יוסי" in label for label in labels(app)) <= 5
    assert app.selectbox[0].options == ["big", "small"]


def test_change_waits_for_approval_then_updates_the_schedule(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, use(DANA_OFF), use(("solve_schedule", {"week_start": WEEK})),
                   use(("validate_schedule", {"schedule_id": "S2"})), say("שירה מחליפה את דנה"))
    app.chat_input[0].set_value("דנה לא זמינה").run()
    assert {"אשר", "דחה"} <= set(labels(app))
    assert app.chat_input[0].disabled
    assert app.session_state["toolbox"].current[WEEK] == "S1"

    press(app, "אשר")
    assert app.session_state["toolbox"].current[WEEK] == "S2"
    assert "שירה מחליפה את דנה" in [m.value for m in app.markdown]
    assert "3 צעדים" in app.expander[0].label
    assert "מי יחליף את דנה פרץ ביום שלישי 5.1, משמרת ערב?" in [h.value for h in app.subheader]
    assert "לעומת הגרסה הקודמת" in html(app) and "במקום דנה פרץ" in html(app)
    assert saved == []
    assert "שינויים נוספים בסידור" in html(app)
    assert proposals(app) == 1  # also when the model says that the schedule was approved
    assert "מוצגת עכשיו" in labels(app)  # shown first, but nobody chose it
    press(app, "בחירה באפשרות 2")
    assert "✔ נבחרה" in labels(app) and "מוצגת עכשיו" not in labels(app)
    assert "במקום דנה פרץ. הטבלה עודכנה" in app.session_state["history"][-1]["text"]
    assert app.session_state["toolbox"].current[WEEK] == "S3"
    assert saved == []  # choosing is not approving
    order = labels(app)
    assert order.index("אשר סידור") > order.index("✔ נבחרה")  # approve under the options
    press(app, "אשר סידור")
    assert saved == ["S3"]
    assert app.session_state["history"][-1]["text"] == "✔ הסידור אושר ונשמר."


def test_only_an_unapproved_new_schedule_is_called_a_proposal(
    monkeypatch: pytest.MonkeyPatch, saved: list[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(Toolbox, "save_schedule", lambda self, i, folder: SAVE(self, i, tmp_path))
    app = open_app(monkeypatch, say("שלום"), use(DANA_OFF),
                   use(("solve_schedule", {"week_start": WEEK})), say("הסידור עודכן ואושר"))
    app.chat_input[0].set_value("מה המצב?").run()
    assert proposals(app) == 0  # no schedule was built
    app.chat_input[0].set_value("דנה לא זמינה").run()
    assert proposals(app) == 0  # the change itself still waits
    press(app, "אשר")
    assert proposals(app) == 1
    press(app, "אשר סידור")
    assert proposals(app) == 0


def test_approving_before_any_question_keeps_the_examples(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch)
    examples = [label for label in labels(app) if "2027" in label]
    press(app, "אשר סידור")
    assert saved == ["S1"]
    assert examples and set(examples) <= set(labels(app))


def test_two_users_do_not_overwrite_each_others_approved_schedule(
    monkeypatch: pytest.MonkeyPatch, saved: list[str], tmp_path: Path
) -> None:
    paths: list[Path] = []

    def save(self: Toolbox, schedule_id: str, folder: Path) -> None:
        folder = tmp_path / folder.relative_to(APP.parent)  # not the real output folder
        paths.append(SAVE(self, schedule_id, folder))

    monkeypatch.setattr(Toolbox, "save_schedule", save)
    first = open_app(monkeypatch)
    second = open_app(monkeypatch, use(DANA_OFF), use(("solve_schedule", {"week_start": WEEK})),
                      use(("validate_schedule", {"schedule_id": "S2"})), say("מוכן"))
    second.chat_input[0].set_value("דנה לא זמינה").run()
    press(second, "אשר")
    press(second, "אשר סידור")
    press(first, "אשר סידור")

    assert len(set(paths)) == 2
    assert paths[0].name == paths[1].name  # the same week
    changed, original = (path.read_bytes() for path in paths)
    assert changed == second.session_state["toolbox"].schedule_csv("S2")
    assert original == first.session_state["toolbox"].schedule_csv("S1")
    assert changed != original
    for app in (first, second):
        assert app.get("download_button")


def test_rejection_keeps_the_schedule(monkeypatch: pytest.MonkeyPatch, saved: list[str]) -> None:
    app = open_app(monkeypatch, use(DANA_OFF), say("לא שיניתי כלום"))
    app.chat_input[0].set_value("דנה לא זמינה").run()
    press(app, "דחה")
    assert app.session_state["toolbox"].current[WEEK] == "S1"
    assert ("E06", "2027-01-05", "evening") in app.session_state["toolbox"].plant.available


def test_impossible_week_is_shown_with_the_gap(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, use(("solve_schedule", {"week_start": "2027-01-10"})), say("אין"))
    app.chat_input[0].set_value("בנה את השבוע השני").run()
    assert app.session_state["week"] == "2027-01-10"
    assert "חסר מנהל משמרת (1)" in app.error[0].value
    assert "אשר סידור" not in labels(app)


def test_failure_shows_a_message_and_not_a_traceback(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, RuntimeError("secret detail"))
    app.chat_input[0].set_value("שלום").run()
    assert not app.exception
    assert "משהו השתבש" in app.warning[0].value
    assert "secret detail" not in str(app.main)


def test_new_conversation_and_model_change_start_over(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, say("תשובה"))
    app.chat_input[0].set_value("שאלה").run()
    assert len(app.session_state["history"]) == 2
    press(app, "שיחה חדשה")
    assert app.session_state["history"] == []
    app.chat_input[0].set_value("שאלה").run()
    app.selectbox[0].select("maker/small").run()
    assert app.session_state["history"] == []
    assert app.session_state["model"] == "maker/small"


def test_missing_settings_are_explained(monkeypatch: pytest.MonkeyPatch, saved: list[str]) -> None:
    monkeypatch.setenv("LLM_MODELS", " ")
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not app.exception
    assert "לא מוגדרת" in app.error[0].value


def test_every_view_opens_and_survives_a_closed_chat(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, say("שלום"))
    for name in ("people", "role", "shift"):
        app.session_state["view"] = name
        app.run()
        assert not app.exception
        assert app.session_state["view"] == name
        table = next(h.value for h in app.get("html") if 'class="schedule' in h.value)
        assert table.count('class="person ') + table.count('class="work ') == 84
    app.toggle(key="chat_open").set_value(False).run()
    assert not app.exception
    assert len(app.chat_input) == 0
    assert "אשר סידור" in labels(app)


def test_opens_even_when_the_solver_is_too_slow(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    def too_slow(*_: Any) -> None:
        raise RuntimeError("TimeLimit")

    st.cache_data.clear()
    monkeypatch.setattr(agent.solver, "solve", too_slow)
    monkeypatch.setattr(agent.tools, "solve", too_slow)
    app = open_app(monkeypatch, say("שלום"))
    assert "עדיין אין סידור" in app.info[0].value
    st.cache_data.clear()


def test_automatic_validation_is_marked_in_the_steps(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, use(("solve_schedule", {"week_start": WEEK})), say("הסידור מוכן"))
    app.chat_input[0].set_value("בנה סידור").run()
    assert not app.exception
    assert any("אימות אוטומטי של המערכת" in m.value for m in app.expander[0].markdown)


@pytest.mark.parametrize("approved", [True, False])
def test_outdated_schedule_is_hidden_and_cannot_be_downloaded_or_approved(
    monkeypatch: pytest.MonkeyPatch, saved: list[str], approved: bool
) -> None:
    app = open_app(monkeypatch, use(DANA_OFF), say("הסידור מוכן"),
                   use(("solve_schedule", {"week_start": WEEK})),
                   use(("validate_schedule", {"schedule_id": "S2"})), say("הסידור המעודכן תקין"))
    if approved:
        app.session_state["toolbox"].approved[WEEK] = "S1"
    app.chat_input[0].set_value("דנה לא זמינה").run()
    press(app, "אשר")
    assert any("לבנות סידור מעודכן?" in m.value for m in app.markdown)
    assert any("כבר לא תקין" in e.value for e in app.error)
    assert any("סידור לא תקין" in h.value for h in app.get("html"))
    assert not any("סידור מאושר" in h.value for h in app.get("html"))
    approve = next(b for b in app.button if b.label.startswith(("אשר סידור", "הסידור אושר")))
    assert approve.disabled
    assert not app.get("download_button")
    assert 'class="schedule' not in html(app)
    assert any("הסידור מוסתר" in info.value for info in app.info)
    assert any("דנה פרץ" in error.value for error in app.error)
    assert saved == []
    assert app.session_state["toolbox"].violations("S1")

    app.chat_input[0].set_value("בנה סידור מעודכן").run()
    assert not app.exception
    assert app.session_state["toolbox"].violations(
        app.session_state["toolbox"].current[WEEK]) == []
    assert 'class="schedule' in html(app)
    assert app.get("download_button")
    assert not app.error
    assert saved == []


def test_second_week_is_checked_at_once_and_the_shortage_can_be_solved(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, say("שלום"))
    app.session_state["week"] = "2027-01-10"
    app.run()
    assert "חסר מנהל משמרת (1)" in app.error[0].value
    assert "98.8%" in html(app)
    assert "אשר סידור" not in labels(app)

    press(app, "טיפול במשמרת ערב")
    assert [c.value for c in app.caption].count("✔ פותר את החוסר") == 3
    app.button(key="ask_E01").click().run()
    box = app.session_state["toolbox"]
    assert ("E01", "2027-01-15", "evening") not in box.plant.available
    press(app, "ביטול")
    assert ("E01", "2027-01-15", "evening") not in box.plant.available

    app.button(key="ask_E01").click().run()
    press(app, "אישור ובניית סידור")
    box = app.session_state["toolbox"]
    assert ("E01", "2027-01-15", "evening") in box.plant.available
    assert box.violations(box.current["2027-01-10"]) == []
    assert "הסכמה להגיע" in html(app) and not app.error
    assert "מחכה לאישור" in app.session_state["history"][-1]["text"]
    assert saved == []  # the schedule itself still waits for approval


def test_a_candidate_who_does_not_solve_the_shortage_is_marked_and_not_hidden(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, say("שלום"))
    for solvers, warned in ({"E02"}, False), (set(), True):
        monkeypatch.setattr(agent.shortage, "can_solve",
                            lambda plant, week, existing, place, i, ok=solvers: i in ok)
        press(app, "שיחה חדשה")
        app.session_state["week"] = "2027-01-10"
        app.run()
        press(app, "טיפול במשמרת ערב")
        marks = [c.value for c in app.caption if c.value[0] in "✔✖"]
        assert len(marks) == 3 and marks.count("✔ פותר את החוסר") == len(solvers)
        assert app.button(key="ask_E01") and bool(app.warning) == warned


def test_shortage_cannot_be_changed_while_the_agent_waits(
    monkeypatch: pytest.MonkeyPatch, saved: list[str]
) -> None:
    app = open_app(monkeypatch, use(DANA_OFF), say("בסדר"))
    app.chat_input[0].set_value("דנה לא זמינה").run()
    app.session_state["week"] = "2027-01-10"
    app.run()
    assert all(b.disabled for b in app.button if b.label.startswith("טיפול במשמרת"))
