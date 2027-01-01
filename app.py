"""The Streamlit app: a chat with the agent next to the weekly schedule."""

import logging
from collections.abc import Callable
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import streamlit as st
from dotenv import load_dotenv

from agent import shortage, view
from agent.config import Config, load_config
from agent.excel import schedule_xlsx
from agent.loop import Agent, Turn, make_client
from agent.plant import Assignment, load_plant
from agent.solver import solve
from agent.tools import Toolbox
from agent.words import SHIFT_NAMES, day_name

ROOT = Path(__file__).parent
FIRST_WEEK = "2027-01-03"
EXAMPLES = (
    "דנה לא זמינה ביום שלישי 5.1.2027. עדכן את הסידור",
    "סאמר לא יכול להגיע ביום שני 4.1.2027 בבוקר. מצא לו מחליף",
    "מרים יכולה לעבוד רק בבוקר ביום שישי 8.1.2027. תסדר בהתאם",
    "מי לא זמין ביום שישי 15.1.2027, והאם עדיין אפשר לאייש את כל המשמרות באותו שבוע?",
    "מתי יוסי לא יכול לעבוד בשבוע הראשון?",
)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
VIEWS = {"shift": "לפי משמרות", "people": "לפי עובדים", "role": "לפי תפקיד"}
LEGEND = """<div class="legend"><span>תפקיד:</span>
<span><i class="shift_manager"></i>מנהל משמרת</span>
<span><i class="machine_operator"></i>מפעיל מכונות</span>
<span><i class="quality_inspector"></i>מבקר איכות</span></div>"""

log = logging.getLogger("app")
state = st.session_state


@st.cache_data(show_spinner="בונה את הסידור הראשון…")
def first_schedule() -> list[Assignment]:
    """Build the opening schedule once for all visitors. It is always the same."""
    return solve(load_plant(), FIRST_WEEK).schedule


def start_conversation() -> None:
    """Start over with the original data and a ready schedule for the first week."""
    state.folder = TemporaryDirectory(ignore_cleanup_errors=True)  # one copy for each visitor
    state.output = ROOT / "output" / uuid4().hex  # never shared, so nobody's file is replaced
    state.toolbox = Toolbox(Path(state.folder.name))
    try:
        state.toolbox.open_with(FIRST_WEEK, first_schedule())
    except RuntimeError:  # too slow right now: open without a schedule
        log.exception("The first schedule was not built")
    state.agent = None
    state.history = []
    state.job = None  # what the agent has to do in this run
    state.missing = set()  # weeks that cannot be covered
    state.places = {}  # week -> where the shortage can be handled
    state.checked = {}  # week -> the data its last check was based on
    state.solvers = {}  # place -> who can solve the shortage there, checked when it is chosen
    state.place = None  # the place the manager chose to handle
    state.asked = None  # the employee who agreed to come
    state.agreed = set()  # (employee, date, shift) that were added this way
    state.added = None  # what was just approved, until a schedule is built
    state.chosen = None  # the replacement option the manager picked
    state.week = FIRST_WEEK
    state.view = "shift"


def ask(text: str | None = None) -> None:
    question = (text or state.question or "").strip()
    if question:
        state.history.append({"role": "user", "text": question})
        state.job = ("ask", question)


def decide(approved: bool) -> None:
    state.history.append({"role": "user", "text": "✔ אישרתי" if approved else "✖ דחיתי"})
    state.job = ("decide", approved)


def run_job(config: Config, on_tool: Callable[[str], None]) -> None:
    kind, value = state.job
    state.job = None
    if state.agent is None:
        state.agent = Agent(make_client(config), state.model, state.toolbox)
    state.agent.on_tool = on_tool
    try:
        if kind == "ask":
            turn = state.agent.send(value)
        else:
            turn = state.agent.decide(dict.fromkeys(state.agent.waiting, value))
    except Exception:  # the user must never see a traceback
        log.exception("The agent failed")
        state.agent = None
        state.toolbox.pending.clear()
        turn = Turn("error", "משהו השתבש. אפשר לנסות לשאול שוב.")
    for step in turn.steps:
        if step.tool != "solve_schedule" or "status" not in step.result:
            continue
        if step.result["status"] == "solved":
            week = state.toolbox.schedules[step.result["schedule_id"]][0]
            state.missing.discard(week)
        else:
            week = step.result["week_start"]
            state.missing.add(week)
        state.next_week = week  # shown on the next run, a drawn widget cannot be changed
    if turn.status != "approval":
        state.history.append({"role": "assistant", "text": turn.text, "steps": turn.steps,
                              "error": turn.status == "error"})


def show_sidebar(config: Config, busy: bool) -> None:
    with st.sidebar:
        st.header("הגדרות")
        st.selectbox("מודל", config.models, key="model", on_change=start_conversation,
                     format_func=lambda m: m.split("/")[-1], disabled=busy)
        st.caption("החלפת מודל מתחילה שיחה חדשה.")


def is_proposal(steps: list) -> bool:
    """Tell if this answer built a current schedule that is not approved yet."""
    box = state.toolbox
    built = {s.result["schedule_id"] for s in steps
             if s.tool == "solve_schedule" and s.result.get("status") == "solved"}
    return any(i in built and box.approved.get(week) != i and not box.violations(i)
               for week, i in box.current.items())


def show_steps(steps: list) -> None:
    if not steps:
        return
    count = "צעד אחד" if len(steps) == 1 else f"{len(steps)} צעדים"
    with st.expander(f"איך הגעתי לתשובה ({count})"):
        for number, step in enumerate(steps, start=1):
            name = view.TOOL_NAMES.get(step.tool, step.tool)
            if step.automatic:
                name = "אימות אוטומטי של המערכת"
            st.markdown(f"**{number}. {name}** · `{step.tool}`")
            st.caption("מה נשלח")
            st.code(step.arguments, language="json", wrap_lines=True)
            st.caption("מה חזר")
            st.json(step.result, expanded=1)


def show_chat(config: Config, busy: bool) -> None:
    waiting = state.agent.waiting if state.agent else []
    title, new = st.columns([3, 2], vertical_alignment="center")
    title.subheader("עוזר AI", anchor=False)
    new.button("שיחה חדשה", on_click=start_conversation, disabled=busy, width="stretch",
               help="מחזירה גם את הנתונים והסידור למצב ההתחלתי")
    with st.container(height=560, border=False):
        welcome = st.empty()  # emptied at once when the conversation starts
        if not state.history:
            with welcome.container():
                st.markdown("שלום! ספרו לי מה השתנה, ואעדכן את הסידור. אפשר להתחיל מאחת הדוגמאות:")
                for example in EXAMPLES:
                    st.button(example, on_click=ask, args=(example,), width="stretch")
        for message in state.history:
            with st.chat_message(message["role"]):
                if message.get("error"):
                    st.warning(message["text"])
                else:
                    st.markdown(message["text"])
                if is_proposal(message.get("steps", [])):
                    st.info("הסידור הזה הוא הצעה. הוא יאושר רק אחרי לחיצה על **אשר סידור**.")
                show_steps(message.get("steps", []))
        if busy:
            with st.chat_message("assistant"), st.status("העוזר חושב. זה יכול לקחת עד דקה…") as box:
                run_job(config, lambda name: box.update(label=f"{view.TOOL_NAMES.get(name, name)}…"))
            st.rerun()
        if waiting:
            with st.chat_message("assistant"):
                st.markdown("**לאשר את השינוי?** שום דבר עוד לא השתנה.")
                for line in view.change_texts(state.toolbox.describe(i) for i in waiting):
                    st.markdown(f"- {line}")
                yes, no = st.columns(2)
                yes.button("אשר", type="primary", on_click=decide, args=(True,), width="stretch")
                no.button("דחה", on_click=decide, args=(False,), width="stretch")
    st.chat_input("כתבו לי מה השתנה…" if not waiting else "קודם צריך לאשר או לדחות את השינוי",
                  key="question", on_submit=ask, max_chars=500, disabled=busy or bool(waiting))


def check_week(week: str) -> None:
    """Build the week if it has no schedule yet. If that is impossible, find where to handle it."""
    box = state.toolbox
    if week in box.current and week not in state.missing and not state.added:
        return
    data = (box.plant, [i for w, i in box.current.items() if w != week])
    if state.checked.get(week) == data:
        return
    state.checked[week] = data
    state.solvers.clear()
    added, state.added = state.added, None
    try:
        with st.spinner("בודק את השבוע…"):
            if week not in box.current or added:
                solved = box.solve_schedule(week)["status"] == "solved"
                (state.missing.discard if solved else state.missing.add)(week)
                if solved and state.agent:
                    state.agent.note(f"המערכת בנתה סידור לשבוע {view.week_name(week)}")
            state.places[week] = [] if week not in state.missing else shortage.find_places(
                box.plant, week, [a for i in data[1] for a in box.schedules[i][1]])
            if not state.places[week]:
                state.missing.discard(week)
    except RuntimeError:
        log.exception("The week was not checked")
    if added:
        result = ("עדיין אין סידור מלא לשבוע הזה." if week in state.missing or week not in box.current
                  else "הסידור מוכן ותקין, ומחכה לאישור שלך.")
        state.history.append({"role": "assistant", "text": f"{added} {result}"})


def choose_place(place: shortage.Place) -> None:
    state.place, state.asked = place, None


def find_solvers(place: shortage.Place) -> set[str] | None:
    """Return the employees who can solve the shortage alone, or None if the check failed."""
    if place not in state.solvers:
        box = state.toolbox
        existing = [a for w, i in box.current.items() if w != state.week
                    for a in box.schedules[i][1]]
        try:
            with st.spinner("בודק מי יכול לפתור את החוסר…"):
                state.solvers[place] = {i for i in place.could_come if shortage.can_solve(
                    box.plant, state.week, existing, place, i)}
        except RuntimeError:
            log.exception("The candidates were not checked")
            state.solvers[place] = None
    return state.solvers[place]


def choose_person(employee_id: str | None) -> None:
    state.asked = employee_id


def add_availability() -> None:
    """The manager approved: this employee can come. The week is built on the next run."""
    box, place, employee_id = state.toolbox, state.place, state.asked
    result = box.update_availability(employee_id, place.date, place.shift, True)
    if "request_id" in result:
        box.approve(result["request_id"])
    state.agreed.add((employee_id, place.date, place.shift))
    state.place = state.asked = None
    state.added = (f"הזמינות עודכנה: {view.short_name(box.plant, employee_id)}, "
                   f"{day_name(place.date)}, משמרת {SHIFT_NAMES[place.shift]}.")
    if state.agent:
        state.agent.note(f"אישרתי במסך: {state.added}")


def show_shortage(locked: bool) -> None:
    """Show what is missing, and let the manager say who agreed to come."""
    plant, places = state.toolbox.plant, state.places.get(state.week, [])
    with st.container(key="bar_bad"):
        st.html('<div class="bar"><b>✖ אין סידור מלא לשבוע הזה</b></div>')
    if not places:
        st.info("הבדיקה לא הסתיימה. אפשר לבקש מהעוזר לבנות את הסידור.")
        return
    st.error("דרישה שלא מכוסה:\n" + "".join(f"\n- {x}" for x in view.shortage_texts(places)))
    st.subheader("איפה עדיף לך לטפל בחוסר?", anchor=False)
    st.caption("בכל אחת מהאפשרויות שאר הדרישות מכוסות.")
    for start in range(0, len(places), 3):
        for number, (column, place) in enumerate(
                zip(st.columns(3), places[start:start + 3], strict=False), start + 1):
            chosen = state.place == place
            key = f"place_card_{number}{'_chosen' if chosen else ''}"
            with column, st.container(border=True, key=key):
                st.html(view.place_html(plant, place))
                st.button("נבחרה" if chosen else f"טיפול במשמרת {SHIFT_NAMES[place.shift]}",
                          key=f"place_{number}", on_click=choose_place, args=(place,),
                          disabled=locked or chosen or not place.could_come, width="stretch")
    if state.place not in places:
        return
    place, when = state.place, f"{day_name(state.place.date)}, משמרת {SHIFT_NAMES[state.place.shift]}"
    with st.container(border=True, key="pick"):
        if state.asked:
            st.markdown(f"**לאשר את השינוי?** {view.short_name(plant, state.asked)} זמין/ה ב{when}")
            yes, no = st.columns(2)
            yes.button("אישור ובניית סידור", type="primary", on_click=add_availability,
                       disabled=locked, width="stretch")
            no.button("ביטול", on_click=choose_person, args=(None,), width="stretch")
        else:
            solvers = find_solvers(place)
            st.markdown(f"**מי הסכים או הסכימה לעבוד ב{when}?**")
            if solvers is None:
                st.info("לא הצלחתי לבדוק מי פותר את החוסר. אחרי אישור הסידור ייבדק מחדש.")
            elif not solvers:
                st.warning("אף אחד מהעובדים האלה לא פותר את החוסר לבדו. "
                           "ייתכן שצריך יותר מעובד אחד, או שינוי נוסף.")
            for start in range(0, len(place.could_come), 3):
                for column, employee_id in zip(st.columns(3), place.could_come[start:start + 3],
                                               strict=False):
                    column.button(view.short_name(plant, employee_id), key=f"ask_{employee_id}",
                                  on_click=choose_person, args=(employee_id,), disabled=locked,
                                  width="stretch")
                    if solvers is not None:
                        column.caption("✔ פותר את החוסר" if employee_id in solvers
                                       else "✖ לא מספיק לבד")


def approve_schedule(schedule_id: str) -> None:
    state.toolbox.save_schedule(schedule_id, state.output)
    if state.history:  # an empty chat keeps its examples
        state.history.append({"role": "assistant", "text": "✔ הסידור אושר ונשמר."})
    if state.agent:
        state.agent.note("אישרתי את הסידור שמוצג")


def choose_option(schedule_id: str, number: int) -> None:
    box = state.toolbox
    box.choose(schedule_id)
    state.chosen = schedule_id
    state.history.append({"role": "assistant", "text": (
        f"בחרת באפשרות {number}{view.choice_text(box.plant, box.option(schedule_id))}. "
        "הטבלה עודכנה. כדי לסיים, צריך ללחוץ על **אשר סידור**.")})
    if state.agent:
        state.agent.note(f"בחרתי באפשרות {number}, והיא הסידור שמוצג עכשיו")


def show_options(schedule_id: str, busy: bool) -> None:
    """Let the manager compare the replacements and pick one."""
    box = state.toolbox
    ids = box.options.get(schedule_id, [])
    if len(ids) < 2 or box.approved.get(state.week) in ids:
        return
    options = [box.option(i) for i in ids]
    st.subheader(view.options_title(box.plant, options), anchor=False)
    for number, (column, option_id) in enumerate(zip(st.columns(len(ids)), ids, strict=True), 1):
        shown = option_id == schedule_id
        with column, st.container(border=True,
                                  key=f"option_card_{number}{'_chosen' if shown else ''}"):
            option, schedule = options[number - 1], box.schedules[option_id][1]
            before = box.schedules[box.previous(option_id)][1]
            more = view.more_changes(box.plant, option, schedule, before)
            st.html(view.option_html(box.plant, option, more))
            label = "✔ נבחרה" if state.chosen == option_id else "מוצגת עכשיו"
            st.button(label if shown else f"בחירה באפשרות {number}",
                      key=f"option_{number}", on_click=choose_option, args=(option_id, number),
                      disabled=busy or shown or bool(box.violations(option_id)), width="stretch")


def show_bar(schedule_id: str, busy: bool) -> None:
    """Show the state of the schedule, with the buttons to download and approve it."""
    box = state.toolbox
    week, schedule = box.schedules[schedule_id]
    done = box.approved.get(week) == schedule_id
    broken = bool(box.violations(schedule_id))
    shifts, all_shifts, *_ = view.coverage(box.plant, week, schedule)
    parts = [] if broken else [f"{shifts}/{all_shifts} משמרות מאוישות"]
    old_id = box.previous(schedule_id)
    moved = sum(len(new) for _, _, new in view.changes(
        schedule, box.schedules[old_id][1] if old_id else None))
    if moved and not broken:
        since = "הסידור שאושר" if old_id in box.approved_before else "הגרסה הקודמת"
        parts.append(f"{'שיבוץ אחד השתנה' if moved == 1 else f'{moved} שיבוצים השתנו'} לעומת {since}")
    kind, label = (("bad", "✖ סידור לא תקין") if broken else
                   ("ok", "✔ סידור מאושר") if done else ("wait", "✔ סידור תקין"))
    if kind == "wait":
        parts.append("ממתין לאישור")
    with st.container(key=f"bar_{kind}", horizontal=True, vertical_alignment="center"):
        detail = f" · {' · '.join(parts)}" if parts else ""
        st.html(f'<div class="bar"><b>{label}</b>{detail}</div>')
        if not broken:
            # The file is written only when the button is pressed
            file = partial(schedule_xlsx, box.plant, week, schedule,
                           box.schedules[old_id][1] if old_id else None, set(state.agreed), done)
            st.download_button("הורדה לאקסל", file, disabled=busy, file_name=f"schedule_{week}.xlsx",
                               mime=XLSX)
        st.button("הסידור אושר ונשמר ✔" if done and not broken else "אשר סידור", type="primary",
                  on_click=approve_schedule, args=(schedule_id,),
                  disabled=busy or done or broken)


def show_schedule(busy: bool, waiting: bool) -> None:
    box = state.toolbox
    schedule_id = box.current.get(state.week)
    violations = box.violations(schedule_id) if schedule_id else []
    if state.week in state.missing and (violations or not schedule_id):
        show_shortage(busy or waiting)
        return
    if schedule_id is None:
        st.info("עדיין אין סידור לשבוע הזה. אפשר לבקש מהעוזר לבנות אותו.")
        return

    if violations:
        show_bar(schedule_id, busy)
        st.error("הסידור הנוכחי כבר לא תקין:\n" + "".join(
            f"\n- {view.violation_text(box.plant, v)}" for v in violations))
        st.info("הסידור מוסתר ולא ניתן להוריד אותו עד לבנייה ואימות של סידור תקין. "
                "אפשר לבקש מהעוזר לבנות סידור מעודכן.")
        return
    show_options(schedule_id, busy)
    show_bar(schedule_id, busy)  # under the options: first choose, then approve
    tabs, legend = st.columns([1, 1], vertical_alignment="center")
    tabs.segmented_control("תצוגה", list(VIEWS), key="view", format_func=VIEWS.get, required=True,
                           label_visibility="collapsed")
    legend.html(LEGEND)
    days = view.week_days(state.week)
    with st.container(key="days"):  # on a phone the table shows one day
        day = st.segmented_control("יום", days, key=f"day_{state.week}", default=days[0],
                                   required=True, format_func=view.short_day,
                                   label_visibility="collapsed")
    old_id = box.previous(schedule_id)
    table = view.shift_table if state.view == "shift" else partial(
        view.people_table, by_role=state.view == "role")
    st.html(table(box.plant, state.week, box.schedules[schedule_id][1],
                  box.schedules[old_id][1] if old_id else None, state.agreed, days.index(day)))
    st.caption("לחיצה על שם פותחת כרטיס עובד ומסמנת את המשמרות שלו.")


def main() -> None:
    st.set_page_config("עוזר שיבוץ משמרות", page_icon="🗓️", layout="wide",
                       initial_sidebar_state="collapsed")
    st.html(ROOT / "style.css")
    load_dotenv(ROOT / ".env")
    try:
        config = load_config()
    except ValueError:
        log.exception("Settings are missing")
        st.error("האפליקציה עוד לא מוגדרת: חסרים פרטי החיבור למודל.")
        st.stop()
    if "toolbox" not in state:
        start_conversation()
    for name in ("week", "view"):
        # Setting the value again keeps it when the control was not on the screen
        state[name] = state.pop(f"next_{name}", state.get(name) or "shift")
    busy = state.job is not None
    waiting = bool(state.agent and state.agent.waiting)
    show_sidebar(config, busy)

    with st.container(key="header"):
        title, week, assistant = st.columns([4, 4, 2], vertical_alignment="center")
    title.title("עוזר שיבוץ משמרות", anchor=False)
    weeks = sorted({day for day, _, _ in state.toolbox.plant.required})[::7]
    week.segmented_control("שבוע", weeks, key="week", format_func=view.week_name, disabled=busy,
                           required=True, label_visibility="collapsed")
    chat_open = assistant.toggle("הצגת העוזר", value=True, key="chat_open",
                                 disabled=busy or waiting)
    check_week(state.week)
    with st.container(key="body"):
        schedule, chat = st.columns([7, 3], gap="small") if chat_open else (st.container(), None)
    with schedule:
        show_schedule(busy, waiting)
    if chat:
        with chat, st.container(border=True, key="chat_card"):
            show_chat(config, busy)
    st.caption("אחרי זמן בלי שימוש האפליקציה נרדמת, והטעינה הראשונה יכולה לקחת עשרות שניות.")


main()
