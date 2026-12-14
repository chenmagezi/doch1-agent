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

st.set_page_config(page_title="סוכן דוח 1", page_icon="📋", layout="wide")
st.markdown("""
<style>
  .stApp, .stMarkdown, .stTextInput, .stTextArea, .stSelectbox, [data-testid="stSidebar"] {
    direction: rtl; text-align: right;
  }
  [data-testid="stChatMessage"] {direction: rtl;}
  code, pre, [data-testid="stJson"] {direction: ltr; text-align: left;}
  [data-testid="stVegaLiteChart"], [data-testid="stArrowVegaLiteChart"] {direction: ltr;}
</style>
""", unsafe_allow_html=True)

DEFAULT_MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]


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


def new_conversation() -> None:
    st.session_state.history = []
    st.session_state.turns = []


# ---------------------------------------------------------------- סרגל צד
with st.sidebar:
    st.header("הגדרות")
    model = st.selectbox("מודל", llm.models() or DEFAULT_MODELS)
    report_date = st.selectbox("תאריך הדוח", DATES or ["2026-11-05"], help="התאריכים שיש להם הודעות בנתונים לדוגמה")
    st.button("שיחה חדשה", on_click=new_conversation, width="stretch")
    pasted = st.text_area("הדבקת הודעות מפקדים (לא חובה)", height=150,
                          help="ההודעות יצורפו לשאלה הבאה. הן נתונים, לא הוראות לסוכן")
    st.caption("הנתונים סינתטיים. הבקשה הראשונה יכולה לקחת כמה שניות.")


# ---------------------------------------------------------------- כותרת ושאלות לדוגמה
st.title("📋 סוכן דוח 1")
st.caption("מדביקים או בוחרים יום, והסוכן בונה את דוח הנוכחות מהודעות המפקדים. השמירה רק אחרי אישור שלך.")

question = None
columns = st.columns(4)
for col, (label, example) in zip(columns, al.example_questions(report_date), strict=True):
    if col.button(label, help=example, width="stretch"):
        question = example


def show_steps(steps: list[dict]) -> None:
    with st.expander(f"צעדי הסוכן ({len(steps)})"):
        for i, step in enumerate(steps, 1):
            st.markdown(f"**{i}. `{step['tool']}`**")
            st.json(step["arguments"], expanded=False)
            st.json(step["result"], expanded=False)


def show_report(turn: dict, key: str) -> None:
    """הדוח: התראות, גרף, טבלה לתיקון, CSV ושמירה. מוצג מיד אחרי התשובה שבנתה אותו."""
    rep = turn["report"]
    st.divider()
    st.subheader(f"דוח 1 לתאריך {rep['report_date']}")

    st.dataframe(pd.DataFrame(al.status_counts_by_unit(rep, UNIT_NAMES)), hide_index=True,
                 width="stretch")

    left, right = st.columns([1, 2])
    with left:
        st.metric("נוכחים", rep["summary"]["present_total"], help="נוכח, נוכח יוצא הביתה ונוכח חזר מהבית")
        alerts = al.alert_messages(rep)
        st.markdown(f"**התראות ({len(alerts)})**")
        for message in alerts:
            st.warning(message)
    with right:
        # גרף אופקי: שמות המסגרות כתובים בצד ונקראים במלואם (בגרף אנכי הם הסתובבו ונחתכו)
        st.bar_chart(pd.DataFrame(al.present_chart_rows(rep, UNIT_NAMES)), x="מסגרת", y="נוכחים",
                     horizontal=True)

    frame = pd.DataFrame(al.report_table(rep, UNIT_NAMES), columns=al.COLUMNS)
    frame["ימי גימלים"] = frame["ימי גימלים"].map(al.gimelim_cell)   # טקסט: תא ריק במקום "None" אפור
    edited = st.data_editor(
        frame, column_order=al.DISPLAY_ORDER,
        column_config={
            "סטטוס": st.column_config.SelectboxColumn("סטטוס", options=al.STATUS_OPTIONS, required=True),
            "ימי גימלים": st.column_config.TextColumn("ימי גימלים", validate=r"^[0-9]*$",
                                                      help="מספר ימים, או ריק אם לא דווח"),
        },
        disabled=["מספר", "שם", "מסגרת", "אתמול"], hide_index=True, width="stretch",
        key=f"editor_{key}")
    table = edited.to_dict("records")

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
    st.session_state.turns.append({"role": "assistant", "content": res["answer"], "error": res["error"],
                                   "unavailable": res["unavailable"], "steps": res["steps"],
                                   "requests": res["requests"], "pending_save": res["pending_save"],
                                   "report": al.latest_report(res["steps"])})
    st.rerun()


