"""The Streamlit app: a chat with the agent next to the weekly schedule."""

import logging
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

import streamlit as st
from dotenv import load_dotenv

from agent import view
from agent.config import Config, load_config
from agent.loop import Agent, Turn, make_client
from agent.tools import Toolbox

ROOT = Path(__file__).parent
FIRST_WEEK = "2027-01-03"
EXAMPLES = (
    "דנה לא זמינה ביום שלישי 5.1.2027. עדכן את הסידור",
    "סאמר לא יכול להגיע ביום רביעי 6.1.2027 בבוקר. מצא לו מחליף",
    "מרים יכולה לעבוד רק בבוקר ביום שישי 8.1.2027. תסדר בהתאם",
    "מי לא זמין ביום שישי 15.1.2027, והאם עדיין אפשר לאייש את כל המשמרות באותו שבוע?",
    "מתי יוסי לא יכול לעבוד בשבוע הראשון?",
)
STYLE = """<style>
[data-testid="stMainBlockContainer"], [data-testid="stSidebarContent"],
[data-testid="stSelectboxVirtualDropdown"] { direction: rtl; text-align: right; }
[data-testid="stMainBlockContainer"] { padding: 2rem 2rem 3rem; }
[data-testid="stHeading"] * { text-align: right; }
[data-testid="stChatInput"] textarea { direction: rtl; }
[data-testid="stCode"], [data-testid="stJson"] { direction: ltr; text-align: left; }
.schedule { overflow-x: auto; direction: rtl; }
.schedule table { border-collapse: collapse; font-size: 11.5px; width: 100%; }
.schedule th, .schedule td { border: 1px solid #E3E7F0; padding: 2px 1px; text-align: center;
  height: 27px; min-width: 25px; font-weight: 500; white-space: nowrap; }
.schedule thead th { background: #F3F5FA; }
.schedule .day { border-right: 2px solid #A9B3CC; }
.schedule .name { position: sticky; right: 0; background: #FFFFFF; text-align: right;
  padding: 2px 6px; z-index: 1; }
.schedule thead .name { background: #F3F5FA; }
.schedule small { color: #5B6579; }
.schedule span, .legend span { display: inline-block; border-radius: 4px; padding: 1px 2px;
  font-weight: 600; line-height: 1.5; }
.shift_manager { background: #DDE3F8; color: #2A3F88; }
.machine_operator { background: #D5EEE3; color: #14573F; }
.quality_inspector { background: #FCE5C8; color: #7A4106; }
.new { outline: 2px solid #C22F5B; }
.gone { border: 1px dashed #8A93A6; color: #5B6579; text-decoration: line-through; }
.legend { direction: rtl; font-size: 13px; display: flex; gap: 16px; flex-wrap: wrap; }
.legend span { margin-left: 4px; }
</style>"""
LEGEND = """<div class="legend">
<div><span class="shift_manager">מנ׳</span> מנהל משמרת</div>
<div><span class="machine_operator">מפ׳</span> מפעיל מכונות</div>
<div><span class="quality_inspector">אכ׳</span> מבקר איכות</div>
<div><span class="new">חדש</span> שיבוץ חדש</div>
<div><span class="gone">הוסר</span> שיבוץ שהוסר</div></div>"""

log = logging.getLogger("app")
state = st.session_state


def start_conversation() -> None:
    """Start over with the original data and a ready schedule for the first week."""
    state.folder = TemporaryDirectory(ignore_cleanup_errors=True)  # one copy for each visitor
    state.toolbox = Toolbox(Path(state.folder.name))
    state.toolbox.solve_schedule(FIRST_WEEK)
    state.agent = None
    state.history = []
    state.job = None  # what the agent has to do in this run
    state.missing = {}  # week -> requirements that cannot be covered
    state.approved = set()
    state.week = FIRST_WEEK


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
                     format_func=lambda m: m.split("/")[-1], disabled=busy,
                     help="החלפת מודל מתחילה שיחה חדשה")
        st.button("שיחה חדשה", on_click=start_conversation, disabled=busy, width="stretch")
        st.caption("שיחה חדשה מחזירה גם את הנתונים והסידור למצב ההתחלתי.")
        st.divider()
        st.caption("הנתונים מומצאים ואינם מבוססים על מפעל או על אנשים אמיתיים.")
        st.caption("אחרי זמן בלי שימוש האפליקציה נרדמת, והטעינה הראשונה יכולה לקחת עשרות שניות.")


def show_steps(steps: list) -> None:
    if not steps:
        return
    count = "צעד אחד" if len(steps) == 1 else f"{len(steps)} צעדים"
    with st.expander(f"איך הגעתי לתשובה ({count})"):
        for number, step in enumerate(steps, start=1):
            st.markdown(f"**{number}. {view.TOOL_NAMES.get(step.tool, step.tool)}** · `{step.tool}`")
            st.caption("מה נשלח")
            st.code(step.arguments, language="json", wrap_lines=True)
            st.caption("מה חזר")
            st.json(step.result, expanded=1)


def show_chat(config: Config, busy: bool) -> None:
    waiting = state.agent.waiting if state.agent else []
    with st.container(height=560):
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
    state.toolbox.save_schedule(schedule_id, ROOT / "output")
    state.approved.add(schedule_id)


def show_schedule(busy: bool) -> None:
    box = state.toolbox
    weeks = sorted({day for day, _, _ in box.plant.required})[::7]
    st.segmented_control("שבוע", weeks, key="week", format_func=view.week_name, disabled=busy,
                         required=True)
    if state.week in state.missing:
        st.error("אי אפשר לאייש את כל המשמרות בשבוע הזה:\n" + "".join(
            f"\n- {view.missing_text(gap)}" for gap in state.missing[state.week]))
    schedule_id = box.current.get(state.week)
    if schedule_id is None:
        if state.week not in state.missing:
            st.info("עדיין אין סידור לשבוע הזה. אפשר לבקש ממני לבנות אותו.")
        return

    violations = box.violations(schedule_id)
    if violations:
        st.error("הסידור שמוצג כבר לא תקין:\n" + "".join(
            f"\n- {view.violation_text(box.plant, v)}" for v in violations))
    else:
        st.success("הסידור תקין: אין הפרות.")
    previous = box.previous(schedule_id)
    st.html(LEGEND)
    st.html(view.schedule_table(box.plant, state.week, box.schedules[schedule_id][1],
                                box.schedules[previous][1] if previous else None))
    approve, download = st.columns(2)
    done = schedule_id in state.approved
    approve.button("הסידור אושר ונשמר ✔" if done else "אשר סידור", type="primary",
                   on_click=approve_schedule, args=(schedule_id,), width="stretch",
                   disabled=busy or done or bool(violations))
    download.download_button("הורדה כ-CSV", box.schedule_csv(schedule_id), width="stretch",
                             file_name=f"schedule_{state.week}.csv", mime="text/csv", disabled=busy)


def main() -> None:
    st.set_page_config("עוזר שיבוץ משמרות", page_icon="🗓️", layout="wide")
    st.html(STYLE)
    st.title("עוזר שיבוץ משמרות")
    load_dotenv(ROOT / ".env")
    try:
        config = load_config()
    except ValueError:
        log.exception("Settings are missing")
        st.error("האפליקציה עוד לא מוגדרת: חסרים פרטי החיבור למודל.")
        st.stop()
    if "toolbox" not in state:
        start_conversation()
    if "next_week" in state:
        state.week = state.pop("next_week")
    busy = state.job is not None
    show_sidebar(config, busy)
    chat, schedule = st.columns([1, 2], gap="medium")
    with schedule:
        show_schedule(busy)
    with chat:
        show_chat(config, busy)


main()
