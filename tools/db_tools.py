"""
הכלים שעובדים מול בסיס הנתונים (CLAUDE.md 8.1, 8.2, 8.4), והעטיפה של build_report (8.3).

כללים לכל הכלים:
- מחזירים dict שאפשר להפוך ל-JSON. בשגיאה מחזירים {"error": "..."} ולא זורקים חריגה.
- כלי הסוכן (get_unit, lookup_soldier, build_report) קוראים רק דרך ro_connection.
- save_daily_report הוא היחיד שכותב, דרך rw_connection. הלולאה לא מריצה אותו: רק הממשק, אחרי "אשר".
- שאילתות פרמטריות בלבד, ושליפת מסגרת שלמה בשאילתה אחת (בלי N+1).
"""

from __future__ import annotations

import functools
import json
import re
from datetime import date, datetime, timedelta

from tools import db, rules
from tools.build_report import compute_report

REPORT_CUTOFF = "11:00"   # דוח 1 מוגש עד 11:00. הודעה שייכת לדוח לפי שעת השליחה  [6.0]
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NOT_SHAMAP = ("shamap_closed", "will_report")   # סטטוסים ששוברים את רצף ימי השמ"פ  [6.0]
GERESH = str.maketrans({"׳": "'", "’": "'", "`": "'", "״": '"'})


def _check_date(value: str) -> str | None:
    """מחזיר הודעת שגיאה אם התאריך לא בפורמט YYYY-MM-DD, אחרת None."""
    if not isinstance(value, str) or not DATE_RE.match(value):
        return f"תאריך לא תקין: {value!r}. הפורמט הוא YYYY-MM-DD"
    try:
        date.fromisoformat(value)
    except ValueError:
        return f"תאריך לא קיים: {value}"
    return None


def _guard(fn):
    """שגיאת בסיס נתונים הופכת להודעה שהמודל יכול להמשיך ממנה, במקום לעצור את הלולאה."""
    @functools.wraps(fn)   # שומר את החתימה, כדי שטסט ה-registry יוכל להשוות אותה להגדרות שנשלחות למודל
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except db.DatabaseUnavailable as e:
            return {"error": str(e)}
        except db.DB_ERRORS as e:
            return {"error": f"שגיאת בסיס נתונים: {e}"}
    return wrapper


# ---------------------------------------------------------------------------
# היסטוריה וחלון ההודעות
# ---------------------------------------------------------------------------
def _previous_report_date(con, report_date: str) -> str | None:
    return con.value("SELECT MAX(report_date) AS d FROM daily_reports WHERE report_date < :d", {"d": report_date})


def _message_window(report_date: str, previous: str | None) -> tuple[str, str]:
    """(התחלה, סוף] לפי שעת שליחה: מ-11:00 ביום הדוח הקודם ועד 11:00 ביום הדוח.  [6.0]"""
    start_day = previous or (date.fromisoformat(report_date) - timedelta(days=1)).isoformat()
    return f"{start_day}T{REPORT_CUTOFF}", f"{report_date}T{REPORT_CUTOFF}"


def _leading(history: list[dict], keep) -> list[dict]:
    """הדוחות הרצופים מהאחרון אחורה, כל עוד keep(status) מתקיים."""
    out = []
    for h in history:
        if not keep(h["status"]):
            break
        out.append(h)
    return out


def _soldier_state(soldier: dict, history: list[dict]) -> dict:
    """המצב של חייל עד הדוח הקודם, כולל. history ממוין מהחדש לישן.  [6.0, 8.2]"""
    gimelim = _leading(history, lambda st: st == "gimelim")
    streak = len(_leading(history, lambda st: st not in NOT_SHAMAP))
    return {
        **soldier,
        "yesterday_status": history[0]["status"] if history else None,
        "shamap_streak": streak,
        "org_days_used": len(_leading(history, lambda st: st == "org_days")),
        "org_days_entitled": rules.org_days_entitled(streak),
        # מספר הימים נשמר לרוב רק ביום הראשון של הגימלים, ולכן לוקחים את האחרון שדווח באותו רצף
        "gimelim_days_reported": next((g["gimelim_days"] for g in gimelim if g["gimelim_days"]), None),
        "gimelim_days_so_far": len(gimelim),
    }


def _load_soldiers(con, report_date: str, unit_id: str | None = None) -> list[dict]:
    """כל החיילים (או חיילי מסגרת אחת) עם ההיסטוריה שלהם לפני report_date, בשאילתה אחת."""
    rows = con.all(
        "SELECT s.soldier_id, s.full_name, s.nicknames, s.unit_id, r.status, r.gimelim_days "
        "FROM soldiers s LEFT JOIN daily_reports r "
        "  ON r.soldier_id = s.soldier_id AND r.report_date < :d "
        # CAST: ב-Postgres פרמטר שהוא רק NULL צריך טיפוס מפורש
        "WHERE (CAST(:u AS TEXT) IS NULL OR s.unit_id = :u) "
        "ORDER BY s.soldier_id, r.report_date DESC",
        {"d": report_date, "u": unit_id})
    soldiers: dict[str, tuple[dict, list[dict]]] = {}
    for row in rows:
        sid = row["soldier_id"]
        if sid not in soldiers:
            soldiers[sid] = ({"soldier_id": sid, "full_name": row["full_name"],
                              "nicknames": row["nicknames"] or "", "unit_id": row["unit_id"]}, [])
        if row["status"] is not None:
            soldiers[sid][1].append({"status": row["status"], "gimelim_days": row["gimelim_days"]})
    return [_soldier_state(s, hist) for s, hist in soldiers.values()]


# ---------------------------------------------------------------------------
# 8.2 get_unit
# ---------------------------------------------------------------------------
@_guard
def get_unit(unit_id: str, report_date: str) -> dict:
    """החיילים במסגרת, המצב שלהם עד אתמול, וההודעות של היום."""
    if err := _check_date(report_date):
        return {"error": err}
    with db.ro_connection() as con:
        # המודל רואה בהודעה את שם המסגרת ("פלוגה א"), לא את המזהה, ולכן מקבלים את שניהם
        unit = con.one("SELECT unit_id, name, unit_type FROM units WHERE unit_id = :u OR name = :u",
                       {"u": (unit_id or "").strip()})
        if unit is None:
            known = ", ".join(f"{u['unit_id']} ({u['name']})" for u in con.all(
                "SELECT unit_id, name FROM units ORDER BY unit_id"))
            return {"error": f"מסגרת לא קיימת: {unit_id!r}. המסגרות הקיימות: {known}"}
        unit_id = unit["unit_id"]
        previous = _previous_report_date(con, report_date)
        start, end = _message_window(report_date, previous)
        messages = con.all(
            "SELECT sent_at, sender, text FROM messages "
            "WHERE unit_id = :u AND substr(sent_at, 1, 16) > :start AND substr(sent_at, 1, 16) <= :end "
            "ORDER BY sent_at, message_id",
            {"u": unit_id, "start": start, "end": end})
        soldiers = _load_soldiers(con, report_date, unit_id)
    return {
        "unit": unit,
        "previous_report_date": previous,
        "reported_today": bool(messages),
        # message_order לפי סדר השליחה, כדי שהמודל יעביר אותו ב-mentions והתיקון יגבר  [6.2]
        "messages": [{"message_order": i, **m} for i, m in enumerate(messages, start=1)],
        "soldiers": soldiers,
    }


@_guard
def list_units() -> dict:
    """רשימת המסגרות, לבניית ההנחיות למודל. זה לא כלי של המודל."""
    with db.ro_connection() as con:
        return {"units": con.all("SELECT unit_id, name FROM units ORDER BY unit_id")}


@_guard
def list_report_dates() -> dict:
    """התאריכים שיש להם הודעות, לבחירת תאריך בממשק. זה לא כלי של המודל."""
    with db.ro_connection() as con:
        return {"dates": [r["report_date"] for r in con.all(
            "SELECT DISTINCT report_date FROM messages ORDER BY report_date")]}


# ---------------------------------------------------------------------------
# 8.1 lookup_soldier
# ---------------------------------------------------------------------------
def _words(text: str) -> list[str]:
    return (text or "").translate(GERESH).split()


@_guard
def lookup_soldier(name: str, unit_id: str | None = None) -> dict:
    """מזהה חייל לפי שם פרטי, שם משפחה, שם מלא או כינוי. לא מנחש בין כמה מועמדים."""
    query = _words(name)
    if not query:
        return {"error": "שם ריק"}
    with db.ro_connection() as con:
        if unit_id is not None and con.one("SELECT unit_id FROM units WHERE unit_id = :u", {"u": unit_id}) is None:
            return {"error": f"מסגרת לא קיימת: {unit_id!r}"}
        rows = con.all(
            "SELECT soldier_id, full_name, nicknames, unit_id FROM soldiers "
            "WHERE (CAST(:u AS TEXT) IS NULL OR unit_id = :u) ORDER BY soldier_id", {"u": unit_id})

    wanted = " ".join(query)
    matches = []
    for row in rows:
        nicknames = {" ".join(_words(n)) for n in (row["nicknames"] or "").split(",") if n.strip()}
        # מילים שלמות בלבד: "טל" מתאים ל"טל ברק" ולא ל"נוי טלמור"
        if set(query) <= set(_words(row["full_name"])) or wanted in nicknames:
            matches.append({"soldier_id": row["soldier_id"], "full_name": row["full_name"],
                            "unit_id": row["unit_id"]})
    if not matches:
        where = f" במסגרת {unit_id}" if unit_id else ""
        return {"error": f"לא נמצא חייל בשם {name.strip()!r}{where}"}
    if len(matches) == 1:
        return {"match": matches[0]}
    return {"candidates": matches}


# ---------------------------------------------------------------------------
# 8.3 build_report: קורא מבסיס הנתונים ומעביר לפונקציה הטהורה
# ---------------------------------------------------------------------------
@_guard
def build_report(report_date: str, mentions: list[dict], all_others: dict | list | None = None,
                 unknown_names: list[dict] | None = None) -> dict:
    """הופך את האזכורים שהמודל חילץ לדוח מלא ובדוק, לכל המסגרות."""
    if err := _check_date(report_date):
        return {"error": err}
    if not isinstance(mentions, list):
        return {"error": "mentions חייב להיות רשימה"}
    if isinstance(all_others, list):   # המודל שולח רשימה [{unit_id, event}], הפונקציה הטהורה מקבלת dict
        all_others = {item.get("unit_id"): item.get("event", "here") for item in all_others}
    with db.ro_connection() as con:
        units = con.all("SELECT unit_id, name FROM units ORDER BY unit_id")
        previous = _previous_report_date(con, report_date)
        start, end = _message_window(report_date, previous)
        reported = {row["unit_id"] for row in con.all(
            "SELECT DISTINCT unit_id FROM messages "
            "WHERE substr(sent_at, 1, 16) > :start AND substr(sent_at, 1, 16) <= :end",
            {"start": start, "end": end})}
        soldiers = _load_soldiers(con, report_date)
    return compute_report(report_date, previous, units, soldiers, reported, mentions,
                          all_others=all_others, unknown_names=unknown_names)


# ---------------------------------------------------------------------------
# 8.4 save_daily_report: רק מהממשק, אחרי "אשר"
# ---------------------------------------------------------------------------
def _validate_rows(rows, soldiers_by_id) -> str | None:
    if not rows:
        return "אין שורות לשמירה"
    seen = set()
    for row in rows:
        sid, status, gim = row.get("soldier_id"), row.get("status"), row.get("gimelim_days")
        if sid not in soldiers_by_id:
            return f"חייל לא קיים: {sid!r}"
        if sid in seen:
            return f"{soldiers_by_id[sid]['full_name']} מופיע/ה פעמיים"
        seen.add(sid)
        if status is None:
            return f"חסר סטטוס ל{soldiers_by_id[sid]['full_name']}. אי אפשר לשמור חייל בלי סטטוס"
        if status not in rules.STATUSES:
            return f"סטטוס לא מוכר: {status!r}"
        if gim is not None and (not isinstance(gim, int) or gim <= 0):
            return f"מספר ימי גימלים לא תקין: {gim!r}"
    return None


@_guard
def add_soldier(full_name: str, unit_id: str, gender: str, nicknames: str = "", role: str | None = None) -> dict:
    """מוסיף חייל שהגיע באמצע הסבב. רץ רק מהטופס בממשק, אחרי לחיצה של השלישה. זה לא כלי של המודל.
    המספר האישי במערכת נקבע לבד (S049 אחרי S048). מהדוח הבא הסוכן מכיר אותו."""
    full_name = " ".join((full_name or "").split())
    if len(full_name.split()) < 2:
        return {"error": "צריך שם פרטי ושם משפחה"}
    if gender not in ("m", "f"):
        return {"error": "מין לא תקין"}
    nicknames = ",".join(n.strip() for n in (nicknames or "").split(",") if n.strip())
    with db.rw_connection() as con:
        if con.one("SELECT unit_id FROM units WHERE unit_id = :u", {"u": unit_id}) is None:
            return {"error": f"מסגרת לא קיימת: {unit_id!r}"}
        if con.one("SELECT soldier_id FROM soldiers WHERE full_name = :n AND unit_id = :u",
                   {"n": full_name, "u": unit_id}) is not None:
            return {"error": f"{full_name} כבר רשום/ה במסגרת הזו"}
        ids = [r["soldier_id"] for r in con.all("SELECT soldier_id FROM soldiers")]
        numbers = [int(i[1:]) for i in ids if i[:1] == "S" and i[1:].isdigit()]
        soldier_id = f"S{max(numbers, default=0) + 1:03d}"
        con.many("INSERT INTO soldiers (soldier_id, full_name, nicknames, gender, unit_id, role) "
                 "VALUES (:sid, :name, :nick, :g, :u, :role)",
                 [{"sid": soldier_id, "name": full_name, "nick": nicknames, "g": gender, "u": unit_id,
                   "role": (role or "").strip() or None}])
    return {"added": {"soldier_id": soldier_id, "full_name": full_name, "unit_id": unit_id}}


@_guard
def save_daily_report(report_date: str, rows: list[dict], force: bool = False) -> dict:
    """שומר את הדוח. מעבר לא חוקי נשמר רק עם force=True (אישור מפורש מהממשק)."""
    if err := _check_date(report_date):
        return {"error": err}
    with db.rw_connection() as con:
        soldiers_by_id = {s["soldier_id"]: s for s in _load_soldiers(con, report_date)}
        if err := _validate_rows(rows, soldiers_by_id):
            return {"error": err}

        records, invalid = [], []
        for row in rows:
            s = soldiers_by_id[row["soldier_id"]]
            status, prev = row["status"], s["yesterday_status"]
            codes = [] if rules.is_allowed(prev, status) else ["invalid_transition"]
            if codes:
                invalid.append(f"{s['full_name']}: {rules.label(prev) if prev else 'אין דוח קודם'} → "
                               f"{rules.label(status)}")
            gim = row.get("gimelim_days")
            if status == "gimelim" and gim is None and prev == "gimelim":
                gim = s["gimelim_days_reported"]     # ממשיכים את מספר הימים שדווח בתחילת הגימלים
            records.append({"d": report_date, "sid": s["soldier_id"], "status": status,
                            "gim": gim if status == "gimelim" else None,
                            "alerts": json.dumps(codes) if codes else None,
                            "at": datetime.now().isoformat(timespec="seconds")})
        if invalid and not force:
            return {"error": "יש מעברים לא חוקיים, הדוח לא נשמר: " + "; ".join(invalid)}

        con.many(
            "INSERT INTO daily_reports (report_date, soldier_id, status, gimelim_days, alerts, source, saved_at) "
            "VALUES (:d, :sid, :status, :gim, :alerts, 'saved', :at) "
            "ON CONFLICT (report_date, soldier_id) DO UPDATE SET status = excluded.status, "
            "gimelim_days = excluded.gimelim_days, alerts = excluded.alerts, "
            "source = excluded.source, saved_at = excluded.saved_at",
            records)
    return {"saved": len(records), "date": report_date}
