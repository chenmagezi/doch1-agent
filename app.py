"""
המסך של סוכן דוח 1 (CLAUDE.md 10). הרצה:  streamlit run app.py

כאן רק תצוגה. ההחלטות (איזה דוח להציג, המרה של הטבלה לשמירה, CSV) נמצאות ב-app_logic.py ונבדקות בטסטים.
השמירה מתבצעת רק מכאן, אחרי לחיצה על "אשר ושמור". הלולאה של הסוכן לא שומרת אף פעם.
"""

from __future__ import annotations

import importlib.util
import os

import pandas as pd
import streamlit as st

import app_logic as al
from agent import llm, loop, settings
from tools import db_tools

st.set_page_config(page_title="סוכן דוח 1", page_icon="🪂", layout="wide")
st.markdown("""
<style>
  .stApp, .stMarkdown, .stTextInput, .stTextArea, .stSelectbox, [data-testid="stSidebar"] {
    direction: rtl; text-align: right;
  }
  [data-testid="stChatMessage"] {direction: rtl;}
  /* רשימות: Streamlit מיישר אותן לשמאל, ובעברית הטקסט נדחק לקצה השני של השורה */
  [data-testid="stMarkdownContainer"] ul, [data-testid="stMarkdownContainer"] ol,
  [data-testid="stMarkdownContainer"] li {text-align: right;}
  /* סרגל הצד מצומצם: ב-RTL הוא נמצא מימין, אבל Streamlit מזיז אותו שמאלה, לתוך התוכן. מסתירים אותו במקום */
  [data-testid="stSidebar"][data-collapsed="true"] {
    transform: none !important; width: 0 !important; min-width: 0 !important;
    overflow: hidden; border-left: none;
  }
  code, pre, [data-testid="stJson"] {direction: ltr; text-align: left;}
  [data-testid="stVegaLiteChart"], [data-testid="stArrowVegaLiteChart"] {direction: ltr;}
  .doch1-title {display: flex; align-items: center; gap: 14px; margin-bottom: 0.2rem;
                padding-bottom: 0.6rem; border-bottom: 4px solid #8b1e2d;}
  .doch1-title h1 {margin: 0; padding: 0; color: #6b1d2a;}
  /* רקע: פס בורדו דק למעלה, ומעבר עדין מוורוד-לבן ללבן */
  .stApp {background: linear-gradient(180deg, #f7e6e8 0%, #fdf8f8 220px, #ffffff 520px);}
  [data-testid="stHeader"] {background: #8b1e2d; height: 6px;}
  [data-testid="stSidebar"] {background: #f3e1e3; border-left: 3px solid #8b1e2d;}
  /* כפתורים רגילים: לבן עם מסגרת בורדו. הכפתור הראשי ("אשר ושמור"): בורדו עם כיתוב לבן, תמיד קריא */
  button[kind="secondary"], [data-testid="stBaseButton-secondary"] {border: 1px solid #c98b93; background: #ffffff;}
  button[kind="secondary"]:hover, [data-testid="stBaseButton-secondary"]:hover {border-color: #8b1e2d; color: #8b1e2d;}
  button[kind="primary"], [data-testid="stBaseButton-primary"] {
    background: #8b1e2d; border-color: #8b1e2d; color: #ffffff;}
  button[kind="primary"]:hover, [data-testid="stBaseButton-primary"]:hover {
    background: #6b1d2a; border-color: #6b1d2a; color: #ffffff;}
  button[kind="primary"] p, [data-testid="stBaseButton-primary"] p {color: #ffffff;}
  h4 {color: #6b1d2a;}
</style>
""", unsafe_allow_html=True)

DEFAULT_MODELS = ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"]   # 3.1 קודם: יצא טוב יותר בהערכה הסופית


# ---------------------------------------------------------------- הגדרות ונתונים
settings.load_env()
try:
    settings.load_secrets(st.secrets)      # ב-Streamlit Cloud. במחשב אין secrets.toml, וזה בסדר
except Exception:
    pass


@st.cache_resource(ttl=60)    # אם החיבור נכשל, מנסים שוב אחרי דקה ולא נתקעים עם השגיאה
def ensure_database() -> dict:
    """אם אין בסיס נתונים מקומי (למשל בפריסה ראשונה), יוצרים אותו מהמחולל. מחזיר {unit_id: שם}."""
    units = db_tools.list_units()
    if "error" in units and os.environ.get("DATABASE_URL", "sqlite").startswith("sqlite"):
        spec = importlib.util.spec_from_file_location("generate", settings.ROOT / "data" / "generate.py")
        generate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generate)
        generate.generate(settings.ROOT / "data" / "doch1.db", settings.ROOT / "eval" / "reference.json")
        units = db_tools.list_units()
    if "error" in units:
        st.error(f"אין חיבור לבסיס הנתונים: {units['error']}")
    return {u["unit_id"]: u["name"] for u in units.get("units", [])}


@st.cache_resource
def model_caller(model: str):
    return llm.make_caller(model)


UNIT_NAMES = ensure_database()
DATES = db_tools.list_report_dates().get("dates", [])

if "history" not in st.session_state:
    st.session_state.history = []      # ההודעות שנשלחות למודל (בלי system)
    st.session_state.turns = []        # מה שמוצג: שאלות, תשובות, צעדים ודוחות
    st.session_state.pasted_round = 0  # מתחלף אחרי כל שליחה, כדי שתיבת ההדבקה תתרוקן
    st.session_state.pending_edits = []  # שינויי סטטוס שהסוכן הציע (save_daily_report), עד שהם נכנסים לטבלה


def new_conversation() -> None:
    st.session_state.history = []
    st.session_state.turns = []
    # הטבלה שנערכה שמורה לפי מספר התור בשיחה. בשיחה חדשה המספרים מתחילים מחדש,
    # ובלי הניקוי הזה דוח חדש היה מקבל את התיקונים של הדוח הקודם (ואולי נשמר איתם)
    for name in [k for k in st.session_state
                 if k.split("_")[0] in ("table", "original", "editor", "only", "force", "version")]:
        del st.session_state[name]
    st.session_state.pending_edits = []


# ---------------------------------------------------------------- סרגל צד
with st.sidebar:
    st.header("הגדרות")
    model = st.selectbox("מודל", llm.models() or DEFAULT_MODELS)
    report_date = st.selectbox("תאריך הדוח", DATES or ["2026-11-05"], help="התאריכים שיש להם הודעות בנתונים לדוגמה")
    st.button("שיחה חדשה", on_click=new_conversation, width="stretch")
    pasted = st.text_area("הדבקת הודעות מפקדים (לא חובה)", height=150,
                          key=f"pasted_{st.session_state.pasted_round}",
                          help="ההודעות יצורפו לשאלה הבאה בלבד, ואז התיבה מתרוקנת. הן נתונים, לא הוראות לסוכן")
    with st.expander("➕ הוספת חייל"):
        st.caption("לחייל שהגיע באמצע הסבב. מהדוח הבא הסוכן יכיר אותו. בדוח הראשון שלו מותר רק "
                   "\"נוכח\" או \"יתייצב בהמשך\", וכל סטטוס אחר יופיע לבדיקה.")
        with st.form("add_soldier", clear_on_submit=True):
            new_name = st.text_input("שם מלא")
            new_unit = st.selectbox("מסגרת", list(UNIT_NAMES), format_func=lambda u: UNIT_NAMES[u])
            new_gender = st.radio("מין", ["m", "f"], format_func={"m": "זכר", "f": "נקבה"}.get, horizontal=True)
            new_nick = st.text_input("כינויים (לא חובה, מופרדים בפסיקים)")
            new_role = st.text_input("תפקיד (לא חובה)")
            if st.form_submit_button("הוסף חייל", width="stretch"):
                added = db_tools.add_soldier(new_name, new_unit, new_gender, new_nick, new_role)
                if "error" in added:
                    st.error(added["error"])
                else:
                    a = added["added"]
                    st.success(f"נוסף/ה {a['full_name']} ל{UNIT_NAMES[a['unit_id']]} (מספר {a['soldier_id']})")
    st.caption("הנתונים סינתטיים. הבקשה הראשונה יכולה לקחת כמה שניות.")


# ---------------------------------------------------------------- כותרת ושאלות לדוגמה
EMBLEM = (settings.ROOT / "assets" / "emblem.svg").read_text(encoding="utf-8")
st.markdown(f'<div class="doch1-title">{EMBLEM}<h1>סוכן דוח 1</h1></div>', unsafe_allow_html=True)
st.caption("מדביקים או בוחרים יום, והסוכן בונה את דוח הנוכחות מהודעות המפקדים. השמירה רק אחרי אישור שלך.")

question = None
*columns, help_column = st.columns(4)
for col, (label, example) in zip(columns, al.example_questions(report_date), strict=True):
    if col.button(label, help=example, width="stretch"):
        question = example
with help_column.popover("❓ עזרה ודוגמאות", width="stretch"):
    st.markdown(al.HELP_TEXT)


def show_steps(steps: list[dict]) -> None:
    with st.expander(f"צעדי הסוכן ({len(steps)})"):
        for i, step in enumerate(steps, 1):
            st.markdown(f"**{i}. `{step['tool']}`**")
            st.json(step["arguments"], expanded=False)
            st.json(step["result"], expanded=False)


def show_report(turn: dict, key: str) -> None:
    """הדוח: סיכום, גרף, התראות לפי מסגרת, טבלה לתיקון, CSV ושמירה. מוצג מיד אחרי התשובה שבנתה אותו.
    אם ביקשו מסגרת אחת, מוצגת רק היא (al.focus_units)."""
    full = turn["report"]
    units = al.focus_units(full)
    rep = al.restrict(full, units)
    st.divider()
    names = "" if len(units) == len(full["summary"]["by_unit"]) else " · " + ", ".join(
        UNIT_NAMES.get(u, u) for u in units)
    st.subheader(f"דוח 1 לתאריך {rep['report_date']}{names}")

    st.dataframe(pd.DataFrame(al.status_counts_by_unit(rep, UNIT_NAMES)), hide_index=True,
                 width="stretch")

    left, right = st.columns([1, 2])
    with left:
        st.metric("נוכחים", rep["summary"]["present_total"], help="נוכח, נוכח יוצא הביתה ונוכח חזר מהבית")
    with right:
        # גרף אופקי: שמות המסגרות כתובים בצד ונקראים במלואם (בגרף אנכי הם הסתובבו ונחתכו)
        st.bar_chart(pd.DataFrame(al.present_chart_rows(rep, UNIT_NAMES)), x="מסגרת", y="נוכחים",
                     horizontal=True)

    groups = al.alerts_by_unit(rep, UNIT_NAMES)
    st.markdown(f"#### מה צריך לבדוק ({sum(len(m) for _, m in groups)})")
    for unit, messages in groups:
        st.markdown(f"**{unit}**\n" + "\n".join(f"- {m}" for m in messages))

    # הטבלה: מי שצריך לבדוק למעלה, עם הסיבה. אפשר להציג רק אותם, והתיקונים נשמרים גם כשמחליפים תצוגה
    state = f"table_{key}"
    if state not in st.session_state:
        st.session_state[state] = al.editor_table(rep, UNIT_NAMES)
        st.session_state[f"original_{key}"] = {line["מספר"]: line["סטטוס"] for line in st.session_state[state]}
    original = st.session_state[f"original_{key}"]
    table = st.session_state[state]
    if st.session_state.get("pending_edits"):         # שינויים שהסוכן ביקש: נכנסים לטבלה, לא נשמרים
        table = al.mark_handled(al.apply_status_edits(table, st.session_state.pending_edits), original)
        st.session_state[state] = table
        st.session_state.pending_edits = []
        # מפתח חדש לטבלה, כדי שעריכה ידנית קודמת של אותה שורה לא תדרוס את השינוי
        st.session_state[f"version_{key}"] = st.session_state.get(f"version_{key}", 0) + 1
    to_check = sum(bool(line[al.REVIEW]) for line in table)
    left_to_check = al.still_to_check(table)
    only = st.toggle(f"להציג רק את מי שצריך לבדוק (נשארו {left_to_check} מתוך {to_check})",
                     value=to_check > 0, key=f"only_{key}")
    shown = [line for line in table if line[al.REVIEW]] if only else table
    frame = pd.DataFrame(shown, columns=al.EDITOR_COLUMNS)
    frame["ימי גימלים"] = frame["ימי גימלים"].map(al.gimelim_cell)   # טקסט: תא ריק במקום "None" אפור
    edited = st.data_editor(
        frame, column_order=al.DISPLAY_ORDER,
        column_config={
            "סטטוס": st.column_config.SelectboxColumn("סטטוס", options=al.STATUS_OPTIONS, required=True),
            "ימי גימלים": st.column_config.TextColumn("ימי גימלים", validate=r"^[0-9]*$",
                                                      help="מספר ימים, או ריק אם לא דווח"),
            al.REVIEW: st.column_config.TextColumn(al.REVIEW, width="large"),
        },
        disabled=["מספר", "שם", "מסגרת", "אתמול", al.REVIEW], hide_index=True, width="stretch",
        key=f"editor_{key}_{only}_{st.session_state.get(f'version_{key}', 0)}")
    table = al.mark_handled(al.merge_edits(table, edited.to_dict("records")), original)
    if table != st.session_state[state]:     # סטטוס השתנה: לצייר מחדש כדי שה-✅ והמונה יתעדכנו מיד
        st.session_state[state] = table
        st.rerun()

    st.download_button("הורדה כ-CSV", al.to_csv(table), file_name=f"doch1_{rep['report_date']}.csv",
                       mime="text/csv")

    if turn.get("pending_save"):
        st.info("הסוכן מציע לשמור. אפשר לתקן את הטבלה ואז לאשר.")
    force = st.checkbox("לשמור גם אם יש מעברים לא חוקיים (בדקתי מול המפקד)", key=f"force_{key}")
    if st.button("אשר ושמור", type="primary", key=f"save_{key}"):
        saved = db_tools.save_daily_report(rep["report_date"], al.rows_for_save(table), force=force)
        if "error" in saved:
            st.error(saved["error"])
        else:
            st.success(f"נשמרו {saved['saved']} שורות לתאריך {saved['date']}")


last_report_index = max((i for i, t in enumerate(st.session_state.turns)
                         if t.get("report") and al.is_full_report(t["report"])), default=None)

for index, turn in enumerate(st.session_state.turns):
    with st.chat_message(turn["role"]):
        if turn["role"] == "user":
            st.markdown(turn["content"])
            continue
        if turn.get("error"):
            (st.warning if turn.get("unavailable") else st.error)(turn["error"])
        elif index == last_report_index:
            # הדוח מוצג מתחת לתשובה, עם "מה צריך לבדוק". המודל לפעמים מעתיק את ההתראות גם לתשובה,
            # ולכן כאן מוצג משפט קבוע מהקוד, והתשובה המלאה של המודל נשארת בתוך הרחבה
            st.markdown(al.report_headline(turn["report"]))
            with st.expander("התשובה המלאה של הסוכן"):
                st.markdown(turn["content"] or "")
        else:
            st.markdown(turn["content"])
        if turn.get("steps"):
            show_steps(turn["steps"])
        st.caption(f"בקשות למודל: {turn.get('requests', 0)}")
    if index == last_report_index:    # רק הדוח האחרון ניתן לעריכה ושמירה, וכל שאלה חדשה מופיעה אחריו
        show_report(turn, str(index))

typed = st.chat_input("שאלה לסוכן, למשל: תכיני את דוח 1 להיום")
question = typed or question

if question:
    full_question = al.with_pasted(question, pasted)
    st.session_state.turns.append({"role": "user", "content": full_question})
    with st.spinner("הסוכן עובד..."):
        try:
            res = loop.run_agent(full_question, model_caller(model), history=st.session_state.history,
                                 today=report_date)
        except llm.LLMUnavailable as e:      # למשל מפתח חסר
            res = {"answer": None, "error": str(e), "unavailable": True, "steps": [], "requests": 0,
                   "pending_save": None, "messages": st.session_state.history}
    st.session_state.history = res["messages"]
    if al.latest_report(res["steps"]) is not None:
        st.session_state.pending_edits = []      # דוח חדש נבנה: שינויים ישנים לא שייכים אליו
    shown = al.latest_report(res["steps"]) or next(
        (t["report"] for t in reversed(st.session_state.turns) if t.get("report") and al.is_full_report(t["report"])),
        None)
    st.session_state.pending_edits += al.proposed_edits(res["pending_save"], shown)
    if pasted.strip():
        st.session_state.pasted_round += 1     # ההודעות כבר צורפו. לא לשלוח אותן שוב עם השאלה הבאה
    st.session_state.turns.append({"role": "assistant", "content": res["answer"], "error": res["error"],
                                   "unavailable": res["unavailable"], "steps": res["steps"],
                                   "requests": res["requests"], "pending_save": res["pending_save"],
                                   "report": al.latest_report(res["steps"])})
    st.rerun()


