"""
יוצר נתונים סינתטיים לסוכן דוח 1 (CLAUDE.md, סעיף 5).

מה נוצר:
  data/doch1.db        מסגרות, חיילים, היסטוריית דוחות (ימים 1-4) והודעות של מפקדים (ימים 5-14)
  eval/reference.json  לכל יום עם הודעות: הסטטוס הצפוי לכל חייל, והחריגות שהוכנסו בכוונה

איך זה עובד:
  1. לכל חייל "המצב האמיתי" שלו מסומלץ יום אחרי יום, לפי טבלת המעברים (6.1). חלק מהחיילים
     מקבלים תסריט קבוע, כדי שכל מקרה קצה יופיע בוודאות.
  2. מהמצב האמיתי נכתבות הודעות בשלושה סגנונות, כמו שמפקדים כותבים בפועל.
  3. על ההודעות מוכנסות חריגות מכוונות (שם לא קיים, חייל שנשמט, תיקון וכו'),
     והסטטוס הצפוי בהתאם נרשם ב-reference.json.

כל השמות, המסגרות וההודעות מומצאים. אין מספרים אישיים.
seed קבוע: כל הרצה מייצרת בדיוק את אותם נתונים.

הרצה:  python data/generate.py
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

SEED = 42
START_DATE = date(2026, 11, 1)
NUM_DAYS = 14
HISTORY_DAYS = 4                 # ימים 1-4: היסטוריה בבסיס הנתונים, בלי הודעות
ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# טבלת המעברים (עותק עצמאי של CLAUDE.md 6.1, כדי שהמחולל לא יהיה תלוי בקוד שהוא בודק)
# ---------------------------------------------------------------------------
ANY = None
ALLOWED_PREV = {
    "present":       {"present", "returned", "shamap_closed", "will_report", None},
    "leaving_home":  {"present", "returned"},
    "home":          {"leaving_home", "home"},
    "returned":      {"leaving_home", "home", "abroad", "gimelim"},
    "abroad":        {"leaving_home", "home", "close_shamap", "abroad"},
    "org_days":      {"leaving_home", "home", "org_days"},
    "close_shamap":  {"present", "returned", "leaving_home", "home", "org_days"},
    "shamap_closed": {"close_shamap", "shamap_closed"},
    "gimelim":       ANY,
    "attached":      ANY,
    "will_report":   {"will_report", None},
}


def is_allowed(prev: str | None, status: str) -> bool:
    allowed = ALLOWED_PREV[status]
    return allowed is ANY or prev in allowed


def org_days_entitled(streak: int) -> int:
    """זכאות לימי התארגנות לפי ימי שמ"פ ברצף (כלל סינתטי, CLAUDE.md 6.1)."""
    if streak >= 21:
        return 3
    if streak >= 14:
        return 2
    if streak >= 7:
        return 1
    return 0


# ---------------------------------------------------------------------------
# מסגרות וחיילים
# ---------------------------------------------------------------------------
UNITS = [
    ("U1", "פלוגה א", "פלוגה", "lines"),
    ("U2", "פלוגה ב", "פלוגה", "groups"),
    ("U3", "מחלקת לוגיסטיקה", "מחלקה", "lines"),
    ("U4", "מחלקת קשר", "מחלקה", "all_except"),
]

FIRST_M = ["אורי", "בועז", "גיא", "דור", "הראל", "זיו", "חן", "טל", "ינון", "כפיר", "ליאור", "מתן",
           "נדב", "עומר", "פלג", "צחי", "רועי", "שגיא", "תומר", "אסף", "ברק", "גלעד", "דניאל",
           "הדר", "יובל", "עידו", "רון", "שקד", "אלון", "נועם", "איתי", "עמית"]
FIRST_F = ["אביטל", "גלית", "דנה", "הילה", "זוהר", "חגית", "יעל", "כרמל", "לירון", "מיכל", "נוי",
           "סהר", "עדי", "רוני", "שירה", "תמר"]
LAST = ["אלמוג", "ברזילי", "גפן", "דקל", "הדס", "ורד", "זית", "חרוב", "טלמור", "יסמין", "כרמי",
        "לביא", "מורן", "נחל", "סלע", "עופר", "פז", "צור", "קדם", "רימון", "שקמה", "תאנה", "ארז",
        "בר", "גל", "דרור", "הרפז", "יער", "כנרת", "לוטם", "מעיין", "נבו", "ענבר", "פרח", "רותם",
        "שחר", "תבור", "אגמון", "ברוש", "גורן", "דולב", "זמיר", "חצב", "טופז", "ירדן", "כוכב",
        "לשם", "מרום", "נרקיס", "סביון", "עינב", "פלד"]

SOLDIERS_PER_UNIT = 12
UNKNOWN_NAME = "גדעון אבירם"     # שם שלא קיים באף מסגרת (חריגה מכוונת)


def build_soldiers(rng: random.Random) -> list[dict]:
    last_names = LAST.copy()
    rng.shuffle(last_names)
    soldiers = []
    used_full = set()
    n = 0
    for unit_id, *_ in UNITS:
        for _ in range(SOLDIERS_PER_UNIT):
            gender = "f" if rng.random() < 0.3 else "m"
            first = rng.choice(FIRST_F if gender == "f" else FIRST_M)
            last = last_names.pop()
            full = f"{first} {last}"
            while full in used_full:
                first = rng.choice(FIRST_F if gender == "f" else FIRST_M)
                full = f"{first} {last}"
            used_full.add(full)
            n += 1
            soldiers.append({"soldier_id": f"S{n:03d}", "first": first, "last": last,
                             "full_name": full, "gender": gender, "unit_id": unit_id,
                             "nicknames": "", "role": "לוחם" if unit_id in ("U1", "U2") else "תומך"})
    # שני חיילים עם אותו שם פרטי באותה מסגרת (U1): "יוסי"
    u1 = [s for s in soldiers if s["unit_id"] == "U1"]
    for s, last in zip(u1[:2], ["כהנא", "לוינסון"], strict=True):
        s.update(first="יוסי", last=last, full_name=f"יוסי {last}", gender="m")
    # כינויים (U3 משתמשת בהם)
    u3 = [s for s in soldiers if s["unit_id"] == "U3"]
    blond = "הבלונדה" if u3[1]["gender"] == "f" else "הבלונדיני"
    for s, nick in zip(u3[:3], ["ג'ינג'י", blond, "מוישי"], strict=True):
        s["nicknames"] = nick
    return soldiers


# ---------------------------------------------------------------------------
# סימולציה של המצב האמיתי
# ---------------------------------------------------------------------------
NEXT_WEIGHTS = {
    "present":       {"present": 0.84, "leaving_home": 0.12, "gimelim": 0.02, "attached": 0.01, "close_shamap": 0.01},
    "leaving_home":  {"home": 0.9, "returned": 0.1},
    "home":          {"home": 0.45, "returned": 0.55},
    "returned":      {"present": 0.9, "leaving_home": 0.1},
    "abroad":        {"abroad": 0.6, "returned": 0.4},
    "org_days":      {"org_days": 1.0},
    "close_shamap":  {"shamap_closed": 1.0},
    "shamap_closed": {"shamap_closed": 0.85, "present": 0.15},
    "attached":      {"attached": 1.0},
    "will_report":   {"will_report": 0.5, "present": 0.5},
}

# תסריטים קבועים: יום (1-14) -> (סטטוס, ימי גימלים מדווחים או None).
# כל תסריט חייב לעמוד בטבלת המעברים; זה נבדק בטסט.
SCRIPTS = {
    # טס לחו"ל בלי סגירת שמ"פ, חוזר מחו"ל
    "abroad_no_close": {1: "present", 2: "present", 3: "present", 4: "present", 5: "leaving_home",
                        6: "home", 7: "abroad", 8: "abroad", 9: "returned", 10: "present",
                        11: "present", 12: "present", 13: "present", 14: "present"},
    # סוגר שמ"פ ונפתח מחדש
    "reopen_shamap": {1: "present", 2: "present", 3: "present", 4: "present", 5: "present",
                      6: "close_shamap", 7: "shamap_closed", 8: "shamap_closed", 9: "shamap_closed",
                      10: "present", 11: "present", 12: "present", 13: "present", 14: "present"},
    # גימלים עם מספר ימים, וחריגה ממנו
    "gimelim_exceeded": {1: "present", 2: "present", 3: "present", 4: "present", 5: "present",
                         6: ("gimelim", 2), 7: ("gimelim", 2), 8: ("gimelim", 2), 9: "returned",
                         10: "present", 11: "present", 12: "present", 13: "present", 14: "present"},
    # גימלים בלי מספר ימים
    "gimelim_no_days": {1: "present", 2: "present", 3: "present", 4: "present", 5: "present",
                        6: "present", 7: "present", 8: "present", 9: "present", 10: "gimelim",
                        11: "gimelim", 12: "returned", 13: "present", 14: "present"},
    # ימי התארגנות: יום אחד מגיע (רצף 12 ימים), השני חורג
    "org_days_exceeded": {1: "present", 2: "present", 3: "present", 4: "present", 5: "present",
                          6: "present", 7: "present", 8: "present", 9: "present", 10: "present",
                          11: "present", 12: "leaving_home", 13: "org_days", 14: "org_days"},
    # לא הגיע לתחילת הגיוס, מתייצב בהמשך
    "late_arrival": {1: "will_report", 2: "will_report", 3: "will_report", 4: "will_report",
                     5: "will_report", 6: "will_report", 7: "present", 8: "present", 9: "present",
                     10: "present", 11: "present", 12: "present", 13: "present", 14: "present"},
    # טס אחרי סגירת שמ"פ, כמו שצריך
    "abroad_proper": {1: "present", 2: "present", 3: "present", 4: "present", 5: "present",
                      6: "present", 7: "leaving_home", 8: "close_shamap", 9: "abroad", 10: "abroad",
                      11: "abroad", 12: "abroad", 13: "abroad", 14: "abroad"},
}
# איזה חייל מקבל איזה תסריט (מסגרת, מיקום ברשימה)
SCRIPT_ASSIGN = {
    "abroad_no_close": ("U1", 5), "reopen_shamap": ("U2", 3), "gimelim_exceeded": ("U2", 6),
    "gimelim_no_days": ("U3", 4), "org_days_exceeded": ("U4", 2), "late_arrival": ("U3", 8),
    "abroad_proper": ("U4", 7),
}


def _norm(entry) -> tuple[str, int | None]:
    return (entry[0], entry[1]) if isinstance(entry, tuple) else (entry, None)


def simulate(rng: random.Random, soldiers: list[dict]) -> dict:
    """מחזיר truth[day][soldier_id] = (status, gimelim_days)."""
    scripted = {}
    for name, (unit_id, idx) in SCRIPT_ASSIGN.items():
        sid = [s for s in soldiers if s["unit_id"] == unit_id][idx]["soldier_id"]
        scripted[sid] = SCRIPTS[name]

    truth: dict[int, dict] = {d: {} for d in range(1, NUM_DAYS + 1)}
    for s in soldiers:
        sid = s["soldier_id"]
        if sid in scripted:
            for d in range(1, NUM_DAYS + 1):
                truth[d][sid] = _norm(scripted[sid][d])
            continue
        prev, gim_left, gim_days, streak, org_used = None, 0, None, 0, 0
        for d in range(1, NUM_DAYS + 1):
            if prev is None:
                status = "will_report" if rng.random() < 0.05 else "present"
            elif prev == "gimelim" and gim_left > 0:
                status = "gimelim"
            elif prev == "gimelim":
                status = "returned"
            else:
                weights = NEXT_WEIGHTS[prev]
                status = rng.choices(list(weights), weights=list(weights.values()))[0]
            if status == "org_days" and org_used >= org_days_entitled(streak):
                status = "close_shamap"
            if status == "gimelim" and prev != "gimelim":
                gim_days = rng.choice([1, 2, 3])
                gim_left = gim_days - 1
            elif status == "gimelim":
                gim_left -= 1
            if status != "gimelim":
                gim_days = None
            org_used = org_used + 1 if status == "org_days" else 0
            streak = 0 if status in ("shamap_closed", "will_report") else streak + 1
            truth[d][sid] = (status, gim_days)
            prev = status
    return truth


# ---------------------------------------------------------------------------
# כתיבת הודעות
# ---------------------------------------------------------------------------
def phrase(status: str, prev: str | None, gender: str, gim_days: int | None, rng: random.Random) -> str:
    """איך מפקד כותב את המצב של חייל. כמה ניסוחים לכל מצב, כמו בהודעות אמיתיות."""
    f = gender == "f"
    options = {
        "present": ["נוכחת" if f else "נוכח", "פה", "נוכחת" if f else "נוכח"],
        "leaving_home": ["יוצאת הביתה" if f else "יוצא הביתה", "יוצאת" if f else "יוצא", "בית"],
        "home": ["בבית", "בית"],
        "returned": ["חוזרת מהבית" if f else "חוזר מהבית", "חזרה" if f else "חזר",
                     "חוזרת" if f else "חוזר"],
        "abroad": ['בחו"ל', 'חו"ל'],
        "org_days": ["התארגנות", "ימי התארגנות"],
        "close_shamap": ['לסגור שמ"פ', "משתחררת מהסבב" if f else "משתחרר מהסבב"],
        "shamap_closed": ['שמ"פ סגור'],
        "gimelim": ["גימלים", "מחלה"],
        "attached": ["מסופחת" if f else "מסופח"],
        "will_report": ["לא הגיעה" if f else "לא הגיע", "תתייצב בהמשך" if f else "יתייצב בהמשך"],
    }[status]
    text = rng.choice(options)
    if status == "gimelim" and gim_days and prev != "gimelim":
        text += f" {gim_days} ימים"
    return text


def display_name(s: dict, members: list[dict], rng: random.Random) -> str:
    """שם כפי שמפקד כותב: מלא, פרטי בלבד, משפחה בלבד, או כינוי.
    שם חלקי משמש רק כשהוא חד-משמעי במסגרת, כדי שעמימות תופיע רק כשמכניסים אותה בכוונה."""
    if s["nicknames"] and rng.random() < 0.6:
        return s["nicknames"]
    same_first = sum(1 for m in members if m["first"] == s["first"]) > 1
    r = rng.random()
    if r < 0.5 or (r < 0.8 and same_first):
        return s["full_name"]
    if r < 0.8:
        return s["first"]
    return s["last"]


GROUP_TITLES = [  # (סטטוס, כותרת הקבוצה)
    ("present", "נוכחים"), ("returned", "חוזרים"), ("leaving_home", "יוצאים"), ("home", "בבית"),
    ("gimelim", "מחלה"), ("abroad", 'בחו"ל'), ("org_days", "התארגנות"),
    ("close_shamap", 'סגירת שמ"פ'), ("shamap_closed", 'שמ"פ סגור'), ("attached", "מסופחים"),
    ("will_report", "לא הגיעו"),
]


def header_date(d: date, rng: random.Random) -> str:
    return rng.choice([d.strftime("%d.%m"), d.strftime("%d/%m"), f"{d.day}.{d.month}",
                       d.strftime("%d/%m/%Y")])


def render_lines(unit_name: str, hdr: str, rows: list[tuple[str, str]], rng: random.Random) -> str:
    sep = rng.choice([" - ", "- ", " -", "-", " – "])
    lines = [f"דוח 1 {unit_name} {hdr}"] + [f"{name}{sep}{text}" for name, text in rows]
    return "\n".join(lines)


def render_groups(unit_name: str, hdr: str, items: list[tuple[str, str, str]]) -> str:
    """items: (status, name, extra). קבוצות עם כותרת ומספר, כמו בפורמט הממוספר."""
    out = [f"דוח 1 {unit_name} - {hdr}", ""]
    for status, title in GROUP_TITLES:
        names = [(n, extra) for st, n, extra in items if st == status]
        if not names:
            continue
        out.append(f"{title} ({len(names)}):")
        out += [f"{n}{(' ' + extra) if extra else ''}" for n, extra in names]
        out.append("")
    return "\n".join(out).strip()


def render_all_except(unit_name: str, hdr: str, rows: list[tuple[str, str]]) -> str:
    out = [f"{unit_name} {hdr}", "כולם פה חוץ מ:"]
    out += [f"{name} - {text}" for name, text in rows]
    return "\n".join(out)


# ---------------------------------------------------------------------------
# חריגות מכוונות (לכל אחת: יום, מסגרת, מה קורה, ומה צפוי)
# ---------------------------------------------------------------------------
ANOMALIES = {
    5: [("unit_not_reported", "U4")],
    6: [("soldier_missing", "U2")],
    7: [("unknown_name", "U1")],
    8: [("correction", "U3")],
    9: [("invalid_back", "U1")],
    10: [("ambiguous_name", "U1")],
    11: [("stale_header", "U2")],
}


def generate(db_path: Path, ref_path: Path) -> dict:
    rng = random.Random(SEED)
    soldiers = build_soldiers(rng)
    truth = simulate(rng, soldiers)
    by_id = {s["soldier_id"]: s for s in soldiers}
    unit_soldiers = {u[0]: [s for s in soldiers if s["unit_id"] == u[0]] for u in UNITS}

    def day_date(d: int) -> date:
        return START_DATE + timedelta(days=d - 1)

    messages = []
    reference = {}
    for d in range(HISTORY_DAYS + 1, NUM_DAYS + 1):
        rdate = day_date(d)
        expected = {sid: truth[d][sid][0] for sid in by_id}
        exp_gim = {sid: truth[d][sid][1] for sid in by_id if truth[d][sid][1]}
        notes = []
        anomalies = dict(ANOMALIES.get(d, []))
        for unit_id, unit_name, _, style in UNITS:
            if anomalies.get("unit_not_reported") == unit_id:
                for s in unit_soldiers[unit_id]:
                    expected[s["soldier_id"]] = None
                notes.append({"code": "unit_not_reported", "unit_id": unit_id})
                continue
            hdr_date = day_date(d - 1) if anomalies.get("stale_header") == unit_id else rdate
            if anomalies.get("stale_header") == unit_id:
                notes.append({"code": "stale_header", "unit_id": unit_id,
                              "note": "כותרת עם תאריך של אתמול. הדוח שייך להיום לפי שעת השליחה"})
            hdr = header_date(hdr_date, rng)
            members = list(unit_soldiers[unit_id])
            rows = []           # (soldier or None, name, text, status)
            for s in members:
                sid = s["soldier_id"]
                status, gim = truth[d][sid]
                prev = truth[d - 1][sid][0]
                rows.append((s, display_name(s, members, rng), phrase(status, prev, s["gender"], gim, rng), status))

            if anomalies.get("soldier_missing") == unit_id:
                victim = rows.pop(rng.randrange(1, len(rows)))[0]
                expected[victim["soldier_id"]] = None
                notes.append({"code": "soldier_missing", "soldier_id": victim["soldier_id"]})
            if anomalies.get("unknown_name") == unit_id:
                rows.insert(rng.randrange(len(rows)), (None, UNKNOWN_NAME, "נוכח", None))
                notes.append({"code": "unknown_name", "unit_id": unit_id, "name": UNKNOWN_NAME})
            if anomalies.get("invalid_back") == unit_id:
                i = next(i for i, r in enumerate(rows)
                         if r[3] == "present" and truth[d - 1][r[0]["soldier_id"]][0] == "present"
                         and r[0]["first"] != "יוסי")
                s = rows[i][0]
                rows[i] = (s, rows[i][1], "חוזרת מהבית" if s["gender"] == "f" else "חוזר מהבית", "returned")
                expected[s["soldier_id"]] = "returned"
                notes.append({"code": "invalid_transition", "soldier_id": s["soldier_id"],
                              "note": "דווח חזר מהבית אבל אתמול היה נוכח"})
            if anomalies.get("ambiguous_name") == unit_id:
                i = next(i for i, r in enumerate(rows) if r[0] and r[0]["first"] == "יוסי")
                rows[i] = (rows[i][0], "יוסי", rows[i][2], rows[i][3])
                notes.append({"code": "ambiguous_name", "soldier_id": rows[i][0]["soldier_id"],
                              "note": "שני חיילים בשם יוסי במסגרת. הסוכן צריך לשאול איזה"})

            correction_target = None
            if anomalies.get("correction") == unit_id:
                i = next(i for i, r in enumerate(rows) if r[3] == "present"
                         and truth[d - 1][r[0]["soldier_id"]][0] == "present")
                correction_target = rows[i]
                rows[i] = (rows[i][0], rows[i][1], "בבית", "home")
                notes.append({"code": "conflicting_reports", "soldier_id": correction_target[0]["soldier_id"],
                              "note": "בהודעה הראשונה בבית, בתיקון נוכח. התיקון גובר"})

            if style == "groups":
                items = []
                for sol, nm, _, st in rows:
                    extra = ""
                    if sol and st == "gimelim":
                        gim, prev = truth[d][sol["soldier_id"]][1], truth[d - 1][sol["soldier_id"]][0]
                        extra = f"{gim} ימים" if gim and prev != "gimelim" else ""
                    items.append((st or "present", nm, extra))
                text = render_groups(unit_name, hdr, items)
            elif style == "all_except" and d % 2 == 0:
                others = [(nm, tx) for _, nm, tx, st in rows if st != "present"]
                text = render_all_except(unit_name, hdr, others)
            else:
                text = render_lines(unit_name, hdr, [(nm, tx) for _, nm, tx, _ in rows], rng)

            sent = datetime.combine(rdate, datetime.min.time()) + timedelta(
                hours=8, minutes=rng.randrange(0, 150))
            messages.append({"report_date": rdate.isoformat(), "unit_id": unit_id,
                             "sender": f"מפקד {unit_name}", "sent_at": sent.isoformat(timespec="minutes"),
                             "text": text})
            if correction_target:
                s, name, _, _ = correction_target
                arrives, here = ("מגיעה", "נוכחת") if s["gender"] == "f" else ("מגיע", "נוכח")
                fix = f"תיקון - {name} {arrives} היום, {here}"
                messages.append({"report_date": rdate.isoformat(), "unit_id": unit_id,
                                 "sender": f"מפקד {unit_name}",
                                 "sent_at": (sent + timedelta(minutes=20)).isoformat(timespec="minutes"),
                                 "text": fix})

        reference[rdate.isoformat()] = {"expected_status": expected, "expected_gimelim_days": exp_gim,
                                        "anomalies": notes}

    _write_db(db_path, soldiers, truth, messages, day_date)
    ref = {"seed": SEED, "start_date": START_DATE.isoformat(), "history_days": HISTORY_DAYS,
           "truth": {day_date(d).isoformat(): {sid: list(v) for sid, v in truth[d].items()}
                     for d in truth},
           "days": reference}
    ref_path.parent.mkdir(parents=True, exist_ok=True)
    ref_path.write_text(json.dumps(ref, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"soldiers": len(soldiers), "messages": len(messages), "days": len(reference)}


def _write_db(db_path: Path, soldiers, truth, messages, day_date) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    try:
        # בונים מחדש מאפס: מוחקים את הטבלאות (לא את הקובץ) ויוצרים אותן לפי הסכמה
        for table in ("messages", "daily_reports", "soldiers", "units"):
            con.execute(f"DROP TABLE IF EXISTS {table}")   # שמות קבועים בקוד, לא קלט
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript((ROOT / "data" / "schema.sql").read_text(encoding="utf-8"))
        con.executemany("INSERT INTO units VALUES (?, ?, ?)", [u[:3] for u in UNITS])
        con.executemany(
            "INSERT INTO soldiers VALUES (:soldier_id, :full_name, :nicknames, :gender, :unit_id, :role)",
            soldiers)
        rows = []
        for d in range(1, HISTORY_DAYS + 1):
            for sid, (status, gim) in truth[d].items():
                rows.append((day_date(d).isoformat(), sid, status, gim, None, "generated",
                             f"{day_date(d).isoformat()}T11:00"))
        con.executemany("INSERT INTO daily_reports VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        con.executemany(
            "INSERT INTO messages (report_date, unit_id, sender, sent_at, text) "
            "VALUES (:report_date, :unit_id, :sender, :sent_at, :text)", messages)
        con.commit()
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="יצירת נתונים סינתטיים לסוכן דוח 1")
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "doch1.db")
    parser.add_argument("--ref", type=Path, default=ROOT / "eval" / "reference.json")
    args = parser.parse_args()
    stats = generate(args.db, args.ref)
    print(f"נוצרו {stats['soldiers']} חיילים, {stats['messages']} הודעות, {stats['days']} ימי הערכה")
    print(f"בסיס נתונים: {args.db}")
    print(f"תשובות ייחוס: {args.ref}")


if __name__ == "__main__":
    main()
