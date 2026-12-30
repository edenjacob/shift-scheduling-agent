"""The Streamlit app: a chat with the agent next to the weekly schedule."""

import logging
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import streamlit as st
from dotenv import load_dotenv

from agent import view
from agent.config import Config, load_config
from agent.loop import Agent, Turn, make_client
from agent.plant import Assignment, load_plant
from agent.solver import solve
from agent.tools import Toolbox
from agent.words import missing_text

ROOT = Path(__file__).parent
FIRST_WEEK = "2027-01-03"
EXAMPLES = (
    "דנה לא זמינה ביום שלישי 5.1.2027. עדכן את הסידור",
    "סאמר לא יכול להגיע ביום שני 4.1.2027 בבוקר. מצא לו מחליף",
    "מרים יכולה לעבוד רק בבוקר ביום שישי 8.1.2027. תסדר בהתאם",
    "מי לא זמין ביום שישי 15.1.2027, והאם עדיין אפשר לאייש את כל המשמרות באותו שבוע?",
    "מתי יוסי לא יכול לעבוד בשבוע הראשון?",
)
VIEWS = {"week": "לפי עובדים", "day": "לפי משמרת", "changes": "שינויים", "full": "טבלה מלאה"}
STYLE = """<style>
[data-testid="stMainBlockContainer"], [data-testid="stSidebarContent"],
[data-testid="stSelectboxVirtualDropdown"] { direction: rtl; text-align: right; }
[data-testid="stMainBlockContainer"] { padding: 4.4rem 2rem 2rem; }
[data-testid="stMarkdown"], [data-testid="stCaptionContainer"] { width: 100%;
  text-align: right; }
[data-testid="stCheckbox"] label { direction: ltr; }
[data-testid="stAlertContainer"] { padding: 8px 14px; }
[data-testid="stAlertContainer"] ul { padding: 0 1.3rem 0 0; margin: 0 0 1rem; }
[data-testid="stAlertContainer"] li { margin: 0; }
[data-testid="stHeading"] * { text-align: right; color: #1B2A5C; }
[data-testid="stHeading"] h1 { font-size: 1.75rem; padding: 0; }
[data-testid="stHeading"] h3 { font-size: 1.1rem; padding: 0; }
[data-testid="stChatInput"] textarea { direction: rtl; }
[data-testid="stCode"], [data-testid="stJson"] { direction: ltr; text-align: left; }
[data-testid="stExpandSidebarButton"]::after { content: "הגדרות"; font-size: 14px;
  margin-left: 6px; }
[data-testid="stExpandSidebarButton"] { width: auto; }
.st-key-schedule_card, .st-key-chat_card { background: #FFFFFF; border-color: #E1E6F0; }
.cards { direction: rtl; display: grid; gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); }
.cards div { background: #FFFFFF; border: 1px solid #E1E6F0; border-radius: 8px;
  padding: 10px 16px; color: #55607A; font-size: 13px; }
.cards b { display: block; font-size: 23px; line-height: 1.3; color: #1B2A5C; direction: ltr;
  text-align: right; }
.cards .bad b { color: #B3261E; }
.status { direction: rtl; text-align: left; font-size: 14px; font-weight: 600; }
.status span { border-radius: 6px; padding: 3px 10px; background: #FFF1D6; color: #6B4300; }
.status .done { background: #DDF3E6; color: #14573F; }
.status .broken { background: #FBE3E3; color: #8A1C1C; }
.empty { direction: rtl; padding: 20px; color: #55607A; }
.schedule { overflow-x: auto; direction: rtl; }
.schedule table { border-collapse: collapse; font-size: 13.5px; width: 100%; }
.schedule th, .schedule td { border: 0; border-bottom: 1px solid #EBEEF5; padding: 6px 4px;
  text-align: center; font-weight: 500; white-space: nowrap; }
.schedule thead th { color: #1B2A5C; font-weight: 600; background: #F4F6FA; line-height: 1.35; }
.schedule .name { position: sticky; right: 0; background: #FFFFFF; text-align: right;
  padding: 6px 8px; z-index: 1; }
.schedule thead .name, .schedule .total th { background: #F4F6FA; }
.schedule .total td { background: #F4F6FA; font-weight: 600; }
.schedule small { color: inherit; opacity: 0.8; font-weight: 400; }
.week thead th { width: 11%; }
.week .chip small { display: block; line-height: 1.2; }
.schedule .group th { text-align: right; padding: 12px 8px 5px; color: #1B2A5C;
  font-weight: 700; }
.schedule .group i { display: inline-block; width: 10px; height: 10px; border-radius: 3px;
  margin-left: 7px; border: 1px solid currentColor; }
.schedule .off { color: #A3ACBF; font-weight: 400; }
.full table { font-size: 11.5px; }
.full th, .full td { padding: 2px 1px; height: 27px; min-width: 25px;
  border: 1px solid #E3E7F0; }
.full .day { border-right: 2px solid #A9B3CC; }
.schedule span, .legend span { display: inline-block; border-radius: 4px; padding: 1px 2px;
  font-weight: 600; line-height: 1.5; }
.schedule .chip, .legend .chip { padding: 2px 8px; border-radius: 6px; margin: 1px; }
.shift_manager { background: #E3E8FA; color: #2A3F88; }
.machine_operator { background: #DAF1E6; color: #14573F; }
.quality_inspector { background: #FDEBD3; color: #7A4106; }
.chip.shift_manager.evening { background: #B5C1F0; color: #1D2C66; }
.chip.machine_operator.evening { background: #A3D8C0; color: #0B3B29; }
.chip.quality_inspector.evening { background: #F5C78C; color: #532B02; }
.chip.shift_manager.night { background: #34499A; color: #FFFFFF; }
.chip.machine_operator.night { background: #1B6A4D; color: #FFFFFF; }
.chip.quality_inspector.night { background: #8F4E0B; color: #FFFFFF; }
.new { outline: 2px solid #C22F5B; }
.schedule .gone.gone.gone, .legend .gone { background: #FFFFFF; border: 1px dashed #8A93A6; color: #5B6579;
  text-decoration: line-through; }
.option { direction: rtl; font-size: 14px; }
.option h4 { margin: 0; font-size: 16px; color: #1B2A5C; }
.option p { margin: 0 0 8px; }
.option ul { margin: 0; padding: 0 18px 0 0; font-size: 13px; }
.option .warn { background: #FFF1D6; color: #6B4300; border-radius: 6px; padding: 2px 8px; }
[class*="st-key-option_card"] { background: #F9FAFD; }
.legend { direction: rtl; font-size: 13px; display: flex; gap: 8px 16px; flex-wrap: wrap; }
.legend span { margin-left: 4px; }
</style>"""
LEGEND = """<div class="legend">
<div><span class="shift_manager">מנ׳</span> מנהל משמרת</div>
<div><span class="machine_operator">מפ׳</span> מפעיל מכונות</div>
<div><span class="quality_inspector">אכ׳</span> מבקר איכות</div>
<div><span class="new">חדש</span> שיבוץ חדש</div>
<div><span class="gone">הוסר</span> שיבוץ שהוסר</div></div>"""
MARKS = """<div class="legend">
<div>הצבע מראה את התפקיד, וככל שהמשמרת מאוחרת יותר הגוון כהה יותר</div>
<div><span class="chip new">חדש</span></div><div><span class="chip gone">הוסר</span></div></div>"""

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
    state.missing = {}  # week -> requirements that cannot be covered
    state.week = FIRST_WEEK
    state.view = "week"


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
            state.missing.pop(week, None)
            if any(step.result.get("changes", {}).values()):
                state.next_view = "changes"
        else:
            week = step.result["week_start"]
            state.missing[week] = step.result["missing"]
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
    with st.container(height=470, border=False):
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


def approve_schedule(schedule_id: str) -> None:
    state.toolbox.save_schedule(schedule_id, state.output)
    if state.agent:
        state.agent.note("אישרתי את הסידור שמוצג")


def choose_option(schedule_id: str, number: int) -> None:
    state.toolbox.choose(schedule_id)
    if state.agent:
        state.agent.note(f"בחרתי באפשרות {number}, והיא הסידור שמוצג עכשיו")


def show_options(schedule_id: str, busy: bool) -> None:
    """Let the manager compare the replacements and pick one."""
    box = state.toolbox
    ids = box.options.get(schedule_id, [])
    if len(ids) < 2 or box.approved.get(state.week) in ids:
        return
    st.markdown("**אפשרויות להחלפה.** כולן תקינות, והבחירה שלך:")
    for number, (column, option_id) in enumerate(zip(st.columns(len(ids)), ids, strict=True), 1):
        shown = option_id == schedule_id
        with column, st.container(border=True, key=f"option_card_{number}"):
            st.caption(f"אפשרות {number}")
            st.html(view.option_html(box.option(option_id)))
            st.button("מוצגת עכשיו" if shown else f"בחירה באפשרות {number}",
                      key=f"option_{number}", on_click=choose_option, args=(option_id, number),
                      disabled=busy or shown or bool(box.violations(option_id)), width="stretch")


def show_numbers(week: str) -> None:
    """Show the main numbers of the week, calculated from the schedule on screen."""
    box = state.toolbox
    schedule_id = box.current.get(week)
    if schedule_id:
        shifts, all_shifts, places, all_places = view.coverage(
            box.plant, week, box.schedules[schedule_id][1])
        problems = len(box.violations(schedule_id))
        numbers = [("משמרות מאוישות", f"{shifts}/{all_shifts}", shifts < all_shifts),
                   ("שיבוצים", f"{places}/{all_places}", places < all_places),
                   ("פער לילות בין עובדים", view.night_gap(
                       box.plant, week, box.schedules[schedule_id][1]), False),
                   ("הפרות אילוצים", problems, problems > 0)]
    else:
        gaps = sum(gap["people_short"] for gap in state.missing.get(week, []))
        numbers = [("סידור", "אין", False), ("עובדים חסרים", gaps or "–", gaps > 0)]
    cards = "".join(f'<div class="{"bad" if bad else ""}"><b>{value}</b>{name}</div>'
                    for name, value, bad in [("עובדים", len(box.plant.employees), False), *numbers])
    st.html(f'<div class="cards">{cards}</div>')


def show_view(schedule_id: str, busy: bool) -> None:
    box = state.toolbox
    week, schedule = box.schedules[schedule_id]
    old_id = box.previous(schedule_id)
    previous = box.schedules[old_id][1] if old_id else None
    if state.view == "day":
        day = st.segmented_control("יום", view.week_days(week), key=f"day_{week}", required=True,
                                   default=week, format_func=view.day_name)
        st.html(view.day_table(box.plant, day, schedule, previous))
    elif state.view == "changes":
        show_options(schedule_id, busy)
        moved = view.changes(schedule, previous)
        since = "הסידור שאושר" if old_id in box.approved_before else "הגרסה הקודמת"
        if moved:
            count = "שיבוץ אחד" if len(moved) == 1 else f"{len(moved)} שיבוצים"
            st.markdown(f"**מה השתנה לעומת {since}:** {count}")
            st.html(view.changes_table(box.plant, moved))
        else:
            st.info(f"אין שינויים לעומת {since}.")
    elif state.view == "full":
        st.html(LEGEND)
        st.html(view.schedule_table(box.plant, week, schedule, previous))
    else:
        search, role = st.columns([2, 3], vertical_alignment="bottom")
        text = search.text_input("חיפוש עובד", placeholder="שם או מספר עובד")
        skill = role.pills("תפקיד", list(view.SKILL_GROUPS), format_func=view.SKILL_GROUPS.get)
        st.html(MARKS)
        st.html(view.week_table(box.plant, week, schedule, previous, skill, text))


def show_schedule(busy: bool) -> None:
    box = state.toolbox
    if state.week in state.missing:
        st.error("אי אפשר לאייש את כל המשמרות בשבוע הזה:\n" + "".join(
            f"\n- {missing_text(gap)}" for gap in state.missing[state.week]))
    schedule_id = box.current.get(state.week)
    if schedule_id is None:
        if state.week not in state.missing:
            st.info("עדיין אין סידור לשבוע הזה. אפשר לבקש מהעוזר לבנות אותו.")
        return

    done = box.approved.get(state.week) == schedule_id
    title, status = st.columns([3, 2], vertical_alignment="center")
    title.subheader(f"סידור עבודה {view.week_name(state.week)}", anchor=False)
    violations = box.violations(schedule_id)
    kind, label = (("broken", "✖ סידור לא תקין") if violations else
                   ("done", "✔ סידור מאושר") if done else ("", "סידור מוצע, עוד לא אושר"))
    status.html(f'<div class="status"><span class="{kind}">{label}</span></div>')
    if violations:
        st.error("הסידור שמוצג כבר לא תקין:\n" + "".join(
            f"\n- {view.violation_text(box.plant, v)}" for v in violations))
    else:
        st.success("הסידור תקין: אין הפרות.", icon=":material/check_circle:")
    st.segmented_control("תצוגה", list(VIEWS), key="view", format_func=VIEWS.get, required=True,
                         label_visibility="collapsed")
    show_view(schedule_id, busy)
    approve, download = st.columns(2)
    approve.button("הסידור אושר ונשמר ✔" if done else "אשר סידור", type="primary",
                   on_click=approve_schedule, args=(schedule_id,), width="stretch",
                   disabled=busy or done or bool(violations))
    download.download_button("הורדה לאקסל (CSV)", box.schedule_csv(schedule_id), width="stretch",
                             file_name=f"schedule_{state.week}.csv", mime="text/csv", disabled=busy)


def main() -> None:
    st.set_page_config("עוזר שיבוץ משמרות", page_icon="🗓️", layout="wide",
                       initial_sidebar_state="collapsed")
    st.html(STYLE)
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
        state[name] = state.pop(f"next_{name}", state.get(name) or "week")
    busy = state.job is not None
    waiting = bool(state.agent and state.agent.waiting)
    show_sidebar(config, busy)

    title, week, assistant = st.columns([4, 4, 2], vertical_alignment="center")
    title.title("עוזר שיבוץ משמרות", anchor=False)
    weeks = sorted({day for day, _, _ in state.toolbox.plant.required})[::7]
    week.segmented_control("שבוע", weeks, key="week", format_func=view.week_name, disabled=busy,
                           required=True, label_visibility="collapsed")
    chat_open = assistant.toggle("הצגת העוזר", value=True, key="chat_open",
                                 disabled=busy or waiting)
    show_numbers(state.week)
    if chat_open:
        chat, schedule = st.columns([3, 7], gap="small")
    else:
        chat, schedule = None, st.container()
    with schedule, st.container(border=True, key="schedule_card"):
        show_schedule(busy)
    if chat:
        with chat, st.container(border=True, key="chat_card"):
            show_chat(config, busy)
    st.caption("הנתונים מומצאים ואינם מבוססים על מפעל או על אנשים אמיתיים. אחרי זמן בלי שימוש "
               "האפליקציה נרדמת, והטעינה הראשונה יכולה לקחת עשרות שניות.")


main()
